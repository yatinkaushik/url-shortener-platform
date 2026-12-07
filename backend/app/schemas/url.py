from datetime import datetime
from typing import Dict, Literal, Optional
from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.alias_validator import validate_custom_alias
from app.core.config import settings
from app.core.url_validator import validate_destination_url

MAX_TITLE_LENGTH = 120


def _validate_title_value(value: object) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("Title must be a string.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise ValueError("Title contains invalid control characters.")
    cleaned = value.strip()
    if not cleaned:
        return None
    if len(cleaned) > MAX_TITLE_LENGTH:
        raise ValueError(f"Title must not exceed {MAX_TITLE_LENGTH} characters.")
    return cleaned


class ShortenRequest(BaseModel):
    """Payload to create a shortened HTTP/HTTPS URL with optional expiration, alias, and title."""

    model_config = ConfigDict(extra="forbid")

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
    title: Optional[str] = Field(
        default=None,
        description="Optional link title (up to 120 characters).",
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

    @field_validator("title", mode="before")
    @classmethod
    def validate_title_input(cls, value: object) -> Optional[str]:
        return _validate_title_value(value)


class ShortenResponse(BaseModel):
    """Response returned when a short URL is created."""

    short_code: str
    short_url: str
    original_url: str
    title: Optional[str] = None
    created_at: datetime
    expires_at: Optional[datetime] = None
    is_owned: bool = False


class PatchLinkRequest(BaseModel):
    """Partial update payload for an owned link (short_code and ownership are immutable)."""

    model_config = ConfigDict(extra="forbid")

    title: Optional[str] = None
    url: Optional[AnyHttpUrl] = None
    expires_in_minutes: Optional[int] = Field(
        default=None,
        ge=1,
        le=settings.MAX_EXPIRATION_MINUTES,
    )
    clear_expiration: Optional[bool] = None
    is_active: Optional[bool] = None

    @field_validator("title", mode="before")
    @classmethod
    def validate_title_input(cls, value: object) -> Optional[str]:
        return _validate_title_value(value)

    @field_validator("url", mode="before")
    @classmethod
    def validate_raw_url(cls, value: object) -> object:
        if value is None:
            return None
        if isinstance(value, str):
            return validate_destination_url(value)
        return value

    @field_validator("url")
    @classmethod
    def validate_parsed_url(cls, value: Optional[AnyHttpUrl]) -> Optional[AnyHttpUrl]:
        if value is not None:
            validate_destination_url(str(value))
        return value

    @model_validator(mode="after")
    def validate_patch_semantics(self) -> "PatchLinkRequest":
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided for update.")
        if self.clear_expiration and self.expires_in_minutes is not None:
            raise ValueError("Cannot specify both expires_in_minutes and clear_expiration=true.")
        if "url" in self.model_fields_set and self.url is None:
            raise ValueError("Destination url cannot be null.")
        if "is_active" in self.model_fields_set and self.is_active is None:
            raise ValueError("is_active cannot be null.")
        return self


class OwnedLinkResponse(BaseModel):
    short_code: str
    short_url: str
    original_url: str
    title: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    expires_at: Optional[datetime] = None
    deactivated_at: Optional[datetime] = None
    status: Literal["active", "expired", "deactivated"]


class LinkCountsResponse(BaseModel):
    total: int
    active: int
    expired: int
    deactivated: int


class OwnedLinksListResponse(BaseModel):
    items: list[OwnedLinkResponse]
    total: int
    page: int
    page_size: int
    total_pages: int
    counts: LinkCountsResponse


class HealthResponse(BaseModel):
    """Health and readiness status payload."""

    status: str
    services: Dict[str, str]
