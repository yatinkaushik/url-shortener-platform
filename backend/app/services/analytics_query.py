from contextlib import contextmanager
import csv
from datetime import datetime, timedelta, timezone
import io
import json
import re
import threading
from typing import Optional, Tuple

from fastapi import HTTPException
import psycopg
from psycopg_pool import PoolTimeout

from app.core.config import settings
from app.core.exceptions import ShortLinkNotFoundError
from app.core.metrics import ANALYTICS_ADMISSION_TOTAL, ANALYTICS_API_REQUESTS_TOTAL
from app.db import analytics_repository
from app.schemas.analytics import (
    AnalyticsOverviewResponse,
    BreakdownItemResponse,
    LinkAnalyticsResponse,
    TimeSeriesPointResponse,
    TopLinkAnalyticsResponse,
)

_DATE_ONLY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_UNIQUE_METHOD = "daily_rotated_hmac_upper_bound"

_adm_lock = threading.Lock()
_adm_limit = max(1, settings.ANALYTICS_MAX_CONCURRENT_QUERIES)
_adm_active = 0
_adm_sem = threading.BoundedSemaphore(_adm_limit)


@contextmanager
def _admitted_analytics_query(endpoint: str):
    """
    Bound concurrent heavy analytical PostgreSQL queries per worker process so concurrent
    reporting traffic queues briefly and sheds excess load gracefully with HTTP 503
    instead of triggering PostgreSQL statement timeouts (Phase 8 mixed-load finding).
    """
    global _adm_limit, _adm_active, _adm_sem
    with _adm_lock:
        configured = max(1, settings.ANALYTICS_MAX_CONCURRENT_QUERIES)
        if _adm_active == 0 and _adm_limit != configured:
            _adm_limit = configured
            _adm_sem = threading.BoundedSemaphore(_adm_limit)
        sem = _adm_sem

    timeout = max(0.05, settings.ANALYTICS_ADMISSION_TIMEOUT_SECONDS)
    if not sem.acquire(timeout=timeout):
        ANALYTICS_ADMISSION_TOTAL.labels(outcome="busy_rejected").inc()
        ANALYTICS_API_REQUESTS_TOTAL.labels(endpoint=endpoint, outcome="busy").inc()
        raise HTTPException(
            status_code=503,
            detail="Analytics service is temporarily busy. Please try again shortly.",
            headers={"Retry-After": "2"},
        )

    with _adm_lock:
        _adm_active += 1
    ANALYTICS_ADMISSION_TOTAL.labels(outcome="admitted").inc()
    try:
        yield
    except (psycopg.errors.QueryCanceled, PoolTimeout):
        ANALYTICS_API_REQUESTS_TOTAL.labels(endpoint=endpoint, outcome="timeout").inc()
        raise
    except psycopg.Error:
        ANALYTICS_API_REQUESTS_TOTAL.labels(endpoint=endpoint, outcome="error").inc()
        raise
    finally:
        with _adm_lock:
            _adm_active = max(0, _adm_active - 1)
        sem.release()


def _parse_bound_timestamp(raw: str, *, is_end: bool) -> datetime:
    cleaned = raw.strip()
    if _DATE_ONLY_RE.fullmatch(cleaned):
        base = datetime.strptime(cleaned, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        if is_end:
            return base + timedelta(days=1) - timedelta(microseconds=1)
        return base
    try:
        dt = datetime.fromisoformat(cleaned)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"Invalid timestamp or date format: '{cleaned}'.") from exc
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def resolve_date_range(
    start_date: Optional[str],
    end_date: Optional[str],
    granularity: str,
) -> Tuple[datetime, datetime, str]:
    """Validate and resolve bounded UTC start/end timestamps and bucket granularity."""
    now_utc = datetime.now(timezone.utc)

    if end_date:
        end_utc = _parse_bound_timestamp(end_date, is_end=True)
    else:
        end_utc = now_utc

    if start_date:
        start_utc = _parse_bound_timestamp(start_date, is_end=False)
    else:
        base_start = (end_utc - timedelta(days=6)).replace(hour=0, minute=0, second=0, microsecond=0)
        start_utc = base_start

    if end_utc < start_utc:
        raise HTTPException(status_code=422, detail="end_date must be greater than or equal to start_date.")

    span_seconds = (end_utc - start_utc).total_seconds()
    max_seconds = settings.MAX_ANALYTICS_RANGE_DAYS * 86400 + 86399
    if span_seconds > max_seconds:
        raise HTTPException(
            status_code=422,
            detail=f"Date range cannot exceed {settings.MAX_ANALYTICS_RANGE_DAYS} days.",
        )

    if granularity == "auto":
        effective_gran = "hour" if span_seconds <= 48 * 3600 else "day"
    else:
        if granularity == "hour" and span_seconds > 7 * 86400:
            raise HTTPException(
                status_code=422,
                detail="Hourly granularity is limited to date ranges of at most 7 days.",
            )
        effective_gran = granularity

    return start_utc, end_utc, effective_gran


def _floor_bucket(dt: datetime, granularity: str) -> datetime:
    utc = dt.astimezone(timezone.utc)
    if granularity == "hour":
        return utc.replace(minute=0, second=0, microsecond=0)
    return utc.replace(hour=0, minute=0, second=0, microsecond=0)


def _zero_fill_series(
    raw_series: list[dict],
    *,
    start_utc: datetime,
    end_utc: datetime,
    granularity: str,
) -> list[TimeSeriesPointResponse]:
    lookup: dict[datetime, tuple[int, int]] = {}
    for row in raw_series:
        b = _floor_bucket(row["bucket"], granularity)
        lookup[b] = (row["clicks"], row["estimated_unique_visitors"])

    step = timedelta(hours=1) if granularity == "hour" else timedelta(days=1)
    cursor = _floor_bucket(start_utc, granularity)
    end_bucket = _floor_bucket(end_utc, granularity)

    points: list[TimeSeriesPointResponse] = []
    while cursor <= end_bucket and len(points) < 366:
        clicks, uniq = lookup.get(cursor, (0, 0))
        points.append(
            TimeSeriesPointResponse(
                bucket_utc=cursor,
                clicks=clicks,
                estimated_unique_visitors=uniq,
            )
        )
        cursor += step
    return points


def _compute_daily_avg_and_peak(
    *,
    filtered_clicks: int,
    start_utc: datetime,
    end_utc: datetime,
    series: list[TimeSeriesPointResponse],
) -> Tuple[float, Optional[TimeSeriesPointResponse]]:
    days = max(1.0, ((end_utc - start_utc).total_seconds() + 1) / 86400.0)
    daily_avg = round(filtered_clicks / days, 2)
    non_zero = [p for p in series if p.clicks > 0]
    peak = max(non_zero, key=lambda p: p.clicks) if non_zero else None
    return daily_avg, peak


def get_overview_analytics(
    *,
    owner_id: int,
    start_date: Optional[str],
    end_date: Optional[str],
    granularity: str,
    include_bots: bool,
) -> AnalyticsOverviewResponse:
    start_utc, end_utc, eff_gran = resolve_date_range(start_date, end_date, granularity)
    with _admitted_analytics_query("overview"):
        agg = analytics_repository.query_analytics_report(
            owner_id=owner_id,
            start_utc=start_utc,
            end_utc=end_utc,
            granularity=eff_gran,
            include_bots=include_bots,
            url_id=None,
        )
    series = _zero_fill_series(
        agg["raw_series"],
        start_utc=start_utc,
        end_utc=end_utc,
        granularity=eff_gran,
    )
    filtered_clicks = agg["total_clicks"] if include_bots else agg["human_clicks"]
    daily_avg, peak = _compute_daily_avg_and_peak(
        filtered_clicks=filtered_clicks,
        start_utc=start_utc,
        end_utc=end_utc,
        series=series,
    )
    ANALYTICS_API_REQUESTS_TOTAL.labels(endpoint="overview", outcome="ok").inc()
    return AnalyticsOverviewResponse(
        start_date=start_utc,
        end_date=end_utc,
        granularity=eff_gran,
        include_bots=include_bots,
        retention_days=settings.ANALYTICS_RETENTION_DAYS,
        total_clicks=agg["total_clicks"],
        human_clicks=agg["human_clicks"],
        bot_clicks=agg["bot_clicks"],
        estimated_unique_visitors=agg["estimated_unique_visitors"],
        unique_visitors_method=_UNIQUE_METHOD,
        daily_average_clicks=daily_avg,
        peak_bucket=peak,
        timeseries=series,
        referrers=[BreakdownItemResponse(**r) for r in agg["referrers"]],
        browsers=[BreakdownItemResponse(**r) for r in agg["browsers"]],
        devices=[BreakdownItemResponse(**r) for r in agg["devices"]],
        operating_systems=[BreakdownItemResponse(**r) for r in agg["operating_systems"]],
        top_links=[TopLinkAnalyticsResponse(**r) for r in agg["top_links"]],
        deleted_links_included=True,
    )


def get_link_analytics(
    *,
    owner_id: int,
    short_code: str,
    start_date: Optional[str],
    end_date: Optional[str],
    granularity: str,
    include_bots: bool,
) -> LinkAnalyticsResponse:
    link = analytics_repository.get_owned_link_for_analytics(short_code, owner_id)
    if not link:
        ANALYTICS_API_REQUESTS_TOTAL.labels(endpoint="link", outcome="not_found").inc()
        raise ShortLinkNotFoundError("Short link not found")

    start_utc, end_utc, eff_gran = resolve_date_range(start_date, end_date, granularity)
    with _admitted_analytics_query("link"):
        agg = analytics_repository.query_analytics_report(
            owner_id=owner_id,
            start_utc=start_utc,
            end_utc=end_utc,
            granularity=eff_gran,
            include_bots=include_bots,
            url_id=link["id"],
        )
    series = _zero_fill_series(
        agg["raw_series"],
        start_utc=start_utc,
        end_utc=end_utc,
        granularity=eff_gran,
    )
    filtered_clicks = agg["total_clicks"] if include_bots else agg["human_clicks"]
    daily_avg, peak = _compute_daily_avg_and_peak(
        filtered_clicks=filtered_clicks,
        start_utc=start_utc,
        end_utc=end_utc,
        series=series,
    )

    now_utc = datetime.now(timezone.utc)
    if link["deactivated_at"] is not None:
        link_status = "deactivated"
    elif link["expires_at"] is not None and now_utc >= link["expires_at"]:
        link_status = "expired"
    else:
        link_status = "active"

    ANALYTICS_API_REQUESTS_TOTAL.labels(endpoint="link", outcome="ok").inc()
    return LinkAnalyticsResponse(
        short_code=link["short_code"],
        short_url=f"{settings.SHORT_BASE_URL}/{link['short_code']}",
        title=link["title"],
        status=link_status,
        start_date=start_utc,
        end_date=end_utc,
        granularity=eff_gran,
        include_bots=include_bots,
        retention_days=settings.ANALYTICS_RETENTION_DAYS,
        total_clicks=agg["total_clicks"],
        human_clicks=agg["human_clicks"],
        bot_clicks=agg["bot_clicks"],
        estimated_unique_visitors=agg["estimated_unique_visitors"],
        unique_visitors_method=_UNIQUE_METHOD,
        daily_average_clicks=daily_avg,
        peak_bucket=peak,
        timeseries=series,
        referrers=[BreakdownItemResponse(**r) for r in agg["referrers"]],
        browsers=[BreakdownItemResponse(**r) for r in agg["browsers"]],
        devices=[BreakdownItemResponse(**r) for r in agg["devices"]],
        operating_systems=[BreakdownItemResponse(**r) for r in agg["operating_systems"]],
    )


def _neutralize_csv_cell(value: object) -> str:
    text = str(value if value is not None else "")
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return f"'{text}"
    return text


def generate_analytics_export(
    *,
    owner_id: int,
    export_format: str,
    short_code: Optional[str],
    start_date: Optional[str],
    end_date: Optional[str],
    include_bots: bool,
) -> Tuple[str, str, str]:
    """
    Build an aggregated CSV or JSON export strictly for owner_id without exposing
    raw IPs, visitor_hash, session tokens, or raw User-Agent strings.
    Returns (content, media_type, filename).
    """
    endpoint_label = "export_json" if export_format == "json" else "export_csv"
    url_id: Optional[int] = None
    scope_label = "overview"
    if short_code:
        link = analytics_repository.get_owned_link_for_analytics(short_code, owner_id)
        if not link:
            ANALYTICS_API_REQUESTS_TOTAL.labels(endpoint=endpoint_label, outcome="not_found").inc()
            raise ShortLinkNotFoundError("Short link not found")
        url_id = link["id"]
        scope_label = re.sub(r"[^0-9a-zA-Z_-]", "", short_code) or "link"

    start_utc, end_utc, _ = resolve_date_range(start_date, end_date, "day")
    with _admitted_analytics_query(endpoint_label):
        rows = analytics_repository.query_analytics_export_rows(
            owner_id=owner_id,
            start_utc=start_utc,
            end_utc=end_utc,
            include_bots=include_bots,
            url_id=url_id,
            limit=5000,
        )

    ANALYTICS_API_REQUESTS_TOTAL.labels(endpoint=endpoint_label, outcome="ok").inc()
    if export_format == "json":
        payload = {
            "scope": scope_label,
            "start_date_utc": start_utc.isoformat(),
            "end_date_utc": end_utc.isoformat(),
            "include_bots": include_bots,
            "unique_visitors_method": _UNIQUE_METHOD,
            "rows": rows,
        }
        return (
            json.dumps(payload, indent=2),
            "application/json; charset=utf-8",
            f"analytics-{scope_label}.json",
        )

    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n", quoting=csv.QUOTE_ALL)
    writer.writerow(
        [
            "date_utc",
            "short_code",
            "referrer_host",
            "device",
            "browser",
            "os",
            "clicks",
            "bot_clicks",
            "estimated_unique_visitors",
        ]
    )
    for r in rows:
        writer.writerow(
            [
                _neutralize_csv_cell(r["date_utc"]),
                _neutralize_csv_cell(r["short_code"]),
                _neutralize_csv_cell(r["referrer_host"]),
                _neutralize_csv_cell(r["device"]),
                _neutralize_csv_cell(r["browser"]),
                _neutralize_csv_cell(r["os"]),
                r["clicks"],
                r["bot_clicks"],
                r["estimated_unique_visitors"],
            ]
        )
    return buf.getvalue(), "text/csv; charset=utf-8", f"analytics-{scope_label}.csv"
