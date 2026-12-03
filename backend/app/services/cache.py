import logging
from typing import Optional
from app.core.database import redis_client

logger = logging.getLogger("url_shortener")


def get_cached_url(short_code: str) -> Optional[str]:
    try:
        return redis_client.get(f"url:{short_code}")
    except Exception as exc:
        logger.warning(f"Redis lookup failed for {short_code}: {exc}")
        return None


def set_cached_url(short_code: str, original_url: str, ttl_seconds: int) -> bool:
    try:
        redis_client.set(f"url:{short_code}", original_url, ex=ttl_seconds)
        return True
    except Exception as exc:
        logger.warning(f"Failed to cache {short_code} in Redis: {exc}")
        return False
