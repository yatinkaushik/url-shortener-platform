import logging
from fastapi import HTTPException, Request, status
from app.core.database import redis_client

logger = logging.getLogger("url_shortener")


def rate_limit(limit: int, window_seconds: int = 60):
    """
    Dependency factory for IP-based rate limiting via Redis.
    Uses atomic INCR and sets TTL on the initial key creation.
    """
    def dependency(request: Request):
        # Extract client IP (handle direct or reverse-proxy forwarded-for)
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
                # First request in window: establish expiry
                redis_client.expire(rate_key, window_seconds)

            if current_count > limit:
                ttl = redis_client.ttl(rate_key)
                logger.warning(f"Rate limit exceeded for IP {client_ip} on {endpoint_tag}")
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Rate limit exceeded. Please try again later.",
                    headers={"Retry-After": str(max(ttl, 1))},
                )
        except HTTPException:
            raise
        except Exception as exc:
            # If Redis fails, fail open to avoid service outage
            logger.error(f"Rate limiter Redis error: {exc}")

    return dependency
