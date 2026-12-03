import logging
import secrets
from datetime import datetime, timezone, timedelta
from typing import Optional, Tuple

from psycopg.errors import UniqueViolation

from app.core.config import settings
from app.core.database import get_db_connection
from app.schemas.url import ShortenResponse
from app.services.cache import set_cached_url

logger = logging.getLogger("url_shortener")

BASE62_ALPHABET = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"


def generate_short_code(length: int = 7) -> str:
    return "".join(secrets.choice(BASE62_ALPHABET) for _ in range(length))


def create_short_url(original_url: str, expires_in_minutes: Optional[int]) -> Optional[ShortenResponse]:
    expires_at = None
    cache_ttl = settings.DEFAULT_CACHE_TTL_SECONDS

    if expires_in_minutes is not None:
        now_utc = datetime.now(timezone.utc)
        expires_at = now_utc + timedelta(minutes=expires_in_minutes)
        cache_ttl = min(expires_in_minutes * 60, settings.DEFAULT_CACHE_TTL_SECONDS)

    for attempt in range(5):
        short_code = generate_short_code()
        try:
            with get_db_connection() as connection:
                with connection.cursor() as cursor:
                    cursor.execute(
                        """
                        INSERT INTO urls (short_code, original_url, expires_at)
                        VALUES (%s, %s, %s)
                        RETURNING created_at;
                        """,
                        (short_code, original_url, expires_at),
                    )
                    created_at = cursor.fetchone()[0]
                    connection.commit()

            set_cached_url(short_code, original_url, cache_ttl)
            logger.info(f"Created short URL {short_code} -> {original_url}")

            base_url = settings.SHORT_BASE_URL.rstrip("/")
            return ShortenResponse(
                short_code=short_code,
                short_url=f"{base_url}/{short_code}",
                original_url=original_url,
                created_at=created_at,
                expires_at=expires_at,
            )
        except UniqueViolation:
            logger.warning(f"Collision on code {short_code}. Retrying...")
            continue

    return None


def resolve_short_url(short_code: str) -> Tuple[Optional[str], Optional[int]]:
    with get_db_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT original_url, expires_at
                FROM urls
                WHERE short_code = %s;
                """,
                (short_code,),
            )
            row = cursor.fetchone()

    if not row:
        return None, None

    original_url, expires_at = row

    if expires_at is not None:
        now_utc = datetime.now(timezone.utc)
        if now_utc >= expires_at:
            logger.info(f"Short code {short_code} has expired.")
            return None, None
        remaining_seconds = int((expires_at - now_utc).total_seconds())
        cache_ttl = max(1, min(remaining_seconds, settings.DEFAULT_CACHE_TTL_SECONDS))
    else:
        cache_ttl = settings.DEFAULT_CACHE_TTL_SECONDS

    return original_url, cache_ttl
