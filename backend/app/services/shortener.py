import logging
import math
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Optional, Tuple

from psycopg.errors import UniqueViolation

from app.core.alias_validator import RESERVED_ALIASES
from app.core.config import settings
from app.core.exceptions import (
    AliasConflictError,
    ShortCodeGenerationError,
    ShortLinkNotFoundError,
)
from app.core.logging import sanitize_url_for_log
from app.db import url_repository
from app.schemas.url import ShortenResponse
from app.services import cache as cache_service

logger = logging.getLogger("url_shortener")

BASE62_ALPHABET = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"


def generate_short_code(length: int = settings.SHORT_CODE_LENGTH) -> str:
    """Generate a cryptographically random Base62 short code outside reserved namespaces."""
    while True:
        candidate = "".join(secrets.choice(BASE62_ALPHABET) for _ in range(length))
        if candidate.lower() not in RESERVED_ALIASES:
            return candidate


def create_short_url(
    original_url: str,
    expires_in_minutes: Optional[int],
    custom_alias: Optional[str] = None,
) -> ShortenResponse:
    """
    Create and cache a short URL using either a validated custom alias (HTTP 409 on conflict)
    or a randomly generated 7-character Base62 code.
    """
    expires_at: Optional[datetime] = None
    cache_ttl = settings.DEFAULT_CACHE_TTL_SECONDS

    if expires_in_minutes is not None:
        now_utc = datetime.now(timezone.utc)
        expires_at = now_utc + timedelta(minutes=expires_in_minutes)
        cache_ttl = min(expires_in_minutes * 60, settings.DEFAULT_CACHE_TTL_SECONDS)

    if custom_alias is not None:
        try:
            created_at = url_repository.insert_short_url(
                short_code=custom_alias,
                original_url=original_url,
                expires_at=expires_at,
            )
        except UniqueViolation as exc:
            logger.info("Custom alias conflict: alias=%s", custom_alias)
            raise AliasConflictError() from exc

        cache_service.set_cached_url(
            custom_alias,
            original_url,
            cache_ttl,
            expires_at=expires_at,
        )
        logger.info(
            "Created custom alias %s -> %s",
            custom_alias,
            sanitize_url_for_log(original_url),
        )
        return ShortenResponse(
            short_code=custom_alias,
            short_url=f"{settings.SHORT_BASE_URL}/{custom_alias}",
            original_url=original_url,
            created_at=created_at,
            expires_at=expires_at,
        )

    for _ in range(settings.MAX_SHORT_CODE_RETRIES):
        short_code = generate_short_code()
        try:
            created_at = url_repository.insert_short_url(
                short_code=short_code,
                original_url=original_url,
                expires_at=expires_at,
            )
            cache_service.set_cached_url(
                short_code,
                original_url,
                cache_ttl,
                expires_at=expires_at,
            )
            logger.info(
                "Created short URL %s -> %s",
                short_code,
                sanitize_url_for_log(original_url),
            )
            return ShortenResponse(
                short_code=short_code,
                short_url=f"{settings.SHORT_BASE_URL}/{short_code}",
                original_url=original_url,
                created_at=created_at,
                expires_at=expires_at,
            )
        except UniqueViolation:
            logger.warning("Short code collision on %s. Retrying...", short_code)
            continue

    raise ShortCodeGenerationError()


def resolve_short_url(short_code: str) -> Tuple[str, bool]:
    """
    Resolve a short code or alias via Redis cache-aside (positive + bounded negative) + PostgreSQL.
    Returns (original_url, cache_hit). Raises ShortLinkNotFoundError if missing or expired.
    """
    entry = cache_service.get_cache_entry(short_code)
    if entry.hit:
        if entry.is_negative:
            logger.info("NEGATIVE CACHE HIT: %s", short_code)
            raise ShortLinkNotFoundError()
        if entry.expires_at_ts is not None and time.time() >= entry.expires_at_ts:
            logger.info("Cached short code %s has reached expiration boundary.", short_code)
            raise ShortLinkNotFoundError()
        if entry.url:
            logger.info("CACHE HIT: %s -> %s", short_code, sanitize_url_for_log(entry.url))
            return entry.url, True

    logger.info("CACHE MISS: %s. Querying PostgreSQL...", short_code)
    row = url_repository.get_url_by_short_code(short_code)
    if not row:
        cache_service.set_negative_cache(short_code, settings.CACHE_NEGATIVE_TTL_SECONDS)
        raise ShortLinkNotFoundError()

    original_url, expires_at = row
    if expires_at is not None:
        now_utc = datetime.now(timezone.utc)
        if now_utc >= expires_at:
            logger.info("Short code %s has expired.", short_code)
            cache_service.set_negative_cache(short_code, settings.CACHE_NEGATIVE_TTL_SECONDS)
            raise ShortLinkNotFoundError()
        remaining_floor = math.floor((expires_at - now_utc).total_seconds())
        cache_ttl = min(remaining_floor, settings.DEFAULT_CACHE_TTL_SECONDS)
    else:
        cache_ttl = settings.DEFAULT_CACHE_TTL_SECONDS

    if cache_ttl >= 1:
        cache_service.set_cached_url(
            short_code,
            original_url,
            cache_ttl,
            expires_at=expires_at,
        )
    return original_url, False
