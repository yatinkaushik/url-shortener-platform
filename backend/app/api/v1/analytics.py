from typing import Literal, Optional

from fastapi import APIRouter, Depends, Query, Response

from app.core.config import settings
from app.core.dependencies import get_required_auth, set_no_store_headers
from app.core.rate_limiter import rate_limit
from app.schemas.analytics import AnalyticsOverviewResponse, LinkAnalyticsResponse
from app.services import analytics_query
from app.services.auth import AuthenticatedSession

router = APIRouter(prefix="/api/v1/analytics", tags=["analytics"])


@router.get(
    "/overview",
    response_model=AnalyticsOverviewResponse,
    dependencies=[
        Depends(
            rate_limit(
                scope="analytics",
                limit=settings.RATE_LIMIT_ANALYTICS_LIMIT,
                window_seconds=settings.RATE_LIMIT_ANALYTICS_WINDOW_SECONDS,
                fail_closed=True,
            )
        )
    ],
)
def analytics_overview(
    response: Response,
    start_date: Optional[str] = Query(default=None, max_length=40),
    end_date: Optional[str] = Query(default=None, max_length=40),
    granularity: Literal["auto", "hour", "day"] = Query(default="auto"),
    include_bots: bool = Query(default=True),
    auth: AuthenticatedSession = Depends(get_required_auth),
):
    """Return account-wide aggregated analytics strictly scoped to the authenticated user."""
    set_no_store_headers(response)
    return analytics_query.get_overview_analytics(
        owner_id=auth.user_id,
        start_date=start_date,
        end_date=end_date,
        granularity=granularity,
        include_bots=include_bots,
    )


@router.get(
    "/links/{short_code}",
    response_model=LinkAnalyticsResponse,
    dependencies=[
        Depends(
            rate_limit(
                scope="analytics",
                limit=settings.RATE_LIMIT_ANALYTICS_LIMIT,
                window_seconds=settings.RATE_LIMIT_ANALYTICS_WINDOW_SECONDS,
                fail_closed=True,
            )
        )
    ],
)
def analytics_for_link(
    short_code: str,
    response: Response,
    start_date: Optional[str] = Query(default=None, max_length=40),
    end_date: Optional[str] = Query(default=None, max_length=40),
    granularity: Literal["auto", "hour", "day"] = Query(default="auto"),
    include_bots: bool = Query(default=True),
    auth: AuthenticatedSession = Depends(get_required_auth),
):
    """Return per-link aggregated analytics strictly for an owned non-deleted short link."""
    set_no_store_headers(response)
    return analytics_query.get_link_analytics(
        owner_id=auth.user_id,
        short_code=short_code,
        start_date=start_date,
        end_date=end_date,
        granularity=granularity,
        include_bots=include_bots,
    )


@router.get(
    "/export",
    dependencies=[
        Depends(
            rate_limit(
                scope="analytics",
                limit=settings.RATE_LIMIT_ANALYTICS_LIMIT,
                window_seconds=settings.RATE_LIMIT_ANALYTICS_WINDOW_SECONDS,
                fail_closed=True,
            )
        )
    ],
)
def export_analytics(
    format: Literal["csv", "json"] = Query(default="csv"),
    short_code: Optional[str] = Query(default=None, max_length=32),
    start_date: Optional[str] = Query(default=None, max_length=40),
    end_date: Optional[str] = Query(default=None, max_length=40),
    include_bots: bool = Query(default=True),
    auth: AuthenticatedSession = Depends(get_required_auth),
):
    """Export aggregated analytics rows in CSV or JSON strictly for the authenticated owner."""
    content, media_type, filename = analytics_query.generate_analytics_export(
        owner_id=auth.user_id,
        export_format=format,
        short_code=short_code,
        start_date=start_date,
        end_date=end_date,
        include_bots=include_bots,
    )
    resp = Response(
        content=content,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
        },
    )
    set_no_store_headers(resp)
    return resp
