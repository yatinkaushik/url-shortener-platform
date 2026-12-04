import logging
from fastapi import HTTPException, Request, status
from app.db.connection import redis_client

logger = logging.getLogger("url_shortener")


def rate_limit(limit: int, window_seconds: int = 60):
    """
    Dependency factory for IP-based rate limiting via Redis.
    Uses atomic INCR and sets TTL on the initial key creation.
    """
    def dependency(request: Request):
        forwarded_for = request.headers.get("X-Forwarded-For")
        if forwarded_for:
            client_ip = forwarded_for.split(",")[0].strip()
        else:
            client_ip = request.client.host if request.client else "unknown"

        endpoint_tag = request.url.path
        rate_key = f"ratelimit:{client_ip}:{endpoint_tag}"

        try:
            current_count = redis_client.incr(rate_key)
            if current_count == 1:
                redis_client.expire(rate_key, window_seconds)

            if current_count > limit:
                ttl = redis_client.ttl(rate_key)
                logger.warning("Rate limit exceeded for client on %s", endpoint_tag)
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Rate limit exceeded. Please try again later.",
                    headers={"Retry-After": str(max(ttl, 1))},
                )
        except HTTPException:
            raise
        except Exception as exc:
            # Fail open on Redis failure to preserve availability
            logger.error("Rate limiter Redis error: %s", type(exc).__name__)

    return dependency
