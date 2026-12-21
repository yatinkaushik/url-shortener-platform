import os
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlparse, urlunparse
import uuid

import psycopg
import pytest

from app.core.config import settings
from app.core.exceptions import MigrationError
from app.db.migrate import (
    DEFAULT_MIGRATIONS_DIR,
    are_migrations_current,
    ensure_runtime_role_privileges,
    ensure_worker_role_privileges,
    get_migration_status,
    run_migrations,
)


def _admin_and_db_dsn(db_name: str) -> tuple[str, str]:
    base_dsn = os.environ.get("MIGRATION_TEST_DATABASE_URL") or settings.database_conninfo
    parsed = urlparse(base_dsn)
    admin_dsn = urlunparse(parsed._replace(path="/postgres"))
    target_dsn = urlunparse(parsed._replace(path=f"/{db_name}"))
    return admin_dsn, target_dsn


@contextmanager
def ephemeral_database(prefix: str):
    db_name = f"{prefix}_{uuid.uuid4().hex[:8]}"
    admin_dsn, target_dsn = _admin_and_db_dsn(db_name)
    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{db_name}";')
    try:
        yield target_dsn
    finally:
        with psycopg.connect(admin_dsn, autocommit=True) as conn:
            conn.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s AND pid <> pg_backend_pid();",
                (db_name,),
            )
            conn.execute(f'DROP DATABASE IF EXISTS "{db_name}";')


@pytest.mark.integration
def test_migration_fresh_database_and_idempotency():
    with ephemeral_database("mig_fresh") as dsn:
        applied_first = run_migrations(conninfo=dsn)
        assert applied_first == ["0001", "0002", "0003", "0004", "0005", "0006"]

        status = get_migration_status(conninfo=dsn)
        assert status["applied"] == ["0001", "0002", "0003", "0004", "0005", "0006"]
        assert status["pending"] == []
        assert status["is_up_to_date"] is True

        # Repeated execution is a no-op
        applied_second = run_migrations(conninfo=dsn)
        assert applied_second == []

        with psycopg.connect(dsn) as conn:
            assert are_migrations_current(conn) is True
            indexes = {
                row[0]
                for row in conn.execute(
                    "SELECT indexname FROM pg_indexes WHERE tablename = 'urls';"
                ).fetchall()
            }
            assert "urls_short_code_key" in indexes
            assert "idx_urls_expires_at_active" in indexes
            assert "idx_urls_short_code" not in indexes


@pytest.mark.integration
def test_migration_adopts_existing_schema_preserving_data():
    with ephemeral_database("mig_existing") as dsn:
        # Set up pre-migration schema and data
        with psycopg.connect(dsn, autocommit=True) as conn:
            conn.execute(
                """
                CREATE TABLE urls (
                    id BIGSERIAL PRIMARY KEY,
                    short_code VARCHAR(10) NOT NULL UNIQUE,
                    original_url TEXT NOT NULL,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    expires_at TIMESTAMPTZ
                );
                CREATE INDEX idx_urls_short_code ON urls (short_code);
                INSERT INTO urls (short_code, original_url, created_at, expires_at)
                VALUES
                    ('AbCd123', 'https://example.com/1', NOW() - INTERVAL '1 hour', NULL),
                    ('XyZ9876', 'https://example.com/2', NOW() - INTERVAL '1 hour', NOW() + INTERVAL '1 hour');
                """
            )

        applied = run_migrations(conninfo=dsn)
        assert applied == ["0001", "0002", "0003", "0004", "0005", "0006"]

        with psycopg.connect(dsn) as conn:
            rows = conn.execute(
                "SELECT id, short_code, original_url FROM urls ORDER BY id;"
            ).fetchall()
            assert rows == [
                (1, "AbCd123", "https://example.com/1"),
                (2, "XyZ9876", "https://example.com/2"),
            ]
            seq_val = conn.execute("SELECT last_value FROM urls_id_seq;").fetchone()[0]
            assert seq_val == 2

            constraints = {
                row[0]
                for row in conn.execute(
                    "SELECT conname FROM pg_constraint WHERE conrelid = 'public.urls'::regclass;"
                ).fetchall()
            }
            assert {
                "urls_pkey",
                "urls_short_code_key",
                "chk_urls_short_code_format",
                "chk_urls_expires_after_created",
                "chk_urls_original_url_nonempty",
            }.issubset(constraints)


@pytest.mark.integration
def test_migration_refuses_incompatible_existing_schema():
    with ephemeral_database("mig_incompat") as dsn:
        with psycopg.connect(dsn, autocommit=True) as conn:
            conn.execute("CREATE TABLE urls (id INT PRIMARY KEY, short_code TEXT);")

        with pytest.raises(MigrationError, match="refusing to stamp"):
            run_migrations(conninfo=dsn)


@pytest.mark.integration
def test_migration_rollback_and_checksum_drift(tmp_path: Path):
    for f in DEFAULT_MIGRATIONS_DIR.glob("*.sql"):
        (tmp_path / f.name).write_text(f.read_text(encoding="utf-8"), encoding="utf-8")

    # Add a failing 0007 migration that creates a table before failing
    (tmp_path / "0007_broken.sql").write_text(
        "CREATE TABLE partial_should_rollback (id INT);\nINVALID SQL STATEMENT;\n",
        encoding="utf-8",
    )

    with ephemeral_database("mig_fail") as dsn:
        # Apply real migrations first using real dir
        run_migrations(conninfo=dsn, migrations_dir=DEFAULT_MIGRATIONS_DIR)

        with pytest.raises(MigrationError):
            run_migrations(conninfo=dsn, migrations_dir=tmp_path)

        with psycopg.connect(dsn) as conn:
            assert conn.execute("SELECT to_regclass('public.partial_should_rollback');").fetchone()[0] is None
            versions = [
                r[0]
                for r in conn.execute("SELECT version FROM schema_migrations ORDER BY version;").fetchall()
            ]
            assert versions == ["0001", "0002", "0003", "0004", "0005", "0006"]

        # Checksum drift detection
        (tmp_path / "0007_broken.sql").unlink()
        (tmp_path / "0002_optimize_indexes_and_constraints.sql").write_text(
            "-- tampered\n", encoding="utf-8"
        )
        with pytest.raises(MigrationError, match="Checksum mismatch"):
            run_migrations(conninfo=dsn, migrations_dir=tmp_path)


@pytest.mark.integration
def test_migration_provisions_least_privilege_runtime_role():
    role_name = f"rt_role_{uuid.uuid4().hex[:8]}"
    admin_dsn, _ = _admin_and_db_dsn("postgres")
    try:
        with ephemeral_database("mig_role") as dsn:
            db_name = urlparse(dsn).path.lstrip("/")
            run_migrations(conninfo=dsn)
            with psycopg.connect(dsn, autocommit=True) as conn:
                ensure_runtime_role_privileges(conn, role_name, "test_pw_123!", db_name)
            rt_dsn = urlunparse(
                urlparse(dsn)._replace(
                    netloc=f"{role_name}:test_pw_123!@{urlparse(dsn).hostname}:{urlparse(dsn).port or 5432}"
                )
            )
            with psycopg.connect(rt_dsn) as rt_conn:
                assert are_migrations_current(rt_conn) is True
                rt_conn.execute(
                    "INSERT INTO urls (short_code, original_url) VALUES ('RoleTst', 'https://example.com/');"
                )
                rt_conn.commit()
    finally:
        with psycopg.connect(admin_dsn, autocommit=True) as admin_conn:
            admin_conn.execute(f'DROP ROLE IF EXISTS "{role_name}";')


@pytest.mark.integration
def test_migration_0003_upgrades_from_0002_preserving_data_and_least_privilege(tmp_path: Path):
    for f in DEFAULT_MIGRATIONS_DIR.glob("000[12]_*.sql"):
        (tmp_path / f.name).write_text(f.read_text(encoding="utf-8"), encoding="utf-8")

    role_name = f"rt_p4_{uuid.uuid4().hex[:8]}"
    admin_dsn, _ = _admin_and_db_dsn("postgres")
    try:
        with ephemeral_database("mig_0003") as dsn:
            db_name = urlparse(dsn).path.lstrip("/")
            assert run_migrations(conninfo=dsn, migrations_dir=tmp_path) == ["0001", "0002"]

            with psycopg.connect(dsn, autocommit=True) as conn:
                conn.execute(
                    "INSERT INTO urls (short_code, original_url) VALUES ('Legacy1', 'https://example.com/legacy');"
                )
                ensure_runtime_role_privileges(conn, role_name, "test_pw_123!", db_name)

            # Now apply 0003..0006 on top of 0001..0002 and re-sync runtime + worker privileges
            worker_role = f"wk_p6_{uuid.uuid4().hex[:8]}"
            assert run_migrations(conninfo=dsn, migrations_dir=DEFAULT_MIGRATIONS_DIR) == ["0003", "0004", "0005", "0006"]
            with psycopg.connect(dsn, autocommit=True) as conn:
                ensure_runtime_role_privileges(conn, role_name, "test_pw_123!", db_name)
                ensure_worker_role_privileges(conn, worker_role, "wk_pw_123!", db_name)

            with psycopg.connect(dsn) as conn:
                max_len = conn.execute(
                    """
                    SELECT character_maximum_length
                    FROM information_schema.columns
                    WHERE table_schema = 'public' AND table_name = 'urls' AND column_name = 'short_code';
                    """
                ).fetchone()[0]
                assert max_len == 32
                rows = conn.execute(
                    "SELECT id, short_code, original_url, owner_id FROM urls ORDER BY id;"
                ).fetchall()
                assert rows == [(1, "Legacy1", "https://example.com/legacy", None)]

            rt_dsn = urlunparse(
                urlparse(dsn)._replace(
                    netloc=f"{role_name}:test_pw_123!@{urlparse(dsn).hostname}:{urlparse(dsn).port or 5432}"
                )
            )
            with psycopg.connect(rt_dsn) as rt_conn:
                assert are_migrations_current(rt_conn) is True
                rt_conn.execute(
                    "INSERT INTO urls (short_code, original_url) VALUES ('my-custom_alias-0123456789abcdef', 'https://example.com/custom');"
                )
                rt_conn.commit()
                can_upd_dest = rt_conn.execute(
                    "SELECT has_column_privilege(%s, 'public.urls', 'original_url', 'UPDATE');",
                    (role_name,),
                ).fetchone()[0]
                can_upd_code = rt_conn.execute(
                    "SELECT has_column_privilege(%s, 'public.urls', 'short_code', 'UPDATE');",
                    (role_name,),
                ).fetchone()[0]
                can_upd_owner = rt_conn.execute(
                    "SELECT has_column_privilege(%s, 'public.urls', 'owner_id', 'UPDATE');",
                    (role_name,),
                ).fetchone()[0]
                can_delete = rt_conn.execute(
                    "SELECT has_table_privilege(%s, 'public.urls', 'DELETE');", (role_name,)
                ).fetchone()[0]
                can_del_users = rt_conn.execute(
                    "SELECT has_table_privilege(%s, 'public.users', 'DELETE');", (role_name,)
                ).fetchone()[0]
                can_ins_events = rt_conn.execute(
                    "SELECT has_table_privilege(%s, 'public.click_events', 'INSERT');", (role_name,)
                ).fetchone()[0]
                assert can_upd_dest is True
                assert can_upd_code is False
                assert can_upd_owner is False
                assert can_delete is False
                assert can_del_users is False
                assert can_ins_events is False

            wk_dsn = urlunparse(
                urlparse(dsn)._replace(
                    netloc=f"{worker_role}:wk_pw_123!@{urlparse(dsn).hostname}:{urlparse(dsn).port or 5432}"
                )
            )
            with psycopg.connect(wk_dsn) as wk_conn:
                assert wk_conn.execute("SELECT has_table_privilege(%s, 'public.click_events', 'INSERT');", (worker_role,)).fetchone()[0] is True
                assert wk_conn.execute("SELECT has_table_privilege(%s, 'public.users', 'SELECT');", (worker_role,)).fetchone()[0] is False
                assert wk_conn.execute("SELECT has_table_privilege(%s, 'public.urls', 'SELECT');", (worker_role,)).fetchone()[0] is False
    finally:
        with psycopg.connect(admin_dsn, autocommit=True) as admin_conn:
            admin_conn.execute(f'DROP ROLE IF EXISTS "{role_name}";')
            admin_conn.execute(f'DROP ROLE IF EXISTS "{worker_role}";')


@pytest.mark.integration
def test_migration_repeated_role_reconciliation_under_non_superuser_admin():
    suffix = uuid.uuid4().hex[:8]
    mg_admin = f"mg_admin_{suffix}"
    mg_admin_pw = f"MgAdm_{suffix}_Pw1!"
    rt_role = f"rt_ns_{suffix}"
    wk_role = f"wk_ns_{suffix}"
    rogue_su = f"rogue_su_{suffix}"
    db_name = f"mig_nonsuper_{suffix}"

    admin_dsn, target_dsn = _admin_and_db_dsn(db_name)
    parsed = urlparse(target_dsn)
    mg_dsn = urlunparse(parsed._replace(netloc=f"{mg_admin}:{mg_admin_pw}@{parsed.hostname}:{parsed.port or 5432}"))

    with psycopg.connect(admin_dsn, autocommit=True) as admin_conn:
        admin_conn.execute(
            f"CREATE ROLE \"{mg_admin}\" WITH LOGIN NOSUPERUSER NOCREATEDB CREATEROLE "
            f"INHERIT NOREPLICATION NOBYPASSRLS PASSWORD '{mg_admin_pw}';"
        )
        admin_conn.execute(f'CREATE DATABASE "{db_name}" OWNER "{mg_admin}";')
        admin_conn.execute(
            f'CREATE ROLE "{rogue_su}" WITH LOGIN SUPERUSER PASSWORD \'Rogue_{suffix}_1!\';'
        )

    try:
        # 1st deploy as non-superuser managed admin (mirrors Neon neondb_owner)
        assert run_migrations(conninfo=mg_dsn) == ["0001", "0002", "0003", "0004", "0005", "0006"]
        with psycopg.connect(mg_dsn, autocommit=True) as conn:
            ensure_runtime_role_privileges(conn, rt_role, "InitialRtPw1!", db_name)
            ensure_worker_role_privileges(conn, wk_role, "InitialWkPw1!", db_name)
            conn.execute(
                "INSERT INTO urls (short_code, original_url) VALUES ('NeonId1', 'https://example.com/neon-idempotency');"
            )

        # 2nd deploy (repeated idempotent reconciliation with same passwords)
        assert run_migrations(conninfo=mg_dsn) == []
        with psycopg.connect(mg_dsn, autocommit=True) as conn:
            ensure_runtime_role_privileges(conn, rt_role, "InitialRtPw1!", db_name)
            ensure_worker_role_privileges(conn, wk_role, "InitialWkPw1!", db_name)

        # 3rd deploy (password rotation under non-superuser without altering SUPERUSER bit)
        with psycopg.connect(mg_dsn, autocommit=True) as conn:
            ensure_runtime_role_privileges(conn, rt_role, "RotatedRtPw2!", db_name)
            ensure_worker_role_privileges(conn, wk_role, "RotatedWkPw2!", db_name)

        old_rt_dsn = urlunparse(parsed._replace(netloc=f"{rt_role}:InitialRtPw1!@{parsed.hostname}:{parsed.port or 5432}"))
        new_rt_dsn = urlunparse(parsed._replace(netloc=f"{rt_role}:RotatedRtPw2!@{parsed.hostname}:{parsed.port or 5432}"))
        new_wk_dsn = urlunparse(parsed._replace(netloc=f"{wk_role}:RotatedWkPw2!@{parsed.hostname}:{parsed.port or 5432}"))

        with pytest.raises(psycopg.OperationalError):
            with psycopg.connect(old_rt_dsn):
                pass

        with psycopg.connect(new_rt_dsn) as rt_conn:
            row = rt_conn.execute(
                "SELECT short_code, original_url FROM urls WHERE short_code = 'NeonId1';"
            ).fetchone()
            assert row == ("NeonId1", "https://example.com/neon-idempotency")
            assert rt_conn.execute(
                "SELECT has_table_privilege(%s, 'public.urls', 'DELETE');", (rt_role,)
            ).fetchone()[0] is False
            assert rt_conn.execute(
                "SELECT has_table_privilege(%s, 'public.click_events', 'INSERT');", (rt_role,)
            ).fetchone()[0] is False

        with psycopg.connect(new_wk_dsn) as wk_conn:
            assert wk_conn.execute(
                "SELECT has_table_privilege(%s, 'public.click_events', 'INSERT');", (wk_role,)
            ).fetchone()[0] is True
            assert wk_conn.execute(
                "SELECT has_table_privilege(%s, 'public.users', 'SELECT');", (wk_role,)
            ).fetchone()[0] is False

        # Non-superuser admin must fail closed if an existing target role holds SUPERUSER
        with psycopg.connect(mg_dsn, autocommit=True) as conn:
            with pytest.raises(MigrationError, match="SUPERUSER"):
                ensure_runtime_role_privileges(conn, rogue_su, "ShouldFail1!", db_name)
    finally:
        with psycopg.connect(admin_dsn, autocommit=True) as admin_conn:
            admin_conn.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s AND pid <> pg_backend_pid();",
                (db_name,),
            )
            admin_conn.execute(f'DROP DATABASE IF EXISTS "{db_name}";')
            for r in (rt_role, wk_role, rogue_su, mg_admin):
                admin_conn.execute(f'DROP ROLE IF EXISTS "{r}";')
