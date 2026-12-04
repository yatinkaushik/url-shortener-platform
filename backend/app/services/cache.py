import logging
from typing import Optional

from app.db.connection import redis_client

logger = logging.getLogger("url_shortener")


def get_cached_url(short_code: str) -> Optional[str]:
    """Retrieve a cached destination URL from Redis, failing open if Redis is unavailable."""
    try:
        return redis_client.get(f"url:{short_code}")
    except Exception as exc:
        logger.warning("Redis lookup failed for %s: %s", short_code, type(exc).__name__)
        return None


def set_cached_url(short_code: str, original_url: str, ttl_seconds: int) -> bool:
    """Store a destination URL in Redis with TTL, failing open if Redis is unavailable."""
    try:
        redis_client.set(f"url:{short_code}", original_url, ex=ttl_seconds)
        return True
    except Exception as exc:
        logger.warning("Failed to cache %s in Redis: %s", short_code, type(exc).__name__)
        return False
