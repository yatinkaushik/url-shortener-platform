from datetime import datetime
from typing import Dict, Optional
from pydantic import AnyHttpUrl, BaseModel, Field, field_validator

from app.core.config import settings


class ShortenRequest(BaseModel):
    """Payload to create a shortened HTTP/HTTPS URL."""

    url: AnyHttpUrl
    expires_in_minutes: Optional[int] = Field(
        default=None,
        ge=1,
        le=settings.MAX_EXPIRATION_MINUTES,
        description="Optional duration in minutes (max 525600 / 1 year) after which the short URL expires.",
    )

    @field_validator("url")
    @classmethod
    def validate_http_url(cls, value: AnyHttpUrl) -> AnyHttpUrl:
        if value.scheme not in {"http", "https"}:
            raise ValueError("Only HTTP and HTTPS URLs are supported.")
        return value


class ShortenResponse(BaseModel):
    """Response returned when a short URL is created."""

    short_code: str
    short_url: str
    original_url: str
    created_at: datetime
    expires_at: Optional[datetime] = None


class HealthResponse(BaseModel):
    """Health and readiness status payload."""

    status: str
    services: Dict[str, str]
