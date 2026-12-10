from datetime import datetime, timezone
from typing import Optional

import psycopg
from psycopg import sql

from app.core.config import settings
from app.db.connection import get_analytics_db_connection, get_db_connection, observe_db_query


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


def _breakdown_branch_sql(column_name: str, bot_filter_sql: sql.Composable) -> sql.Composable:
    col_ident = sql.Identifier(column_name)
    return sql.SQL(
        """
        SELECT {kind}, NULL::timestamptz, label::text, NULL::text, clicks, 0, 0, uniq
        FROM (
            SELECT
                {col} AS label,
                SUM(cnt)::INT AS clicks,
                COUNT(*)::INT AS uniq
            FROM (
                SELECT {col}, visitor_hash, COUNT(*)::INT AS cnt
                FROM filtered
                WHERE {bot_cond}
                GROUP BY {col}, visitor_hash
            ) grouped
            GROUP BY {col}
            ORDER BY clicks DESC, {col} ASC
            LIMIT 10
        ) ranked
        """
    ).format(
        kind=sql.Literal(column_name),
        col=col_ident,
        bot_cond=bot_filter_sql,
    )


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
    Execute owner-scoped PostgreSQL analytics via a single MATERIALIZED scan and
    two-stage HashAggregate facets under a dedicated analytics pool, work_mem,
    and statement timeout so analytics never starve redirect connections or spill
    repeatedly to disk.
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

    where_sql = sql.SQL(" AND ").join(base_clauses)
    bot_filter_sql = sql.SQL("TRUE") if include_bots else sql.SQL("NOT is_bot")
    summary_uniq_cond = sql.SQL("TRUE") if include_bots else sql.SQL("h_cnt > 0")
    trunc_unit = "hour" if granularity == "hour" else "day"

    branches: list[sql.Composable] = [
        sql.SQL(
            """
            SELECT
                'summary' AS kind,
                NULL::timestamptz AS bucket_utc,
                ''::text AS label,
                NULL::text AS title,
                COALESCE(SUM(cnt), 0)::INT AS c1,
                COALESCE(SUM(h_cnt), 0)::INT AS c2,
                COALESCE(SUM(b_cnt), 0)::INT AS c3,
                COUNT(*) FILTER (WHERE {uniq_cond})::INT AS uniq
            FROM (
                SELECT
                    visitor_hash,
                    COUNT(*)::INT AS cnt,
                    COUNT(*) FILTER (WHERE NOT is_bot)::INT AS h_cnt,
                    COUNT(*) FILTER (WHERE is_bot)::INT AS b_cnt
                FROM filtered
                GROUP BY visitor_hash
            ) s
            """
        ).format(uniq_cond=summary_uniq_cond),
        sql.SQL(
            """
            SELECT
                'ts',
                (bucket_naive AT TIME ZONE 'UTC'),
                ''::text,
                NULL::text,
                SUM(cnt)::INT,
                0,
                0,
                COUNT(*)::INT
            FROM (
                SELECT
                    date_trunc(%s, occurred_at AT TIME ZONE 'UTC') AS bucket_naive,
                    visitor_hash,
                    COUNT(*)::INT AS cnt
                FROM filtered
                WHERE {bot_cond}
                GROUP BY 1, visitor_hash
            ) t
            GROUP BY bucket_naive
            """
        ).format(bot_cond=bot_filter_sql),
        _breakdown_branch_sql("referrer_host", bot_filter_sql),
        _breakdown_branch_sql("browser", bot_filter_sql),
        _breakdown_branch_sql("device", bot_filter_sql),
        _breakdown_branch_sql("os", bot_filter_sql),
    ]

    if url_id is None:
        branches.append(
            sql.SQL(
                """
                SELECT
                    'top',
                    NULL::timestamptz,
                    u.short_code::text,
                    u.title::text,
                    tp.clicks,
                    tp.url_id::INT,
                    0,
                    tp.uniq
                FROM (
                    SELECT
                        url_id,
                        SUM(cnt)::INT AS clicks,
                        COUNT(*)::INT AS uniq
                    FROM (
                        SELECT url_id, visitor_hash, COUNT(*)::INT AS cnt
                        FROM filtered
                        WHERE not_deleted AND {bot_cond}
                        GROUP BY url_id, visitor_hash
                    ) grouped_links
                    GROUP BY url_id
                    ORDER BY clicks DESC, url_id DESC
                    LIMIT 10
                ) tp
                JOIN urls u ON u.id = tp.url_id
                """
            ).format(bot_cond=bot_filter_sql)
        )

    union_sql = sql.SQL("\nUNION ALL\n").join(branches)
    full_query = sql.SQL(
        """
        WITH filtered AS MATERIALIZED (
            SELECT
                c.url_id,
                (u.deleted_at IS NULL) AS not_deleted,
                c.occurred_at,
                c.visitor_hash,
                c.referrer_host,
                c.browser,
                c.device,
                c.os,
                c.is_bot
            FROM click_events c
            JOIN urls u ON u.id = c.url_id
            WHERE {where_clause}
        )
        {union_branches};
        """
    ).format(where_clause=where_sql, union_branches=union_sql)

    report_op = "report_overview" if url_id is None else "report_link"
    with observe_db_query("analytics", report_op):
        with get_analytics_db_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    sql.SQL("SET LOCAL statement_timeout = {}; SET LOCAL work_mem = {};").format(
                        sql.Literal(f"{settings.ANALYTICS_QUERY_TIMEOUT_MS}ms"),
                        sql.Literal(f"{settings.ANALYTICS_QUERY_WORK_MEM_MB}MB"),
                    )
                )
                cursor.execute(full_query, [*base_params, trunc_unit])
                rows = cursor.fetchall()
            connection.rollback()

    total_clicks = 0
    human_clicks = 0
    bot_clicks = 0
    est_unique = 0
    raw_series: list[dict] = []
    referrers: list[dict] = []
    browsers: list[dict] = []
    devices: list[dict] = []
    operating_systems: list[dict] = []
    top_links_raw: list[tuple[int, dict]] = []

    breakdown_map = {
        "referrer_host": referrers,
        "browser": browsers,
        "device": devices,
        "os": operating_systems,
    }

    for kind, bucket_utc, label, title, c1, c2, c3, uniq in rows:
        if kind == "summary":
            total_clicks = int(c1)
            human_clicks = int(c2)
            bot_clicks = int(c3)
            est_unique = int(uniq)
        elif kind == "ts":
            raw_series.append(
                {
                    "bucket": bucket_utc,
                    "clicks": int(c1),
                    "estimated_unique_visitors": int(uniq),
                }
            )
        elif kind in breakdown_map:
            breakdown_map[kind].append(
                {
                    "name": label,
                    "clicks": int(c1),
                    "estimated_unique_visitors": int(uniq),
                }
            )
        elif kind == "top":
            top_links_raw.append(
                (
                    int(c2),
                    {
                        "short_code": label,
                        "title": title,
                        "clicks": int(c1),
                        "estimated_unique_visitors": int(uniq),
                    },
                )
            )

    raw_series.sort(key=lambda item: item["bucket"])
    for lst in breakdown_map.values():
        lst.sort(key=lambda item: (-item["clicks"], item["name"]))
    top_links_raw.sort(key=lambda pair: (-pair[1]["clicks"], -pair[0]))

    return {
        "total_clicks": total_clicks,
        "human_clicks": human_clicks,
        "bot_clicks": bot_clicks,
        "estimated_unique_visitors": est_unique,
        "raw_series": raw_series,
        "referrers": referrers,
        "browsers": browsers,
        "devices": devices,
        "operating_systems": operating_systems,
        "top_links": [entry for _uid, entry in top_links_raw],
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

    with observe_db_query("analytics", "export"):
        with get_analytics_db_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    sql.SQL("SET LOCAL statement_timeout = {}; SET LOCAL work_mem = {};").format(
                        sql.Literal(f"{settings.ANALYTICS_QUERY_TIMEOUT_MS}ms"),
                        sql.Literal(f"{settings.ANALYTICS_QUERY_WORK_MEM_MB}MB"),
                    )
                )
                cursor.execute(
                    sql.SQL(
                        """
                    SELECT
                        to_char(day_naive, 'YYYY-MM-DD') AS day_utc,
                        short_code,
                        referrer_host,
                        device,
                        browser,
                        os,
                        SUM(cnt)::INT AS clicks,
                        SUM(b_cnt)::INT AS bot_clicks,
                        COUNT(*)::INT AS est_unique_visitors
                    FROM (
                        SELECT
                            date_trunc('day', c.occurred_at AT TIME ZONE 'UTC') AS day_naive,
                            u.short_code,
                            c.referrer_host,
                            c.device,
                            c.browser,
                            c.os,
                            c.visitor_hash,
                            COUNT(*)::INT AS cnt,
                            COUNT(*) FILTER (WHERE c.is_bot)::INT AS b_cnt
                        FROM click_events c
                        JOIN urls u ON u.id = c.url_id
                        WHERE {}
                        GROUP BY 1, u.short_code, c.referrer_host, c.device, c.browser, c.os, c.visitor_hash
                    ) sub
                    GROUP BY day_naive, short_code, referrer_host, device, browser, os
                    ORDER BY 1 DESC, clicks DESC, short_code ASC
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
