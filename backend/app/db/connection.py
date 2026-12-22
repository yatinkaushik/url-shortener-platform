import logging
import time
from contextlib import contextmanager
from typing import Generator

import psycopg
from psycopg_pool import ConnectionPool, PoolTimeout
import redis

from app.core.config import settings
from app.core.metrics import DB_ERRORS_TOTAL, DB_POOL_TIMEOUTS_TOTAL, DB_POOL_WAIT_SECONDS, DB_QUERY_DURATION_SECONDS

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
    socket_connect_timeout=settings.effective_redis_socket_timeout_seconds,
    socket_timeout=settings.effective_redis_socket_timeout_seconds,
    socket_keepalive=True,
    max_connections=64,
)

rate_limit_redis_client = redis.Redis.from_url(
    settings.effective_rate_limit_redis_url,
    decode_responses=True,
    socket_connect_timeout=settings.effective_redis_socket_timeout_seconds,
    socket_timeout=settings.effective_redis_socket_timeout_seconds,
    socket_keepalive=True,
    max_connections=64,
)

analytics_redis_client = redis.Redis.from_url(
    settings.effective_analytics_redis_url,
    decode_responses=True,
    socket_connect_timeout=settings.effective_analytics_connect_timeout_seconds,
    socket_timeout=settings.effective_analytics_socket_timeout_seconds,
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


def _acquire_from_pool(pool: ConnectionPool, pool_name: str) -> Generator[psycopg.Connection, None, None]:
    wait_start = time.perf_counter()
    try:
        ctx = pool.connection()
        conn = ctx.__enter__()
    except PoolTimeout:
        DB_POOL_WAIT_SECONDS.labels(pool=pool_name).observe(max(0.0, time.perf_counter() - wait_start))
        DB_POOL_TIMEOUTS_TOTAL.labels(pool=pool_name).inc()
        raise
    except psycopg.Error as exc:
        DB_ERRORS_TOTAL.labels(pool=pool_name, error_type=type(exc).__name__).inc()
        raise
    DB_POOL_WAIT_SECONDS.labels(pool=pool_name).observe(max(0.0, time.perf_counter() - wait_start))
    try:
        yield conn
    except psycopg.Error as exc:
        DB_ERRORS_TOTAL.labels(pool=pool_name, error_type=type(exc).__name__).inc()
        ctx.__exit__(type(exc), exc, exc.__traceback__)
        raise
    except BaseException as exc:
        ctx.__exit__(type(exc), exc, exc.__traceback__)
        raise
    else:
        ctx.__exit__(None, None, None)


@contextmanager
def get_db_connection() -> Generator[psycopg.Connection, None, None]:
    """Acquire and release a PostgreSQL connection from the primary pool safely."""
    yield from _acquire_from_pool(db_pool, "primary")


@contextmanager
def get_analytics_db_connection() -> Generator[psycopg.Connection, None, None]:
    """Acquire and release a PostgreSQL connection from the bounded analytics pool safely."""
    yield from _acquire_from_pool(analytics_db_pool, "analytics")


@contextmanager
def observe_db_query(pool_name: str, operation: str) -> Generator[None, None, None]:
    """Record bounded database query latency and error counts by operation."""
    start = time.perf_counter()
    try:
        yield
    except psycopg.errors.QueryCanceled as exc:
        DB_ERRORS_TOTAL.labels(pool=pool_name, error_type="query_timeout").inc()
        raise
    except psycopg.Error as exc:
        DB_ERRORS_TOTAL.labels(pool=pool_name, error_type=type(exc).__name__).inc()
        raise
    finally:
        DB_QUERY_DURATION_SECONDS.labels(pool=pool_name, operation=operation).observe(
            max(0.0, time.perf_counter() - start)
        )
