import re
from fastapi import APIRouter, Depends
from fastapi.responses import RedirectResponse

from app.core.config import settings
from app.core.exceptions import ShortLinkNotFoundError
from app.core.rate_limiter import rate_limit
from app.services import shortener as shortener_service

router = APIRouter(tags=["redirect"])

SHORT_CODE_PATTERN = re.compile(rf"^[0-9a-zA-Z]{{{settings.SHORT_CODE_LENGTH}}}$")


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
def redirect_to_url(short_code: str):
    """Resolve a 7-character Base62 short code and redirect (302 Found)."""
    if not SHORT_CODE_PATTERN.fullmatch(short_code):
        raise ShortLinkNotFoundError()

    original_url, cache_hit = shortener_service.resolve_short_url(short_code)
    return RedirectResponse(
        url=original_url,
        status_code=302,
        headers={"X-Cache": "HIT" if cache_hit else "MISS"},
    )
