import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.health import router as health_router
from app.api.redirect import router as redirect_router
from app.api.v1.analytics import router as analytics_v1_router
from app.api.v1.auth import router as auth_v1_router
from app.api.v1.links import router as links_v1_router
from app.api.v1.urls import router as urls_v1_router
from app.core.config import settings
from app.core.exceptions import register_exception_handlers
from app.db.connection import close_resources, open_db_pool
from app.db.migrate import run_migrations

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("url_shortener")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    logger.info("Starting %s (env=%s)...", settings.APP_NAME, settings.APP_ENV)
    try:
        if settings.RUN_MIGRATIONS_ON_STARTUP:
            run_migrations()
        open_db_pool()
        yield
    except Exception as exc:
        logger.error("Application startup failed: %s", type(exc).__name__)
        raise
    finally:
        logger.info("Shutting down database and Redis resources...")
        close_resources()


def create_app() -> FastAPI:
    """Create and configure the FastAPI application instance."""
    application = FastAPI(
        title=settings.APP_NAME,
        description="A scalable, production-grade URL shortening service.",
        version=settings.APP_VERSION,
        lifespan=lifespan,
        docs_url="/docs" if settings.docs_enabled else None,
        redoc_url="/redoc" if settings.docs_enabled else None,
        openapi_url="/openapi.json" if settings.docs_enabled else None,
    )

    register_exception_handlers(application)

    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_credentials=settings.CORS_ALLOW_CREDENTIALS,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-CSRF-Token"],
    )

    application.include_router(health_router)
    application.include_router(auth_v1_router)
    application.include_router(links_v1_router)
    application.include_router(analytics_v1_router)
    application.include_router(urls_v1_router)
    application.include_router(redirect_router)
    return application


app = create_app()
