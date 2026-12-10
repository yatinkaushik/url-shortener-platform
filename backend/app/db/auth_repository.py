from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import UUID
import uuid

from app.core.logging import sanitize_log_value
from app.db.connection import get_db_connection, observe_db_query


def create_user(email: str, password_hash: str) -> dict:
    """Persist a new user with normalized unique email and Argon2id password hash."""
    with get_db_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO users (email, password_hash)
                VALUES (%s, %s)
                RETURNING id, email, is_active, created_at, updated_at, password_changed_at;
                """,
                (email, password_hash),
            )
            row = cursor.fetchone()
            connection.commit()
    return {
        "id": row[0],
        "email": row[1],
        "is_active": row[2],
        "created_at": row[3],
        "updated_at": row[4],
        "password_changed_at": row[5],
    }


def get_user_by_email(email: str) -> Optional[dict]:
    """Fetch user authentication record by normalized email."""
    with observe_db_query("primary", "get_user_by_email"):
        with get_db_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT id, email, password_hash, is_active, created_at, updated_at, password_changed_at
                    FROM users
                    WHERE email = %s;
                    """,
                    (email,),
                )
                row = cursor.fetchone()
    if not row:
        return None
    return {
        "id": row[0],
        "email": row[1],
        "password_hash": row[2],
        "is_active": row[3],
        "created_at": row[4],
        "updated_at": row[5],
        "password_changed_at": row[6],
    }


def create_session(
    *,
    user_id: int,
    token_hash: str,
    csrf_secret: str,
    idle_expires_at: datetime,
    absolute_expires_at: datetime,
    user_agent: Optional[str],
    max_sessions_per_user: int,
) -> dict:
    """
    Create a new server-side session, prune a bounded batch of expired/stale sessions,
    and enforce an active-session cap per user.
    """
    session_id = uuid.uuid4()
    safe_ua = sanitize_log_value(user_agent, max_len=255) if user_agent else None
    stale_cutoff = datetime.now(timezone.utc) - timedelta(days=7)

    with get_db_connection() as connection:
        with connection.cursor() as cursor:
            # Bounded cleanup prevents unbounded session growth without locking tables.
            cursor.execute(
                """
                DELETE FROM user_sessions
                WHERE id IN (
                    SELECT id
                    FROM user_sessions
                    WHERE idle_expires_at <= NOW()
                       OR absolute_expires_at <= NOW()
                       OR (revoked_at IS NOT NULL AND revoked_at < %s)
                    LIMIT 100
                );
                """,
                (stale_cutoff,),
            )

            cursor.execute(
                """
                INSERT INTO user_sessions (
                    id, user_id, token_hash, csrf_secret,
                    idle_expires_at, absolute_expires_at, user_agent
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                RETURNING id, user_id, created_at, last_seen_at, idle_expires_at, absolute_expires_at;
                """,
                (
                    session_id,
                    user_id,
                    token_hash,
                    csrf_secret,
                    idle_expires_at,
                    absolute_expires_at,
                    safe_ua,
                ),
            )
            row = cursor.fetchone()

            # Enforce per-user active session cap by revoking oldest excess sessions.
            cursor.execute(
                """
                UPDATE user_sessions
                SET revoked_at = NOW()
                WHERE id IN (
                    SELECT id
                    FROM user_sessions
                    WHERE user_id = %s
                      AND revoked_at IS NULL
                      AND idle_expires_at > NOW()
                      AND absolute_expires_at > NOW()
                    ORDER BY created_at DESC, id DESC
                    OFFSET %s
                );
                """,
                (user_id, max_sessions_per_user),
            )
            connection.commit()

    return {
        "id": row[0],
        "user_id": row[1],
        "created_at": row[2],
        "last_seen_at": row[3],
        "idle_expires_at": row[4],
        "absolute_expires_at": row[5],
    }


def get_active_session_by_token_hash(token_hash: str) -> Optional[dict]:
    """Look up an active, unrevoked, non-expired session joined with its active user."""
    with observe_db_query("primary", "get_active_session"):
        with get_db_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT
                        s.id,
                        s.user_id,
                        s.csrf_secret,
                        s.created_at,
                        s.last_seen_at,
                        s.idle_expires_at,
                        s.absolute_expires_at,
                        u.email,
                        u.created_at
                    FROM user_sessions s
                    JOIN users u ON u.id = s.user_id
                    WHERE s.token_hash = %s
                      AND s.revoked_at IS NULL
                      AND s.idle_expires_at > NOW()
                      AND s.absolute_expires_at > NOW()
                      AND u.is_active = TRUE;
                    """,
                    (token_hash,),
                )
                row = cursor.fetchone()
    if not row:
        return None
    return {
        "session_id": row[0],
        "user_id": row[1],
        "csrf_secret": row[2],
        "session_created_at": row[3],
        "last_seen_at": row[4],
        "idle_expires_at": row[5],
        "absolute_expires_at": row[6],
        "email": row[7],
        "user_created_at": row[8],
    }


def touch_session(session_id: UUID, new_idle_expires_at: datetime) -> None:
    """Update last_seen_at and bounded sliding expiration for an active session."""
    with get_db_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                UPDATE user_sessions
                SET last_seen_at = NOW(),
                    idle_expires_at = LEAST(%s, absolute_expires_at)
                WHERE id = %s AND revoked_at IS NULL;
                """,
                (new_idle_expires_at, session_id),
            )
            connection.commit()


def revoke_session_by_token_hash(token_hash: str) -> None:
    """Revoke a session by its SHA-256 token hash."""
    with get_db_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                UPDATE user_sessions
                SET revoked_at = COALESCE(revoked_at, NOW())
                WHERE token_hash = %s AND revoked_at IS NULL;
                """,
                (token_hash,),
            )
            connection.commit()


def revoke_session_by_id(session_id: UUID, user_id: int) -> bool:
    """Revoke a specific session belonging strictly to user_id."""
    with get_db_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                UPDATE user_sessions
                SET revoked_at = NOW()
                WHERE id = %s
                  AND user_id = %s
                  AND revoked_at IS NULL
                RETURNING id;
                """,
                (session_id, user_id),
            )
            row = cursor.fetchone()
            connection.commit()
    return row is not None


def list_active_sessions(user_id: int) -> list[dict]:
    """List non-revoked, non-expired sessions for a user (never exposing digests/secrets)."""
    with get_db_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT id, created_at, last_seen_at, idle_expires_at, absolute_expires_at, user_agent
                FROM user_sessions
                WHERE user_id = %s
                  AND revoked_at IS NULL
                  AND idle_expires_at > NOW()
                  AND absolute_expires_at > NOW()
                ORDER BY last_seen_at DESC, created_at DESC
                LIMIT 50;
                """,
                (user_id,),
            )
            rows = cursor.fetchall()
    return [
        {
            "id": r[0],
            "created_at": r[1],
            "last_seen_at": r[2],
            "idle_expires_at": r[3],
            "absolute_expires_at": r[4],
            "user_agent": r[5],
        }
        for r in rows
    ]


def update_password_and_revoke_sessions(user_id: int, new_password_hash: str) -> None:
    """Atomically update a user's password hash and revoke all active sessions."""
    with get_db_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                UPDATE users
                SET password_hash = %s,
                    updated_at = NOW(),
                    password_changed_at = NOW()
                WHERE id = %s;
                """,
                (new_password_hash, user_id),
            )
            cursor.execute(
                """
                UPDATE user_sessions
                SET revoked_at = NOW()
                WHERE user_id = %s AND revoked_at IS NULL;
                """,
                (user_id,),
            )
            connection.commit()


def update_user_password_hash(user_id: int, new_password_hash: str) -> None:
    """Rehash password parameters transparently on successful login if needed."""
    with get_db_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                UPDATE users
                SET password_hash = %s,
                    updated_at = NOW()
                WHERE id = %s;
                """,
                (new_password_hash, user_id),
            )
            connection.commit()


def prune_expired_sessions(batch_size: int = 200) -> int:
    """Delete a bounded batch of expired or stale revoked sessions."""
    stale_cutoff = datetime.now(timezone.utc) - timedelta(days=7)
    with get_db_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                DELETE FROM user_sessions
                WHERE id IN (
                    SELECT id
                    FROM user_sessions
                    WHERE idle_expires_at <= NOW()
                       OR absolute_expires_at <= NOW()
                       OR (revoked_at IS NOT NULL AND revoked_at < %s)
                    LIMIT %s
                );
                """,
                (stale_cutoff, batch_size),
            )
            deleted = cursor.rowcount
            connection.commit()
    return deleted
