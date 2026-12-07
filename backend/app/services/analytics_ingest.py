from datetime import datetime, timezone
import logging
import threading
from typing import Optional
from urllib.parse import urlparse
import uuid

from fastapi import Request

from app.core.analytics_parser import (
    classify_user_agent,
    compute_visitor_hash,
    normalize_referrer_host,
)
from app.core.config import settings
from app.core.rate_limiter import extract_client_ip
from app.db.connection import analytics_redis_client

logger = logging.getLogger("url_shortener")

_metrics_lock = threading.Lock()
_dropped_events_count = 0
_enqueued_events_count = 0


def get_ingest_counters() -> dict[str, int]:
    """Return local process analytics ingestion counters for diagnostics."""
    with _metrics_lock:
        return {
            "enqueued": _enqueued_events_count,
            "dropped": _dropped_events_count,
        }


def _record_enqueue(ok: bool) -> None:
    global _enqueued_events_count, _dropped_events_count
    with _metrics_lock:
        if ok:
            _enqueued_events_count += 1
        else:
            _dropped_events_count += 1


def _is_prefetch_request(request: Request) -> bool:
    for header_name in ("Purpose", "Sec-Purpose", "X-Moz"):
        val = (request.headers.get(header_name) or "").lower()
        if "prefetch" in val or "preview" in val:
            return True
    return False


def enqueue_click_event(request: Request, url_id: Optional[int]) -> bool:
    """
    Create and push a bounded, privacy-preserving click event to the analytics
    Redis Stream AFTER a valid 302 redirect decision. Never raises or blocks redirects.
    """
    if not settings.ANALYTICS_ENABLED or url_id is None:
        return False

    try:
        occurred_at = datetime.now(timezone.utc)
        client_ip = extract_client_ip(request)
        visitor_hash = compute_visitor_hash(
            client_ip,
            settings.ANALYTICS_HMAC_SECRET,
            occurred_at,
        )
        self_host = urlparse(settings.SHORT_BASE_URL).hostname
        referrer_host = normalize_referrer_host(
            request.headers.get("Referer"),
            self_host=self_host,
        )
        parsed = classify_user_agent(
            request.headers.get("User-Agent"),
            is_prefetch=_is_prefetch_request(request),
        )
        event_fields = {
            "event_id": str(uuid.uuid4()),
            "url_id": str(url_id),
            "occurred_at": occurred_at.isoformat(),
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
        return True
    except Exception as exc:
        _record_enqueue(False)
        logger.warning(
            "Analytics click ingestion dropped event for url_id=%s: %s",
            url_id,
            type(exc).__name__,
        )
        return False
