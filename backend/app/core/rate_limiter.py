import ipaddress
import logging
from typing import Optional

from fastapi import HTTPException, Request, status

from app.core.config import settings
from app.core.exceptions import RateLimitUnavailableError
from app.core.logging import hash_ip_for_log, sanitize_log_value
from app.db.connection import rate_limit_redis_client

logger = logging.getLogger("url_shortener")

# Atomic fixed-window counter with self-healing TTL recovery (fixes INCR+EXPIRE race and TTL=-1 keys).
_RATE_LIMIT_LUA = """
local current = redis.call("INCR", KEYS[1])
local ttl = redis.call("TTL", KEYS[1])
if current == 1 or ttl < 0 then
    redis.call("EXPIRE", KEYS[1], tonumber(ARGV[1]))
    ttl = tonumber(ARGV[1])
end
return {current, ttl}
"""


def _normalize_ip(raw: str) -> Optional[str]:
    """Parse and canonicalize IPv4/IPv6 (including unwrapping IPv4-mapped IPv6)."""
    candidate = raw.strip()
    if not candidate:
        return None
    try:
        ip = ipaddress.ip_address(candidate)
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return str(ip.ipv4_mapped)
    return str(ip)


def _resolve_and_cache_ip(request: Request) -> str:
    peer_raw = request.client.host if request.client and request.client.host else ""
    peer_ip = _normalize_ip(peer_raw)

    is_trusted_proxy = False
    if peer_ip is not None:
        peer_addr = ipaddress.ip_address(peer_ip)
        is_trusted_proxy = any(peer_addr in net for net in settings.trusted_proxy_networks)

    resolved = peer_ip or "unknown"
    if is_trusted_proxy:
        x_real_ip = request.headers.get("X-Real-IP")
        if x_real_ip:
            normalized = _normalize_ip(x_real_ip)
            if normalized:
                resolved = normalized
                return resolved

        x_forwarded_for = request.headers.get("X-Forwarded-For")
        if x_forwarded_for:
            # Take the rightmost non-empty entry (closest to trusted gateway)
            for entry in reversed(x_forwarded_for.split(",")):
                normalized = _normalize_ip(entry)
                if normalized:
                    resolved = normalized
                    return resolved

    return resolved


def extract_client_ip(request: Request) -> str:
    """
    Determine the authoritative client IP using explicit trusted-proxy validation.
    Forwarding headers (X-Real-IP / X-Forwarded-For) are ONLY honored when the direct
    peer IP belongs to settings.trusted_proxy_networks. Result is cached per request.
    """
    state = getattr(request, "state", None)
    cached = getattr(state, "client_ip", None) if state is not None else None
    if cached is not None:
        return cached
    resolved = _resolve_and_cache_ip(request)
    if state is not None:
        try:
            state.client_ip = resolved
        except Exception:
            pass
    return resolved


def enforce_rate_limit(
    scope: str,
    identifier: str,
    limit: int,
    window_seconds: int = 60,
    fail_closed: bool = False,
) -> None:
    """Enforce an atomic Redis rate limit for a given scope and canonical identifier."""
    safe_scope = sanitize_log_value(scope, max_len=32)
    rate_key = f"ratelimit:{safe_scope}:{identifier}"

    try:
        result = rate_limit_redis_client.eval(_RATE_LIMIT_LUA, 1, rate_key, window_seconds)
        current_count = int(result[0])
        ttl = int(result[1])

        if current_count > limit:
            logger.warning(
                "Rate limit exceeded: scope=%s client=%s count=%d",
                safe_scope,
                hash_ip_for_log(identifier),
                current_count,
            )
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Rate limit exceeded. Please try again later.",
                headers={"Retry-After": str(max(ttl, 1))},
            )
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(
            "Rate limiter Redis error: scope=%s err=%s fail_closed=%s",
            safe_scope,
            type(exc).__name__,
            fail_closed,
        )
        if fail_closed:
            raise RateLimitUnavailableError()


def rate_limit(
    scope: str,
    limit: int,
    window_seconds: int = 60,
    fail_closed: bool = False,
):
    """
    Dependency factory for atomic, scope-based IP rate limiting via Redis Lua script.
    """
    def dependency(request: Request):
        client_ip = extract_client_ip(request)
        enforce_rate_limit(
            scope=scope,
            identifier=client_ip,
            limit=limit,
            window_seconds=window_seconds,
            fail_closed=fail_closed,
        )

    return dependency
