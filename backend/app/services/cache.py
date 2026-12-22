from dataclasses import dataclass
from datetime import datetime
import json
import logging
import random
import time
from typing import Optional

from app.core.metrics import (
    CACHE_CIRCUIT_BREAKER_EVENTS_TOTAL,
    CACHE_CIRCUIT_BREAKER_OPEN,
    CACHE_OPERATIONS_TOTAL,
)
from app.db.connection import redis_client

logger = logging.getLogger("url_shortener")

NEGATIVE_CACHE_SENTINEL = "__URL_SHORTENER_NEGATIVE_CACHE__"
_CACHE_CIRCUIT_COOLDOWN_SECONDS = 2.0
_circuit_state = {"client_id": 0, "open_until": 0.0, "was_open": False}


def _is_circuit_open() -> bool:
    cur_id = id(redis_client)
    if _circuit_state["client_id"] != cur_id:
        _circuit_state["client_id"] = cur_id
        _circuit_state["open_until"] = 0.0
        _circuit_state["was_open"] = False
        CACHE_CIRCUIT_BREAKER_OPEN.set(0)
        return False
    now = time.monotonic()
    if now < _circuit_state["open_until"]:
        return True
    if _circuit_state["was_open"]:
        _circuit_state["was_open"] = False
        CACHE_CIRCUIT_BREAKER_OPEN.set(0)
        CACHE_CIRCUIT_BREAKER_EVENTS_TOTAL.labels(event="recovered").inc()
    return False


def _trip_circuit() -> None:
    now = time.monotonic()
    cur_id = id(redis_client)
    already_open = _circuit_state["client_id"] == cur_id and now < _circuit_state["open_until"]
    _circuit_state["client_id"] = cur_id
    _circuit_state["open_until"] = now + _CACHE_CIRCUIT_COOLDOWN_SECONDS
    _circuit_state["was_open"] = True
    CACHE_CIRCUIT_BREAKER_OPEN.set(1)
    if not already_open:
        CACHE_CIRCUIT_BREAKER_EVENTS_TOTAL.labels(event="opened").inc()
    try:
        from app.api.health import invalidate_redis_health_cache
        invalidate_redis_health_cache()
    except Exception:
        pass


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
        CACHE_OPERATIONS_TOTAL.labels(operation="get", outcome="circuit_open").inc()
        return CacheLookupResult(hit=False, redis_ok=False)
    try:
        raw = redis_client.get(f"url:{short_code}")
    except Exception as exc:
        _trip_circuit()
        CACHE_OPERATIONS_TOTAL.labels(operation="get", outcome="error").inc()
        logger.warning("Redis lookup failed for %s: %s", short_code, type(exc).__name__)
        return CacheLookupResult(hit=False, redis_ok=False)

    if raw is None:
        CACHE_OPERATIONS_TOTAL.labels(operation="get", outcome="miss").inc()
        return CacheLookupResult(hit=False)

    if raw == NEGATIVE_CACHE_SENTINEL:
        CACHE_OPERATIONS_TOTAL.labels(operation="get", outcome="negative_hit").inc()
        return CacheLookupResult(hit=True, is_negative=True)

    if raw.startswith("{"):
        try:
            payload = json.loads(raw)
            url = payload.get("u")
            exp_ts = payload.get("e")
            raw_id = payload.get("id")
            url_id = int(raw_id) if isinstance(raw_id, int) and raw_id > 0 else None
            if isinstance(url, str) and url.startswith(("http://", "https://")):
                CACHE_OPERATIONS_TOTAL.labels(operation="get", outcome="hit").inc()
                return CacheLookupResult(
                    hit=True,
                    is_negative=False,
                    url=url,
                    expires_at_ts=float(exp_ts) if exp_ts is not None else None,
                    url_id=url_id,
                )
        except Exception:
            CACHE_OPERATIONS_TOTAL.labels(operation="get", outcome="parse_error").inc()
            return CacheLookupResult(hit=False)

    # Backward compatibility for plain cached HTTP(S) URLs
    if raw.startswith(("http://", "https://")):
        CACHE_OPERATIONS_TOTAL.labels(operation="get", outcome="hit").inc()
        return CacheLookupResult(hit=True, is_negative=False, url=raw, expires_at_ts=None)

    CACHE_OPERATIONS_TOTAL.labels(operation="get", outcome="miss").inc()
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
        if _is_circuit_open():
            CACHE_OPERATIONS_TOTAL.labels(operation="set", outcome="circuit_open").inc()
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
        CACHE_OPERATIONS_TOTAL.labels(operation="set", outcome="ok").inc()
        return True
    except Exception as exc:
        _trip_circuit()
        CACHE_OPERATIONS_TOTAL.labels(operation="set", outcome="error").inc()
        logger.warning("Failed to cache %s in Redis: %s", short_code, type(exc).__name__)
        return False


def set_negative_cache(short_code: str, ttl_seconds: int) -> bool:
    """
    Store a bounded negative-cache entry using SET NX EX so a stale miss lookup
    cannot overwrite a concurrently created positive URL entry.
    """
    if ttl_seconds < 1 or _is_circuit_open():
        if _is_circuit_open():
            CACHE_OPERATIONS_TOTAL.labels(operation="set_negative", outcome="circuit_open").inc()
        return False
    try:
        stored = bool(
            redis_client.set(
                f"url:{short_code}",
                NEGATIVE_CACHE_SENTINEL,
                ex=ttl_seconds,
                nx=True,
            )
        )
        CACHE_OPERATIONS_TOTAL.labels(operation="set_negative", outcome="ok").inc()
        return stored
    except Exception as exc:
        _trip_circuit()
        CACHE_OPERATIONS_TOTAL.labels(operation="set_negative", outcome="error").inc()
        logger.warning("Failed to set negative cache for %s: %s", short_code, type(exc).__name__)
        return False


def delete_cache_entry(short_code: str) -> bool:
    """
    Delete any cached entry (positive or negative) for short_code.
    Logs and returns False on Redis failure so database mutations still complete.
    """
    try:
        redis_client.delete(f"url:{short_code}")
        CACHE_OPERATIONS_TOTAL.labels(operation="delete", outcome="ok").inc()
        return True
    except Exception as exc:
        CACHE_OPERATIONS_TOTAL.labels(operation="delete", outcome="error").inc()
        logger.warning("Failed to delete cache entry for %s: %s", short_code, type(exc).__name__)
        return False
