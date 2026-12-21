"""
Versioned SQL database migration runner for PostgreSQL (psycopg).

Features:
- PostgreSQL advisory lock to prevent concurrent migration execution.
- Transactional DDL per migration so failed migrations roll back cleanly.
- SHA-256 checksum tracking in `schema_migrations` to detect drift/tampering.
- Safe adoption of pre-migration `public.urls` schemas with strict structural verification.
"""

from __future__ import annotations

import argparse
import hashlib
import logging
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Optional
from urllib.parse import urlparse

import psycopg
from psycopg import sql

from app.core.config import settings
from app.core.exceptions import MigrationError

logger = logging.getLogger("url_shortener")

DEFAULT_MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "migrations"
MIGRATION_FILENAME_RE = re.compile(r"^(\d{4})_([a-z0-9_]+)\.sql$")
MIGRATION_LOCK_ID = 847291034

EXPECTED_BASELINE_COLUMNS = {
    "id": ("bigint", "NO"),
    "short_code": ("character varying", "NO"),
    "original_url": ("text", "NO"),
    "created_at": ("timestamp with time zone", "NO"),
    "expires_at": ("timestamp with time zone", "YES"),
}


@dataclass(frozen=True)
class MigrationFile:
    version: str
    name: str
    path: Path
    checksum: str
    sql: str


def discover_migrations(migrations_dir: Path = DEFAULT_MIGRATIONS_DIR) -> List[MigrationFile]:
    """Discover and validate ordered SQL migration files."""
    if not migrations_dir.exists():
        raise MigrationError(f"Migrations directory does not exist: {migrations_dir}")

    migrations: List[MigrationFile] = []
    seen_versions: set[str] = set()
    for path in sorted(migrations_dir.iterdir()):
        if not path.is_file() or path.suffix != ".sql":
            continue
        match = MIGRATION_FILENAME_RE.match(path.name)
        if not match:
            raise MigrationError(
                f"Invalid migration filename '{path.name}'. Expected NNNN_description.sql."
            )
        version, name = match.groups()
        if version in seen_versions:
            raise MigrationError(f"Duplicate migration version '{version}'.")
        seen_versions.add(version)

        normalized_sql = path.read_text(encoding="utf-8").replace("\r\n", "\n")
        checksum = hashlib.sha256(normalized_sql.encode("utf-8")).hexdigest()
        migrations.append(
            MigrationFile(
                version=version,
                name=name,
                path=path,
                checksum=checksum,
                sql=normalized_sql,
            )
        )

    migrations.sort(key=lambda m: m.version)
    return migrations


def _ensure_history_table(conn: psycopg.Connection) -> None:
    with conn.cursor() as cursor:
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version VARCHAR(64) PRIMARY KEY,
                name VARCHAR(255) NOT NULL,
                checksum VARCHAR(64) NOT NULL,
                applied_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
                execution_ms INTEGER NOT NULL DEFAULT 0
            );
            """
        )


def _fetch_applied_migrations(conn: psycopg.Connection) -> dict[str, tuple[str, str]]:
    with conn.cursor() as cursor:
        cursor.execute("SELECT version, name, checksum FROM schema_migrations ORDER BY version;")
        return {row[0]: (row[1], row[2]) for row in cursor.fetchall()}


def _verify_existing_urls_schema(conn: psycopg.Connection) -> None:
    """
    Verify an existing pre-migration `public.urls` table matches the baseline schema
    before stamping `0001` as adopted. Raises MigrationError if incompatible.
    """
    with conn.cursor() as cursor:
        cursor.execute(
            """
            SELECT column_name, data_type, is_nullable, character_maximum_length
            FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = 'urls';
            """
        )
        rows = cursor.fetchall()

    columns = {row[0]: (row[1], row[2], row[3]) for row in rows}
    if set(columns.keys()) != set(EXPECTED_BASELINE_COLUMNS.keys()):
        raise MigrationError(
            "Existing public.urls table columns do not match expected baseline schema; refusing to stamp."
        )

    for col_name, (exp_type, exp_null) in EXPECTED_BASELINE_COLUMNS.items():
        actual_type, actual_null, max_len = columns[col_name]
        if actual_type != exp_type or actual_null != exp_null:
            raise MigrationError(
                f"Existing column '{col_name}' ({actual_type}, nullable={actual_null}) "
                f"is incompatible with baseline ({exp_type}, nullable={exp_null}); refusing to stamp."
            )
        if col_name == "short_code" and (max_len is None or max_len < 7):
            raise MigrationError("Existing short_code column length is incompatible with baseline.")

    with conn.cursor() as cursor:
        cursor.execute(
            """
            SELECT contype
            FROM pg_constraint
            WHERE conrelid = 'public.urls'::regclass;
            """
        )
        constraint_types = {row[0] for row in cursor.fetchall()}

    if "p" not in constraint_types or "u" not in constraint_types:
        raise MigrationError(
            "Existing public.urls table is missing required primary key or unique constraint; refusing to stamp."
        )


def _record_migration(
    conn: psycopg.Connection, migration: MigrationFile, execution_ms: int
) -> None:
    with conn.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO schema_migrations (version, name, checksum, execution_ms)
            VALUES (%s, %s, %s, %s);
            """,
            (migration.version, migration.name, migration.checksum, execution_ms),
        )


_ROLE_NAME_RE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


def _reconcile_role(
    cursor: psycopg.Cursor,
    role_name: str,
    role_password: str,
    *,
    inherit: bool,
) -> None:
    """
    Create or reconcile a least-privilege LOGIN role safely under both true SUPERUSER
    and managed non-superuser CREATEROLE admins (e.g., Neon `neondb_owner`).

    PostgreSQL rejects ALTER ROLE ... NOSUPERUSER/NOREPLICATION/NOBYPASSRLS when the
    calling role lacks SUPERUSER, even if the target role already has those flags false.
    Only emit privileged attribute changes when actually needed, and fail closed if an
    existing role holds disallowed privileges that the caller cannot revoke.
    """
    role_ident = sql.Identifier(role_name)
    cursor.execute(
        """
        SELECT rolsuper, rolreplication, rolbypassrls
        FROM pg_roles
        WHERE rolname = current_user;
        """
    )
    caller_row = cursor.fetchone()
    caller_super = bool(caller_row[0]) if caller_row else False
    caller_repl = bool(caller_row[1]) if caller_row else False
    caller_bypass = bool(caller_row[2]) if caller_row else False

    cursor.execute(
        """
        SELECT rolsuper, rolcreatedb, rolcreaterole, rolcanlogin, rolinherit, rolreplication, rolbypassrls
        FROM pg_roles
        WHERE rolname = %s;
        """,
        (role_name,),
    )
    existing = cursor.fetchone()

    if existing is None:
        attrs = ["LOGIN", "NOCREATEDB", "NOCREATEROLE", "INHERIT" if inherit else "NOINHERIT"]
        if caller_super:
            attrs.extend(["NOSUPERUSER", "NOREPLICATION", "NOBYPASSRLS"])
        else:
            if caller_repl:
                attrs.append("NOREPLICATION")
            if caller_bypass:
                attrs.append("NOBYPASSRLS")
        stmt = sql.SQL("CREATE ROLE {} WITH " + " ".join(attrs) + " PASSWORD {};").format(
            role_ident, sql.Literal(role_password)
        )
        cursor.execute(stmt)
    else:
        (
            rolsuper,
            rolcreatedb,
            rolcreaterole,
            rolcanlogin,
            rolinherit,
            rolreplication,
            rolbypassrls,
        ) = (bool(v) for v in existing)

        alter_clauses: list[str] = []
        if not rolcanlogin:
            alter_clauses.append("LOGIN")
        if rolinherit != inherit:
            alter_clauses.append("INHERIT" if inherit else "NOINHERIT")
        if rolcreatedb:
            alter_clauses.append("NOCREATEDB")
        if rolcreaterole:
            alter_clauses.append("NOCREATEROLE")

        if rolsuper:
            if not caller_super:
                raise MigrationError(
                    f"Existing role '{role_name}' has SUPERUSER privilege which current_user cannot revoke."
                )
            alter_clauses.append("NOSUPERUSER")
        if rolreplication:
            if not (caller_super or caller_repl):
                raise MigrationError(
                    f"Existing role '{role_name}' has REPLICATION privilege which current_user cannot revoke."
                )
            alter_clauses.append("NOREPLICATION")
        if rolbypassrls:
            if not (caller_super or caller_bypass):
                raise MigrationError(
                    f"Existing role '{role_name}' has BYPASSRLS privilege which current_user cannot revoke."
                )
            alter_clauses.append("NOBYPASSRLS")

        alter_clauses.append("PASSWORD {}")
        stmt = sql.SQL("ALTER ROLE {} WITH " + " ".join(alter_clauses) + ";").format(
            role_ident, sql.Literal(role_password)
        )
        cursor.execute(stmt)

    # Verify least-privilege posture after create/alter
    cursor.execute(
        """
        SELECT rolsuper, rolcreatedb, rolcreaterole, rolcanlogin, rolinherit, rolreplication, rolbypassrls
        FROM pg_roles
        WHERE rolname = %s;
        """,
        (role_name,),
    )
    verified = cursor.fetchone()
    if verified is None:
        raise MigrationError(f"Role '{role_name}' was not found after provisioning.")
    v_super, v_createdb, v_createrole, v_login, v_inherit, v_repl, v_bypass = (bool(v) for v in verified)
    if v_super or v_createdb or v_createrole or v_repl or v_bypass or not v_login or v_inherit != inherit:
        raise MigrationError(
            f"Role '{role_name}' failed least-privilege verification after provisioning."
        )


def ensure_runtime_role_privileges(
    conn: psycopg.Connection,
    role_name: str,
    role_password: str,
    db_name: str,
) -> None:
    """
    Ensure a dedicated non-superuser runtime role exists with least-privilege
    grants for URL shortening, redirection, and readiness verification only.
    """
    if not _ROLE_NAME_RE.fullmatch(role_name):
        raise MigrationError("Invalid runtime role name format.")
    if not _ROLE_NAME_RE.fullmatch(db_name):
        raise MigrationError("Invalid database name format.")
    if not role_password:
        raise MigrationError("APP_DB_PASSWORD must be non-empty when provisioning runtime role.")

    role_ident = sql.Identifier(role_name)
    db_ident = sql.Identifier(db_name)

    with conn.transaction():
        with conn.cursor() as cursor:
            _reconcile_role(cursor, role_name, role_password, inherit=False)

            cursor.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {};").format(db_ident, role_ident))
            cursor.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {};").format(role_ident))
            cursor.execute(sql.SQL("REVOKE CREATE ON SCHEMA public FROM {};").format(role_ident))
            cursor.execute(
                sql.SQL("GRANT SELECT, INSERT ON TABLE public.urls TO {};").format(role_ident)
            )
            cursor.execute(
                sql.SQL("REVOKE DELETE ON TABLE public.urls FROM {};").format(role_ident)
            )
            cursor.execute(
                sql.SQL("GRANT USAGE, SELECT ON SEQUENCE public.urls_id_seq TO {};").format(role_ident)
            )
            cursor.execute(
                sql.SQL("GRANT SELECT ON TABLE public.schema_migrations TO {};").format(role_ident)
            )

            cursor.execute(
                """
                SELECT 1
                FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = 'urls' AND column_name = 'deleted_at';
                """
            )
            if cursor.fetchone() is not None:
                cursor.execute(
                    sql.SQL("REVOKE UPDATE ON TABLE public.urls FROM {};").format(role_ident)
                )
                cursor.execute(
                    sql.SQL(
                        "GRANT UPDATE (original_url, title, expires_at, updated_at, deactivated_at, deleted_at) "
                        "ON TABLE public.urls TO {};"
                    ).format(role_ident)
                )

            cursor.execute("SELECT to_regclass('public.users'), to_regclass('public.user_sessions');")
            users_tbl, sessions_tbl = cursor.fetchone()
            if users_tbl is not None:
                cursor.execute(
                    sql.SQL("GRANT SELECT, INSERT ON TABLE public.users TO {};").format(role_ident)
                )
                cursor.execute(
                    sql.SQL("REVOKE UPDATE, DELETE ON TABLE public.users FROM {};").format(role_ident)
                )
                cursor.execute(
                    sql.SQL(
                        "GRANT UPDATE (email, password_hash, updated_at, password_changed_at) "
                        "ON TABLE public.users TO {};"
                    ).format(role_ident)
                )
                cursor.execute(
                    sql.SQL("GRANT USAGE, SELECT ON SEQUENCE public.users_id_seq TO {};").format(role_ident)
                )

            if sessions_tbl is not None:
                cursor.execute(
                    sql.SQL("GRANT SELECT, INSERT, DELETE ON TABLE public.user_sessions TO {};").format(role_ident)
                )
                cursor.execute(
                    sql.SQL("REVOKE UPDATE ON TABLE public.user_sessions FROM {};").format(role_ident)
                )
                cursor.execute(
                    sql.SQL(
                        "GRANT UPDATE (last_seen_at, idle_expires_at, revoked_at) "
                        "ON TABLE public.user_sessions TO {};"
                    ).format(role_ident)
                )

            cursor.execute("SELECT to_regclass('public.click_events');")
            if cursor.fetchone()[0] is not None:
                cursor.execute(
                    sql.SQL("GRANT SELECT ON TABLE public.click_events TO {};").format(role_ident)
                )
                cursor.execute(
                    sql.SQL("REVOKE INSERT, UPDATE, DELETE ON TABLE public.click_events FROM {};").format(role_ident)
                )
    logger.info("Ensured least-privilege grants for runtime role '%s'.", role_name)


def ensure_worker_role_privileges(
    conn: psycopg.Connection,
    role_name: str,
    role_password: str,
    db_name: str,
) -> None:
    """
    Ensure the analytics worker role exists with strictly scoped write/prune
    permissions on public.click_events only (zero access to users or sessions).
    """
    if not _ROLE_NAME_RE.fullmatch(role_name):
        raise MigrationError("Invalid worker role name format.")
    if not _ROLE_NAME_RE.fullmatch(db_name):
        raise MigrationError("Invalid database name format.")
    if not role_password:
        raise MigrationError("WORKER_DB_PASSWORD must be non-empty when provisioning worker role.")

    role_ident = sql.Identifier(role_name)
    db_ident = sql.Identifier(db_name)

    with conn.transaction():
        with conn.cursor() as cursor:
            _reconcile_role(cursor, role_name, role_password, inherit=False)

            cursor.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {};").format(db_ident, role_ident))
            cursor.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {};").format(role_ident))
            cursor.execute(sql.SQL("REVOKE CREATE ON SCHEMA public FROM {};").format(role_ident))
            cursor.execute(
                sql.SQL("GRANT SELECT ON TABLE public.schema_migrations TO {};").format(role_ident)
            )
            cursor.execute("SELECT to_regclass('public.click_events');")
            if cursor.fetchone()[0] is not None:
                cursor.execute(
                    sql.SQL("GRANT SELECT, INSERT, DELETE ON TABLE public.click_events TO {};").format(role_ident)
                )
                cursor.execute(
                    sql.SQL("REVOKE UPDATE ON TABLE public.click_events FROM {};").format(role_ident)
                )
                cursor.execute(
                    sql.SQL("GRANT USAGE, SELECT ON SEQUENCE public.click_events_id_seq TO {};").format(role_ident)
                )
    logger.info("Ensured least-privilege grants for worker role '%s'.", role_name)


def ensure_monitor_role_privileges(
    conn: psycopg.Connection,
    role_name: str,
    role_password: str,
    database_name: str,
) -> None:
    """
    Create or reconcile a dedicated PostgreSQL monitoring role with pg_monitor
    privileges ONLY and zero access to application tables (urls, users, user_sessions, click_events).
    """
    if not _ROLE_NAME_RE.fullmatch(role_name):
        raise MigrationError(f"Invalid MONITOR_DB_USER identifier: '{role_name}'.")
    if not role_password:
        raise MigrationError("MONITOR_DB_PASSWORD must not be empty when MONITOR_DB_USER is set.")

    role_ident = sql.Identifier(role_name)
    db_ident = sql.Identifier(database_name)

    with conn.transaction():
        with conn.cursor() as cursor:
            _reconcile_role(cursor, role_name, role_password, inherit=True)

            cursor.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {};").format(db_ident, role_ident))
            cursor.execute(sql.SQL("GRANT pg_monitor TO {};").format(role_ident))
            cursor.execute(sql.SQL("REVOKE ALL ON SCHEMA public FROM {};").format(role_ident))
            cursor.execute(sql.SQL("REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM {};").format(role_ident))
    logger.info("Ensured pg_monitor read-only role '%s' with zero application table grants.", role_name)


def run_migrations(
    conninfo: Optional[str] = None,
    migrations_dir: Path = DEFAULT_MIGRATIONS_DIR,
) -> List[str]:
    """
    Apply all pending SQL migrations in version order under a PostgreSQL advisory lock.
    Returns the list of versions newly applied or adopted during this run.
    """
    dsn = conninfo or settings.migration_conninfo
    migrations = discover_migrations(migrations_dir)
    if not migrations:
        raise MigrationError("No SQL migration files found.")

    applied_now: List[str] = []

    with psycopg.connect(dsn, connect_timeout=settings.DB_CONNECT_TIMEOUT_SECONDS) as conn:
        conn.autocommit = True
        with conn.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_lock(%s);", (MIGRATION_LOCK_ID,))

        try:
            with conn.transaction():
                _ensure_history_table(conn)
                applied = _fetch_applied_migrations(conn)

            # Verify checksums of already-applied migrations
            for migration in migrations:
                if migration.version in applied:
                    applied_name, applied_checksum = applied[migration.version]
                    if applied_checksum != migration.checksum:
                        raise MigrationError(
                            f"Checksum mismatch for applied migration {migration.version}_{applied_name}."
                        )

            for migration in migrations:
                if migration.version in applied:
                    continue

                started = time.monotonic()
                with conn.transaction():
                    if migration.version == "0001":
                        with conn.cursor() as cursor:
                            cursor.execute("SELECT to_regclass('public.urls');")
                            urls_exists = cursor.fetchone()[0] is not None

                        if urls_exists:
                            _verify_existing_urls_schema(conn)
                            _record_migration(conn, migration, execution_ms=0)
                            logger.info(
                                "Adopted existing database schema at baseline migration %s_%s.",
                                migration.version,
                                migration.name,
                            )
                            applied_now.append(migration.version)
                            continue

                    with conn.cursor() as cursor:
                        cursor.execute(migration.sql)
                    elapsed_ms = int((time.monotonic() - started) * 1000)
                    _record_migration(conn, migration, execution_ms=elapsed_ms)
                    logger.info(
                        "Applied migration %s_%s in %dms.",
                        migration.version,
                        migration.name,
                        elapsed_ms,
                    )
                    applied_now.append(migration.version)

            app_db_user = os.environ.get("APP_DB_USER", "").strip()
            app_db_password = os.environ.get("APP_DB_PASSWORD", "")
            if app_db_user and app_db_password:
                db_name = os.environ.get("POSTGRES_DB") or urlparse(dsn).path.lstrip("/")
                ensure_runtime_role_privileges(conn, app_db_user, app_db_password, db_name)

            worker_db_user = os.environ.get("WORKER_DB_USER", "").strip()
            worker_db_password = os.environ.get("WORKER_DB_PASSWORD", "")
            if worker_db_user and worker_db_password:
                db_name = os.environ.get("POSTGRES_DB") or urlparse(dsn).path.lstrip("/")
                ensure_worker_role_privileges(conn, worker_db_user, worker_db_password, db_name)

            monitor_db_user = os.environ.get("MONITOR_DB_USER", "").strip()
            monitor_db_password = os.environ.get("MONITOR_DB_PASSWORD", "")
            if monitor_db_user and monitor_db_password:
                db_name = os.environ.get("POSTGRES_DB") or urlparse(dsn).path.lstrip("/")
                ensure_monitor_role_privileges(conn, monitor_db_user, monitor_db_password, db_name)
        except MigrationError:
            raise
        except psycopg.Error as exc:
            raise MigrationError(f"Database migration failed: {type(exc).__name__}: {exc}") from exc
        finally:
            try:
                with conn.cursor() as cursor:
                    cursor.execute("SELECT pg_advisory_unlock(%s);", (MIGRATION_LOCK_ID,))
            except Exception as unlock_exc:
                logger.warning("Failed to release migration advisory lock: %s", type(unlock_exc).__name__)

    return applied_now


def get_migration_status(
    conninfo: Optional[str] = None,
    migrations_dir: Path = DEFAULT_MIGRATIONS_DIR,
) -> dict:
    """Return applied, pending, and drift status for CLI inspection and diagnostics."""
    dsn = conninfo or settings.migration_conninfo
    migrations = discover_migrations(migrations_dir)

    with psycopg.connect(dsn, connect_timeout=settings.DB_CONNECT_TIMEOUT_SECONDS) as conn:
        with conn.cursor() as cursor:
            cursor.execute("SELECT to_regclass('public.schema_migrations');")
            has_table = cursor.fetchone()[0] is not None

        applied = _fetch_applied_migrations(conn) if has_table else {}

    pending = [m.version for m in migrations if m.version not in applied]
    checksum_mismatches = [
        m.version
        for m in migrations
        if m.version in applied and applied[m.version][1] != m.checksum
    ]
    return {
        "applied": sorted(applied.keys()),
        "pending": pending,
        "checksum_mismatches": checksum_mismatches,
        "is_up_to_date": not pending and not checksum_mismatches,
    }


def are_migrations_current(
    conn: psycopg.Connection,
    migrations_dir: Path = DEFAULT_MIGRATIONS_DIR,
) -> bool:
    """Lightweight check used by readiness probes on an active pooled connection."""
    expected_versions = {m.version for m in discover_migrations(migrations_dir)}
    with conn.cursor() as cursor:
        cursor.execute("SELECT to_regclass('public.schema_migrations');")
        if cursor.fetchone()[0] is None:
            return False
        cursor.execute("SELECT version FROM schema_migrations;")
        applied_versions = {row[0] for row in cursor.fetchall()}
    return expected_versions.issubset(applied_versions)


def main(argv: Optional[Iterable[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="URL Shortener PostgreSQL migration CLI")
    parser.add_argument("command", nargs="?", default="up", choices=["up", "status"])
    args = parser.parse_args(list(argv) if argv is not None else None)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

    if args.command == "status":
        status = get_migration_status()
        print(status)
        return 0 if status["is_up_to_date"] else 1

    applied = run_migrations()
    print(f"Migrations complete. Newly applied: {applied or 'none (up to date)'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
