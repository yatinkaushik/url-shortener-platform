import logging
from contextlib import contextmanager
from typing import Generator

import psycopg
from psycopg_pool import ConnectionPool
import redis

from app.core.config import settings

logger = logging.getLogger("url_shortener")

# Persistent PostgreSQL connection pool:
# min_size: 4 idle connections ready
# max_size: burst up to 20 connections per container
# Bounded timeouts prevent hanging indefinitely during DB outages.
db_pool = ConnectionPool(
    conninfo=settings.database_conninfo,
    min_size=4,
    max_size=20,
    open=False,
    timeout=10.0,
    kwargs={"connect_timeout": 5},
)

# Persistent Redis client with connection pooling
redis_client = redis.Redis.from_url(
    settings.REDIS_URL,
    decode_responses=True,
    socket_connect_timeout=2,
    socket_timeout=2,
)


@contextmanager
def get_db_connection() -> Generator[psycopg.Connection, None, None]:
    """Context manager for acquiring and releasing pool connections safely."""
    with db_pool.connection() as connection:
        yield connection


def initialize_database():
    """Create the urls table and index if they do not exist."""
    with get_db_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS urls (
                    id BIGSERIAL PRIMARY KEY,
                    short_code VARCHAR(10) NOT NULL UNIQUE,
                    original_url TEXT NOT NULL,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    expires_at TIMESTAMPTZ
                );
                CREATE INDEX IF NOT EXISTS idx_urls_short_code ON urls (short_code);
                """
            )
            connection.commit()
    logger.info("Database schema initialized with indexed short_code.")
