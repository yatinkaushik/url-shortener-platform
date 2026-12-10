from dataclasses import dataclass
from datetime import datetime
import json
import logging
import random
import time
from typing import Optional

from app.db.connection import redis_client

logger = logging.getLogger("url_shortener")

NEGATIVE_CACHE_SENTINEL = "__URL_SHORTENER_NEGATIVE_CACHE__"
_CACHE_CIRCUIT_COOLDOWN_SECONDS = 2.0
_circuit_state = {"client_id": 0, "open_until": 0.0}


def _is_circuit_open() -> bool:
    cur_id = id(redis_client)
    if _circuit_state["client_id"] != cur_id:
        _circuit_state["client_id"] = cur_id
        _circuit_state["open_until"] = 0.0
        return False
    return time.monotonic() < _circuit_state["open_until"]


def _trip_circuit() -> None:
    _circuit_state["client_id"] = id(redis_client)
    _circuit_state["open_until"] = time.monotonic() + _CACHE_CIRCUIT_COOLDOWN_SECONDS


@dataclass(frozen=True)
class CacheLookupResult:
    hit: bool
    is_negative: bool = False
    url: Optional[str] = None
    expires_at_ts: Optional[float] = None
    url_id: Optional[int] = None
    redis_ok: bool = True


def get_cache_entry(short_code: str) -> CacheLookupResult:
    """
    Retrieve a positive or negative cache entry from Redis.
    Fails open (returns cache miss) if Redis is unavailable or unparseable,
    using a short per-process cooldown to avoid repeated socket timeouts.
    """
    if _is_circuit_open():
        return CacheLookupResult(hit=False, redis_ok=False)
    try:
        raw = redis_client.get(f"url:{short_code}")
    except Exception as exc:
        _trip_circuit()
        logger.warning("Redis lookup failed for %s: %s", short_code, type(exc).__name__)
        return CacheLookupResult(hit=False, redis_ok=False)

    if raw is None:
        return CacheLookupResult(hit=False)

    if raw == NEGATIVE_CACHE_SENTINEL:
        return CacheLookupResult(hit=True, is_negative=True)

    if raw.startswith("{"):
        try:
            payload = json.loads(raw)
            url = payload.get("u")
            exp_ts = payload.get("e")
            raw_id = payload.get("id")
            url_id = int(raw_id) if isinstance(raw_id, int) and raw_id > 0 else None
            if isinstance(url, str) and url.startswith(("http://", "https://")):
                return CacheLookupResult(
                    hit=True,
                    is_negative=False,
                    url=url,
                    expires_at_ts=float(exp_ts) if exp_ts is not None else None,
                    url_id=url_id,
                )
        except Exception:
            return CacheLookupResult(hit=False)

    # Backward compatibility for plain cached HTTP(S) URLs
    if raw.startswith(("http://", "https://")):
        return CacheLookupResult(hit=True, is_negative=False, url=raw, expires_at_ts=None)

    return CacheLookupResult(hit=False)


def set_cached_url(
    short_code: str,
    original_url: str,
    ttl_seconds: int,
    expires_at: Optional[datetime] = None,
    url_id: Optional[int] = None,
) -> bool:
    """
    Store a destination URL, optional stable url_id, and optional exact expiration timestamp in Redis.
    Skips caching if ttl_seconds < 1 to avoid extending short-lived expirations.
    Overwrites any existing negative-cache sentinel.
    """
    if ttl_seconds < 1 or _is_circuit_open():
        return False

    # Apply tiny downward jitter (max 60s) on long-lived TTLs to prevent synchronized stampedes
    # without ever extending cache residence past exact expiration timestamps.
    effective_ttl = ttl_seconds
    if ttl_seconds >= 3600:
        max_jitter = min(60, max(1, int(ttl_seconds * 0.01)))
        effective_ttl = max(1, ttl_seconds - random.randint(0, max_jitter))

    payload_dict = {
        "u": original_url,
        "e": expires_at.timestamp() if expires_at is not None else None,
    }
    if url_id is not None:
        payload_dict["id"] = url_id
    payload = json.dumps(payload_dict, separators=(",", ":"))
    try:
        redis_client.set(f"url:{short_code}", payload, ex=effective_ttl)
        return True
    except Exception as exc:
        _trip_circuit()
        logger.warning("Failed to cache %s in Redis: %s", short_code, type(exc).__name__)
        return False


def set_negative_cache(short_code: str, ttl_seconds: int) -> bool:
    """
    Store a bounded negative-cache entry using SET NX EX so a stale miss lookup
    cannot overwrite a concurrently created positive URL entry.
    """
    if ttl_seconds < 1 or _is_circuit_open():
        return False
    try:
        return bool(
            redis_client.set(
                f"url:{short_code}",
                NEGATIVE_CACHE_SENTINEL,
                ex=ttl_seconds,
                nx=True,
            )
        )
    except Exception as exc:
        _trip_circuit()
        logger.warning("Failed to set negative cache for %s: %s", short_code, type(exc).__name__)
        return False


def delete_cache_entry(short_code: str) -> bool:
    """
    Delete any cached entry (positive or negative) for short_code.
    Logs and returns False on Redis failure so database mutations still complete.
    """
    try:
        redis_client.delete(f"url:{short_code}")
        return True
    except Exception as exc:
        logger.warning("Failed to delete cache entry for %s: %s", short_code, type(exc).__name__)
        return False
