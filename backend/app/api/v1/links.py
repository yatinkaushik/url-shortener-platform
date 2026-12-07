from typing import Literal, Optional

from fastapi import APIRouter, Depends, Query, Response

from app.core.config import settings
from app.core.dependencies import (
    get_required_auth,
    require_authenticated_csrf,
    set_no_store_headers,
)
from app.core.rate_limiter import rate_limit
from app.schemas.auth import MessageResponse
from app.schemas.url import (
    OwnedLinkResponse,
    OwnedLinksListResponse,
    PatchLinkRequest,
)
from app.services.auth import AuthenticatedSession
from app.services import shortener as shortener_service

router = APIRouter(prefix="/api/v1/links", tags=["links"])


@router.get(
    "",
    response_model=OwnedLinksListResponse,
    dependencies=[
        Depends(
            rate_limit(
                scope="links_manage",
                limit=settings.RATE_LIMIT_LINKS_MANAGE_LIMIT,
                window_seconds=settings.RATE_LIMIT_LINKS_MANAGE_WINDOW_SECONDS,
                fail_closed=True,
            )
        )
    ],
)
def list_owned_links(
    response: Response,
    page: int = Query(default=1, ge=1, le=1000),
    page_size: int = Query(default=10, ge=1, le=50),
    search: Optional[str] = Query(default=None, max_length=100),
    status: Literal["all", "active", "expired", "deactivated"] = Query(default="all"),
    sort_by: Literal["created_at", "updated_at"] = Query(default="created_at"),
    sort_order: Literal["asc", "desc"] = Query(default="desc"),
    auth: AuthenticatedSession = Depends(get_required_auth),
):
    """List paginated, filtered, and sorted links owned exclusively by the authenticated user."""
    set_no_store_headers(response)
    return shortener_service.list_user_links(
        owner_id=auth.user_id,
        page=page,
        page_size=page_size,
        search=search,
        status_filter=status,
        sort_by=sort_by,
        sort_order=sort_order,
    )


@router.get(
    "/{short_code}",
    response_model=OwnedLinkResponse,
    dependencies=[
        Depends(
            rate_limit(
                scope="links_manage",
                limit=settings.RATE_LIMIT_LINKS_MANAGE_LIMIT,
                window_seconds=settings.RATE_LIMIT_LINKS_MANAGE_WINDOW_SECONDS,
                fail_closed=True,
            )
        )
    ],
)
def get_owned_link(
    short_code: str,
    response: Response,
    auth: AuthenticatedSession = Depends(get_required_auth),
):
    """Retrieve details for a single link owned by the authenticated user."""
    set_no_store_headers(response)
    return shortener_service.get_user_link(short_code=short_code, owner_id=auth.user_id)


@router.patch(
    "/{short_code}",
    response_model=OwnedLinkResponse,
    dependencies=[
        Depends(
            rate_limit(
                scope="links_manage",
                limit=settings.RATE_LIMIT_LINKS_MANAGE_LIMIT,
                window_seconds=settings.RATE_LIMIT_LINKS_MANAGE_WINDOW_SECONDS,
                fail_closed=True,
            )
        )
    ],
)
def patch_owned_link(
    short_code: str,
    payload: PatchLinkRequest,
    response: Response,
    auth: AuthenticatedSession = Depends(require_authenticated_csrf),
):
    """Edit title, destination URL, expiration, or active status for an owned link."""
    set_no_store_headers(response)
    return shortener_service.patch_user_link(
        short_code=short_code,
        owner_id=auth.user_id,
        payload=payload,
    )


@router.delete(
    "/{short_code}",
    response_model=MessageResponse,
    dependencies=[
        Depends(
            rate_limit(
                scope="links_manage",
                limit=settings.RATE_LIMIT_LINKS_MANAGE_LIMIT,
                window_seconds=settings.RATE_LIMIT_LINKS_MANAGE_WINDOW_SECONDS,
                fail_closed=True,
            )
        )
    ],
)
def delete_owned_link(
    short_code: str,
    response: Response,
    auth: AuthenticatedSession = Depends(require_authenticated_csrf),
):
    """Soft-delete an owned link while preserving alias non-reuse."""
    set_no_store_headers(response)
    shortener_service.delete_user_link(short_code=short_code, owner_id=auth.user_id)
    return MessageResponse(message="Short link deleted.")
