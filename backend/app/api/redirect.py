import time

from fastapi import APIRouter, BackgroundTasks, Depends, Request
from fastapi.responses import RedirectResponse

from app.core.alias_validator import is_valid_lookup_code
from app.core.config import settings
from app.core.exceptions import ShortLinkNotFoundError
from app.core.metrics import (
    REDIRECTS_TOTAL,
    REDIRECT_DURATION_SECONDS,
    SECURITY_REJECTIONS_TOTAL,
)
from app.core.rate_limiter import rate_limit
from app.services import analytics_ingest
from app.services import shortener as shortener_service

router = APIRouter(tags=["redirect"])


@router.get(
    "/{short_code}",
    dependencies=[
        Depends(
            rate_limit(
                scope="redirect",
                limit=settings.RATE_LIMIT_REDIRECT_LIMIT,
                window_seconds=settings.RATE_LIMIT_REDIRECT_WINDOW_SECONDS,
                fail_closed=False,
            )
        )
    ],
)
def redirect_to_url(short_code: str, request: Request, background_tasks: BackgroundTasks):
    """Resolve a 7-char Base62 code or valid 3-32 char custom alias and redirect (302 Found)."""
    start = time.perf_counter()
    if not is_valid_lookup_code(short_code):
        REDIRECTS_TOTAL.labels(
            link_type="unknown", cache_outcome="bypass", outcome="invalid_format"
        ).inc()
        SECURITY_REJECTIONS_TOTAL.labels(category="invalid_short_code").inc()
        REDIRECT_DURATION_SECONDS.labels(cache_outcome="invalid_format").observe(
            max(0.0, time.perf_counter() - start)
        )
        raise ShortLinkNotFoundError()

    try:
        resolved = shortener_service.resolve_short_url_with_meta(short_code)
    except ShortLinkNotFoundError:
        REDIRECT_DURATION_SECONDS.labels(cache_outcome="not_found").observe(
            max(0.0, time.perf_counter() - start)
        )
        raise

    cache_label = "hit" if resolved.cache_hit else "miss"
    REDIRECT_DURATION_SECONDS.labels(cache_outcome=cache_label).observe(
        max(0.0, time.perf_counter() - start)
    )

    snapshot = analytics_ingest.capture_click_snapshot(request, resolved.url_id)
    if snapshot is not None:
        analytics_ingest.schedule_click_snapshot(background_tasks, snapshot)
    return RedirectResponse(
        url=resolved.original_url,
        status_code=302,
        headers={"X-Cache": "HIT" if resolved.cache_hit else "MISS"},
    )
