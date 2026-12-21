from pathlib import Path
import json
import re
import threading
import time
from unittest.mock import MagicMock

from fastapi.testclient import TestClient
import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.core.rate_limiter import extract_client_ip
from app.main import create_app
from app.workers.analytics_worker import AnalyticsWorker


def test_cloud_settings_dsns_and_secret_redaction(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    cfg = Settings(
        _env_file=None,
        DATABASE_URL="postgresql://shortener_app:testpass_a@ep-1.neon.tech/neondb?sslmode=require",
        MIGRATION_DATABASE_URL="postgresql://neondb_owner:testpass_b@ep-1.neon.tech/neondb?sslmode=require",
        WORKER_DATABASE_URL="postgresql://shortener_worker:testpass_c@ep-1.neon.tech/neondb?sslmode=require",
        REDIS_URL="rediss://default:testpass_d@db.upstash.io:6379",
        EDGE_PROXY_SECRET="e" * 24,
        REGISTRATION_MODE="invite_only",
        REGISTRATION_INVITE_CODE="i" * 16,
    )
    rendered = repr(cfg)
    for secret in ("testpass_a", "testpass_b", "testpass_c", "testpass_d", "e" * 24, "i" * 16):
        assert secret not in rendered

    assert cfg.migration_conninfo.startswith("postgresql://neondb_owner:")
    assert cfg.worker_database_conninfo.startswith("postgresql://shortener_worker:")
    assert cfg.database_conninfo.startswith("postgresql://shortener_app:")


@pytest.mark.parametrize(
    "bad_cloud_cfg",
    [
        {"MIGRATION_DATABASE_URL": "mysql://u:p@host/db"},
        {"WORKER_DATABASE_URL": "sqlite:///local.db"},
        {"REGISTRATION_MODE": "invite_only", "REGISTRATION_INVITE_CODE": "short"},
        {"REGISTRATION_MODE": "invite_only"},
        {"REQUIRE_EDGE_PROXY_SECRET": True, "EDGE_PROXY_SECRET": "too-short"},
        {"REQUIRE_EDGE_PROXY_SECRET": True},
    ],
)
def test_cloud_settings_reject_invalid_modes(bad_cloud_cfg):
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            DATABASE_URL="postgresql://u:p@localhost:5432/test_db",
            REDIS_URL="redis://localhost:6379/0",
            **bad_cloud_cfg,
        )


def _fake_request(peer_host: str, headers: dict[str, str]):
    req = MagicMock()
    req.client = MagicMock()
    req.client.host = peer_host
    req.headers = {k.lower(): v for k, v in headers.items()}
    # Match Starlette case-insensitive Headers.get behavior
    class _Headers(dict):
        def get(self, key, default=None):
            return super().get(key.lower(), default)

    req.headers = _Headers({k.lower(): v for k, v in headers.items()})
    req.state = MagicMock()
    req.state.client_ip = None
    return req


def test_render_edge_ip_extraction_ignores_spoofable_headers(monkeypatch):
    cloud_cfg = Settings(
        _env_file=None,
        DATABASE_URL="postgresql://u:p@localhost:5432/test_db",
        REDIS_URL="redis://localhost:6379/0",
        PROXY_TRUST_MODE="render_edge",
        TRUSTED_PROXY_CIDRS="10.0.0.0/8,127.0.0.1/32",
        EDGE_PROXY_SECRET="e" * 24,
    )
    import app.core.rate_limiter as rl_mod

    monkeypatch.setattr(rl_mod, "settings", cloud_cfg)

    # Direct Render request with forged X-Real-IP & X-Vercel-Forwarded-For must use True-Client-IP
    req_direct = _fake_request(
        "10.20.1.5",
        {
            "True-Client-IP": "198.51.100.77",
            "X-Real-IP": "9.9.9.9",
            "X-Vercel-Forwarded-For": "8.8.8.8",
            "X-Forwarded-For": "7.7.7.7, 198.51.100.77",
        },
    )
    assert extract_client_ip(req_direct) == "198.51.100.77"

    # Without True-Client-IP/CF-Connecting-IP, falls back to rightmost untrusted X-Forwarded-For
    req_xff = _fake_request(
        "10.20.1.5",
        {
            "X-Real-IP": "9.9.9.9",
            "X-Forwarded-For": "1.1.1.1, 203.0.113.45, 10.20.1.5",
        },
    )
    assert extract_client_ip(req_xff) == "203.0.113.45"

    # Authenticated shared edge secret honors X-Vercel-Forwarded-For
    req_edge = _fake_request(
        "10.20.1.5",
        {
            "True-Client-IP": "76.76.21.99",
            "X-Vercel-Forwarded-For": "198.51.100.99",
            "X-Edge-Proxy-Secret": "e" * 24,
        },
    )
    assert extract_client_ip(req_edge) == "198.51.100.99"

    # Authenticated shared edge secret honors X-Vercel-Forwarded-For even if LB peer is outside RFC1918
    req_edge_cgnat = _fake_request(
        "100.64.1.25",
        {
            "True-Client-IP": "76.76.21.99",
            "X-Vercel-Forwarded-For": "::ffff:198.51.100.99, 76.76.21.99",
            "X-Edge-Proxy-Secret": "e" * 24,
        },
    )
    assert extract_client_ip(req_edge_cgnat) == "198.51.100.99"

    # Untrusted peer without matching secret cannot spoof any forwarding header
    req_untrusted = _fake_request(
        "203.0.113.10",
        {
            "True-Client-IP": "1.1.1.1",
            "X-Forwarded-For": "2.2.2.2",
            "X-Vercel-Forwarded-For": "3.3.3.3",
            "X-Edge-Proxy-Secret": "wrong-secret",
        },
    )
    assert extract_client_ip(req_untrusted) == "203.0.113.10"


def test_require_edge_proxy_secret_blocks_direct_api_but_allows_health(monkeypatch):
    cloud_cfg = Settings(
        _env_file=None,
        APP_ENV="production",
        DATABASE_URL="postgresql://u:p@localhost:5432/test_db",
        REDIS_URL="redis://localhost:6379/0",
        CSRF_SECRET_KEY="c" * 32,
        ANALYTICS_HMAC_SECRET="h" * 32,
        EDGE_PROXY_SECRET="s" * 32,
        REQUIRE_EDGE_PROXY_SECRET=True,
        METRICS_ENABLED=False,
    )
    import app.main as main_mod
    import app.core.rate_limiter as rl_mod
    import app.core.dependencies as deps_mod

    monkeypatch.setattr(main_mod, "settings", cloud_cfg)
    monkeypatch.setattr(rl_mod, "settings", cloud_cfg)
    monkeypatch.setattr(deps_mod, "settings", cloud_cfg)
    monkeypatch.setattr(main_mod, "open_db_pool", lambda: None)
    monkeypatch.setattr(main_mod, "close_resources", lambda: None)

    app = create_app()
    edge_headers = {"X-Edge-Proxy-Secret": "s" * 32}
    with TestClient(app) as client:
        assert client.get("/live").status_code == 200
        assert client.get("/metrics").status_code == 403
        assert client.get("/metrics", headers=edge_headers).status_code == 404
        blocked = client.get("/api/v1/auth/me")
        assert blocked.status_code == 403
        assert client.get("/api/v1/auth/me", headers=edge_headers).status_code == 200
        assert client.post("/api/v1/shorten", json={"url": "https://example.com"}).status_code == 403
        assert client.get("/AbCd123", follow_redirects=False).status_code == 403


def test_registration_modes_disabled_and_invite_only(monkeypatch):
    import app.api.v1.auth as auth_api
    import app.core.dependencies as deps_mod
    import app.core.rate_limiter as rl_mod
    import app.main as main_mod

    monkeypatch.setattr(rl_mod, "enforce_rate_limit", lambda *a, **k: None)
    monkeypatch.setattr(main_mod, "open_db_pool", lambda: None)
    monkeypatch.setattr(main_mod, "close_resources", lambda: None)

    disabled_cfg = Settings(
        _env_file=None,
        DATABASE_URL="postgresql://u:p@localhost:5432/test_db",
        REDIS_URL="redis://localhost:6379/0",
        CSRF_SECRET_KEY="u" * 32,
        REGISTRATION_MODE="disabled",
    )
    monkeypatch.setattr(auth_api, "settings", disabled_cfg)
    monkeypatch.setattr(deps_mod, "settings", disabled_cfg)
    monkeypatch.setattr(main_mod, "settings", disabled_cfg)

    with TestClient(create_app()) as client:
        me_resp = client.get("/api/v1/auth/me")
        assert me_resp.status_code == 200
        assert me_resp.json()["registration_mode"] == "disabled"
        csrf = me_resp.json()["csrf_token"]
        reg_resp = client.post(
            "/api/v1/auth/register",
            json={"email": "reviewer@example.com", "password": "VeryStrongPassword123!"},
            headers={"X-CSRF-Token": csrf},
        )
        assert reg_resp.status_code == 403

    invite_cfg = Settings(
        _env_file=None,
        DATABASE_URL="postgresql://u:p@localhost:5432/test_db",
        REDIS_URL="redis://localhost:6379/0",
        CSRF_SECRET_KEY="u" * 32,
        REGISTRATION_MODE="invite_only",
        REGISTRATION_INVITE_CODE="i" * 16,
    )
    monkeypatch.setattr(auth_api, "settings", invite_cfg)
    monkeypatch.setattr(deps_mod, "settings", invite_cfg)
    monkeypatch.setattr(main_mod, "settings", invite_cfg)

    with TestClient(create_app()) as client:
        me_resp = client.get("/api/v1/auth/me")
        assert me_resp.json()["registration_mode"] == "invite_only"
        csrf = me_resp.json()["csrf_token"]

        wrong = client.post(
            "/api/v1/auth/register",
            json={
                "email": "reviewer@example.com",
                "password": "VeryStrongPassword123!",
                "invite_code": "wrong-code",
            },
            headers={"X-CSRF-Token": csrf},
        )
        assert wrong.status_code == 403


def test_embedded_analytics_worker_event_driven_and_stops_cleanly(monkeypatch):
    from app.services.analytics_ingest import notify_analytics_consumer

    worker = AnalyticsWorker(
        db_conninfo="postgresql://u:p@localhost:5432/test_db",
        analytics_redis_url="redis://localhost:6379/0",
        idle_poll_seconds=60.0,
        backlog_metrics_enabled=False,
    )
    process_calls: list[tuple[int, bool]] = []
    backlog_calls = 0

    monkeypatch.setattr(worker, "ensure_group", lambda: None)

    def _fake_process_once(*, block_ms: int = 1000, reclaim_pending: bool = True) -> int:
        process_calls.append((block_ms, reclaim_pending))
        return 0

    def _fake_refresh(*, force: bool = False) -> None:
        nonlocal backlog_calls
        backlog_calls += 1

    monkeypatch.setattr(worker, "process_once", _fake_process_once)
    monkeypatch.setattr(worker, "maybe_prune_retention", lambda *, force=False: 0)
    monkeypatch.setattr(worker, "refresh_backlog_metrics", _fake_refresh)
    monkeypatch.setattr(worker, "close", lambda: None)

    t = threading.Thread(target=worker.run_embedded_loop, daemon=True)
    t.start()
    time.sleep(0.08)
    # Waking via event triggers exactly one additional drain without 60s wait
    notify_analytics_consumer()
    time.sleep(0.08)
    worker.request_stop()
    t.join(timeout=2.0)

    assert not t.is_alive()
    assert process_calls[0] == (0, True)
    assert len(process_calls) >= 2
    assert backlog_calls == 0


def test_vercel_and_render_manifests_enforce_security_and_route_precedence(tmp_path):
    import importlib.util

    repo_root = Path(__file__).resolve().parents[2]
    vercel_path = repo_root / "frontend" / "vercel.json"
    render_path = repo_root / "render.yaml"
    helper_path = repo_root / "scripts" / "init_cloud_env.py"
    if not vercel_path.exists():
        pytest.skip("Repository root manifests are not mounted inside backend-only test image.")

    vercel = json.loads(vercel_path.read_text(encoding="utf-8"))

    headers_by_source = {
        block["source"]: {h["key"]: h["value"] for h in block["headers"]}
        for block in vercel["headers"]
    }
    csp = headers_by_source["/(.*)"]["Content-Security-Policy"]
    assert "unsafe-inline" not in csp
    assert "unsafe-eval" not in csp
    assert "connect-src 'self'" in csp
    assert headers_by_source["/(.*)"]["X-Frame-Options"] == "DENY"
    assert "no-store" in headers_by_source["/api/(.*)"]["Cache-Control"]
    assert "immutable" in headers_by_source["/assets/(.*)"]["Cache-Control"]

    rewrites = vercel["rewrites"]
    assert rewrites[-1] == {"source": "/(.*)", "destination": "/index.html"}
    api_rule = next(r for r in rewrites if r["source"] == "/api/:path*")
    assert api_rule["destination"] == "/api/proxy?__vp=/api/:path*"
    code_rule = next(r for r in rewrites if r["source"].startswith("/:code("))
    assert code_rule["destination"] == "/api/proxy?__vp=/:code"
    inner = code_rule["source"][len("/:code("):-1]
    pattern = re.compile(f"^/{inner}$")

    proxy_js_path = repo_root / "frontend" / "api" / "proxy.js"
    assert proxy_js_path.exists()
    proxy_js = proxy_js_path.read_text(encoding="utf-8")
    assert "X-Edge-Proxy-Secret" in proxy_js
    assert "X-Vercel-Forwarded-For" in proxy_js
    assert 'redirect: "manual"' in proxy_js
    assert "getSetCookie" in proxy_js

    for short in ("AbC1234", "my-alias", "apisauce", "login-demo", "healthcheck"):
        assert pattern.fullmatch(f"/{short}"), f"Expected short code /{short} to proxy to backend"

    for reserved in ("/api", "/login", "/register", "/dashboard", "/links", "/analytics", "/account", "/settings", "/health", "/ready", "/live", "/metrics", "/docs", "/robots.txt", "/assets/app.js"):
        assert not pattern.fullmatch(reserved), f"Reserved path {reserved} must not match short-code rewrite"

    render_text = render_path.read_text(encoding="utf-8")
    assert "plan: free" in render_text
    assert "METRICS_ENABLED" in render_text
    assert "PROXY_TRUST_MODE" in render_text
    assert "REGISTRATION_MODE" in render_text

    spec = importlib.util.spec_from_file_location("init_cloud_env", helper_path)
    helper = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(helper)

    tmp_vercel = tmp_path / "vercel.json"
    tmp_vercel.write_text(
        json.dumps(
            {
                "rewrites": [
                    {"source": "/api/:path*", "destination": "https://YOUR_RENDER_SERVICE.onrender.com/api/:path*"},
                    {"source": "/health", "destination": "https://YOUR_RENDER_SERVICE.onrender.com/health"},
                    {"source": "/ready", "destination": "https://YOUR_RENDER_SERVICE.onrender.com/ready"},
                    {"source": "/live", "destination": "https://YOUR_RENDER_SERVICE.onrender.com/live"},
                    {"source": "/:code", "destination": "https://YOUR_RENDER_SERVICE.onrender.com/:code"},
                ]
            }
        ),
        encoding="utf-8",
    )
    updated_count = helper.update_vercel_backend_origin(tmp_vercel, "https://demo-api.onrender.com/")
    assert updated_count >= 5
    assert "https://demo-api.onrender.com/api/:path*" in tmp_vercel.read_text(encoding="utf-8")
    with pytest.raises(ValueError):
        helper.update_vercel_backend_origin(tmp_vercel, "http://insecure.onrender.com")

    secrets_dict = helper.generate_cloud_secrets()
    assert len(secrets_dict["CSRF_SECRET_KEY"]) >= 32
    assert len(secrets_dict["ANALYTICS_HMAC_SECRET"]) >= 32
    assert len(secrets_dict["EDGE_PROXY_SECRET"]) >= 32
    assert secrets_dict["CSRF_SECRET_KEY"] != secrets_dict["ANALYTICS_HMAC_SECRET"]


def test_analytics_connect_timeout_preserves_local_and_adapts_single_endpoint(monkeypatch):
    monkeypatch.delenv("RATE_LIMIT_REDIS_URL", raising=False)
    monkeypatch.delenv("ANALYTICS_REDIS_URL", raising=False)
    monkeypatch.delenv("ANALYTICS_REDIS_CONNECT_TIMEOUT_SECONDS", raising=False)

    local_split = Settings(
        _env_file=None,
        DATABASE_URL="postgresql://u:p@localhost:5432/test_db",
        REDIS_URL="redis://redis:6379/0",
        ANALYTICS_REDIS_URL="redis://redis-analytics:6379/0",
        REDIS_SOCKET_TIMEOUT_SECONDS=2.0,
        ANALYTICS_INGEST_TIMEOUT_SECONDS=0.35,
    )
    assert local_split.effective_analytics_connect_timeout_seconds == 0.35
    assert local_split.effective_analytics_socket_timeout_seconds == 0.35
    assert local_split.effective_health_check_redis_cache_ttl_seconds == 0.0

    # Even without optional timeout env vars, render_edge + rediss:// picks up safe cloud defaults
    render_minimal = Settings(
        _env_file=None,
        DATABASE_URL="postgresql://u:p@localhost:5432/test_db",
        REDIS_URL="rediss://default:pass@upstash.io:6379",
        PROXY_TRUST_MODE="render_edge",
    )
    assert render_minimal.effective_redis_socket_timeout_seconds == 5.0
    assert render_minimal.effective_analytics_socket_timeout_seconds == 2.5
    assert render_minimal.effective_analytics_connect_timeout_seconds == 5.0
    assert render_minimal.effective_health_check_redis_cache_ttl_seconds == 60.0

    shared_cloud = Settings(
        _env_file=None,
        DATABASE_URL="postgresql://u:p@localhost:5432/test_db",
        REDIS_URL="rediss://default:pass@upstash.io:6379",
        REDIS_SOCKET_TIMEOUT_SECONDS=5.0,
        ANALYTICS_INGEST_TIMEOUT_SECONDS=2.0,
    )
    assert shared_cloud.effective_analytics_connect_timeout_seconds == 5.0
    assert shared_cloud.effective_analytics_socket_timeout_seconds == 2.0

    explicit_cloud = Settings(
        _env_file=None,
        DATABASE_URL="postgresql://u:p@localhost:5432/test_db",
        REDIS_URL="rediss://default:pass@upstash.io:6379",
        REDIS_SOCKET_TIMEOUT_SECONDS=5.0,
        ANALYTICS_REDIS_CONNECT_TIMEOUT_SECONDS=7.5,
        ANALYTICS_INGEST_TIMEOUT_SECONDS=2.0,
    )
    assert explicit_cloud.effective_analytics_connect_timeout_seconds == 7.5


def test_health_check_redis_cache_respects_ttl_invalidation_and_never_falsifies(monkeypatch):
    import app.api.health as health_mod

    cloud_cfg = Settings(
        _env_file=None,
        DATABASE_URL="postgresql://u:p@localhost:5432/test_db",
        REDIS_URL="rediss://default:pass@upstash.io:6379",
        REDIS_SOCKET_TIMEOUT_SECONDS=5.0,
        ANALYTICS_INGEST_TIMEOUT_SECONDS=2.0,
        HEALTH_CHECK_REDIS_CACHE_TTL_SECONDS=60.0,
    )
    ping_calls = {"analytics": 0, "redis": 0}
    analytics_should_timeout = False

    class _FakeAnalyticsRedis:
        def ping(self):
            ping_calls["analytics"] += 1
            if analytics_should_timeout:
                raise TimeoutError("simulated cross-region analytics timeout")
            return True

    class _FakeSharedRedis:
        def ping(self):
            ping_calls["redis"] += 1
            return True

    class _FakeDbConn:
        def cursor(self):
            cur = MagicMock()
            cur.__enter__.return_value = cur
            cur.__exit__.return_value = False
            cur.fetchone.return_value = (1,)
            return cur

    class _FakeDbCtx:
        def __enter__(self):
            return _FakeDbConn()

        def __exit__(self, *_a):
            return False

    monkeypatch.setattr(health_mod, "settings", cloud_cfg)
    monkeypatch.setattr(health_mod, "analytics_redis_client", _FakeAnalyticsRedis())
    monkeypatch.setattr(health_mod, "redis_client", _FakeSharedRedis())
    monkeypatch.setattr(health_mod, "rate_limit_redis_client", _FakeSharedRedis())
    monkeypatch.setattr(health_mod, "get_db_connection", lambda: _FakeDbCtx())
    monkeypatch.setattr(health_mod, "are_migrations_current", lambda _c: True)
    health_mod.invalidate_redis_health_cache()

    first = health_mod._evaluate_readiness()
    second = health_mod._evaluate_readiness()
    assert first.status == "healthy"
    assert second.status == "healthy"
    # Second probe hit the 60s readiness cache instead of pinging Upstash again
    assert ping_calls["analytics"] == 1

    # Simulate live runtime failure -> invalidates cache immediately so degraded state is reported truthfully
    analytics_should_timeout = True
    health_mod.invalidate_redis_health_cache()
    degraded = health_mod._evaluate_readiness()
    assert degraded.status == "degraded"
    assert degraded.services["analytics"] == "degraded"
    assert degraded.services["redis"] == "healthy"
    assert ping_calls["analytics"] == 2
    health_mod.invalidate_redis_health_cache()


def test_shared_single_endpoint_analytics_timeout_never_reports_false_healthy(monkeypatch):
    import app.api.health as health_mod

    monkeypatch.delenv("RATE_LIMIT_REDIS_URL", raising=False)
    monkeypatch.delenv("ANALYTICS_REDIS_URL", raising=False)
    cloud_cfg = Settings(
        _env_file=None,
        DATABASE_URL="postgresql://u:p@localhost:5432/test_db",
        REDIS_URL="rediss://default:pass@upstash.io:6379",
        HEALTH_CHECK_REDIS_CACHE_TTL_SECONDS=60.0,
    )
    fake_analytics = MagicMock()
    fake_analytics.ping.side_effect = TimeoutError("analytics handshake timed out")
    fake_cache = MagicMock()
    fake_cache.ping.return_value = True

    monkeypatch.setattr(health_mod, "settings", cloud_cfg)
    monkeypatch.setattr(health_mod, "analytics_redis_client", fake_analytics)
    monkeypatch.setattr(health_mod, "redis_client", fake_cache)
    monkeypatch.setattr(health_mod, "rate_limit_redis_client", fake_cache)
    # Match un-mocked ID tuple check to exercise shared-endpoint single-ping branch
    monkeypatch.setattr(
        health_mod,
        "_BASE_REDIS_CLIENT_IDS",
        (id(fake_cache), id(fake_cache), id(fake_analytics)),
    )
    health_mod.invalidate_redis_health_cache()

    statuses = health_mod._evaluate_redis_statuses()
    assert statuses == {"redis": "healthy", "rate_limiter": "healthy", "analytics": "degraded"}
    fake_analytics.ping.assert_called_once()
    fake_cache.ping.assert_called_once()
    health_mod.invalidate_redis_health_cache()


def test_analytics_ingest_timeout_does_not_fail_redirect_and_invalidates_health(monkeypatch):
    import app.services.analytics_ingest as ingest_mod
    import app.api.health as health_mod
    from datetime import datetime, timezone

    invalidation_calls = 0

    def _track_invalidate():
        nonlocal invalidation_calls
        invalidation_calls += 1

    broken_redis = MagicMock()
    broken_redis.xadd.side_effect = TimeoutError("simulated upstash write timeout")
    monkeypatch.setattr(ingest_mod, "analytics_redis_client", broken_redis)
    monkeypatch.setattr(health_mod, "invalidate_redis_health_cache", _track_invalidate)

    snap = ingest_mod.ClickEventSnapshot(
        url_id=42,
        occurred_at=datetime.now(timezone.utc),
        client_ip="198.51.100.1",
        raw_referer="https://referrer.example/path",
        raw_user_agent="Mozilla/5.0",
        is_prefetch=False,
    )
    ok = ingest_mod.submit_click_snapshot(snap)
    assert ok is False
    assert invalidation_calls >= 1


def test_reconcile_role_sql_under_non_superuser_omits_privileged_flags():
    from app.core.exceptions import MigrationError
    from app.db.migrate import _reconcile_role

    class _FakeCursor:
        def __init__(self, responses):
            self._responses = list(responses)
            self.executed: list[str] = []

        def execute(self, query, _params=None):
            if hasattr(query, "as_string"):
                self.executed.append(query.as_string(None))
            else:
                self.executed.append(str(query))

        def fetchone(self):
            return self._responses.pop(0) if self._responses else None

    # 1. Existing least-privilege role under non-superuser (e.g. Neon neondb_owner):
    #    must only emit ALTER ROLE ... WITH PASSWORD ..., never NOSUPERUSER/NOREPLICATION/NOBYPASSRLS.
    cur_alter = _FakeCursor(
        [
            (False, False, False),  # caller: non-superuser
            (False, False, False, True, False, False, False),  # existing target role
            (False, False, False, True, False, False, False),  # post-verify
        ]
    )
    _reconcile_role(cur_alter, "shortener_app", "NewPass123!", inherit=False)
    alter_sql = next(q for q in cur_alter.executed if q.startswith("ALTER ROLE"))
    assert "NOSUPERUSER" not in alter_sql
    assert "NOREPLICATION" not in alter_sql
    assert "NOBYPASSRLS" not in alter_sql
    assert "PASSWORD" in alter_sql

    # 2. First-time CREATE ROLE under non-superuser omits privileged flags and verifies posture.
    cur_create = _FakeCursor(
        [
            (False, False, False),  # caller: non-superuser
            None,  # does not exist yet
            (False, False, False, True, False, False, False),  # post-verify
        ]
    )
    _reconcile_role(cur_create, "shortener_worker", "WkPass123!", inherit=False)
    create_sql = next(q for q in cur_create.executed if q.startswith("CREATE ROLE"))
    assert "LOGIN NOCREATEDB NOCREATEROLE NOINHERIT" in create_sql
    assert "NOSUPERUSER" not in create_sql
    assert "NOREPLICATION" not in create_sql
    assert "NOBYPASSRLS" not in create_sql

    # 3. Drifted non-privileged attributes (createdb/createrole/inherit) are reconciled safely.
    cur_drift = _FakeCursor(
        [
            (False, False, False),
            (False, True, True, False, True, False, False),  # drifted target
            (False, False, False, True, False, False, False),  # post-verify
        ]
    )
    _reconcile_role(cur_drift, "shortener_app", "Pass123!", inherit=False)
    drift_sql = next(q for q in cur_drift.executed if q.startswith("ALTER ROLE"))
    assert "LOGIN" in drift_sql
    assert "NOINHERIT" in drift_sql
    assert "NOCREATEDB" in drift_sql
    assert "NOCREATEROLE" in drift_sql
    assert "NOSUPERUSER" not in drift_sql

    # 4. Existing role with SUPERUSER / REPLICATION / BYPASSRLS fails closed under non-superuser.
    for bad_target, expected_msg in (
        ((True, False, False, True, False, False, False), "SUPERUSER"),
        ((False, False, False, True, False, True, False), "REPLICATION"),
        ((False, False, False, True, False, False, True), "BYPASSRLS"),
    ):
        cur_bad = _FakeCursor([(False, False, False), bad_target])
        with pytest.raises(MigrationError, match=expected_msg):
            _reconcile_role(cur_bad, "shortener_app", "Pass123!", inherit=False)


