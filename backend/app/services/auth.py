from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import logging
from typing import Optional, Tuple
from uuid import UUID

from psycopg.errors import UniqueViolation

from app.core.config import settings
from app.core.exceptions import (
    EmailAlreadyRegisteredError,
    InvalidCredentialsError,
)
from app.core.logging import hash_ip_for_log
from app.core.metrics import AUTH_EVENTS_TOTAL
from app.core.security import (
    DUMMY_PASSWORD_HASH,
    generate_csrf_secret,
    generate_session_token,
    hash_password,
    hash_session_token,
    issue_session_csrf_token,
    password_needs_rehash,
    verify_password,
)
from app.db import auth_repository

logger = logging.getLogger("url_shortener")


@dataclass(frozen=True)
class AuthenticatedSession:
    user_id: int
    email: str
    user_created_at: datetime
    session_id: UUID
    csrf_secret: str
    token_hash: str


def _new_session_for_user(
    *,
    user_id: int,
    email: str,
    user_created_at: datetime,
    user_agent: Optional[str],
    prior_token_hash: Optional[str] = None,
) -> Tuple[str, str, AuthenticatedSession]:
    """Create a fresh opaque session, revoking any prior session token cleanly."""
    if prior_token_hash:
        auth_repository.revoke_session_by_token_hash(prior_token_hash)

    raw_token = generate_session_token()
    token_hash = hash_session_token(raw_token)
    csrf_secret = generate_csrf_secret()
    now_utc = datetime.now(timezone.utc)
    idle_exp = now_utc + timedelta(seconds=settings.SESSION_IDLE_TTL_SECONDS)
    abs_exp = now_utc + timedelta(seconds=settings.SESSION_ABSOLUTE_TTL_SECONDS)

    created = auth_repository.create_session(
        user_id=user_id,
        token_hash=token_hash,
        csrf_secret=csrf_secret,
        idle_expires_at=idle_exp,
        absolute_expires_at=abs_exp,
        user_agent=user_agent,
        max_sessions_per_user=settings.MAX_SESSIONS_PER_USER,
    )
    auth_ctx = AuthenticatedSession(
        user_id=user_id,
        email=email,
        user_created_at=user_created_at,
        session_id=created["id"],
        csrf_secret=csrf_secret,
        token_hash=token_hash,
    )
    csrf_token = issue_session_csrf_token(auth_ctx.session_id, csrf_secret)
    return raw_token, csrf_token, auth_ctx


def register_user(
    *,
    normalized_email: str,
    password: str,
    user_agent: Optional[str],
    prior_token_hash: Optional[str] = None,
) -> Tuple[str, str, AuthenticatedSession]:
    """Register a new local account and issue a rotated session."""
    password_hash = hash_password(password)
    try:
        user = auth_repository.create_user(normalized_email, password_hash)
    except UniqueViolation as exc:
        AUTH_EVENTS_TOTAL.labels(action="register", outcome="conflict").inc()
        logger.info("Registration rejected for existing normalized email hash=%s", hash_ip_for_log(normalized_email))
        raise EmailAlreadyRegisteredError() from exc

    AUTH_EVENTS_TOTAL.labels(action="register", outcome="success").inc()
    logger.info("Registered new account hash=%s", hash_ip_for_log(normalized_email))
    return _new_session_for_user(
        user_id=user["id"],
        email=user["email"],
        user_created_at=user["created_at"],
        user_agent=user_agent,
        prior_token_hash=prior_token_hash,
    )


def login_user(
    *,
    normalized_email: str,
    password: str,
    user_agent: Optional[str],
    prior_token_hash: Optional[str] = None,
) -> Tuple[str, str, AuthenticatedSession]:
    """
    Authenticate user credentials using constant-work Argon2id verification on missing
    accounts and rotate the server-side session cleanly.
    """
    user = auth_repository.get_user_by_email(normalized_email)
    if not user:
        verify_password(DUMMY_PASSWORD_HASH, password)
        AUTH_EVENTS_TOTAL.labels(action="login", outcome="invalid_credentials").inc()
        logger.warning("Failed login attempt (unknown account) hash=%s", hash_ip_for_log(normalized_email))
        raise InvalidCredentialsError()

    if not user["is_active"] or not verify_password(user["password_hash"], password):
        AUTH_EVENTS_TOTAL.labels(action="login", outcome="invalid_credentials").inc()
        logger.warning("Failed login attempt hash=%s", hash_ip_for_log(normalized_email))
        raise InvalidCredentialsError()

    if password_needs_rehash(user["password_hash"]):
        auth_repository.update_user_password_hash(user["id"], hash_password(password))

    AUTH_EVENTS_TOTAL.labels(action="login", outcome="success").inc()
    logger.info("Successful login hash=%s", hash_ip_for_log(normalized_email))
    return _new_session_for_user(
        user_id=user["id"],
        email=user["email"],
        user_created_at=user["created_at"],
        user_agent=user_agent,
        prior_token_hash=prior_token_hash,
    )


def change_user_password(
    *,
    auth_ctx: AuthenticatedSession,
    current_password: str,
    new_password: str,
    user_agent: Optional[str],
) -> Tuple[str, str, AuthenticatedSession]:
    """
    Verify current password, update Argon2id hash, revoke all prior sessions,
    and rotate into a fresh session for the current client.
    """
    user = auth_repository.get_user_by_email(auth_ctx.email)
    if not user or not verify_password(user["password_hash"], current_password):
        AUTH_EVENTS_TOTAL.labels(action="password_change", outcome="invalid_credentials").inc()
        logger.warning("Password change denied (bad current password) hash=%s", hash_ip_for_log(auth_ctx.email))
        raise InvalidCredentialsError("Current password is incorrect.")

    if verify_password(user["password_hash"], new_password):
        raise ValueError("New password must be different from your current password.")

    new_hash = hash_password(new_password)
    auth_repository.update_password_and_revoke_sessions(user["id"], new_hash)
    AUTH_EVENTS_TOTAL.labels(action="password_change", outcome="success").inc()
    logger.info("Password changed and all prior sessions revoked hash=%s", hash_ip_for_log(auth_ctx.email))
    return _new_session_for_user(
        user_id=user["id"],
        email=user["email"],
        user_created_at=user["created_at"],
        user_agent=user_agent,
    )


def resolve_session_token(raw_token: str) -> Optional[AuthenticatedSession]:
    """Resolve and validate an opaque cookie token, sliding idle expiration when due."""
    if not raw_token or len(raw_token) < 20 or len(raw_token) > 256:
        return None
    token_hash = hash_session_token(raw_token)
    session = auth_repository.get_active_session_by_token_hash(token_hash)
    if not session:
        return None

    now_utc = datetime.now(timezone.utc)
    if (now_utc - session["last_seen_at"]).total_seconds() >= settings.SESSION_SLIDING_REFRESH_SECONDS:
        new_idle = now_utc + timedelta(seconds=settings.SESSION_IDLE_TTL_SECONDS)
        auth_repository.touch_session(session["session_id"], new_idle)

    return AuthenticatedSession(
        user_id=session["user_id"],
        email=session["email"],
        user_created_at=session["user_created_at"],
        session_id=session["session_id"],
        csrf_secret=session["csrf_secret"],
        token_hash=token_hash,
    )
