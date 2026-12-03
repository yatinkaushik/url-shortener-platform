from typing import List, Optional
from urllib.parse import quote
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    DATABASE_URL: Optional[str] = None
    POSTGRES_HOST: str = "postgres"
    POSTGRES_PORT: int = 5432
    POSTGRES_DB: Optional[str] = None
    POSTGRES_USER: Optional[str] = None
    POSTGRES_PASSWORD: Optional[str] = None

    REDIS_URL: str
    SHORT_BASE_URL: str = "http://localhost:8081"
    CORS_ORIGINS: str = (
        "http://localhost:8081,http://127.0.0.1:8081,"
        "http://localhost:5173,http://127.0.0.1:5173"
    )
    APP_ENV: str = "development"
    DEFAULT_CACHE_TTL_SECONDS: int = 7 * 24 * 60 * 60  # 7 days

    @property
    def cors_origins_list(self) -> List[str]:
        return [origin.strip() for origin in self.CORS_ORIGINS.split(",") if origin.strip()]

    @property
    def database_conninfo(self) -> str:
        if self.DATABASE_URL:
            return self.DATABASE_URL
        if self.POSTGRES_USER and self.POSTGRES_PASSWORD is not None and self.POSTGRES_DB:
            encoded_user = quote(self.POSTGRES_USER, safe="")
            encoded_pw = quote(self.POSTGRES_PASSWORD, safe="")
            encoded_db = quote(self.POSTGRES_DB, safe="")
            return (
                f"postgresql://{encoded_user}:{encoded_pw}"
                f"@{self.POSTGRES_HOST}:{self.POSTGRES_PORT}/{encoded_db}"
            )
        raise ValueError(
            "Database configuration missing: set DATABASE_URL or POSTGRES_USER/POSTGRES_PASSWORD/POSTGRES_DB."
        )


settings = Settings()
