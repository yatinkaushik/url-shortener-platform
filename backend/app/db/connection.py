import logging
from contextlib import contextmanager
from typing import Generator

import psycopg
from psycopg_pool import ConnectionPool
import redis

from app.core.config import settings

logger = logging.getLogger("url_shortener")

db_pool = ConnectionPool(
    conninfo=settings.database_conninfo,
    min_size=settings.DB_POOL_MIN_SIZE,
    max_size=settings.DB_POOL_MAX_SIZE,
    open=False,
    timeout=settings.DB_POOL_TIMEOUT_SECONDS,
    kwargs={"connect_timeout": settings.DB_CONNECT_TIMEOUT_SECONDS},
)

# Dedicated bounded pool prevents heavy analytics queries from starving redirect/auth pools.
analytics_db_pool = ConnectionPool(
    conninfo=settings.database_conninfo,
    min_size=settings.ANALYTICS_DB_POOL_MIN_SIZE,
    max_size=settings.ANALYTICS_DB_POOL_MAX_SIZE,
    open=False,
    timeout=settings.ANALYTICS_DB_POOL_TIMEOUT_SECONDS,
    kwargs={"connect_timeout": settings.DB_CONNECT_TIMEOUT_SECONDS},
)

redis_client = redis.Redis.from_url(
    settings.REDIS_URL,
    decode_responses=True,
    socket_connect_timeout=settings.REDIS_SOCKET_TIMEOUT_SECONDS,
    socket_timeout=settings.REDIS_SOCKET_TIMEOUT_SECONDS,
    socket_keepalive=True,
    max_connections=64,
)

rate_limit_redis_client = redis.Redis.from_url(
    settings.effective_rate_limit_redis_url,
    decode_responses=True,
    socket_connect_timeout=settings.REDIS_SOCKET_TIMEOUT_SECONDS,
    socket_timeout=settings.REDIS_SOCKET_TIMEOUT_SECONDS,
    socket_keepalive=True,
    max_connections=64,
)

analytics_redis_client = redis.Redis.from_url(
    settings.effective_analytics_redis_url,
    decode_responses=True,
    socket_connect_timeout=settings.ANALYTICS_INGEST_TIMEOUT_SECONDS,
    socket_timeout=settings.ANALYTICS_INGEST_TIMEOUT_SECONDS,
    socket_keepalive=True,
    max_connections=64,
)


def open_db_pool() -> None:
    """Open primary and bounded analytics PostgreSQL connection pools cleanly."""
    db_pool.open(wait=True, timeout=settings.DB_POOL_TIMEOUT_SECONDS)
    analytics_db_pool.open(wait=True, timeout=settings.ANALYTICS_DB_POOL_TIMEOUT_SECONDS)


def close_resources() -> None:
    """Close PostgreSQL and Redis pools cleanly during shutdown or failed startup."""
    for label, pool in (("primary", db_pool), ("analytics", analytics_db_pool)):
        try:
            pool.close()
        except Exception as exc:
            logger.warning("Error closing %s database pool: %s", label, type(exc).__name__)
    for label, client in (
        ("cache", redis_client),
        ("rate-limit", rate_limit_redis_client),
        ("analytics", analytics_redis_client),
    ):
        try:
            client.close()
        except Exception as exc:
            logger.warning("Error closing %s Redis client: %s", label, type(exc).__name__)


@contextmanager
def get_db_connection() -> Generator[psycopg.Connection, None, None]:
    """Acquire and release a PostgreSQL connection from the primary pool safely."""
    with db_pool.connection() as connection:
        yield connection


@contextmanager
def get_analytics_db_connection() -> Generator[psycopg.Connection, None, None]:
    """Acquire and release a PostgreSQL connection from the bounded analytics pool safely."""
    with analytics_db_pool.connection() as connection:
        yield connection
