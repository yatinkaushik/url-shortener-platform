from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import time
from unittest.mock import MagicMock

import httpx
import psycopg
from psycopg.errors import UniqueViolation
from psycopg_pool import PoolTimeout
import pytest

from app.core.config import settings
from app.core.exceptions import ShortCodeGenerationError, ShortLinkNotFoundError
from app.core.logging import sanitize_url_for_log
from app.main import create_app
from app.services import cache as cache_service
from app.services import shortener as shortener_service
from app.services.cache import CacheLookupResult


def test_generate_short_code_format():
    codes = {shortener_service.generate_short_code() for _ in range(50)}
    assert len(codes) == 50
    for code in codes:
        assert len(code) == settings.SHORT_CODE_LENGTH
        assert all(ch in shortener_service.BASE62_ALPHABET for ch in code)


def test_sanitize_url_for_log_strips_credentials_and_queries():
    raw = "https://user:secret@example.com:8443/callback?token=abc123&code=xyz#frag"
    sanitized = sanitize_url_for_log(raw)
    assert "secret" not in sanitized
    assert "token" not in sanitized
    assert "abc123" not in sanitized
    assert "frag" not in sanitized
    assert sanitized == "https://example.com:8443/callback?[redacted]"


def test_create_short_url_retries_collision_and_succeeds(monkeypatch):
    codes = iter(["DupCode", "OkCode1"])
    monkeypatch.setattr(shortener_service, "generate_short_code", lambda: next(codes))

    attempts = {"count": 0}

    def fake_insert(short_code, original_url, expires_at):
        attempts["count"] += 1
        if short_code == "DupCode":
            raise UniqueViolation("duplicate key")
        return datetime(2026, 12, 4, 0, 0, tzinfo=timezone.utc)

    cached = {}
    monkeypatch.setattr(shortener_service.url_repository, "insert_short_url", fake_insert)
    monkeypatch.setattr(
        shortener_service.cache_service,
        "set_cached_url",
        lambda code, url, ttl, expires_at=None: cached.update({code: (url, ttl)}) or True,
    )

    res = shortener_service.create_short_url("https://example.com/path?secret=1", expires_in_minutes=15)
    assert attempts["count"] == 2
    assert res.short_code == "OkCode1"
    assert res.short_url == f"{settings.SHORT_BASE_URL}/OkCode1"
    assert cached["OkCode1"] == ("https://example.com/path?secret=1", 900)


def test_create_short_url_exhausts_retries(monkeypatch):
    monkeypatch.setattr(shortener_service, "generate_short_code", lambda: "Always1")

    def always_collide(short_code, original_url, expires_at):
        raise UniqueViolation("duplicate key")

    monkeypatch.setattr(shortener_service.url_repository, "insert_short_url", always_collide)
    with pytest.raises(ShortCodeGenerationError):
        shortener_service.create_short_url("https://example.com/", None)


def test_resolve_short_url_cache_hit_and_miss(monkeypatch):
    monkeypatch.setattr(
        shortener_service.cache_service,
        "get_cache_entry",
        lambda c: CacheLookupResult(hit=True, url="https://cached.example/", expires_at_ts=None),
    )
    monkeypatch.setattr(
        shortener_service.url_repository,
        "get_url_by_short_code",
        lambda c: (_ for _ in ()).throw(AssertionError("DB should not be called on cache hit")),
    )
    url, hit = shortener_service.resolve_short_url("AbCd123")
    assert url == "https://cached.example/" and hit is True

    # Cache miss -> DB hit -> repopulate cache
    monkeypatch.setattr(
        shortener_service.cache_service,
        "get_cache_entry",
        lambda c: CacheLookupResult(hit=False),
    )
    monkeypatch.setattr(
        shortener_service.url_repository,
        "get_url_by_short_code",
        lambda c: ("https://db.example/", datetime.now(timezone.utc) + timedelta(minutes=10)),
    )
    populated = {}
    monkeypatch.setattr(
        shortener_service.cache_service,
        "set_cached_url",
        lambda c, u, ttl, expires_at=None: populated.update({c: (u, ttl)}) or True,
    )
    url, hit = shortener_service.resolve_short_url("AbCd123")
    assert url == "https://db.example/" and hit is False
    assert "AbCd123" in populated


def test_resolve_short_url_missing_or_expired(monkeypatch):
    monkeypatch.setattr(
        shortener_service.cache_service,
        "get_cache_entry",
        lambda c: CacheLookupResult(hit=False),
    )
    neg_calls = []
    monkeypatch.setattr(
        shortener_service.cache_service,
        "set_negative_cache",
        lambda c, ttl: neg_calls.append((c, ttl)) or True,
    )
    monkeypatch.setattr(shortener_service.url_repository, "get_url_by_short_code", lambda c: None)
    with pytest.raises(ShortLinkNotFoundError):
        shortener_service.resolve_short_url("NoSuch1")
    assert len(neg_calls) == 1 and neg_calls[0][0] == "NoSuch1"

    monkeypatch.setattr(
        shortener_service.url_repository,
        "get_url_by_short_code",
        lambda c: ("https://expired.example/", datetime.now(timezone.utc) - timedelta(seconds=5)),
    )
    with pytest.raises(ShortLinkNotFoundError):
        shortener_service.resolve_short_url("Expire1")

    # Cached entry whose embedded exact timestamp already expired must reject
    monkeypatch.setattr(
        shortener_service.cache_service,
        "get_cache_entry",
        lambda c: CacheLookupResult(hit=True, url="https://stale.example/", expires_at_ts=time.time() - 0.1),
    )
    with pytest.raises(ShortLinkNotFoundError):
        shortener_service.resolve_short_url("Stale01")


def test_cache_service_fails_open_on_redis_error(monkeypatch):
    broken_redis = MagicMock()
    broken_redis.get.side_effect = ConnectionError("redis down")
    broken_redis.set.side_effect = ConnectionError("redis down")
    monkeypatch.setattr(cache_service, "redis_client", broken_redis)

    assert cache_service.get_cache_entry("AbCd123").hit is False
    assert cache_service.set_cached_url("AbCd123", "https://example.com", 60) is False
    assert cache_service.set_negative_cache("AbCd123", 30) is False


@pytest.mark.anyio
async def test_api_error_handlers_and_degraded_health(monkeypatch):
    test_app = create_app()
    import app.core.rate_limiter as rl_mod

    ok_redis = MagicMock()
    ok_redis.eval.return_value = [1, 60]
    monkeypatch.setattr(rl_mod, "rate_limit_redis_client", ok_redis)

    import app.api.health as health_mod

    broken_redis = MagicMock()
    broken_redis.ping.side_effect = ConnectionError("redis down")
    monkeypatch.setattr(health_mod, "redis_client", broken_redis)

    @contextmanager
    def healthy_db_conn():
        yield MagicMock()

    monkeypatch.setattr(health_mod, "get_db_connection", healthy_db_conn)
    monkeypatch.setattr(health_mod, "are_migrations_current", lambda conn: True)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=test_app, raise_app_exceptions=False),
        base_url="http://test",
    ) as ac:
        live = await ac.get("/live")
        assert live.status_code == 200 and live.json() == {"status": "alive"}

        ready = await ac.get("/ready")
        assert ready.status_code == 200
        assert ready.json()["status"] == "degraded"
        assert ready.json()["services"]["redis"] == "degraded"

        import app.api.redirect as redirect_mod

        monkeypatch.setattr(
            redirect_mod.shortener_service,
            "resolve_short_url",
            lambda c: (_ for _ in ()).throw(AssertionError("Should not resolve invalid format")),
        )
        bad_code = await ac.get("/bad!code")
        assert bad_code.status_code == 404

        import app.api.v1.urls as urls_mod

        def raise_pool_timeout(**kwargs):
            raise PoolTimeout("secret-dsn-should-never-leak")

        monkeypatch.setattr(urls_mod.shortener_service, "create_short_url", raise_pool_timeout)
        res_503 = await ac.post("/api/v1/shorten", json={"url": "https://example.com"})
        assert res_503.status_code == 503
        assert "secret-dsn" not in res_503.text

        def raise_unexpected(**kwargs):
            raise RuntimeError("internal-secret-info")

        monkeypatch.setattr(urls_mod.shortener_service, "create_short_url", raise_unexpected)
        res_500 = await ac.post("/api/v1/shorten", json={"url": "https://example.com"})
        assert res_500.status_code == 500
        assert res_500.json() == {"detail": "Internal server error."}

        @contextmanager
        def broken_db_conn():
            raise psycopg.OperationalError("db down")
            yield

        monkeypatch.setattr(health_mod, "get_db_connection", broken_db_conn)
        unhealthy = await ac.get("/health")
        assert unhealthy.status_code == 503
