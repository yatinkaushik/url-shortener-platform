from datetime import datetime, timezone
from typing import Optional

import psycopg
from psycopg import sql

from app.core.config import settings
from app.db.connection import get_db_connection


def insert_click_events_batch(
    connection: psycopg.Connection,
    events: list[dict],
) -> int:
    """
    Insert a batch of validated click events idempotently via ON CONFLICT (event_id) DO NOTHING.
    Caller controls transaction commit/rollback so Redis XACK runs only after DB commit.
    """
    if not events:
        return 0
    rows = [
        (
            ev["event_id"],
            ev["url_id"],
            ev["occurred_at"],
            ev["visitor_hash"],
            ev["referrer_host"],
            ev["browser"],
            ev["os"],
            ev["device"],
            ev["is_bot"],
        )
        for ev in events
    ]
    with connection.cursor() as cursor:
        cursor.executemany(
            """
            INSERT INTO click_events (
                event_id, url_id, occurred_at, visitor_hash,
                referrer_host, browser, os, device, is_bot
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (event_id) DO NOTHING;
            """,
            rows,
        )
    return len(rows)


def prune_expired_click_events_before(
    connection: psycopg.Connection,
    *,
    cutoff_utc: datetime,
    batch_size: int = 1000,
) -> int:
    """Delete a bounded batch of expired click_events strictly older than cutoff_utc."""
    with connection.cursor() as cursor:
        cursor.execute(
            """
            DELETE FROM click_events
            WHERE id IN (
                SELECT id
                FROM click_events
                WHERE occurred_at < %s
                ORDER BY occurred_at ASC
                LIMIT %s
            );
            """,
            (cutoff_utc.astimezone(timezone.utc), batch_size),
        )
        deleted = cursor.rowcount
    connection.commit()
    return deleted


def get_owned_link_for_analytics(short_code: str, owner_id: int) -> Optional[dict]:
    """Fetch a non-deleted owned link or return None if missing/unauthorized/deleted."""
    with get_db_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT
                    id, short_code, original_url, title,
                    created_at, updated_at, expires_at, deactivated_at
                FROM urls
                WHERE short_code = %s
                  AND owner_id = %s
                  AND deleted_at IS NULL;
                """,
                (short_code, owner_id),
            )
            row = cursor.fetchone()
    if not row:
        return None
    return {
        "id": int(row[0]),
        "short_code": row[1],
        "original_url": row[2],
        "title": row[3],
        "created_at": row[4],
        "updated_at": row[5],
        "expires_at": row[6],
        "deactivated_at": row[7],
    }


def _breakdown_query(
    connection: psycopg.Connection,
    *,
    column_ident: sql.Identifier,
    where_sql: sql.Composable,
    params: list[object],
    limit: int = 10,
) -> list[dict]:
    query = sql.SQL(
        """
        SELECT {} AS label, COUNT(*)::INT AS clicks, COUNT(DISTINCT c.visitor_hash)::INT AS unique_est
        FROM click_events c
        JOIN urls u ON u.id = c.url_id
        WHERE {}
        GROUP BY 1
        ORDER BY clicks DESC, 1 ASC
        LIMIT %s;
        """
    ).format(column_ident, where_sql)
    with connection.cursor() as cursor:
        cursor.execute(query, [*params, limit])
        rows = cursor.fetchall()
    return [{"name": r[0], "clicks": int(r[1]), "estimated_unique_visitors": int(r[2])} for r in rows]


def query_analytics_report(
    *,
    owner_id: int,
    start_utc: datetime,
    end_utc: datetime,
    granularity: str,
    include_bots: bool,
    url_id: Optional[int] = None,
) -> dict:
    """
    Execute bounded, owner-scoped PostgreSQL analytics aggregations with a per-transaction
    statement timeout so analytics queries cannot starve redirect database connections.
    """
    base_clauses = [
        sql.SQL("u.owner_id = %s"),
        sql.SQL("c.occurred_at >= %s"),
        sql.SQL("c.occurred_at <= %s"),
    ]
    base_params: list[object] = [owner_id, start_utc, end_utc]
    if url_id is not None:
        base_clauses.append(sql.SQL("c.url_id = %s"))
        base_params.append(url_id)

    summary_where = sql.SQL(" AND ").join(base_clauses)

    filtered_clauses = list(base_clauses)
    filtered_params = list(base_params)
    if not include_bots:
        filtered_clauses.append(sql.SQL("c.is_bot = FALSE"))
    filtered_where = sql.SQL(" AND ").join(filtered_clauses)

    trunc_unit = "hour" if granularity == "hour" else "day"

    with get_db_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                sql.SQL("SET LOCAL statement_timeout = {};").format(
                    sql.Literal(f"{settings.ANALYTICS_QUERY_TIMEOUT_MS}ms")
                )
            )

            cursor.execute(
                sql.SQL(
                    """
                    SELECT
                        COUNT(*)::INT AS total_clicks,
                        COUNT(*) FILTER (WHERE NOT c.is_bot)::INT AS human_clicks,
                        COUNT(*) FILTER (WHERE c.is_bot)::INT AS bot_clicks,
                        COUNT(DISTINCT c.visitor_hash) FILTER (
                            WHERE {}
                        )::INT AS est_unique
                    FROM click_events c
                    JOIN urls u ON u.id = c.url_id
                    WHERE {};
                    """
                ).format(
                    sql.SQL("TRUE") if include_bots else sql.SQL("NOT c.is_bot"),
                    summary_where,
                ),
                base_params,
            )
            sum_row = cursor.fetchone()

            cursor.execute(
                sql.SQL(
                    """
                    SELECT
                        (date_trunc(%s, c.occurred_at AT TIME ZONE 'UTC') AT TIME ZONE 'UTC') AS bucket_utc,
                        COUNT(*)::INT AS clicks,
                        COUNT(DISTINCT c.visitor_hash)::INT AS est_unique
                    FROM click_events c
                    JOIN urls u ON u.id = c.url_id
                    WHERE {}
                    GROUP BY 1
                    ORDER BY 1 ASC;
                    """
                ).format(filtered_where),
                [trunc_unit, *filtered_params],
            )
            ts_rows = cursor.fetchall()

            referrers = _breakdown_query(
                connection,
                column_ident=sql.Identifier("c", "referrer_host"),
                where_sql=filtered_where,
                params=filtered_params,
            )
            browsers = _breakdown_query(
                connection,
                column_ident=sql.Identifier("c", "browser"),
                where_sql=filtered_where,
                params=filtered_params,
            )
            devices = _breakdown_query(
                connection,
                column_ident=sql.Identifier("c", "device"),
                where_sql=filtered_where,
                params=filtered_params,
            )
            operating_systems = _breakdown_query(
                connection,
                column_ident=sql.Identifier("c", "os"),
                where_sql=filtered_where,
                params=filtered_params,
            )

            top_links: list[dict] = []
            if url_id is None:
                top_clauses = [
                    sql.SQL("u.owner_id = %s"),
                    sql.SQL("u.deleted_at IS NULL"),
                    sql.SQL("c.occurred_at >= %s"),
                    sql.SQL("c.occurred_at <= %s"),
                ]
                top_params: list[object] = [owner_id, start_utc, end_utc]
                if not include_bots:
                    top_clauses.append(sql.SQL("c.is_bot = FALSE"))
                top_where = sql.SQL(" AND ").join(top_clauses)
                cursor.execute(
                    sql.SQL(
                        """
                        SELECT
                            u.short_code,
                            u.title,
                            COUNT(*)::INT AS clicks,
                            COUNT(DISTINCT c.visitor_hash)::INT AS est_unique
                        FROM click_events c
                        JOIN urls u ON u.id = c.url_id
                        WHERE {}
                        GROUP BY u.id, u.short_code, u.title
                        ORDER BY clicks DESC, u.id DESC
                        LIMIT 10;
                        """
                    ).format(top_where),
                    top_params,
                )
                top_links = [
                    {
                        "short_code": r[0],
                        "title": r[1],
                        "clicks": int(r[2]),
                        "estimated_unique_visitors": int(r[3]),
                    }
                    for r in cursor.fetchall()
                ]

        connection.rollback()

    return {
        "total_clicks": int(sum_row[0]),
        "human_clicks": int(sum_row[1]),
        "bot_clicks": int(sum_row[2]),
        "estimated_unique_visitors": int(sum_row[3]),
        "raw_series": [
            {
                "bucket": r[0],
                "clicks": int(r[1]),
                "estimated_unique_visitors": int(r[2]),
            }
            for r in ts_rows
        ],
        "referrers": referrers,
        "browsers": browsers,
        "devices": devices,
        "operating_systems": operating_systems,
        "top_links": top_links,
    }


def query_analytics_export_rows(
    *,
    owner_id: int,
    start_utc: datetime,
    end_utc: datetime,
    include_bots: bool,
    url_id: Optional[int] = None,
    limit: int = 5000,
) -> list[dict]:
    """
    Query bounded, aggregated daily export rows strictly scoped to owner_id.
    Never exposes raw IPs, visitor hashes, session tokens, or raw user agents.
    """
    clauses = [
        sql.SQL("u.owner_id = %s"),
        sql.SQL("c.occurred_at >= %s"),
        sql.SQL("c.occurred_at <= %s"),
    ]
    params: list[object] = [owner_id, start_utc, end_utc]
    if url_id is not None:
        clauses.append(sql.SQL("c.url_id = %s"))
        params.append(url_id)
    if not include_bots:
        clauses.append(sql.SQL("c.is_bot = FALSE"))
    where_sql = sql.SQL(" AND ").join(clauses)

    with get_db_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                sql.SQL("SET LOCAL statement_timeout = {};").format(
                    sql.Literal(f"{settings.ANALYTICS_QUERY_TIMEOUT_MS}ms")
                )
            )
            cursor.execute(
                sql.SQL(
                    """
                    SELECT
                        to_char(date_trunc('day', c.occurred_at AT TIME ZONE 'UTC'), 'YYYY-MM-DD') AS day_utc,
                        u.short_code,
                        c.referrer_host,
                        c.device,
                        c.browser,
                        c.os,
                        COUNT(*)::INT AS clicks,
                        COUNT(*) FILTER (WHERE c.is_bot)::INT AS bot_clicks,
                        COUNT(DISTINCT c.visitor_hash)::INT AS est_unique_visitors
                    FROM click_events c
                    JOIN urls u ON u.id = c.url_id
                    WHERE {}
                    GROUP BY 1, u.short_code, c.referrer_host, c.device, c.browser, c.os
                    ORDER BY 1 DESC, clicks DESC, u.short_code ASC
                    LIMIT %s;
                    """
                ).format(where_sql),
                [*params, limit],
            )
            rows = cursor.fetchall()
        connection.rollback()

    return [
        {
            "date_utc": r[0],
            "short_code": r[1],
            "referrer_host": r[2],
            "device": r[3],
            "browser": r[4],
            "os": r[5],
            "clicks": int(r[6]),
            "bot_clicks": int(r[7]),
            "estimated_unique_visitors": int(r[8]),
        }
        for r in rows
    ]
