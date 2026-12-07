from concurrent.futures import ThreadPoolExecutor
import os
import uuid
from unittest.mock import MagicMock

from httpx import ASGITransport, AsyncClient
import psycopg
from psycopg.errors import InsufficientPrivilege
import pytest

from app.core.config import settings
from app.db import url_repository
from app.db.connection import open_db_pool, rate_limit_redis_client, redis_client
from app.main import app
from app.services import cache as cache_service
from app.services import shortener as shortener_service


def _clear_rate_limits():
    for key in rate_limit_redis_client.keys("ratelimit:*"):
        rate_limit_redis_client.delete(key)


async def _register_client(client: AsyncClient, prefix: str = "acct") -> dict:
    csrf = (await client.get("/api/v1/auth/csrf")).json()["csrf_token"]
    res = await client.post(
        "/api/v1/auth/register",
        json={"email": f"{prefix}.{uuid.uuid4().hex[:10]}@example.com", "password": "OwnerTestPassword-2026!"},
        headers={"X-CSRF-Token": csrf},
    )
    assert res.status_code == 201, res.text
    return {"csrf": res.json()["csrf_token"]}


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


@pytest.mark.integration
@pytest.mark.anyio
async def test_client_supplied_owner_id_rejected_and_anonymous_unclaimed(_pool):
    async with (
        AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost:8081") as guest,
        AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost:8081") as user_a,
    ):
        # Guest link creation remains anonymous
        anon_res = await guest.post("/api/v1/shorten", json={"url": "https://example.com/anon"})
        assert anon_res.status_code == 201
        assert anon_res.json()["is_owned"] is False
        anon_code = anon_res.json()["short_code"]

        # Reject forged owner_id / user_id
        for forged_key in ("owner_id", "user_id"):
            bad = await guest.post(
                "/api/v1/shorten",
                json={"url": "https://example.com/forged", forged_key: 1},
            )
            assert bad.status_code == 422

        # Authenticated user cannot view or mutate anonymous link
        state_a = await _register_client(user_a, "owner")
        assert (await user_a.get(f"/api/v1/links/{anon_code}")).status_code == 404
        assert (
            await user_a.patch(
                f"/api/v1/links/{anon_code}",
                json={"title": "Hijack"},
                headers={"X-CSRF-Token": state_a["csrf"]},
            )
        ).status_code == 404
        assert (
            await user_a.delete(
                f"/api/v1/links/{anon_code}",
                headers={"X-CSRF-Token": state_a["csrf"]},
            )
        ).status_code == 404
        assert (await guest.get(f"/{anon_code}", follow_redirects=False)).status_code == 302


@pytest.mark.integration
@pytest.mark.anyio
async def test_cross_account_isolation_search_filter_pagination_and_lifecycle(_pool):
    alias_a = f"ownA-{uuid.uuid4().hex[:6]}"
    async with (
        AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost:8081") as client_a,
        AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost:8081") as client_b,
    ):
        state_a = await _register_client(client_a, "userA")
        state_b = await _register_client(client_b, "userB")

        # User A creates an owned link with title and custom alias
        create_a = await client_a.post(
            "/api/v1/shorten",
            json={
                "url": "https://example.com/a-v1",
                "custom_alias": alias_a,
                "title": "Alpha 100% Docs",
                "expires_in_minutes": 60,
            },
            headers={"X-CSRF-Token": state_a["csrf"]},
        )
        assert create_a.status_code == 201
        assert create_a.json()["is_owned"] is True
        assert create_a.json()["title"] == "Alpha 100% Docs"
        # Account-owned links bypass positive cache for strict mutability consistency
        assert redis_client.get(f"url:{alias_a}") is None

        # User B gets 404 on User A's link and does not see it in list
        assert (await client_b.get(f"/api/v1/links/{alias_a}")).status_code == 404
        assert (
            await client_b.patch(
                f"/api/v1/links/{alias_a}",
                json={"url": "https://example.com/evil"},
                headers={"X-CSRF-Token": state_b["csrf"]},
            )
        ).status_code == 404
        assert (
            await client_b.delete(
                f"/api/v1/links/{alias_a}",
                headers={"X-CSRF-Token": state_b["csrf"]},
            )
        ).status_code == 404
        list_b = (await client_b.get("/api/v1/links")).json()
        assert list_b["counts"]["total"] == 0 and list_b["items"] == []

        # Create 2nd link for User A so pagination & search work cleanly
        second = await client_a.post(
            "/api/v1/shorten",
            json={"url": "https://example.com/second", "title": "Beta Entry"},
            headers={"X-CSRF-Token": state_a["csrf"]},
        )
        assert second.status_code == 201

        # Search with escaped '%' wildcard only matches "100%"
        search_res = (await client_a.get("/api/v1/links?search=100%25&page=1&page_size=1")).json()
        assert search_res["total"] == 1
        assert search_res["items"][0]["short_code"] == alias_a
        assert search_res["counts"]["total"] == 2
        assert search_res["counts"]["active"] == 2

        # Edit destination & clear expiration, validate unsafe URLs rejected and short_code immutable
        bad_dest = await client_a.patch(
            f"/api/v1/links/{alias_a}",
            json={"url": "http://127.0.0.1/secret"},
            headers={"X-CSRF-Token": state_a["csrf"]},
        )
        assert bad_dest.status_code == 422
        bad_code_edit = await client_a.patch(
            f"/api/v1/links/{alias_a}",
            json={"short_code": "new-code"},
            headers={"X-CSRF-Token": state_a["csrf"]},
        )
        assert bad_code_edit.status_code == 422

        patched = await client_a.patch(
            f"/api/v1/links/{alias_a}",
            json={"url": "https://example.com/a-v2", "clear_expiration": True, "title": "Updated Alpha"},
            headers={"X-CSRF-Token": state_a["csrf"]},
        )
        assert patched.status_code == 200
        assert patched.json()["expires_at"] is None
        redir_v2 = await client_b.get(f"/{alias_a}", follow_redirects=False)
        assert redir_v2.status_code == 302 and redir_v2.headers["location"] == "https://example.com/a-v2"

        # Deactivate -> GET populates negative cache -> redirect returns 404
        deact = await client_a.patch(
            f"/api/v1/links/{alias_a}",
            json={"is_active": False},
            headers={"X-CSRF-Token": state_a["csrf"]},
        )
        assert deact.status_code == 200 and deact.json()["status"] == "deactivated"
        assert (await client_b.get(f"/{alias_a}", follow_redirects=False)).status_code == 404
        assert redis_client.get(f"url:{alias_a}") == cache_service.NEGATIVE_CACHE_SENTINEL

        # Filter by deactivated
        deact_list = (await client_a.get("/api/v1/links?status=deactivated")).json()
        assert [i["short_code"] for i in deact_list["items"]] == [alias_a]

        # Reactivate -> negative cache invalidated immediately -> redirect works
        react = await client_a.patch(
            f"/api/v1/links/{alias_a}",
            json={"is_active": True},
            headers={"X-CSRF-Token": state_a["csrf"]},
        )
        assert react.status_code == 200 and react.json()["status"] == "active"
        assert redis_client.get(f"url:{alias_a}") is None
        redir_back = await client_b.get(f"/{alias_a}", follow_redirects=False)
        assert redir_back.status_code == 302 and redir_back.headers["location"] == "https://example.com/a-v2"

        # Soft delete stops redirects AND blocks alias reuse
        deleted = await client_a.delete(
            f"/api/v1/links/{alias_a}",
            headers={"X-CSRF-Token": state_a["csrf"]},
        )
        assert deleted.status_code == 200
        assert (await client_a.get(f"/api/v1/links/{alias_a}")).status_code == 404
        assert (await client_b.get(f"/{alias_a}", follow_redirects=False)).status_code == 404
        reuse = await client_a.post(
            "/api/v1/shorten",
            json={"url": "https://example.com/reuse", "custom_alias": alias_a},
            headers={"X-CSRF-Token": state_a["csrf"]},
        )
        assert reuse.status_code == 409


@pytest.mark.integration
@pytest.mark.anyio
async def test_redis_cache_failure_during_db_update_still_succeeds(_pool, monkeypatch):
    alias = f"rederr-{uuid.uuid4().hex[:6]}"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost:8081") as ac:
        state = await _register_client(ac, "cachefail")
        r = await ac.post(
            "/api/v1/shorten",
            json={"url": "https://example.com/r1", "custom_alias": alias},
            headers={"X-CSRF-Token": state["csrf"]},
        )
        assert r.status_code == 201

        broken_cache = MagicMock()
        broken_cache.get.side_effect = ConnectionError("cache down")
        broken_cache.set.side_effect = ConnectionError("cache down")
        broken_cache.delete.side_effect = ConnectionError("cache down")
        monkeypatch.setattr(cache_service, "redis_client", broken_cache)

        upd = await ac.patch(
            f"/api/v1/links/{alias}",
            json={"url": "https://example.com/r2"},
            headers={"X-CSRF-Token": state["csrf"]},
        )
        assert upd.status_code == 200
        redir = await ac.get(f"/{alias}", follow_redirects=False)
        assert redir.status_code == 302 and redir.headers["location"] == "https://example.com/r2"


@pytest.mark.integration
def test_concurrent_redirect_and_update_never_serves_stale_positive_cache(_pool):
    from app.db import auth_repository
    from app.core.security import hash_password
    from app.schemas.url import PatchLinkRequest

    user = auth_repository.create_user(
        f"conc.{uuid.uuid4().hex[:8]}@example.com",
        hash_password("ConcurrentPass-2026!"),
    )
    alias = f"conc-{uuid.uuid4().hex[:6]}"
    shortener_service.create_short_url(
        "https://example.com/start",
        None,
        custom_alias=alias,
        owner_id=user["id"],
    )

    def read_loop(_):
        return shortener_service.resolve_short_url(alias)[0]

    with ThreadPoolExecutor(max_workers=6) as pool:
        futs = [pool.submit(read_loop, i) for i in range(10)]
        shortener_service.patch_user_link(
            short_code=alias,
            owner_id=user["id"],
            payload=PatchLinkRequest(url="https://example.com/updated"),
        )
        observed = {f.result() for f in futs}

    assert observed.issubset({"https://example.com/start", "https://example.com/updated"})
    assert redis_client.get(f"url:{alias}") is None
    assert shortener_service.resolve_short_url(alias)[0] == "https://example.com/updated"


@pytest.mark.integration
def test_runtime_role_column_level_least_privilege_enforced(_pool):
    with psycopg.connect(settings.database_conninfo) as conn:
        with conn.cursor() as cur:
            # Runtime role CANNOT update immutable short_code or owner_id on urls
            for forbidden in (
                "UPDATE urls SET short_code = 'Xyz1234' WHERE id = -1;",
                "UPDATE urls SET owner_id = 1 WHERE id = -1;",
                "DELETE FROM users WHERE id = -1;",
                "DELETE FROM urls WHERE id = -1;",
            ):
                with pytest.raises(InsufficientPrivilege):
                    cur.execute(forbidden)
                conn.rollback()
