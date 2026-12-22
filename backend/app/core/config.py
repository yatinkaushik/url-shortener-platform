from functools import lru_cache
import ipaddress
from typing import List, Literal, Optional, Union
from urllib.parse import quote, urlparse

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

IPNetwork = Union[ipaddress.IPv4Network, ipaddress.IPv6Network]


@lru_cache(maxsize=8)
def _parse_cidrs_cached(raw_csv: str) -> tuple[IPNetwork, ...]:
    return tuple(
        ipaddress.ip_network(item.strip(), strict=False)
        for item in raw_csv.split(",")
        if item.strip()
    )


@lru_cache(maxsize=8)
def _extract_host_cached(url_str: str) -> Optional[str]:
    return urlparse(url_str.strip()).hostname


@lru_cache(maxsize=8)
def _parse_allowed_origins_cached(short_base_url: str, cors_csv: str) -> frozenset[str]:
    origins = {short_base_url}
    for raw in cors_csv.split(","):
        cleaned = raw.strip()
        if not cleaned:
            continue
        parsed = urlparse(cleaned)
        if parsed.scheme and parsed.netloc:
            origins.add(f"{parsed.scheme}://{parsed.netloc}")
    return frozenset(origins)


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
    MIGRATION_DATABASE_URL: Optional[str] = Field(default=None, repr=False)
    WORKER_DATABASE_URL: Optional[str] = Field(default=None, repr=False)
    POSTGRES_HOST: str = "postgres"
    POSTGRES_PORT: int = Field(default=5432, ge=1, le=65535)
    POSTGRES_DB: Optional[str] = None
    POSTGRES_USER: Optional[str] = None
    POSTGRES_PASSWORD: Optional[str] = Field(default=None, repr=False)

    DB_POOL_MIN_SIZE: int = Field(default=2, ge=1, le=100)
    DB_POOL_MAX_SIZE: int = Field(default=12, ge=1, le=200)
    DB_POOL_TIMEOUT_SECONDS: float = Field(default=10.0, gt=0.0, le=120.0)
    DB_CONNECT_TIMEOUT_SECONDS: int = Field(default=5, ge=1, le=60)
    ANALYTICS_DB_POOL_MIN_SIZE: int = Field(default=1, ge=1, le=50)
    ANALYTICS_DB_POOL_MAX_SIZE: int = Field(default=4, ge=1, le=50)
    ANALYTICS_DB_POOL_TIMEOUT_SECONDS: float = Field(default=5.0, gt=0.0, le=60.0)
    ANALYTICS_QUERY_WORK_MEM_MB: int = Field(default=32, ge=4, le=128)

    REDIS_URL: str = Field(..., repr=False)
    RATE_LIMIT_REDIS_URL: Optional[str] = Field(default=None, repr=False)
    ANALYTICS_REDIS_URL: Optional[str] = Field(default=None, repr=False)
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
    PROXY_TRUST_MODE: Literal["nginx", "render_edge"] = "nginx"
    EDGE_PROXY_SECRET: Optional[str] = Field(default=None, repr=False)
    REQUIRE_EDGE_PROXY_SECRET: bool = False

    # Account registration policy (supports invite-only or disabled mode for public demos)
    REGISTRATION_MODE: Literal["open", "invite_only", "disabled"] = "open"
    REGISTRATION_INVITE_CODE: Optional[str] = Field(default=None, repr=False)

    # Password hashing (OWASP Argon2id interactive baseline, bounded for container RAM)
    ARGON2_TIME_COST: int = Field(default=2, ge=1, le=10)
    ARGON2_MEMORY_COST_KIB: int = Field(default=19456, ge=4096, le=262144)
    ARGON2_PARALLELISM: int = Field(default=1, ge=1, le=8)
    PASSWORD_MIN_LENGTH: int = Field(default=12, ge=12, le=128)
    PASSWORD_MAX_LENGTH: int = Field(default=128, ge=32, le=256)

    # Session, cookie, and CSRF security settings
    CSRF_SECRET_KEY: str = Field(
        default="dev-local-csrf-key-change-me-in-production-32bytes",
        repr=False,
    )
    CSRF_TOKEN_TTL_SECONDS: int = Field(default=43200, ge=60, le=604800)
    SESSION_COOKIE_NAME: str = "url_shortener_session"
    PRE_CSRF_COOKIE_NAME: str = "url_shortener_pre_csrf"
    SESSION_IDLE_TTL_SECONDS: int = Field(default=7 * 24 * 3600, ge=60, le=30 * 24 * 3600)
    SESSION_ABSOLUTE_TTL_SECONDS: int = Field(default=30 * 24 * 3600, ge=300, le=90 * 24 * 3600)
    SESSION_SLIDING_REFRESH_SECONDS: int = Field(default=300, ge=10, le=86400)
    MAX_SESSIONS_PER_USER: int = Field(default=10, ge=1, le=50)
    COOKIE_SECURE: Optional[bool] = None
    COOKIE_SAMESITE: Literal["lax", "strict"] = "lax"

    RATE_LIMIT_SHORTEN_LIMIT: int = Field(default=10, ge=1, le=10_000)
    RATE_LIMIT_SHORTEN_WINDOW_SECONDS: int = Field(default=60, ge=1, le=86_400)
    RATE_LIMIT_REDIRECT_LIMIT: int = Field(default=120, ge=1, le=100_000)
    RATE_LIMIT_REDIRECT_WINDOW_SECONDS: int = Field(default=60, ge=1, le=86_400)
    RATE_LIMIT_AUTH_REGISTER_LIMIT: int = Field(default=5, ge=1, le=1000)
    RATE_LIMIT_AUTH_REGISTER_WINDOW_SECONDS: int = Field(default=300, ge=1, le=86_400)
    RATE_LIMIT_AUTH_LOGIN_LIMIT: int = Field(default=10, ge=1, le=1000)
    RATE_LIMIT_AUTH_LOGIN_WINDOW_SECONDS: int = Field(default=300, ge=1, le=86_400)
    RATE_LIMIT_AUTH_ACCOUNT_LIMIT: int = Field(default=10, ge=1, le=1000)
    RATE_LIMIT_AUTH_ACCOUNT_WINDOW_SECONDS: int = Field(default=300, ge=1, le=86_400)
    RATE_LIMIT_AUTH_PASSWORD_LIMIT: int = Field(default=5, ge=1, le=1000)
    RATE_LIMIT_AUTH_PASSWORD_WINDOW_SECONDS: int = Field(default=300, ge=1, le=86_400)
    RATE_LIMIT_AUTH_SESSIONS_LIMIT: int = Field(default=30, ge=1, le=1000)
    RATE_LIMIT_AUTH_SESSIONS_WINDOW_SECONDS: int = Field(default=60, ge=1, le=86_400)
    RATE_LIMIT_LINKS_MANAGE_LIMIT: int = Field(default=60, ge=1, le=10_000)
    RATE_LIMIT_LINKS_MANAGE_WINDOW_SECONDS: int = Field(default=60, ge=1, le=86_400)
    RATE_LIMIT_ANALYTICS_LIMIT: int = Field(default=60, ge=1, le=10_000)
    RATE_LIMIT_ANALYTICS_WINDOW_SECONDS: int = Field(default=60, ge=1, le=86_400)

    # Phase 6: Click analytics configuration
    ANALYTICS_ENABLED: bool = True
    EMBEDDED_ANALYTICS_WORKER_ENABLED: bool = False
    ANALYTICS_WORKER_POLL_INTERVAL_SECONDS: float = Field(default=1.0, gt=0.0, le=3600.0)
    ANALYTICS_BACKLOG_METRICS_ENABLED: bool = True
    ANALYTICS_HMAC_SECRET: str = Field(
        default="dev-local-analytics-hmac-key-not-for-prod-32",
        repr=False,
    )
    ANALYTICS_INGEST_TIMEOUT_SECONDS: float = Field(default=0.35, gt=0.0, le=15.0)
    ANALYTICS_REDIS_CONNECT_TIMEOUT_SECONDS: Optional[float] = Field(default=None, gt=0.0, le=30.0)
    HEALTH_CHECK_REDIS_CACHE_TTL_SECONDS: float = Field(default=0.0, ge=0.0, le=300.0)
    ANALYTICS_STREAM_NAME: str = "analytics:clicks"
    ANALYTICS_DLQ_STREAM_NAME: str = "analytics:clicks:dlq"
    ANALYTICS_CONSUMER_GROUP: str = "analytics_workers"
    ANALYTICS_STREAM_MAXLEN: int = Field(default=50_000, ge=100, le=5_000_000)
    ANALYTICS_DLQ_MAXLEN: int = Field(default=1000, ge=10, le=100_000)
    ANALYTICS_BATCH_SIZE: int = Field(default=500, ge=1, le=2000)
    ANALYTICS_CLAIM_IDLE_MS: int = Field(default=15_000, ge=500, le=3_600_000)
    ANALYTICS_MAX_RETRIES: int = Field(default=5, ge=1, le=50)
    ANALYTICS_RETENTION_DAYS: int = Field(default=90, ge=1, le=3650)
    ANALYTICS_RETENTION_BATCH_SIZE: int = Field(default=1000, ge=50, le=10_000)
    ANALYTICS_PRUNE_INTERVAL_SECONDS: int = Field(default=3600, ge=60, le=86400)
    ANALYTICS_QUERY_TIMEOUT_MS: int = Field(default=3000, ge=250, le=30000)
    ANALYTICS_MAX_CONCURRENT_QUERIES: int = Field(default=2, ge=1, le=16)
    ANALYTICS_ADMISSION_TIMEOUT_SECONDS: float = Field(default=2.0, gt=0.0, le=15.0)
    MAX_ANALYTICS_RANGE_DAYS: int = Field(default=90, ge=1, le=365)

    # Phase 9: Observability & metrics
    METRICS_ENABLED: bool = True
    PROMETHEUS_MULTIPROC_DIR: Optional[str] = None
    ANALYTICS_WORKER_METRICS_PORT: int = Field(default=9101, ge=1024, le=65535)
    LOG_FORMAT: Literal["json", "text"] = "json"
    LOG_LEVEL: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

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

    @field_validator("REDIS_URL", "RATE_LIMIT_REDIS_URL", "ANALYTICS_REDIS_URL")
    @classmethod
    def validate_redis_url(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        parsed = urlparse(value.strip())
        if parsed.scheme not in {"redis", "rediss"} or not parsed.netloc:
            raise ValueError("Redis URL must use redis:// or rediss:// scheme with a host.")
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
        if self.ANALYTICS_DB_POOL_MIN_SIZE > self.ANALYTICS_DB_POOL_MAX_SIZE:
            raise ValueError("ANALYTICS_DB_POOL_MIN_SIZE cannot exceed ANALYTICS_DB_POOL_MAX_SIZE.")
        has_dsn = bool(self.DATABASE_URL and self.DATABASE_URL.strip())
        has_parts = bool(
            self.POSTGRES_USER and self.POSTGRES_PASSWORD is not None and self.POSTGRES_DB
        )
        if not has_dsn and not has_parts:
            raise ValueError(
                "Database configuration missing: set DATABASE_URL or POSTGRES_USER/POSTGRES_PASSWORD/POSTGRES_DB."
            )
        for dsn_val in (self.DATABASE_URL, self.MIGRATION_DATABASE_URL, self.WORKER_DATABASE_URL):
            if dsn_val and dsn_val.strip():
                parsed_db = urlparse(dsn_val.strip())
                if parsed_db.scheme not in {"postgresql", "postgres"} or not parsed_db.hostname:
                    raise ValueError("Database URL must be a valid postgresql:// URI.")
        if self.REGISTRATION_MODE == "invite_only":
            invite = (self.REGISTRATION_INVITE_CODE or "").strip()
            if len(invite) < 8:
                raise ValueError(
                    "REGISTRATION_INVITE_CODE must be at least 8 characters when REGISTRATION_MODE='invite_only'."
                )
        if self.REQUIRE_EDGE_PROXY_SECRET:
            edge_secret = (self.EDGE_PROXY_SECRET or "").strip()
            if len(edge_secret) < 16:
                raise ValueError(
                    "EDGE_PROXY_SECRET must be at least 16 characters when REQUIRE_EDGE_PROXY_SECRET=true."
                )
        if self.SESSION_IDLE_TTL_SECONDS > self.SESSION_ABSOLUTE_TTL_SECONDS:
            raise ValueError("SESSION_IDLE_TTL_SECONDS cannot exceed SESSION_ABSOLUTE_TTL_SECONDS.")
        if self.PASSWORD_MIN_LENGTH > self.PASSWORD_MAX_LENGTH:
            raise ValueError("PASSWORD_MIN_LENGTH cannot exceed PASSWORD_MAX_LENGTH.")
        if self.is_production:
            if (
                not self.CSRF_SECRET_KEY
                or len(self.CSRF_SECRET_KEY) < 32
                or "change-me" in self.CSRF_SECRET_KEY
            ):
                raise ValueError(
                    "CSRF_SECRET_KEY must be set to a unique secret of at least 32 characters in production."
                )
            if self.COOKIE_SECURE is False:
                raise ValueError("COOKIE_SECURE cannot be false in production.")
            if self.ANALYTICS_ENABLED and (
                not self.ANALYTICS_HMAC_SECRET
                or len(self.ANALYTICS_HMAC_SECRET) < 32
                or "not-for-prod" in self.ANALYTICS_HMAC_SECRET
                or self.ANALYTICS_HMAC_SECRET == self.CSRF_SECRET_KEY
            ):
                raise ValueError(
                    "ANALYTICS_HMAC_SECRET must be a distinct >=32 char secret in production."
                )
        return self

    @property
    def effective_rate_limit_redis_url(self) -> str:
        return self.RATE_LIMIT_REDIS_URL or self.REDIS_URL

    @property
    def effective_analytics_redis_url(self) -> str:
        return self.ANALYTICS_REDIS_URL or self.REDIS_URL

    @property
    def effective_redis_socket_timeout_seconds(self) -> float:
        if "REDIS_SOCKET_TIMEOUT_SECONDS" in self.model_fields_set:
            return self.REDIS_SOCKET_TIMEOUT_SECONDS
        if self.PROXY_TRUST_MODE == "render_edge" or self.REDIS_URL.startswith("rediss://"):
            return max(self.REDIS_SOCKET_TIMEOUT_SECONDS, 5.0)
        return self.REDIS_SOCKET_TIMEOUT_SECONDS

    @property
    def effective_analytics_socket_timeout_seconds(self) -> float:
        if "ANALYTICS_INGEST_TIMEOUT_SECONDS" in self.model_fields_set:
            return self.ANALYTICS_INGEST_TIMEOUT_SECONDS
        if (
            self.PROXY_TRUST_MODE == "render_edge"
            or self.effective_analytics_redis_url.startswith("rediss://")
        ):
            return max(self.ANALYTICS_INGEST_TIMEOUT_SECONDS, 2.5)
        return self.ANALYTICS_INGEST_TIMEOUT_SECONDS

    @property
    def effective_analytics_connect_timeout_seconds(self) -> float:
        if self.ANALYTICS_REDIS_CONNECT_TIMEOUT_SECONDS is not None:
            return self.ANALYTICS_REDIS_CONNECT_TIMEOUT_SECONDS
        if (
            self.effective_analytics_redis_url == self.REDIS_URL
            or self.PROXY_TRUST_MODE == "render_edge"
            or self.effective_analytics_redis_url.startswith("rediss://")
        ):
            return max(
                self.effective_analytics_socket_timeout_seconds,
                self.effective_redis_socket_timeout_seconds,
            )
        return self.effective_analytics_socket_timeout_seconds

    @property
    def effective_health_check_redis_cache_ttl_seconds(self) -> float:
        if "HEALTH_CHECK_REDIS_CACHE_TTL_SECONDS" in self.model_fields_set:
            return float(self.HEALTH_CHECK_REDIS_CACHE_TTL_SECONDS)
        if self.PROXY_TRUST_MODE == "render_edge":
            return 60.0
        return float(self.HEALTH_CHECK_REDIS_CACHE_TTL_SECONDS)

    @property
    def effective_cookie_secure(self) -> bool:
        if self.COOKIE_SECURE is not None:
            return self.COOKIE_SECURE
        return self.is_production or self.SHORT_BASE_URL.startswith("https://")

    @property
    def short_base_host(self) -> Optional[str]:
        return _extract_host_cached(self.SHORT_BASE_URL)

    @property
    def allowed_origins_set(self) -> frozenset[str]:
        return _parse_allowed_origins_cached(self.SHORT_BASE_URL, self.CORS_ORIGINS)

    @property
    def cors_origins_list(self) -> List[str]:
        return [origin.strip() for origin in self.CORS_ORIGINS.split(",") if origin.strip()]

    @property
    def trusted_proxy_networks(self) -> tuple[IPNetwork, ...]:
        return _parse_cidrs_cached(self.TRUSTED_PROXY_CIDRS)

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

    @property
    def migration_conninfo(self) -> str:
        if self.MIGRATION_DATABASE_URL and self.MIGRATION_DATABASE_URL.strip():
            return self.MIGRATION_DATABASE_URL.strip()
        return self.database_conninfo

    @property
    def worker_database_conninfo(self) -> str:
        if self.WORKER_DATABASE_URL and self.WORKER_DATABASE_URL.strip():
            return self.WORKER_DATABASE_URL.strip()
        return self.database_conninfo


def get_settings() -> Settings:
    """Construct and validate settings from environment."""
    return Settings()


settings = get_settings()
