import ipaddress
from typing import List, Literal, Optional, Union
from urllib.parse import quote, urlparse

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

IPNetwork = Union[ipaddress.IPv4Network, ipaddress.IPv6Network]


class Settings(BaseSettings):
    """Validated application configuration loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    APP_NAME: str = "URL Shortener API"
    APP_VERSION: str = "1.0.0"
    APP_ENV: Literal["development", "testing", "production"] = "development"

    DATABASE_URL: Optional[str] = Field(default=None, repr=False)
    POSTGRES_HOST: str = "postgres"
    POSTGRES_PORT: int = Field(default=5432, ge=1, le=65535)
    POSTGRES_DB: Optional[str] = None
    POSTGRES_USER: Optional[str] = None
    POSTGRES_PASSWORD: Optional[str] = Field(default=None, repr=False)

    DB_POOL_MIN_SIZE: int = Field(default=4, ge=1, le=100)
    DB_POOL_MAX_SIZE: int = Field(default=20, ge=1, le=200)
    DB_POOL_TIMEOUT_SECONDS: float = Field(default=10.0, gt=0.0, le=120.0)
    DB_CONNECT_TIMEOUT_SECONDS: int = Field(default=5, ge=1, le=60)

    REDIS_URL: str = Field(..., repr=False)
    REDIS_SOCKET_TIMEOUT_SECONDS: float = Field(default=2.0, gt=0.0, le=30.0)

    SHORT_BASE_URL: str = "http://localhost:8081"
    CORS_ORIGINS: str = (
        "http://localhost:8081,http://127.0.0.1:8081,"
        "http://localhost:5173,http://127.0.0.1:5173"
    )
    CORS_ALLOW_CREDENTIALS: bool = False
    ENABLE_API_DOCS: Optional[bool] = None

    TRUSTED_PROXY_CIDRS: str = (
        "127.0.0.1/32,::1/128,172.16.0.0/12,10.0.0.0/8,192.168.0.0/16"
    )

    RATE_LIMIT_SHORTEN_LIMIT: int = Field(default=10, ge=1, le=10_000)
    RATE_LIMIT_SHORTEN_WINDOW_SECONDS: int = Field(default=60, ge=1, le=86_400)
    RATE_LIMIT_REDIRECT_LIMIT: int = Field(default=120, ge=1, le=100_000)
    RATE_LIMIT_REDIRECT_WINDOW_SECONDS: int = Field(default=60, ge=1, le=86_400)

    DEFAULT_CACHE_TTL_SECONDS: int = Field(default=7 * 24 * 60 * 60, ge=60)
    CACHE_NEGATIVE_TTL_SECONDS: int = Field(default=30, ge=1, le=3600)
    SHORT_CODE_LENGTH: int = Field(default=7, ge=4, le=10)
    MAX_SHORT_CODE_RETRIES: int = Field(default=5, ge=1, le=20)
    MAX_EXPIRATION_MINUTES: int = Field(default=525_600, ge=1, le=5_256_000)
    MAX_DESTINATION_URL_LENGTH: int = Field(default=2048, ge=64, le=8192)
    ALLOW_LOCAL_DESTINATION_URLS: bool = False

    RUN_MIGRATIONS_ON_STARTUP: bool = False

    @field_validator("SHORT_BASE_URL")
    @classmethod
    def validate_short_base_url(cls, value: str) -> str:
        parsed = urlparse(value.strip())
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("SHORT_BASE_URL must be a valid HTTP or HTTPS URL.")
        return value.strip().rstrip("/")

    @field_validator("REDIS_URL")
    @classmethod
    def validate_redis_url(cls, value: str) -> str:
        parsed = urlparse(value.strip())
        if parsed.scheme not in {"redis", "rediss"} or not parsed.netloc:
            raise ValueError("REDIS_URL must use redis:// or rediss:// scheme with a host.")
        return value.strip()

    @field_validator("TRUSTED_PROXY_CIDRS")
    @classmethod
    def validate_trusted_proxy_cidrs(cls, value: str) -> str:
        raw_items = [item.strip() for item in value.split(",") if item.strip()]
        if not raw_items:
            raise ValueError("TRUSTED_PROXY_CIDRS must specify at least one explicit IP or CIDR.")
        for item in raw_items:
            if item in {"*", "0.0.0.0/0", "::/0"}:
                raise ValueError(
                    "Unrestricted wildcard or all-IP ranges are not allowed in TRUSTED_PROXY_CIDRS."
                )
            ipaddress.ip_network(item, strict=False)
        return ",".join(raw_items)

    @field_validator("CORS_ORIGINS")
    @classmethod
    def validate_cors_origins(cls, value: str) -> str:
        origins = [origin.strip() for origin in value.split(",") if origin.strip()]
        if "*" in origins:
            raise ValueError("Wildcard '*' is not allowed in CORS_ORIGINS.")
        return ",".join(origins)

    @model_validator(mode="after")
    def validate_cross_fields(self) -> "Settings":
        if self.DB_POOL_MIN_SIZE > self.DB_POOL_MAX_SIZE:
            raise ValueError("DB_POOL_MIN_SIZE cannot exceed DB_POOL_MAX_SIZE.")
        has_dsn = bool(self.DATABASE_URL and self.DATABASE_URL.strip())
        has_parts = bool(
            self.POSTGRES_USER and self.POSTGRES_PASSWORD is not None and self.POSTGRES_DB
        )
        if not has_dsn and not has_parts:
            raise ValueError(
                "Database configuration missing: set DATABASE_URL or POSTGRES_USER/POSTGRES_PASSWORD/POSTGRES_DB."
            )
        if has_dsn:
            parsed_db = urlparse(self.DATABASE_URL.strip())
            if parsed_db.scheme not in {"postgresql", "postgres"} or not parsed_db.hostname:
                raise ValueError("DATABASE_URL must be a valid postgresql:// URI.")
        return self

    @property
    def cors_origins_list(self) -> List[str]:
        return [origin.strip() for origin in self.CORS_ORIGINS.split(",") if origin.strip()]

    @property
    def trusted_proxy_networks(self) -> List[IPNetwork]:
        return [
            ipaddress.ip_network(item.strip(), strict=False)
            for item in self.TRUSTED_PROXY_CIDRS.split(",")
            if item.strip()
        ]

    @property
    def is_production(self) -> bool:
        return self.APP_ENV == "production"

    @property
    def docs_enabled(self) -> bool:
        if self.ENABLE_API_DOCS is not None:
            return self.ENABLE_API_DOCS
        return not self.is_production

    @property
    def database_conninfo(self) -> str:
        if self.DATABASE_URL and self.DATABASE_URL.strip():
            return self.DATABASE_URL.strip()
        encoded_user = quote(self.POSTGRES_USER or "", safe="")
        encoded_pw = quote(self.POSTGRES_PASSWORD or "", safe="")
        encoded_db = quote(self.POSTGRES_DB or "", safe="")
        return (
            f"postgresql://{encoded_user}:{encoded_pw}"
            f"@{self.POSTGRES_HOST}:{self.POSTGRES_PORT}/{encoded_db}"
        )


def get_settings() -> Settings:
    """Construct and validate settings from environment."""
    return Settings()


settings = get_settings()
