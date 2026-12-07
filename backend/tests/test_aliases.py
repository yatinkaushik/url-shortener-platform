from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import re
import uuid

from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from psycopg.errors import UniqueViolation
import pytest

from app.core.alias_validator import (
    ALIAS_MAX_LENGTH,
    is_valid_lookup_code,
    validate_custom_alias,
)
from app.core.exceptions import AliasConflictError
from app.db import url_repository
from app.db.connection import get_db_connection, open_db_pool, rate_limit_redis_client, redis_client
from app.main import app
from app.services import cache as cache_service
from app.services import shortener as shortener_service


def _unique_alias(prefix: str = "alias") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


@pytest.mark.parametrize(
    "valid_alias",
    [
        "abc",
        "AbC",
        "my-link",
        "my_link_2",
        "0-a_B",
        "a" * ALIAS_MAX_LENGTH,
        "A1" + ("-b" * 15),
    ],
)
def test_validate_custom_alias_accepts_valid_inputs(valid_alias):
    assert validate_custom_alias(valid_alias) == valid_alias


@pytest.mark.parametrize(
    "invalid_alias",
    [
        "ab",
        "a" * (ALIAS_MAX_LENGTH + 1),
        "-leading",
        "_leading",
        "trailing-",
        "trailing_",
        "has space",
        "bad/slash",
        "bad.dot",
        "emoji😀ok",
        "bad@char",
    ],
)
def test_validate_custom_alias_rejects_invalid_format_or_length(invalid_alias):
    with pytest.raises(ValueError):
        validate_custom_alias(invalid_alias)


@pytest.mark.parametrize(
    "reserved",
    [
        "api",
        "API",
        "Api",
        "admin",
        "ADMIN",
        "health",
        "HeAlTh",
        "ready",
        "live",
        "docs",
        "redoc",
        "openapi",
        "assets",
        "static",
        "favicon",
        "robots",
        "sitemap",
        "metrics",
        "login",
        "logout",
        "register",
        "shorten",
    ],
)
def test_validate_custom_alias_rejects_reserved_case_insensitively(reserved):
    with pytest.raises(ValueError, match="reserved"):
        validate_custom_alias(reserved)


def test_is_valid_lookup_code_filters_reserved_and_malformed():
    assert is_valid_lookup_code("AbCd123") is True
    assert is_valid_lookup_code("my-custom_1") is True
    assert is_valid_lookup_code("a" * 32) is True
    assert is_valid_lookup_code("Admin") is False
    assert is_valid_lookup_code("API") is False
    assert is_valid_lookup_code("ab") is False
    assert is_valid_lookup_code("-bad") is False
    assert is_valid_lookup_code("bad-") is False
    assert is_valid_lookup_code("bad.ext") is False
    assert is_valid_lookup_code("a" * 33) is False


def test_generate_short_code_skips_reserved_aliases(monkeypatch):
    # "Metrics" (7 chars) is in RESERVED_ALIASES case-insensitively and must be skipped
    reserved_then_ok = iter(list("Metrics" + "Valid99"))
    monkeypatch.setattr(shortener_service.secrets, "choice", lambda _seq: next(reserved_then_ok))
    assert shortener_service.generate_short_code() == "Valid99"


def test_create_custom_alias_raises_conflict_without_retry(monkeypatch):
    def raise_dup(*_args, **_kwargs):
        raise UniqueViolation("dup")

    monkeypatch.setattr(shortener_service.url_repository, "insert_short_url", raise_dup)
    with pytest.raises(AliasConflictError):
        shortener_service.create_short_url("https://example.com/", None, custom_alias="taken-alias")


@pytest.fixture(scope="module")
def anyio_backend():
    return "asyncio"


@pytest.fixture(scope="module")
def _lifespan():
    # Open the shared pool without closing it on module exit so later test modules remain connected.
    open_db_pool()
    yield


@pytest.fixture(autouse=True)
def _reset_rate_limits(request):
    if request.node.get_closest_marker("integration") is not None:
        for key in rate_limit_redis_client.keys("ratelimit:*"):
            rate_limit_redis_client.delete(key)
    yield
    if request.node.get_closest_marker("integration") is not None:
        for key in rate_limit_redis_client.keys("ratelimit:*"):
            rate_limit_redis_client.delete(key)


@pytest.mark.integration
@pytest.mark.anyio
async def test_custom_alias_create_redirect_and_query_preservation(_lifespan):
    alias = _unique_alias("promo")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        res = await ac.post(
            "/api/v1/shorten",
            json={
                "url": "https://example.com/landing?utm=test",
                "custom_alias": alias,
                "expires_in_minutes": 60,
            },
        )
        assert res.status_code == 201
        body = res.json()
        assert body["short_code"] == alias
        assert body["short_url"].endswith(f"/{alias}")
        assert body["expires_at"] is not None

        redirect = await ac.get(f"/{alias}", follow_redirects=False)
        assert redirect.status_code == 302
        assert redirect.headers["location"] == "https://example.com/landing?utm=test"


@pytest.mark.integration
@pytest.mark.anyio
async def test_custom_alias_case_sensitivity_and_conflict(_lifespan):
    base = f"Case_{uuid.uuid4().hex[:8]}"
    lower_alias = base.lower()
    upper_alias = base.upper()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        r1 = await ac.post(
            "/api/v1/shorten",
            json={"url": "https://example.com/lower", "custom_alias": lower_alias},
        )
        assert r1.status_code == 201

        # Exact duplicate returns HTTP 409
        r_dup = await ac.post(
            "/api/v1/shorten",
            json={"url": "https://example.com/other", "custom_alias": lower_alias},
        )
        assert r_dup.status_code == 409
        assert "already in use" in r_dup.json()["detail"].lower()

        # Different casing is distinct and resolves independently
        r2 = await ac.post(
            "/api/v1/shorten",
            json={"url": "https://example.com/upper", "custom_alias": upper_alias},
        )
        assert r2.status_code == 201

        res_lower = await ac.get(f"/{lower_alias}", follow_redirects=False)
        res_upper = await ac.get(f"/{upper_alias}", follow_redirects=False)
        assert res_lower.headers["location"] == "https://example.com/lower"
        assert res_upper.headers["location"] == "https://example.com/upper"


@pytest.mark.integration
@pytest.mark.anyio
async def test_custom_alias_collision_with_existing_random_code(_lifespan):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        random_res = await ac.post("/api/v1/shorten", json={"url": "https://example.com/rand"})
        assert random_res.status_code == 201
        existing_code = random_res.json()["short_code"]
        assert re.fullmatch(r"[0-9a-zA-Z]{7}", existing_code)

        conflict_res = await ac.post(
            "/api/v1/shorten",
            json={"url": "https://example.com/hijack", "custom_alias": existing_code},
        )
        assert conflict_res.status_code == 409


@pytest.mark.integration
@pytest.mark.anyio
async def test_custom_alias_validation_errors_http_422(_lifespan):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        for bad_alias in ["", "   ", " ab ", "ab", "a" * 33, "-bad", "bad-", "bad.name", "Admin", "API", "health"]:
            for key in rate_limit_redis_client.keys("ratelimit:*"):
                rate_limit_redis_client.delete(key)
            res = await ac.post(
                "/api/v1/shorten",
                json={"url": "https://example.com/x", "custom_alias": bad_alias},
            )
            assert res.status_code == 422, f"Expected 422 for {bad_alias!r}, got {res.status_code}"

        # Omitted/null custom_alias falls back to random 7-char code
        rand_res = await ac.post(
            "/api/v1/shorten",
            json={"url": "https://example.com/blank-alias", "custom_alias": None},
        )
        assert rand_res.status_code == 201
        assert len(rand_res.json()["short_code"]) == 7


@pytest.mark.integration
@pytest.mark.anyio
async def test_expired_custom_alias_is_not_reused_or_overwritten(_lifespan):
    alias = _unique_alias("exp")
    created_at = datetime.now(timezone.utc) - timedelta(hours=1)
    expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)
    with get_db_connection() as conn:
        conn.execute(
            """
            INSERT INTO urls (short_code, original_url, created_at, expires_at)
            VALUES (%s, %s, %s, %s);
            """,
            (alias, "https://example.com/expired", created_at, expires_at),
        )
        conn.commit()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # Expired alias returns 404 on resolve
        get_res = await ac.get(f"/{alias}", follow_redirects=False)
        assert get_res.status_code == 404

        # Cannot silently overwrite/reuse an existing DB row (append-only DB role + unique constraint)
        post_res = await ac.post(
            "/api/v1/shorten",
            json={"url": "https://example.com/new-target", "custom_alias": alias},
        )
        assert post_res.status_code == 409


@pytest.mark.integration
@pytest.mark.anyio
async def test_negative_cache_invalidated_when_custom_alias_created(_lifespan):
    alias = _unique_alias("neg")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        first_get = await ac.get(f"/{alias}", follow_redirects=False)
        assert first_get.status_code == 404
        assert redis_client.get(f"url:{alias}") == cache_service.NEGATIVE_CACHE_SENTINEL

        created = await ac.post(
            "/api/v1/shorten",
            json={"url": "https://example.com/now-active", "custom_alias": alias},
        )
        assert created.status_code == 201

        second_get = await ac.get(f"/{alias}", follow_redirects=False)
        assert second_get.status_code == 302
        assert second_get.headers["location"] == "https://example.com/now-active"


@pytest.mark.integration
@pytest.mark.anyio
async def test_malformed_and_reserved_paths_skip_database(monkeypatch, _lifespan):
    db_calls = []
    orig_get = url_repository.get_url_by_short_code

    def spy_get(code: str):
        db_calls.append(code)
        return orig_get(code)

    monkeypatch.setattr(shortener_service.url_repository, "get_url_by_short_code", spy_get)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        for path in ["/ab", "/-bad", "/bad.txt", "/Admin", "/API", f"/{'x' * 33}"]:
            res = await ac.get(path, follow_redirects=False)
            assert res.status_code == 404
    assert db_calls == []


@pytest.mark.integration
def test_concurrent_duplicate_custom_alias_race_allows_exactly_one(monkeypatch, _lifespan):
    monkeypatch.setattr("app.main.close_resources", lambda: None)
    alias = _unique_alias("race")
    with TestClient(app) as client:
        def submit(idx: int) -> int:
            r = client.post(
                "/api/v1/shorten",
                json={"url": f"https://example.com/race/{idx}", "custom_alias": alias},
            )
            return r.status_code

        with ThreadPoolExecutor(max_workers=6) as pool:
            statuses = list(pool.map(submit, range(6)))

    assert statuses.count(201) == 1
    assert statuses.count(409) == 5
