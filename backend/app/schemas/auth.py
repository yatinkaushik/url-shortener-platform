from datetime import datetime
from typing import Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.config import settings
from app.core.security import validate_email_address, validate_password_policy


class RegisterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str
    password: str
    invite_code: Optional[str] = Field(default=None, max_length=128)

    @field_validator("email", mode="before")
    @classmethod
    def check_email(cls, value: object) -> str:
        return validate_email_address(value)

    @field_validator("password", mode="before")
    @classmethod
    def check_password(cls, value: object) -> str:
        return validate_password_policy(value)


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str
    password: str = Field(min_length=1, max_length=settings.PASSWORD_MAX_LENGTH)

    @field_validator("email", mode="before")
    @classmethod
    def check_email(cls, value: object) -> str:
        return validate_email_address(value)


class ChangePasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: str = Field(min_length=1, max_length=settings.PASSWORD_MAX_LENGTH)
    new_password: str

    @field_validator("new_password", mode="before")
    @classmethod
    def check_new_password(cls, value: object) -> str:
        return validate_password_policy(value)


class UserResponse(BaseModel):
    email: str
    created_at: datetime


class AuthStatusResponse(BaseModel):
    authenticated: bool
    user: Optional[UserResponse] = None
    csrf_token: str
    auth_mode: Literal["local_dev", "production"] = "local_dev"
    registration_mode: Literal["open", "invite_only", "disabled"] = "open"


class CsrfResponse(BaseModel):
    csrf_token: str


class SessionItemResponse(BaseModel):
    id: UUID
    created_at: datetime
    last_seen_at: datetime
    idle_expires_at: datetime
    absolute_expires_at: datetime
    user_agent: Optional[str] = None
    is_current: bool


class SessionsListResponse(BaseModel):
    sessions: list[SessionItemResponse]


class MessageResponse(BaseModel):
    message: str
    csrf_token: Optional[str] = None
