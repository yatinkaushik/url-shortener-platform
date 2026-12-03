import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.endpoints import router
from app.core.config import settings
from app.core.database import db_pool, initialize_database, redis_client

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("url_shortener")


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Opening database connection pool...")
    try:
        db_pool.open(wait=True, timeout=10.0)
        initialize_database()
        yield
    except Exception as exc:
        logger.error("Application startup failed during database initialization: %s", type(exc).__name__)
        raise
    finally:
        logger.info("Closing database connection pool and Redis client...")
        db_pool.close()
        try:
            redis_client.close()
        except Exception as exc:
            logger.warning("Error closing Redis client: %s", type(exc).__name__)


app = FastAPI(
    title="URL Shortener API",
    description="A scalable, production-grade URL shortening service.",
    version="1.0.0",
    lifespan=lifespan,
)

# Restrict CORS to configured origins (no unrestricted wildcard)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(router)
