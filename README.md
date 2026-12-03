# URL Shortener

A containerized URL shortening service built with FastAPI, React + Vite, PostgreSQL 17, Redis 7, and an Nginx reverse-proxy gateway.

## Architecture

- **Nginx Gateway (`nginx`)**: Routes `/api/`, `/health`, and 7-character Base62 short codes (`/[0-9a-zA-Z]{7}`) to the FastAPI backend, and serves the React SPA from the frontend container. Binds to `127.0.0.1:${GATEWAY_PORT:-8081}` by default.
- **Backend (`backend`)**: FastAPI + Uvicorn serving `POST /api/v1/shorten`, `GET /{short_code}`, `GET /health`, and `GET /`. Uses `psycopg_pool` for PostgreSQL and `redis-py` for cache-aside lookups and IP rate limiting.
- **Frontend (`frontend`)**: React + Vite SPA served by Nginx using same-origin relative API requests (`/api/v1/shorten`).
- **Database (`postgres`)**: PostgreSQL 17 storing shortened URLs and optional expiration timestamps.
- **Cache (`redis`)**: Redis 7 (AOF enabled) caching short code lookups and storing rate-limit counters.

## Local Setup (Docker Compose)

1. **Create `.env` from the template:**
   ```bash
   cp .env.example .env
   ```
   Update `POSTGRES_PASSWORD` (and matching percent-encoded password in `DATABASE_URL`) in `.env`.
   - Default database user/name: `urladmin` / `urlshortener`.
   - Default gateway bind: `127.0.0.1:8081` (configurable via `GATEWAY_BIND_IP`, `GATEWAY_PORT`, and `SHORT_BASE_URL`).
   - If `POSTGRES_PASSWORD` contains special characters (`@`, `:`, `/`, `#`, `%`, `!`), either percent-encode it inside `DATABASE_URL` or omit `DATABASE_URL` so the backend constructs the connection string from `POSTGRES_*` variables.

2. **Start all services:**
   ```bash
   docker compose up -d --build
   ```

3. **Access the application:**
   - Web UI: `http://localhost:8081`
   - Health check: `http://localhost:8081/health`
   - Shorten API: `POST http://localhost:8081/api/v1/shorten`

4. **Stop services (preserving database & Redis volumes):**
   ```bash
   docker compose stop
   # or remove containers/networks while keeping named volumes:
   docker compose down
   ```

> **Warning:** Do **not** run `docker compose down -v` unless you intend to permanently delete all PostgreSQL and Redis data.

## Local Frontend Development (Optional)

`frontend/vite.config.js` proxies `/api` and `/health` requests to `http://localhost:8081` (configurable via `VITE_DEV_PROXY_TARGET`):

```bash
cd frontend
npm install
npm run dev
```

## Running Tests in Isolation

- **Backend unit/integration tests:** `backend/tests/test_api.py` requires isolated `DATABASE_URL` and `REDIS_URL` instances so existing records are not mutated.
- **Full-stack isolated verification:** See `tests/docker-compose.test.yml`, `tests/verify_isolated_api.py`, and `tests/verify_browser.py` (uses independent port `18080` and ephemeral containers).
