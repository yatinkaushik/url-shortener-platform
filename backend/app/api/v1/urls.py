from fastapi import APIRouter, Depends

from app.core.rate_limiter import rate_limit
from app.schemas.url import ShortenRequest, ShortenResponse
from app.services import shortener as shortener_service

router = APIRouter(prefix="/api/v1", tags=["urls"])


@router.post(
    "/shorten",
    response_model=ShortenResponse,
    status_code=201,
    dependencies=[Depends(rate_limit(limit=10, window_seconds=60))],
)
def shorten_url(payload: ShortenRequest):
    """Shorten an HTTP/HTTPS URL into a 7-character Base62 code."""
    return shortener_service.create_short_url(
        original_url=str(payload.url),
        expires_in_minutes=payload.expires_in_minutes,
    )
