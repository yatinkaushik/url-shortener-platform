from datetime import datetime
import threading
from typing import Optional, Tuple

from psycopg import sql

from app.db.connection import get_db_connection, observe_db_query

_insert_tls = threading.local()


def consume_last_inserted_id() -> Optional[int]:
    """Return and clear the thread-local DB row ID recorded by insert_short_url."""
    val = getattr(_insert_tls, "last_url_id", None)
    _insert_tls.last_url_id = None
    return val

_SORT_COLUMNS = {
    "created_at": sql.SQL("created_at"),
    "updated_at": sql.SQL("updated_at"),
}
_SORT_DIRECTIONS = {
    "asc": sql.SQL("ASC"),
    "desc": sql.SQL("DESC"),
}


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _row_to_owned_link_dict(row) -> dict:
    return {
        "short_code": row[0],
        "original_url": row[1],
        "title": row[2],
        "created_at": row[3],
        "updated_at": row[4],
        "expires_at": row[5],
        "deactivated_at": row[6],
    }


def insert_short_url(
    short_code: str,
    original_url: str,
    expires_at: Optional[datetime],
    owner_id: Optional[int] = None,
    title: Optional[str] = None,
) -> datetime:
    """Persist a new short URL mapping (anonymous or user-owned) and return created_at."""
    _insert_tls.last_url_id = None
    with observe_db_query("primary", "insert_short_url"):
        with get_db_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO urls (short_code, original_url, expires_at, owner_id, title)
                    VALUES (%s, %s, %s, %s, %s)
                    RETURNING id, created_at;
                    """,
                    (short_code, original_url, expires_at, owner_id, title),
                )
                row = cursor.fetchone()
                connection.commit()
    _insert_tls.last_url_id = row[0]
    return row[1]


def get_url_by_short_code(
    short_code: str,
) -> Optional[Tuple[int, str, Optional[datetime], bool, bool]]:
    """
    Fetch id, original_url, expires_at, is_owned, and is_disabled for redirect resolution.
    Returns None if no matching short_code exists.
    """
    with observe_db_query("primary", "get_url_by_short_code"):
        with get_db_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT
                        id,
                        original_url,
                        expires_at,
                        (owner_id IS NOT NULL) AS is_owned,
                        (deactivated_at IS NOT NULL OR deleted_at IS NOT NULL) AS is_disabled
                    FROM urls
                    WHERE short_code = %s;
                    """,
                    (short_code,),
                )
                row = cursor.fetchone()
    if not row:
        return None
    return int(row[0]), row[1], row[2], bool(row[3]), bool(row[4])


def get_url_id_by_short_code(short_code: str) -> Optional[int]:
    """Fetch stable url_id for backfilling legacy cached entries without url_id metadata."""
    with get_db_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT id FROM urls WHERE short_code = %s;", (short_code,))
            row = cursor.fetchone()
    return int(row[0]) if row else None


def get_owned_link(short_code: str, owner_id: int) -> Optional[dict]:
    """Fetch a single non-deleted link belonging strictly to owner_id."""
    with get_db_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT
                    short_code, original_url, title,
                    created_at, updated_at, expires_at, deactivated_at
                FROM urls
                WHERE short_code = %s
                  AND owner_id = %s
                  AND deleted_at IS NULL;
                """,
                (short_code, owner_id),
            )
            row = cursor.fetchone()
    return _row_to_owned_link_dict(row) if row else None


def list_owned_links(
    *,
    owner_id: int,
    page: int,
    page_size: int,
    search: Optional[str],
    status_filter: str,
    sort_by: str,
    sort_order: str,
) -> dict:
    """List paginated, filtered, sorted links strictly owned by owner_id along with summary counts."""
    where_clauses = [sql.SQL("owner_id = %s"), sql.SQL("deleted_at IS NULL")]
    params: list[object] = [owner_id]

    if search:
        cleaned_search = search.strip()
        if cleaned_search:
            like_pattern = f"%{_escape_like(cleaned_search)}%"
            where_clauses.append(
                sql.SQL(
                    "(COALESCE(title, '') ILIKE %s ESCAPE '\\' "
                    "OR short_code ILIKE %s ESCAPE '\\' "
                    "OR original_url ILIKE %s ESCAPE '\\')"
                )
            )
            params.extend([like_pattern, like_pattern, like_pattern])

    if status_filter == "active":
        where_clauses.append(
            sql.SQL("deactivated_at IS NULL AND (expires_at IS NULL OR expires_at > NOW())")
        )
    elif status_filter == "expired":
        where_clauses.append(
            sql.SQL("deactivated_at IS NULL AND expires_at IS NOT NULL AND expires_at <= NOW()")
        )
    elif status_filter == "deactivated":
        where_clauses.append(sql.SQL("deactivated_at IS NOT NULL"))

    where_sql = sql.SQL(" AND ").join(where_clauses)
    order_col = _SORT_COLUMNS[sort_by]
    order_dir = _SORT_DIRECTIONS[sort_order]
    offset = (page - 1) * page_size

    with get_db_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT
                    COUNT(*)::INT AS total,
                    COUNT(*) FILTER (
                        WHERE deactivated_at IS NULL AND (expires_at IS NULL OR expires_at > NOW())
                    )::INT AS active_count,
                    COUNT(*) FILTER (
                        WHERE deactivated_at IS NULL AND expires_at IS NOT NULL AND expires_at <= NOW()
                    )::INT AS expired_count,
                    COUNT(*) FILTER (WHERE deactivated_at IS NOT NULL)::INT AS deactivated_count
                FROM urls
                WHERE owner_id = %s AND deleted_at IS NULL;
                """,
                (owner_id,),
            )
            c_row = cursor.fetchone()

            count_query = sql.SQL("SELECT COUNT(*)::INT FROM urls WHERE {};").format(where_sql)
            cursor.execute(count_query, params)
            filtered_total = cursor.fetchone()[0]

            items_query = sql.SQL(
                """
                SELECT
                    short_code, original_url, title,
                    created_at, updated_at, expires_at, deactivated_at
                FROM urls
                WHERE {}
                ORDER BY {} {}, id {}
                LIMIT %s OFFSET %s;
                """
            ).format(where_sql, order_col, order_dir, order_dir)
            cursor.execute(items_query, [*params, page_size, offset])
            rows = cursor.fetchall()

    return {
        "counts": {
            "total": c_row[0],
            "active": c_row[1],
            "expired": c_row[2],
            "deactivated": c_row[3],
        },
        "total": filtered_total,
        "items": [_row_to_owned_link_dict(r) for r in rows],
    }


def update_owned_link(
    *,
    short_code: str,
    owner_id: int,
    update_title: bool = False,
    title: Optional[str] = None,
    original_url: Optional[str] = None,
    update_expires_at: bool = False,
    expires_at: Optional[datetime] = None,
    update_deactivated_at: bool = False,
    is_active: Optional[bool] = None,
) -> Optional[dict]:
    """Update mutable columns on a non-deleted owned link atomically."""
    assignments: list[sql.Composable] = [sql.SQL("updated_at = NOW()")]
    params: list[object] = []

    if update_title:
        assignments.append(sql.SQL("title = %s"))
        params.append(title)
    if original_url is not None:
        assignments.append(sql.SQL("original_url = %s"))
        params.append(original_url)
    if update_expires_at:
        assignments.append(sql.SQL("expires_at = %s"))
        params.append(expires_at)
    if update_deactivated_at and is_active is not None:
        if is_active:
            assignments.append(sql.SQL("deactivated_at = NULL"))
        else:
            assignments.append(sql.SQL("deactivated_at = COALESCE(deactivated_at, NOW())"))

    query = sql.SQL(
        """
        UPDATE urls
        SET {}
        WHERE short_code = %s
          AND owner_id = %s
          AND deleted_at IS NULL
        RETURNING short_code, original_url, title, created_at, updated_at, expires_at, deactivated_at;
        """
    ).format(sql.SQL(", ").join(assignments))

    with get_db_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(query, [*params, short_code, owner_id])
            row = cursor.fetchone()
            connection.commit()

    return _row_to_owned_link_dict(row) if row else None


def soft_delete_owned_link(short_code: str, owner_id: int) -> bool:
    """Soft-delete an owned link while retaining the row so its alias is never reused."""
    with get_db_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                UPDATE urls
                SET deleted_at = COALESCE(deleted_at, NOW()),
                    deactivated_at = COALESCE(deactivated_at, NOW()),
                    updated_at = NOW()
                WHERE short_code = %s
                  AND owner_id = %s
                  AND deleted_at IS NULL
                RETURNING short_code;
                """,
                (short_code, owner_id),
            )
            row = cursor.fetchone()
            connection.commit()
    return row is not None
