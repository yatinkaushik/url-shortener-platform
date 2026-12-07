import logging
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

    try:
        redis_client.ping()
        services["redis"] = "healthy"
    except Exception as exc:
        logger.warning("Readiness cache Redis check degraded: %s", type(exc).__name__)
        services["redis"] = "degraded"

    try:
        rate_limit_redis_client.ping()
        services["rate_limiter"] = "healthy"
    except Exception as exc:
        logger.warning("Readiness rate-limiter Redis check degraded: %s", type(exc).__name__)
        services["rate_limiter"] = "degraded"

    if settings.ANALYTICS_ENABLED:
        try:
            analytics_redis_client.ping()
            services["analytics"] = "healthy"
        except Exception as exc:
            logger.warning("Readiness analytics Redis check degraded: %s", type(exc).__name__)
            services["analytics"] = "degraded"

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
