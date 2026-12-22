from dataclasses import dataclass
from datetime import datetime, timezone
import logging
import threading
from typing import Optional
import uuid

from fastapi import BackgroundTasks, Request

from app.core.analytics_parser import (
    classify_user_agent,
    compute_visitor_hash,
    normalize_referrer_host,
)
from app.core.config import settings
from app.core.metrics import ANALYTICS_INGEST_EVENTS_TOTAL, ANALYTICS_INGEST_PENDING_TASKS
from app.core.rate_limiter import extract_client_ip
from app.db.connection import analytics_redis_client

logger = logging.getLogger("url_shortener")

MAX_PENDING_INGEST_TASKS = 2000

_metrics_lock = threading.Lock()
_dropped_events_count = 0
_enqueued_events_count = 0
_pending_tasks_count = 0
_ingest_wakeup_event = threading.Event()


def notify_analytics_consumer() -> None:
    """Wake up an embedded analytics consumer without idle polling."""
    _ingest_wakeup_event.set()


def clear_analytics_wakeup() -> None:
    """Clear any pending wakeup flag before draining the analytics stream."""
    _ingest_wakeup_event.clear()


def wait_for_analytics_event(timeout_seconds: float) -> bool:
    """Wait until a click event arrives (or stop signal fires) up to timeout_seconds."""
    return _ingest_wakeup_event.wait(timeout=max(0.05, timeout_seconds))


def get_ingest_counters() -> dict[str, int]:
    """Return local process analytics ingestion counters for diagnostics."""
    with _metrics_lock:
        return {
            "enqueued": _enqueued_events_count,
            "dropped": _dropped_events_count,
            "pending": _pending_tasks_count,
        }


def _record_enqueue(ok: bool) -> None:
    global _enqueued_events_count, _dropped_events_count
    with _metrics_lock:
        if ok:
            _enqueued_events_count += 1
        else:
            _dropped_events_count += 1


def _try_reserve_pending_slot() -> bool:
    global _pending_tasks_count
    with _metrics_lock:
        if _pending_tasks_count >= MAX_PENDING_INGEST_TASKS:
            return False
        _pending_tasks_count += 1
        ANALYTICS_INGEST_PENDING_TASKS.set(_pending_tasks_count)
        return True


def _release_pending_slot() -> None:
    global _pending_tasks_count
    with _metrics_lock:
        _pending_tasks_count = max(0, _pending_tasks_count - 1)
        ANALYTICS_INGEST_PENDING_TASKS.set(_pending_tasks_count)


def _is_prefetch_request(request: Request) -> bool:
    for header_name in ("Purpose", "Sec-Purpose", "X-Moz"):
        val = (request.headers.get(header_name) or "").lower()
        if "prefetch" in val or "preview" in val:
            return True
    return False


@dataclass(frozen=True)
class ClickEventSnapshot:
    url_id: int
    occurred_at: datetime
    client_ip: str
    raw_referer: Optional[str]
    raw_user_agent: Optional[str]
    is_prefetch: bool


def capture_click_snapshot(request: Request, url_id: Optional[int]) -> Optional[ClickEventSnapshot]:
    """Capture minimal header/IP metadata synchronously before returning the HTTP 302."""
    if not settings.ANALYTICS_ENABLED:
        ANALYTICS_INGEST_EVENTS_TOTAL.labels(outcome="disabled").inc()
        return None
    if url_id is None:
        return None
    ANALYTICS_INGEST_EVENTS_TOTAL.labels(outcome="eligible").inc()
    return ClickEventSnapshot(
        url_id=url_id,
        occurred_at=datetime.now(timezone.utc),
        client_ip=extract_client_ip(request),
        raw_referer=request.headers.get("Referer"),
        raw_user_agent=request.headers.get("User-Agent"),
        is_prefetch=_is_prefetch_request(request),
    )


def submit_click_snapshot(snapshot: ClickEventSnapshot) -> bool:
    """Parse coarse telemetry, hash visitor IP with daily HMAC, and enqueue to Redis Stream."""
    if not settings.ANALYTICS_ENABLED:
        ANALYTICS_INGEST_EVENTS_TOTAL.labels(outcome="disabled").inc()
        return False

    try:
        visitor_hash = compute_visitor_hash(
            snapshot.client_ip,
            settings.ANALYTICS_HMAC_SECRET,
            snapshot.occurred_at,
        )
        referrer_host = normalize_referrer_host(
            snapshot.raw_referer,
            self_host=settings.short_base_host,
        )
        parsed = classify_user_agent(
            snapshot.raw_user_agent,
            is_prefetch=snapshot.is_prefetch,
        )
        event_fields = {
            "event_id": str(uuid.uuid4()),
            "url_id": str(snapshot.url_id),
            "occurred_at": snapshot.occurred_at.isoformat(),
            "visitor_hash": visitor_hash,
            "referrer_host": referrer_host,
            "browser": parsed.browser,
            "os": parsed.os,
            "device": parsed.device,
            "is_bot": "1" if parsed.is_bot else "0",
        }
        analytics_redis_client.xadd(
            settings.ANALYTICS_STREAM_NAME,
            event_fields,
            maxlen=settings.ANALYTICS_STREAM_MAXLEN,
            approximate=True,
        )
        _record_enqueue(True)
        ANALYTICS_INGEST_EVENTS_TOTAL.labels(outcome="queued").inc()
        notify_analytics_consumer()
        return True
    except Exception as exc:
        try:
            from app.api.health import invalidate_redis_health_cache
            invalidate_redis_health_cache()
        except Exception:
            pass
        _record_enqueue(False)
        ANALYTICS_INGEST_EVENTS_TOTAL.labels(outcome="dropped").inc()
        logger.warning(
            "Analytics click ingestion dropped event for url_id=%s: %s",
            snapshot.url_id,
            type(exc).__name__,
        )
        return False


def _run_background_ingest(snapshot: ClickEventSnapshot) -> None:
    try:
        submit_click_snapshot(snapshot)
    finally:
        _release_pending_slot()


def schedule_click_snapshot(background_tasks: BackgroundTasks, snapshot: ClickEventSnapshot) -> bool:
    """
    Queue asynchronous click ingestion inside Starlette BackgroundTasks with a
    bounded in-process pending cap so sustained traffic spikes cannot exhaust RAM.
    """
    if not _try_reserve_pending_slot():
        _record_enqueue(False)
        ANALYTICS_INGEST_EVENTS_TOTAL.labels(outcome="saturated_dropped").inc()
        logger.warning("Analytics in-process background queue saturated; dropped click telemetry.")
        return False
    background_tasks.add_task(_run_background_ingest, snapshot)
    return True


def enqueue_click_event(request: Request, url_id: Optional[int]) -> bool:
    """
    Create and push a bounded, privacy-preserving click event to the analytics
    Redis Stream AFTER a valid 302 redirect decision. Never raises or blocks redirects.
    """
    snapshot = capture_click_snapshot(request, url_id)
    if snapshot is None:
        return False
    return submit_click_snapshot(snapshot)
