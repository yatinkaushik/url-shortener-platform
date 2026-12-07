from datetime import datetime
from typing import Dict, Optional
from pydantic import AnyHttpUrl, BaseModel, Field, field_validator

from app.core.alias_validator import validate_custom_alias
from app.core.config import settings
from app.core.url_validator import validate_destination_url


class ShortenRequest(BaseModel):
    """Payload to create a shortened HTTP/HTTPS URL with optional expiration and custom alias."""

    url: AnyHttpUrl
    expires_in_minutes: Optional[int] = Field(
        default=None,
        ge=1,
        le=settings.MAX_EXPIRATION_MINUTES,
        description="Optional duration in minutes (max 525600 / 1 year) after which the short URL expires.",
    )
    custom_alias: Optional[str] = Field(
        default=None,
        description="Optional custom alias (3-32 ASCII letters, numbers, '-' or '_'; case-sensitive).",
    )

    @field_validator("url", mode="before")
    @classmethod
    def validate_raw_url(cls, value: object) -> object:
        if isinstance(value, str):
            return validate_destination_url(value)
        return value

    @field_validator("url")
    @classmethod
    def validate_parsed_url(cls, value: AnyHttpUrl) -> AnyHttpUrl:
        validate_destination_url(str(value))
        return value

    @field_validator("custom_alias", mode="before")
    @classmethod
    def validate_alias_input(cls, value: object) -> Optional[str]:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("Custom alias must be a string.")
        return validate_custom_alias(value)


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
