from typing import Optional

from fastapi import APIRouter, Depends

from app.core.config import settings
from app.core.dependencies import require_csrf_if_authenticated
from app.core.rate_limiter import rate_limit
from app.schemas.url import ShortenRequest, ShortenResponse
from app.services.auth import AuthenticatedSession
from app.services import shortener as shortener_service

router = APIRouter(prefix="/api/v1", tags=["urls"])


@router.post(
    "/shorten",
    response_model=ShortenResponse,
    status_code=201,
    dependencies=[
        Depends(
            rate_limit(
                scope="shorten",
                limit=settings.RATE_LIMIT_SHORTEN_LIMIT,
                window_seconds=settings.RATE_LIMIT_SHORTEN_WINDOW_SECONDS,
                fail_closed=True,
            )
        )
    ],
)
def shorten_url(
    payload: ShortenRequest,
    auth: Optional[AuthenticatedSession] = Depends(require_csrf_if_authenticated),
):
    """Shorten an HTTP/HTTPS URL into a random Base62 code or validated custom alias."""
    return shortener_service.create_short_url(
        original_url=str(payload.url),
        expires_in_minutes=payload.expires_in_minutes,
        custom_alias=payload.custom_alias,
        owner_id=auth.user_id if auth is not None else None,
        title=payload.title,
    )
