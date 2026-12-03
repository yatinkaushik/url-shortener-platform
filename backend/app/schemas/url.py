from datetime import datetime
from typing import Optional
from pydantic import AnyHttpUrl, BaseModel, Field, field_validator

MAX_EXPIRATION_MINUTES = 525_600  # 1 year (365 days)


class ShortenRequest(BaseModel):
    url: AnyHttpUrl
    expires_in_minutes: Optional[int] = Field(
        default=None,
        ge=1,
        le=MAX_EXPIRATION_MINUTES,
        description="Optional duration in minutes (max 525600 / 1 year) after which the short URL expires.",
    )

    @field_validator("url")
    @classmethod
    def validate_http_url(cls, value: AnyHttpUrl):
        if value.scheme not in {"http", "https"}:
            raise ValueError("Only HTTP and HTTPS URLs are supported.")
        return value


class ShortenResponse(BaseModel):
    short_code: str
    short_url: str
    original_url: str
    created_at: datetime
    expires_at: Optional[datetime] = None
