from datetime import datetime
from typing import Optional, Tuple

from app.db.connection import get_db_connection


def insert_short_url(
    short_code: str,
    original_url: str,
    expires_at: Optional[datetime],
) -> datetime:
    """Persist a new short URL mapping and return its database creation timestamp."""
    with get_db_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO urls (short_code, original_url, expires_at)
                VALUES (%s, %s, %s)
                RETURNING created_at;
                """,
                (short_code, original_url, expires_at),
            )
            created_at = cursor.fetchone()[0]
            connection.commit()
    return created_at


def get_url_by_short_code(short_code: str) -> Optional[Tuple[str, Optional[datetime]]]:
    """Fetch original_url and expires_at for a short code, or None if not found."""
    with get_db_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT original_url, expires_at
                FROM urls
                WHERE short_code = %s;
                """,
                (short_code,),
            )
            row = cursor.fetchone()
    if not row:
        return None
    return row[0], row[1]
