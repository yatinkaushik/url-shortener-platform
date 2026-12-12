import logging
import threading
import time
from typing import Optional
from fastapi import APIRouter, HTTPException

from app.core.config import settings
from app.db.connection import (
    analytics_redis_client,
    get_db_connection,
    rate_limit_redis_client,
    redis_client,
)
from app.db.migrate import are_migrations_current
from app.schemas.url import HealthResponse

logger = logging.getLogger("url_shortener")
router = APIRouter()

_BASE_REDIS_CLIENT_IDS = (
    id(redis_client),
    id(rate_limit_redis_client),
    id(analytics_redis_client),
)
_redis_health_lock = threading.Lock()
_redis_health_cache: Optional[dict] = None


def invalidate_redis_health_cache() -> None:
    """Clear cached Redis readiness status immediately when a live runtime error occurs."""
    global _redis_health_cache
    with _redis_health_lock:
        _redis_health_cache = None


@router.get("/")
def root():
    """Service identity banner."""
    return {
        "message": "URL Shortener API is running",
        "version": settings.APP_VERSION,
    }


@router.get("/live")
def liveness_check():
    """Lightweight process liveness probe (does not query external dependencies)."""
    return {"status": "alive"}


def _evaluate_redis_statuses() -> dict[str, str]:
    global _redis_health_cache
    """
    Evaluate Redis readiness for cache, rate limiter, and analytics.
    - When HEALTH_CHECK_REDIS_CACHE_TTL_SECONDS > 0 (cloud mode), caches verified states
      for up to TTL seconds (or min(TTL, 15s) when degraded) to protect free-tier quotas.
    - When all three roles share one un-mocked Redis endpoint (e.g. Upstash Free), checks
      analytics_redis_client once when healthy so one probe takes 1 command instead of 3,
      falling back to redis_client if analytics hits a tighter timeout.
    """
    cache_ttl = settings.effective_health_check_redis_cache_ttl_seconds
    cache_key = (
        id(redis_client),
        id(rate_limit_redis_client),
        id(analytics_redis_client),
        bool(settings.ANALYTICS_ENABLED),
        settings.REDIS_URL,
        settings.effective_rate_limit_redis_url,
        settings.effective_analytics_redis_url,
        cache_ttl,
    )
    now = time.monotonic()

    if cache_ttl > 0.0:
        with _redis_health_lock:
            cached = _redis_health_cache
            if cached is not None and cached["key"] == cache_key:
                statuses = cached["statuses"]
                all_healthy = all(
                    v in {"healthy", "disabled"} for v in statuses.values()
                )
                effective_ttl = cache_ttl if all_healthy else min(cache_ttl, 15.0)
                if (now - cached["checked_at"]) < effective_ttl:
                    return dict(statuses)

    statuses = {
        "redis": "unknown",
        "rate_limiter": "unknown",
        "analytics": "disabled" if not settings.ANALYTICS_ENABLED else "unknown",
    }

    unmocked = (
        id(redis_client),
        id(rate_limit_redis_client),
        id(analytics_redis_client),
    ) == _BASE_REDIS_CLIENT_IDS
    shared_single_endpoint = (
        unmocked
        and cache_ttl > 0.0
        and settings.ANALYTICS_ENABLED
        and settings.effective_rate_limit_redis_url == settings.REDIS_URL
        and settings.effective_analytics_redis_url == settings.REDIS_URL
    )

    if shared_single_endpoint:
        try:
            analytics_redis_client.ping()
            statuses["redis"] = "healthy"
            statuses["rate_limiter"] = "healthy"
            statuses["analytics"] = "healthy"
        except Exception as exc:
            logger.warning("Readiness analytics Redis check degraded: %s", type(exc).__name__)
            statuses["analytics"] = "degraded"
            try:
                redis_client.ping()
                statuses["redis"] = "healthy"
                statuses["rate_limiter"] = "healthy"
            except Exception as cache_exc:
                logger.warning("Readiness shared Redis check degraded: %s", type(cache_exc).__name__)
                statuses["redis"] = "degraded"
                statuses["rate_limiter"] = "degraded"
    else:
        try:
            redis_client.ping()
            statuses["redis"] = "healthy"
        except Exception as exc:
            logger.warning("Readiness cache Redis check degraded: %s", type(exc).__name__)
            statuses["redis"] = "degraded"

        try:
            rate_limit_redis_client.ping()
            statuses["rate_limiter"] = "healthy"
        except Exception as exc:
            logger.warning("Readiness rate-limiter Redis check degraded: %s", type(exc).__name__)
            statuses["rate_limiter"] = "degraded"

        if settings.ANALYTICS_ENABLED:
            try:
                analytics_redis_client.ping()
                statuses["analytics"] = "healthy"
            except Exception as exc:
                logger.warning("Readiness analytics Redis check degraded: %s", type(exc).__name__)
                statuses["analytics"] = "degraded"

    if cache_ttl > 0.0:
        with _redis_health_lock:
            _redis_health_cache = {
                "key": cache_key,
                "checked_at": time.monotonic(),
                "statuses": dict(statuses),
            }

    return statuses


def _evaluate_readiness() -> HealthResponse:
    """
    Evaluate required dependencies (PostgreSQL + migrations) and optional cache (Redis).
    - Missing/unhealthy PostgreSQL or pending migrations => 503 unhealthy.
    - Unavailable Redis while PostgreSQL & migrations are healthy => 200 degraded.
    """
    services = {
        "api": "healthy",
        "database": "unknown",
        "migrations": "unknown",
        "redis": "unknown",
        "rate_limiter": "unknown",
        "analytics": "disabled" if not settings.ANALYTICS_ENABLED else "unknown",
    }

    try:
        with get_db_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
                cursor.fetchone()
            services["database"] = "healthy"
            services["migrations"] = (
                "healthy" if are_migrations_current(connection) else "unhealthy"
            )
    except Exception as exc:
        logger.error("Readiness database/migration check error: %s", type(exc).__name__)
        if services["database"] == "unknown":
            services["database"] = "unhealthy"
        if services["migrations"] == "unknown":
            services["migrations"] = "unhealthy"

    services.update(_evaluate_redis_statuses())

    if services["database"] != "healthy" or services["migrations"] != "healthy":
        raise HTTPException(
            status_code=503,
            detail={"status": "unhealthy", "services": services},
        )

    optional_ok = (
        services["redis"] == "healthy"
        and services["rate_limiter"] == "healthy"
        and services["analytics"] in {"healthy", "disabled"}
    )
    overall = "healthy" if optional_ok else "degraded"
    return HealthResponse(status=overall, services=services)


@router.get("/ready", response_model=HealthResponse)
def readiness_check():
    """Readiness probe verifying PostgreSQL connectivity, migrations, and Redis status."""
    return _evaluate_readiness()


@router.get("/health", response_model=HealthResponse)
def health_check():
    """Backward-compatible health and readiness endpoint."""
    return _evaluate_readiness()
