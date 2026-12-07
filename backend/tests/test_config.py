import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.main import create_app


def test_settings_special_character_password_encoding(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    cfg = Settings(
        _env_file=None,
        POSTGRES_HOST="test-pg",
        POSTGRES_PORT=5432,
        POSTGRES_DB="test_db",
        POSTGRES_USER="user@domain",
        POSTGRES_PASSWORD="p@ss:w/ord#%!$",
        REDIS_URL="redis://redis:6379/0",
    )
    dsn = cfg.database_conninfo
    assert "user%40domain:p%40ss%3Aw%2Ford%23%25%21%24@test-pg:5432/test_db" == dsn.replace(
        "postgresql://", ""
    )


def test_settings_repr_redacts_secrets():
    cfg = Settings(
        _env_file=None,
        DATABASE_URL="postgresql://u:supersecret@localhost:5432/db",
        POSTGRES_PASSWORD="supersecret",
        REDIS_URL="redis://:redissecret@localhost:6379/0",
    )
    rendered = repr(cfg)
    assert "supersecret" not in rendered
    assert "redissecret" not in rendered


@pytest.mark.parametrize(
    "overrides",
    [
        {"SHORT_BASE_URL": "ftp://invalid.local"},
        {"SHORT_BASE_URL": "not-a-url"},
        {"REDIS_URL": "http://redis:6379/0"},
        {"DB_POOL_MIN_SIZE": 10, "DB_POOL_MAX_SIZE": 5},
        {"APP_ENV": "staging"},
        {"DATABASE_URL": "mysql://u:p@localhost/db"},
    ],
)
def test_settings_validation_rejects_invalid_values(overrides):
    base = {
        "_env_file": None,
        "DATABASE_URL": "postgresql://u:p@localhost:5432/test_db",
        "REDIS_URL": "redis://localhost:6379/0",
    }
    base.update(overrides)
    with pytest.raises(ValidationError):
        Settings(**base)


@pytest.mark.parametrize(
    "bad_security",
    [
        {"TRUSTED_PROXY_CIDRS": "*"},
        {"TRUSTED_PROXY_CIDRS": "0.0.0.0/0"},
        {"TRUSTED_PROXY_CIDRS": ""},
        {"TRUSTED_PROXY_CIDRS": "not-a-cidr"},
        {"CORS_ORIGINS": "*"},
    ],
)
def test_settings_rejects_unsafe_proxy_or_cors(bad_security):
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            DATABASE_URL="postgresql://u:p@localhost:5432/test_db",
            REDIS_URL="redis://localhost:6379/0",
            **bad_security,
        )


def test_settings_requires_database_config(monkeypatch):
    for var in ("DATABASE_URL", "POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB"):
        monkeypatch.delenv(var, raising=False)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, REDIS_URL="redis://localhost:6379/0")


def test_production_env_disables_openapi_docs(monkeypatch):
    monkeypatch.delenv("ENABLE_API_DOCS", raising=False)
    prod_settings = Settings(
        _env_file=None,
        APP_ENV="production",
        DATABASE_URL="postgresql://u:p@localhost:5432/test_db",
        REDIS_URL="redis://localhost:6379/0",
    )
    import app.main as main_mod

    monkeypatch.setattr(main_mod, "settings", prod_settings)
    prod_app = create_app()
    assert prod_app.docs_url is None
    assert prod_app.redoc_url is None
    assert prod_app.openapi_url is None
