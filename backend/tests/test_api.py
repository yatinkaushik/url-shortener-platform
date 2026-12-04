import re
import pytest
from httpx import ASGITransport, AsyncClient

from app.db.connection import redis_client
from app.main import app, lifespan


@pytest.fixture(scope="module")
def anyio_backend():
    return "asyncio"


@pytest.fixture(scope="module", autouse=True)
async def initialize_app_lifespan():
    """Trigger FastAPI lifespan (migrations + pools) during integration tests."""
    async with lifespan(app):
        yield


@pytest.mark.integration
@pytest.mark.anyio
async def test_root_endpoint():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        response = await ac.get("/")
    assert response.status_code == 200
    assert response.json()["version"] == "1.0.0"


@pytest.mark.integration
@pytest.mark.anyio
async def test_health_check():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        response = await ac.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "healthy"
    assert data["services"]["database"] == "healthy"
    assert data["services"]["migrations"] == "healthy"
    assert data["services"]["redis"] == "healthy"


@pytest.mark.integration
@pytest.mark.anyio
async def test_liveness_and_readiness_endpoints():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        live = await ac.get("/live")
        ready = await ac.get("/ready")
    assert live.status_code == 200 and live.json() == {"status": "alive"}
    assert ready.status_code == 200 and ready.json()["status"] == "healthy"


@pytest.mark.integration
@pytest.mark.anyio
async def test_shorten_and_redirect_flow():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        payload = {"url": "https://example.com/test-endpoint"}
        res = await ac.post("/api/v1/shorten", json=payload)
        assert res.status_code == 201
        data = res.json()
        short_code = data["short_code"]
        assert re.fullmatch(r"[0-9a-zA-Z]{7}", short_code)

        # First redirect hits write-through cache
        redirect_res = await ac.get(f"/{short_code}", follow_redirects=False)
        assert redirect_res.status_code == 302
        assert redirect_res.headers["location"] == "https://example.com/test-endpoint"
        assert redirect_res.headers["x-cache"] == "HIT"

        # Evict cache -> MISS -> repopulate -> HIT
        redis_client.delete(f"url:{short_code}")
        miss_res = await ac.get(f"/{short_code}", follow_redirects=False)
        assert miss_res.status_code == 302
        assert miss_res.headers["x-cache"] == "MISS"

        hit_res = await ac.get(f"/{short_code}", follow_redirects=False)
        assert hit_res.status_code == 302
        assert hit_res.headers["x-cache"] == "HIT"


@pytest.mark.integration
@pytest.mark.anyio
async def test_invalid_url_validation():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        res = await ac.post("/api/v1/shorten", json={"url": "ftp://bad-url.com"})
        assert res.status_code == 422


@pytest.mark.integration
@pytest.mark.anyio
async def test_excessive_expiration_validation():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        res = await ac.post(
            "/api/v1/shorten",
            json={"url": "https://example.com/too-long", "expires_in_minutes": 999999999},
        )
        assert res.status_code == 422


@pytest.mark.integration
@pytest.mark.anyio
async def test_nonexistent_url_returns_404():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        res = await ac.get("/nonEx1st", follow_redirects=False)
        assert res.status_code == 404
        res_valid_missing = await ac.get("/NoCode9", follow_redirects=False)
        assert res_valid_missing.status_code == 404
