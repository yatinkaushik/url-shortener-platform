import logging
import re
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import RedirectResponse
import psycopg
from psycopg_pool import PoolTimeout

from app.core.database import get_db_connection, redis_client
from app.core.rate_limiter import rate_limit
from app.schemas.url import ShortenRequest, ShortenResponse
from app.services import cache as cache_service
from app.services import shortener as shortener_service

logger = logging.getLogger("url_shortener")
router = APIRouter()

SHORT_CODE_PATTERN = re.compile(r"^[0-9a-zA-Z]{7}$")


@router.get("/")
def root():
    return {
        "message": "URL Shortener API is running",
        "version": "1.0.0",
    }


@router.get("/health")
def health_check():
    services = {
        "api": "healthy",
        "database": "unknown",
        "redis": "unknown",
    }

    try:
        with get_db_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
                cursor.fetchone()
        services["database"] = "healthy"
    except Exception as exc:
        logger.error("Healthcheck Database error: %s", type(exc).__name__)
        services["database"] = "unhealthy"

    try:
        redis_client.ping()
        services["redis"] = "healthy"
    except Exception as exc:
        logger.error("Healthcheck Redis error: %s", type(exc).__name__)
        services["redis"] = "unhealthy"

    if any(status != "healthy" for status in services.values()):
        raise HTTPException(
            status_code=503,
            detail={"status": "unhealthy", "services": services},
        )

    return {"status": "healthy", "services": services}


@router.post(
    "/api/v1/shorten",
    response_model=ShortenResponse,
    status_code=201,
    dependencies=[Depends(rate_limit(limit=10, window_seconds=60))],
)
def shorten_url(payload: ShortenRequest):
    try:
        result = shortener_service.create_short_url(
            original_url=str(payload.url),
            expires_in_minutes=payload.expires_in_minutes,
        )
    except (psycopg.Error, PoolTimeout) as exc:
        logger.error("Database error while shortening URL: %s", type(exc).__name__)
        raise HTTPException(
            status_code=503,
            detail="Service temporarily unavailable. Please try again.",
        )

    if not result:
        raise HTTPException(
            status_code=503,
            detail="Could not generate a unique short code. Please retry.",
        )
    return result


@router.get(
    "/{short_code}",
    dependencies=[Depends(rate_limit(limit=120, window_seconds=60))],
)
def redirect_to_url(short_code: str):
    if not SHORT_CODE_PATTERN.fullmatch(short_code):
        raise HTTPException(status_code=404, detail="Short URL not found or expired")

    cached_url = cache_service.get_cached_url(short_code)
    if cached_url:
        logger.info(f"CACHE HIT: {short_code} -> {cached_url}")
        return RedirectResponse(
            url=cached_url,
            status_code=302,
            headers={"X-Cache": "HIT"},
        )

    logger.info(f"CACHE MISS: {short_code}. Querying PostgreSQL...")
    try:
        original_url, cache_ttl = shortener_service.resolve_short_url(short_code)
    except (psycopg.Error, PoolTimeout) as exc:
        logger.error("Database error while resolving short URL: %s", type(exc).__name__)
        raise HTTPException(
            status_code=503,
            detail="Service temporarily unavailable. Please try again.",
        )

    if not original_url:
        raise HTTPException(status_code=404, detail="Short URL not found or expired")

    cache_service.set_cached_url(short_code, original_url, cache_ttl)

    return RedirectResponse(
        url=original_url,
        status_code=302,
        headers={"X-Cache": "MISS"},
    )
