import hashlib
import hmac
import re
import secrets
import time
from typing import Optional
from uuid import UUID

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.core.config import settings

# Practical syntax check only — does NOT claim email ownership verification.
EMAIL_SYNTAX_RE = re.compile(
    r"^[a-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[a-z0-9-]+(?:\.[a-z0-9-]+)+$"
)

_PASSWORD_HASHER = PasswordHasher(
    time_cost=settings.ARGON2_TIME_COST,
    memory_cost=settings.ARGON2_MEMORY_COST_KIB,
    parallelism=settings.ARGON2_PARALLELISM,
    hash_len=32,
    salt_len=16,
    type=Type.ID,
)

# Pre-computed Argon2id digest with identical parameters so non-existent email lookups
# still perform full Argon2id work (mitigating timing side channels).
DUMMY_PASSWORD_HASH: str = _PASSWORD_HASHER.hash("timing-normalization-dummy-secret-2026")


def normalize_email(raw_email: str) -> str:
    """Normalize an email address by stripping surrounding whitespace and lowercasing."""
    return raw_email.strip().lower()


def validate_email_address(raw_email: str) -> str:
    """
    Validate email syntax strictly and return the normalized lowercase email.
    Syntax validation does not prove email ownership.
    """
    if not isinstance(raw_email, str):
        raise ValueError("Email address must be a string.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_email):
        raise ValueError("Email address contains invalid control characters.")

    normalized = normalize_email(raw_email)
    if len(normalized) < 3 or len(normalized) > 254:
        raise ValueError("Email address must be between 3 and 254 characters.")
    if ".." in normalized or not EMAIL_SYNTAX_RE.fullmatch(normalized):
        raise ValueError("Please enter a valid email address.")
    local_part, domain = normalized.split("@", 1)
    if local_part.startswith(".") or local_part.endswith("."):
        raise ValueError("Please enter a valid email address.")
    for label in domain.split("."):
        if not label or label.startswith("-") or label.endswith("-") or len(label) > 63:
            raise ValueError("Please enter a valid email address.")
    if len(domain.rsplit(".", 1)[-1]) < 2:
        raise ValueError("Please enter a valid email address.")
    return normalized


def validate_password_policy(password: object) -> str:
    """
    Enforce bounded length policy (12..128 chars) without silent truncation or arbitrary
    character-composition hurdles, supporting password managers cleanly.
    """
    if not isinstance(password, str):
        raise ValueError("Password must be a string.")
    if "\x00" in password:
        raise ValueError("Password contains invalid null bytes.")
    if len(password) < settings.PASSWORD_MIN_LENGTH:
        raise ValueError(
            f"Password must be at least {settings.PASSWORD_MIN_LENGTH} characters long."
        )
    if len(password) > settings.PASSWORD_MAX_LENGTH:
        raise ValueError(
            f"Password must not exceed {settings.PASSWORD_MAX_LENGTH} characters."
        )
    if len(password.encode("utf-8")) > 512:
        raise ValueError("Password exceeds maximum allowed byte length.")
    return password


def hash_password(password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _PASSWORD_HASHER.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    """Verify a plaintext password against an Argon2id hash in constant-work style."""
    try:
        return bool(_PASSWORD_HASHER.verify(password_hash, password))
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def password_needs_rehash(password_hash: str) -> bool:
    """Return True if stored hash parameters lag current Argon2id settings."""
    try:
        return bool(_PASSWORD_HASHER.check_needs_rehash(password_hash))
    except Exception:
        return False


def generate_session_token() -> str:
    """Generate an opaque 256-bit cryptographically random session bearer token."""
    return secrets.token_urlsafe(32)


def hash_session_token(raw_token: str) -> str:
    """Return the SHA-256 hex digest of an opaque session token for DB persistence."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def generate_csrf_secret() -> str:
    """Generate a random per-session HMAC binding secret."""
    return secrets.token_hex(32)


def generate_pre_csrf_nonce() -> str:
    """Generate a random nonce stored in an HttpOnly cookie for pre-login CSRF binding."""
    return secrets.token_urlsafe(24)


def _hmac_csrf_digest(payload: str) -> str:
    return hmac.new(
        settings.CSRF_SECRET_KEY.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def issue_session_csrf_token(
    session_id: UUID | str,
    csrf_secret: str,
    now_ts: Optional[int] = None,
) -> str:
    """Issue a time-bounded CSRF token cryptographically bound to a specific server session."""
    issued = int(now_ts if now_ts is not None else time.time())
    sig = _hmac_csrf_digest(f"s:{session_id}:{csrf_secret}:{issued}")
    return f"s.{issued}.{sig}"


def issue_pre_csrf_token(nonce: str, now_ts: Optional[int] = None) -> str:
    """Issue a time-bounded pre-session CSRF token bound to an HttpOnly browser nonce cookie."""
    issued = int(now_ts if now_ts is not None else time.time())
    sig = _hmac_csrf_digest(f"a:{nonce}:{issued}")
    return f"a.{issued}.{sig}"


def verify_csrf_token(
    token: Optional[str],
    *,
    session_id: Optional[UUID | str] = None,
    csrf_secret: Optional[str] = None,
    pre_nonce: Optional[str] = None,
    now_ts: Optional[int] = None,
) -> bool:
    """
    Validate a submitted CSRF token against either the active session binding
    or the pre-login HttpOnly nonce binding, enforcing TTL bounds.
    """
    if not token or not isinstance(token, str):
        return False

    parts = token.split(".")
    if len(parts) != 3:
        return False
    kind, issued_raw, provided_sig = parts
    try:
        issued = int(issued_raw)
    except ValueError:
        return False

    current_ts = int(now_ts if now_ts is not None else time.time())
    if issued > current_ts + 60 or (current_ts - issued) > settings.CSRF_TOKEN_TTL_SECONDS:
        return False

    if session_id is not None and csrf_secret is not None:
        if kind != "s":
            return False
        expected_sig = _hmac_csrf_digest(f"s:{session_id}:{csrf_secret}:{issued}")
        return hmac.compare_digest(provided_sig, expected_sig)

    if pre_nonce:
        if kind != "a":
            return False
        expected_sig = _hmac_csrf_digest(f"a:{pre_nonce}:{issued}")
        return hmac.compare_digest(provided_sig, expected_sig)

    return False
