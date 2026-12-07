import os
import time
import uuid

from httpx import ASGITransport, AsyncClient
import psycopg
import pytest

from app.core.config import Settings, settings
from app.core.security import (
    DUMMY_PASSWORD_HASH,
    hash_password,
    hash_session_token,
    issue_session_csrf_token,
    normalize_email,
    validate_email_address,
    validate_password_policy,
    verify_csrf_token,
    verify_password,
)
from app.db import auth_repository
from app.db.connection import get_db_connection, open_db_pool, rate_limit_redis_client
from app.main import app


def _unique_email(prefix: str = "user") -> str:
    return f"{prefix}.{uuid.uuid4().hex[:10]}@example.com"


def _clear_rate_limits():
    for key in rate_limit_redis_client.keys("ratelimit:*"):
        rate_limit_redis_client.delete(key)


@pytest.fixture(scope="module")
def anyio_backend():
    return "asyncio"


@pytest.fixture(scope="module")
def _pool():
    open_db_pool()
    yield


@pytest.fixture(autouse=True)
def _clean_rl(request):
    if request.node.get_closest_marker("integration") is not None:
        _clear_rate_limits()
    yield
    if request.node.get_closest_marker("integration") is not None:
        _clear_rate_limits()


def test_email_normalization_and_syntax_validation():
    assert normalize_email("  Alice.Test+1@Example.COM ") == "alice.test+1@example.com"
    assert validate_email_address("  Bob@Example.org ") == "bob@example.org"
    for bad in ["not-an-email", "@example.com", "a@b", "a..b@example.com", ".a@example.com", "bad\n@example.com"]:
        with pytest.raises(ValueError):
            validate_email_address(bad)


def test_password_policy_and_argon2id_hashing():
    with pytest.raises(ValueError, match="at least 12"):
        validate_password_policy("short123456")
    with pytest.raises(ValueError, match="not exceed 128"):
        validate_password_policy("x" * 129)

    long_pwd = "correct horse battery staple " * 3 + "1234"
    assert len(long_pwd) < 128
    digest = hash_password(long_pwd)
    assert digest.startswith("$argon2id$")
    assert long_pwd not in digest
    assert verify_password(digest, long_pwd) is True
    assert verify_password(digest, long_pwd[:-1]) is False


def test_csrf_token_ttl_and_session_binding():
    now_ts = int(time.time())
    sid_a = uuid.uuid4()
    sid_b = uuid.uuid4()
    tok_a = issue_session_csrf_token(sid_a, "secretA", now_ts=now_ts)
    assert verify_csrf_token(tok_a, session_id=sid_a, csrf_secret="secretA", now_ts=now_ts) is True
    # Cross-session rejected
    assert verify_csrf_token(tok_a, session_id=sid_b, csrf_secret="secretB", now_ts=now_ts) is False
    # Tampered rejected
    assert verify_csrf_token(tok_a[:-4] + "0000", session_id=sid_a, csrf_secret="secretA", now_ts=now_ts) is False
    # Expired rejected
    assert (
        verify_csrf_token(
            tok_a,
            session_id=sid_a,
            csrf_secret="secretA",
            now_ts=now_ts + settings.CSRF_TOKEN_TTL_SECONDS + 5,
        )
        is False
    )


def test_production_settings_enforce_strong_csrf_and_secure_cookies():
    with pytest.raises(ValueError, match="CSRF_SECRET_KEY"):
        Settings(
            _env_file=None,
            APP_ENV="production",
            DATABASE_URL="postgresql://u:p@localhost:5432/db",
            REDIS_URL="redis://localhost:6379/0",
            CSRF_SECRET_KEY="too-short",
        )
    with pytest.raises(ValueError, match="COOKIE_SECURE"):
        Settings(
            _env_file=None,
            APP_ENV="production",
            DATABASE_URL="postgresql://u:p@localhost:5432/db",
            REDIS_URL="redis://localhost:6379/0",
            CSRF_SECRET_KEY="a" * 40,
            COOKIE_SECURE=False,
        )


@pytest.mark.integration
@pytest.mark.anyio
async def test_register_duplicate_email_cookie_security_and_no_secret_leak(_pool):
    email = _unique_email("reg")
    pwd = "SuperSecure-Passphrase-2026!"
    base_origin = settings.SHORT_BASE_URL
    async with AsyncClient(transport=ASGITransport(app=app), base_url=base_origin) as ac:
        csrf_res = await ac.get("/api/v1/auth/csrf")
        assert csrf_res.status_code == 200
        assert "no-store" in csrf_res.headers["cache-control"]
        pre_csrf = csrf_res.json()["csrf_token"]

        reg = await ac.post(
            "/api/v1/auth/register",
            json={"email": f"  {email.upper()}  ", "password": pwd},
            headers={"X-CSRF-Token": pre_csrf, "Origin": base_origin},
        )
        assert reg.status_code == 201
        assert "no-store" in reg.headers["cache-control"]
        body = reg.json()
        assert body["authenticated"] is True
        assert body["user"]["email"] == email
        assert "password" not in reg.text.lower()
        assert "token_hash" not in reg.text

        set_cookie = reg.headers.get("set-cookie", "")
        assert "httponly" in set_cookie.lower()
        assert "samesite=lax" in set_cookie.lower()
        assert "path=/" in set_cookie.lower()
        raw_session = ac.cookies.get(settings.SESSION_COOKIE_NAME)
        assert raw_session and raw_session not in reg.text

        # DB stores Argon2id hash and SHA-256 token digest (never plaintext)
        user_row = auth_repository.get_user_by_email(email)
        assert user_row["password_hash"].startswith("$argon2id$")
        assert user_row["password_hash"] != pwd
        assert auth_repository.get_active_session_by_token_hash(hash_session_token(raw_session)) is not None

        # Duplicate normalized email rejected with 409 (using fresh client/csrf)
        _clear_rate_limits()
        async with AsyncClient(transport=ASGITransport(app=app), base_url=base_origin) as ac2:
            c2 = (await ac2.get("/api/v1/auth/csrf")).json()["csrf_token"]
            dup = await ac2.post(
                "/api/v1/auth/register",
                json={"email": email.upper(), "password": pwd},
                headers={"X-CSRF-Token": c2, "Origin": base_origin},
            )
            assert dup.status_code == 409


@pytest.mark.integration
@pytest.mark.anyio
async def test_login_enumeration_defense_and_session_rotation(_pool, monkeypatch):
    email = _unique_email("login")
    pwd = "AnotherStrongPassword-2026"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost:8081") as ac:
        csrf1 = (await ac.get("/api/v1/auth/csrf")).json()["csrf_token"]
        r = await ac.post(
            "/api/v1/auth/register",
            json={"email": email, "password": pwd},
            headers={"X-CSRF-Token": csrf1},
        )
        assert r.status_code == 201
        first_cookie = ac.cookies.get(settings.SESSION_COOKIE_NAME)
        sess1_csrf = r.json()["csrf_token"]

        # Re-login rotates session cookie and revokes previous session (session fixation defense)
        relogin = await ac.post(
            "/api/v1/auth/login",
            json={"email": email.upper(), "password": pwd},
            headers={"X-CSRF-Token": sess1_csrf},
        )
        assert relogin.status_code == 200
        second_cookie = ac.cookies.get(settings.SESSION_COOKIE_NAME)
        assert second_cookie and second_cookie != first_cookie
        assert auth_repository.get_active_session_by_token_hash(hash_session_token(first_cookie)) is None

    # Enumeration / timing check: unknown email triggers dummy Argon2id verify and identical 401
    import app.services.auth as auth_svc

    dummy_calls = []
    orig_verify = auth_svc.verify_password

    def spy_verify(h: str, p: str) -> bool:
        dummy_calls.append(h == DUMMY_PASSWORD_HASH)
        return orig_verify(h, p)

    monkeypatch.setattr(auth_svc, "verify_password", spy_verify)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost:8081") as anon:
        c = (await anon.get("/api/v1/auth/csrf")).json()["csrf_token"]
        bad_user = await anon.post(
            "/api/v1/auth/login",
            json={"email": _unique_email("nobody"), "password": "WrongPassword-123"},
            headers={"X-CSRF-Token": c},
        )
        bad_pass = await anon.post(
            "/api/v1/auth/login",
            json={"email": email, "password": "WrongPassword-123"},
            headers={"X-CSRF-Token": c},
        )
    assert bad_user.status_code == 401 and bad_pass.status_code == 401
    assert bad_user.json() == bad_pass.json() == {"detail": "Invalid email or password."}
    assert True in dummy_calls


@pytest.mark.integration
@pytest.mark.anyio
async def test_csrf_missing_cross_origin_cross_session_and_logout(_pool):
    email_a = _unique_email("csrfa")
    email_b = _unique_email("csrfb")
    pwd = "CsrfStrongPassword-2026"

    async with (
        AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost:8081") as client_a,
        AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost:8081") as client_b,
    ):
        ca = (await client_a.get("/api/v1/auth/csrf")).json()["csrf_token"]
        cb = (await client_b.get("/api/v1/auth/csrf")).json()["csrf_token"]
        reg_a = await client_a.post(
            "/api/v1/auth/register",
            json={"email": email_a, "password": pwd},
            headers={"X-CSRF-Token": ca},
        )
        reg_b = await client_b.post(
            "/api/v1/auth/register",
            json={"email": email_b, "password": pwd},
            headers={"X-CSRF-Token": cb},
        )
        csrf_a = reg_a.json()["csrf_token"]
        csrf_b = reg_b.json()["csrf_token"]

        # 1. Missing CSRF header on authenticated mutation -> 403
        assert (await client_a.post("/api/v1/shorten", json={"url": "https://example.com/1"})).status_code == 403
        # 2. Cross-session CSRF token (B's token sent with A's cookie) -> 403
        assert (
            await client_a.post(
                "/api/v1/shorten",
                json={"url": "https://example.com/1"},
                headers={"X-CSRF-Token": csrf_b},
            )
        ).status_code == 403
        # 3. Cross-origin Origin/Referer -> 403
        assert (
            await client_a.post(
                "/api/v1/shorten",
                json={"url": "https://example.com/1"},
                headers={"X-CSRF-Token": csrf_a, "Origin": "https://evil.example"},
            )
        ).status_code == 403
        assert (
            await client_a.post(
                "/api/v1/auth/logout",
                headers={"X-CSRF-Token": csrf_a, "Referer": "https://evil.example/attack"},
            )
        ).status_code == 403
        # 4. Pre-login anonymous CSRF rejected once logged in
        assert (
            await client_a.post("/api/v1/auth/logout", headers={"X-CSRF-Token": ca})
        ).status_code == 403

        # 5. Valid logout invalidates session
        out = await client_a.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf_a})
        assert out.status_code == 200 and out.json()["authenticated"] is False
        assert (await client_a.get("/api/v1/auth/sessions")).status_code == 401


@pytest.mark.integration
@pytest.mark.anyio
async def test_change_password_and_session_revocation(_pool):
    email = _unique_email("pwchg")
    pwd1 = "InitialStrongPass-2026"
    pwd2 = "UpdatedStrongPass-2026!"
    async with (
        AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost:8081") as c1,
        AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost:8081") as c2,
    ):
        csrf1 = (await c1.get("/api/v1/auth/csrf")).json()["csrf_token"]
        r1 = await c1.post(
            "/api/v1/auth/register",
            json={"email": email, "password": pwd1},
            headers={"X-CSRF-Token": csrf1},
        )
        assert r1.status_code == 201

        csrf2 = (await c2.get("/api/v1/auth/csrf")).json()["csrf_token"]
        r2 = await c2.post(
            "/api/v1/auth/login",
            json={"email": email, "password": pwd1},
            headers={"X-CSRF-Token": csrf2},
        )
        assert r2.status_code == 200
        tok2 = r2.json()["csrf_token"]

        sessions = (await c2.get("/api/v1/auth/sessions")).json()["sessions"]
        assert len(sessions) == 2

        # Wrong current password -> 401
        bad_chg = await c2.post(
            "/api/v1/auth/change-password",
            json={"current_password": "WrongPassword-999", "new_password": pwd2},
            headers={"X-CSRF-Token": tok2},
        )
        assert bad_chg.status_code == 401

        # Same password rejected -> 422
        same_chg = await c2.post(
            "/api/v1/auth/change-password",
            json={"current_password": pwd1, "new_password": pwd1},
            headers={"X-CSRF-Token": tok2},
        )
        assert same_chg.status_code == 422

        # Valid change rotates current session and revokes c1's old session
        ok_chg = await c2.post(
            "/api/v1/auth/change-password",
            json={"current_password": pwd1, "new_password": pwd2},
            headers={"X-CSRF-Token": tok2},
        )
        assert ok_chg.status_code == 200
        assert (await c1.get("/api/v1/auth/sessions")).status_code == 401
        remaining = (await c2.get("/api/v1/auth/sessions")).json()["sessions"]
        assert len(remaining) == 1 and remaining[0]["is_current"] is True

        # Revoke single session via DELETE
        other_id = remaining[0]["id"]
        del_res = await c2.delete(
            f"/api/v1/auth/sessions/{other_id}",
            headers={"X-CSRF-Token": ok_chg.json()["csrf_token"]},
        )
        assert del_res.status_code == 200
        assert (await c2.get("/api/v1/auth/sessions")).status_code == 401


@pytest.mark.integration
@pytest.mark.anyio
async def test_session_expiry_and_pruning(_pool):
    admin_dsn = os.environ.get("MIGRATION_TEST_DATABASE_URL")
    if not admin_dsn:
        pytest.skip("MIGRATION_TEST_DATABASE_URL not set")

    email = _unique_email("exp")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost:8081") as ac:
        c = (await ac.get("/api/v1/auth/csrf")).json()["csrf_token"]
        reg = await ac.post(
            "/api/v1/auth/register",
            json={"email": email, "password": "ExpiryPassword-2026"},
            headers={"X-CSRF-Token": c},
        )
        assert reg.status_code == 201
        raw = ac.cookies.get(settings.SESSION_COOKIE_NAME)
        th = hash_session_token(raw)

        # Expire idle_expires_at in isolated test DB -> session immediately rejected and prunable
        with get_db_connection() as conn:
            conn.execute(
                "UPDATE user_sessions SET idle_expires_at = NOW() - INTERVAL '1 minute' WHERE token_hash = %s;",
                (th,),
            )
            conn.commit()

        assert (await ac.get("/api/v1/links")).status_code == 401
        pruned = auth_repository.prune_expired_sessions(batch_size=50)
        assert pruned >= 1
        with psycopg.connect(admin_dsn) as conn:
            cnt = conn.execute("SELECT COUNT(*) FROM user_sessions WHERE token_hash = %s;", (th,)).fetchone()[0]
            assert cnt == 0


@pytest.mark.integration
@pytest.mark.anyio
async def test_auth_rate_limits_enforced(_pool):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost:8081") as ac:
        csrf = (await ac.get("/api/v1/auth/csrf")).json()["csrf_token"]
        for i in range(settings.RATE_LIMIT_AUTH_REGISTER_LIMIT):
            r = await ac.post(
                "/api/v1/auth/register",
                json={"email": _unique_email(f"rl{i}"), "password": "RateLimitPass-2026!"},
                headers={"X-CSRF-Token": csrf},
            )
            assert r.status_code == 201
            csrf = r.json()["csrf_token"]
        blocked = await ac.post(
            "/api/v1/auth/register",
            json={"email": _unique_email("rl_over"), "password": "RateLimitPass-2026!"},
            headers={"X-CSRF-Token": csrf},
        )
        assert blocked.status_code == 429
