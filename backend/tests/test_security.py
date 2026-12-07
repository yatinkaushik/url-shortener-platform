from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import logging
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import psycopg
from psycopg.errors import InsufficientPrivilege
import pytest

from app.core.config import Settings, settings
from app.core.logging import hash_ip_for_log, sanitize_log_value
from app.core.rate_limiter import _RATE_LIMIT_LUA, extract_client_ip
from app.core.url_validator import validate_destination_url
from app.db.connection import get_db_connection, rate_limit_redis_client, redis_client
from app.main import create_app
from app.services import cache as cache_service
from app.services import shortener as shortener_service


def _fake_request(peer_host: str, headers: dict[str, str] | None = None):
    return SimpleNamespace(
        client=SimpleNamespace(host=peer_host) if peer_host else None,
        headers=headers or {},
    )


# --- Task 2: Trusted-proxy client IP extraction ---

def test_extract_client_ip_ignores_forged_headers_from_untrusted_peer():
    req = _fake_request(
        "198.51.100.44",
        headers={"X-Forwarded-For": "203.0.113.9, 203.0.113.10", "X-Real-IP": "203.0.113.11"},
    )
    assert extract_client_ip(req) == "198.51.100.44"


def test_extract_client_ip_honors_trusted_proxy_headers_and_ipv6_normalization():
    # Trusted Docker bridge proxy forwarding IPv4-mapped IPv6
    req = _fake_request(
        "172.20.0.6",
        headers={"X-Real-IP": "::ffff:203.0.113.55", "X-Forwarded-For": "1.1.1.1, 203.0.113.55"},
    )
    assert extract_client_ip(req) == "203.0.113.55"

    # Trusted proxy with IPv6 client and X-Forwarded-For fallback (rightmost entry)
    req_v6 = _fake_request(
        "127.0.0.1",
        headers={"X-Forwarded-For": "198.51.100.1, 2001:0db8::1"},
    )
    assert extract_client_ip(req_v6) == "2001:db8::1"

    # Malformed header falls back safely to peer IP
    req_bad = _fake_request("172.20.0.6", headers={"X-Real-IP": "not-an-ip"})
    assert extract_client_ip(req_bad) == "172.20.0.6"


# --- Task 5: Destination URL validation ---

@pytest.mark.parametrize(
    "bad_url",
    [
        "https://user:pass@example.com/secret",
        "https://user@example.com/",
        "http://localhost/admin",
        "http://localhost:8000/health",
        "http://sub.localhost/test",
        "http://127.0.0.1/metrics",
        "http://127.0.1.1/",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://[::ffff:10.0.0.1]/",
        "http://10.0.0.5/",
        "http://172.16.0.10/",
        "http://192.168.1.1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://0.0.0.0/",
        "http://2130706433/",       # integer 127.0.0.1
        "http://0x7f000001/",       # hex 127.0.0.1
        "http://0177.0.0.1/",       # octal 127.0.0.1
        f"{settings.SHORT_BASE_URL}/AbCd123",  # self-referential loop
        "https://example.com/path\r\ninjected",
        "https://example.com/" + ("a" * 2050),
        "javascript:alert(1)",
        "ftp://example.com/file",
    ],
)
def test_validate_destination_url_rejects_unsafe_inputs(bad_url):
    with pytest.raises(ValueError):
        validate_destination_url(bad_url)


def test_validate_destination_url_preserves_valid_paths_queries_and_fragments():
    valid = "https://example.com/docs/v1?page=2&sort=asc#section-3"
    assert validate_destination_url(valid) == valid


def test_validate_destination_url_dev_local_exception_still_blocks_self_loop():
    dev_cfg = Settings(
        _env_file=None,
        DATABASE_URL="postgresql://u:p@localhost:5432/test_db",
        REDIS_URL="redis://localhost:6379/0",
        SHORT_BASE_URL="http://localhost:8081",
        ALLOW_LOCAL_DESTINATION_URLS=True,
    )
    assert validate_destination_url("http://127.0.0.1:9000/local", cfg=dev_cfg) == "http://127.0.0.1:9000/local"
    with pytest.raises(ValueError, match="Self-referential"):
        validate_destination_url("http://localhost:8081/AbCd123", cfg=dev_cfg)


# --- Task 3, 6, 10, 11: Isolated Redis rate limiting, negative cache, docs, logging ---

@pytest.mark.integration
def test_atomic_rate_limit_concurrency_scopes_and_ttl_recovery():
    # Clean specific test keys only (never FLUSHDB)
    test_ip = "198.51.100.77"
    shorten_key = f"ratelimit:shorten:{test_ip}"
    redirect_key = f"ratelimit:redirect:{test_ip}"
    rate_limit_redis_client.delete(shorten_key, redirect_key)

    # 1. Missing TTL recovery: simulate legacy key with TTL = -1
    rate_limit_redis_client.set(shorten_key, "9")
    assert rate_limit_redis_client.ttl(shorten_key) == -1
    res = rate_limit_redis_client.eval(_RATE_LIMIT_LUA, 1, shorten_key, 60)
    assert int(res[0]) == 10 and int(res[1]) > 0
    assert rate_limit_redis_client.ttl(shorten_key) > 0

    # 2. Separate scopes: shorten exhaustion does not block redirect
    res_over = rate_limit_redis_client.eval(_RATE_LIMIT_LUA, 1, shorten_key, 60)
    assert int(res_over[0]) == 11
    res_redir = rate_limit_redis_client.eval(_RATE_LIMIT_LUA, 1, redirect_key, 60)
    assert int(res_redir[0]) == 1

    # 3. Concurrent atomic increments
    conc_key = "ratelimit:shorten:198.51.100.88"
    rate_limit_redis_client.delete(conc_key)

    def hit_once(_):
        return int(rate_limit_redis_client.eval(_RATE_LIMIT_LUA, 1, conc_key, 60)[0])

    with ThreadPoolExecutor(max_workers=8) as pool:
        counts = sorted(pool.map(hit_once, range(20)))
    assert counts == list(range(1, 21))
    assert rate_limit_redis_client.ttl(conc_key) > 0
    rate_limit_redis_client.delete(shorten_key, redirect_key, conc_key)


@pytest.mark.integration
@pytest.mark.anyio
async def test_redirect_rate_limit_cannot_be_bypassed_by_changing_short_codes(monkeypatch):
    import app.core.rate_limiter as rl_mod
    from app.api import redirect as redirect_mod

    test_ip = "198.51.100.99"
    key = f"ratelimit:redirect:{test_ip}"
    rate_limit_redis_client.delete(key)
    monkeypatch.setattr(rl_mod, "extract_client_ip", lambda _req: test_ip)
    monkeypatch.setattr(redirect_mod.settings, "RATE_LIMIT_REDIRECT_LIMIT", 3)
    # Recreate router/test with custom low limit via dependency test
    app_local = create_app()
    monkeypatch.setattr(
        shortener_service,
        "resolve_short_url_with_meta",
        lambda code: shortener_service.ResolvedRedirect(
            original_url="https://example.com/ok",
            cache_hit=True,
            url_id=None,
        ),
    )

    # Override rate_limit threshold cleanly by calling rate_limit directly or setting counter near 120
    rate_limit_redis_client.set(key, "118", ex=30)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app_local), base_url="http://test") as ac:
        r1 = await ac.get("/CodeAa1", follow_redirects=False)
        r2 = await ac.get("/CodeBb2", follow_redirects=False)
        r3 = await ac.get("/CodeCc3", follow_redirects=False)
    assert r1.status_code == 302
    assert r2.status_code == 302
    assert r3.status_code == 429
    assert 1 <= int(r3.headers["retry-after"]) <= 60
    rate_limit_redis_client.delete(key)


@pytest.mark.anyio
async def test_redis_outage_fails_closed_for_shorten_and_open_for_redirect(monkeypatch):
    import app.core.rate_limiter as rl_mod

    broken = MagicMock()
    broken.eval.side_effect = ConnectionError("redis down")
    broken.get.side_effect = ConnectionError("redis down")
    broken.set.side_effect = ConnectionError("redis down")
    monkeypatch.setattr(rl_mod, "rate_limit_redis_client", broken)
    monkeypatch.setattr(cache_service, "redis_client", broken)
    monkeypatch.setattr(
        shortener_service.url_repository,
        "get_url_by_short_code",
        lambda c: ("https://example.com/fallback", None),
    )

    test_app = create_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=test_app), base_url="http://test") as ac:
        s_res = await ac.post("/api/v1/shorten", json={"url": "https://example.com/new"})
        r_res = await ac.get("/FallBk1", follow_redirects=False)

    assert s_res.status_code == 503
    assert "Rate limiting" in s_res.json()["detail"]
    assert r_res.status_code == 302
    assert r_res.headers["location"] == "https://example.com/fallback"


@pytest.mark.integration
def test_negative_cache_miss_hit_nx_race_and_invalidation(monkeypatch):
    code = "NegTst1"
    redis_client.delete(f"url:{code}")

    # 1. Miss in DB -> stores negative cache NX
    db_calls = {"count": 0}

    def fake_get(c):
        db_calls["count"] += 1
        return None

    monkeypatch.setattr(shortener_service.url_repository, "get_url_by_short_code", fake_get)
    with pytest.raises(Exception):
        shortener_service.resolve_short_url(code)
    assert db_calls["count"] == 1

    # 2. Second lookup hits negative cache -> DB NOT called again
    with pytest.raises(Exception):
        shortener_service.resolve_short_url(code)
    assert db_calls["count"] == 1

    # 3. Positive creation overwrites negative cache immediately
    monkeypatch.setattr(
        shortener_service,
        "generate_short_code",
        lambda: code,
    )
    monkeypatch.setattr(
        shortener_service.url_repository,
        "insert_short_url",
        lambda short_code, original_url, expires_at: datetime.now(timezone.utc),
    )
    shortener_service.create_short_url("https://example.com/created-after-neg", None)
    url, hit = shortener_service.resolve_short_url(code)
    assert url == "https://example.com/created-after-neg" and hit is True

    # 4. Concurrent stale negative cache write (SET NX) MUST NOT overwrite positive entry
    assert cache_service.set_negative_cache(code, 30) is False
    assert cache_service.get_cache_entry(code).url == "https://example.com/created-after-neg"
    redis_client.delete(f"url:{code}")


@pytest.mark.integration
def test_subsecond_expiration_not_cached_with_rounded_up_ttl(monkeypatch):
    code = "SubSec1"
    redis_client.delete(f"url:{code}")
    monkeypatch.setattr(
        shortener_service.url_repository,
        "get_url_by_short_code",
        lambda c: ("https://example.com/subsec", datetime.now(timezone.utc) + timedelta(milliseconds=350)),
    )
    url, hit = shortener_service.resolve_short_url(code)
    assert url == "https://example.com/subsec" and hit is False
    assert redis_client.get(f"url:{code}") is None


@pytest.mark.integration
def test_runtime_database_role_enforces_least_privilege():
    with psycopg.connect(settings.database_conninfo) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT current_user, rolsuper FROM pg_roles WHERE rolname = current_user;")
            role, is_super = cur.fetchone()
            assert is_super is False, f"Runtime role {role} must not be superuser"

            # Runtime role MUST NOT be able to create or drop tables, delete rows, or create roles
            for forbidden_sql in (
                "CREATE TABLE unauthorized_test (id INT);",
                "DROP TABLE urls;",
                "DELETE FROM urls WHERE id = -1;",
                "CREATE ROLE rogue_user;",
            ):
                with pytest.raises(InsufficientPrivilege):
                    cur.execute(forbidden_sql)
                conn.rollback()


@pytest.mark.anyio
async def test_configurable_api_docs_exposure(monkeypatch):
    monkeypatch.delenv("ENABLE_API_DOCS", raising=False)
    prod_cfg = Settings(
        _env_file=None,
        APP_ENV="production",
        DATABASE_URL="postgresql://u:p@localhost:5432/test_db",
        REDIS_URL="redis://localhost:6379/0",
    )
    import app.main as main_mod

    monkeypatch.setattr(main_mod, "settings", prod_cfg)
    prod_app = create_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=prod_app), base_url="http://test") as ac:
        assert (await ac.get("/docs")).status_code == 404
        assert (await ac.get("/openapi.json")).status_code == 404

    # Explicit override in dev enables docs
    dev_cfg = Settings(
        _env_file=None,
        APP_ENV="development",
        ENABLE_API_DOCS=True,
        DATABASE_URL="postgresql://u:p@localhost:5432/test_db",
        REDIS_URL="redis://localhost:6379/0",
    )
    monkeypatch.setattr(main_mod, "settings", dev_cfg)
    dev_app = create_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=dev_app), base_url="http://test") as ac:
        assert (await ac.get("/openapi.json")).status_code == 200


def test_logging_sanitization_protects_secrets_and_prevents_log_injection(caplog):
    assert "\n" not in sanitize_log_value("abc\r\nFAKE_LOG_ENTRY")
    assert len(hash_ip_for_log("203.0.113.10")) == 12
    with caplog.at_level(logging.INFO, logger="url_shortener"):
        from unittest.mock import patch

        with (
            patch("app.services.shortener.url_repository.insert_short_url", return_value=datetime.now(timezone.utc)),
            patch("app.services.shortener.cache_service.set_cached_url", return_value=True),
        ):
            shortener_service.create_short_url("https://alice:topsecret@example.com/cb?token=xyz999", None)
    joined = "\n".join(r.getMessage() for r in caplog.records)
    assert "topsecret" not in joined
    assert "xyz999" not in joined
