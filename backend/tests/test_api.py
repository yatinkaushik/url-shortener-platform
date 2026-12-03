import pytest
from httpx import ASGITransport, AsyncClient
from app.main import app, lifespan


@pytest.fixture(scope="session")
def anyio_backend():
    return "asyncio"


@pytest.fixture(scope="session", autouse=True)
async def initialize_app_lifespan():
    """Trigger FastAPI lifespan (opens and closes db_pool) during tests."""
    async with lifespan(app):
        yield


@pytest.mark.anyio
async def test_root_endpoint():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        response = await ac.get("/")
    assert response.status_code == 200
    assert response.json()["version"] == "1.0.0"


@pytest.mark.anyio
async def test_health_check():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        response = await ac.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "healthy"
    assert data["services"]["database"] == "healthy"
    assert data["services"]["redis"] == "healthy"


@pytest.mark.anyio
async def test_shorten_and_redirect_flow():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        payload = {"url": "https://example.com/test-endpoint"}
        res = await ac.post("/api/v1/shorten", json=payload)
        assert res.status_code == 201
        data = res.json()
        short_code = data["short_code"]
        assert len(short_code) == 7

        # Redirect (follow_redirects=False to catch 302)
        redirect_res = await ac.get(f"/{short_code}", follow_redirects=False)
        assert redirect_res.status_code == 302
        assert redirect_res.headers["location"] == "https://example.com/test-endpoint"


@pytest.mark.anyio
async def test_invalid_url_validation():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        res = await ac.post("/api/v1/shorten", json={"url": "ftp://bad-url.com"})
        assert res.status_code == 422


@pytest.mark.anyio
async def test_excessive_expiration_validation():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        res = await ac.post(
            "/api/v1/shorten",
            json={"url": "https://example.com/too-long", "expires_in_minutes": 999999999},
        )
        assert res.status_code == 422


@pytest.mark.anyio
async def test_nonexistent_url_returns_404():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        res = await ac.get("/nonEx1st", follow_redirects=False)
        assert res.status_code == 404
