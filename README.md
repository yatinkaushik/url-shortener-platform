# URL Shortener

A containerized URL shortening service built with FastAPI, React + Vite, PostgreSQL 17, Redis 7, and an Nginx reverse-proxy gateway.

## Architecture Overview

- **Nginx Gateway (`nginx`)**: Binds to `127.0.0.1:${GATEWAY_PORT:-8081}` and proxies `/api/`, `/health`, `/live`, `/ready`, and 7-character Base62 short codes (`/[0-9a-zA-Z]{7}`) to the FastAPI backend while serving the React SPA from `frontend`. Uses Docker's internal DNS resolver (`127.0.0.11`) for dynamic upstream resolution.
- **Backend (`backend`)**: FastAPI + Uvicorn structured into:
  - `app/api/`: Route handlers (`health.py`, `redirect.py`, `v1/urls.py`).
  - `app/core/`: Validated `Settings` (`config.py`), shared domain exceptions & global handlers (`exceptions.py`), URL log sanitizer (`logging.py`), and IP rate limiter (`rate_limiter.py`).
  - `app/db/`: Connection pool & Redis client (`connection.py`), versioned SQL migration runner (`migrate.py`), and PostgreSQL data access (`url_repository.py`).
  - `app/schemas/`: Pydantic request/response contracts (`url.py`).
  - `app/services/`: Business logic (`shortener.py`) and Redis cache-aside helpers (`cache.py`).
- **Frontend (`frontend`)**: React 19 + Vite 8 SPA served by Nginx using same-origin relative API requests (`/api/v1/shorten`).
- **PostgreSQL 17 (`postgres`) & Redis 7 (`redis`)**: Persistent URL mappings (versioned via SQL migrations) and Redis cache/rate-limit state.

## Directory Structure

```text
.
├── .env.example
├── .gitignore
├── docker-compose.yml
├── backend/
│   ├── Dockerfile              # Multi-target: `runtime` (prod) and `test`
│   ├── pyproject.toml
│   ├── requirements.txt        # Pinned production runtime dependencies
│   ├── requirements-dev.txt    # Pinned test, coverage, and pip-audit tools
│   ├── migrations/
│   │   ├── 0001_initial_schema.sql
│   │   └── 0002_optimize_indexes_and_constraints.sql
│   ├── app/
│   │   ├── main.py
│   │   ├── api/
│   │   ├── core/
│   │   ├── db/
│   │   ├── schemas/
│   │   └── services/
│   └── tests/                  # Unit, migration, and isolated API tests
├── frontend/
│   ├── Dockerfile
│   ├── package.json
│   ├── package-lock.json
│   └── src/
├── nginx/
│   └── nginx.conf
└── tests/                      # Full-stack isolated compose + E2E verification scripts
```

## Environment Configuration

Copy `.env.example` to `.env` and update credentials before starting:

```bash
cp .env.example .env
```

Key settings (all documented in `.env.example`):
- **Database:** `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `DATABASE_URL`, `DB_POOL_MIN_SIZE`, `DB_POOL_MAX_SIZE`, `DB_POOL_TIMEOUT_SECONDS`, `DB_CONNECT_TIMEOUT_SECONDS`.
  - Special characters in `POSTGRES_PASSWORD` (`@`, `:`, `/`, `#`, `%`, `!`) must either be percent-encoded inside `DATABASE_URL`, or omit `DATABASE_URL` so `Settings.database_conninfo` percent-encodes `POSTGRES_*` automatically.
- **Redis:** `REDIS_URL`, `REDIS_SOCKET_TIMEOUT_SECONDS`.
- **Gateway & URL:** `GATEWAY_BIND_IP` (`127.0.0.1`), `GATEWAY_PORT` (`8081`), `SHORT_BASE_URL` (`http://localhost:8081`), `CORS_ORIGINS`.
- **Runtime & Limits:** `APP_ENV` (`development` | `testing` | `production`; disables `/docs` & `/redoc` in `production`), `DEFAULT_CACHE_TTL_SECONDS`, `SHORT_CODE_LENGTH`, `MAX_SHORT_CODE_RETRIES`, `MAX_EXPIRATION_MINUTES`, `RUN_MIGRATIONS_ON_STARTUP`.

## Local Startup Commands

```bash
# Build and start all 5 services (waits for health checks)
docker compose up -d --build --wait

# Check container status and port bindings
docker compose ps

# Access primary endpoints
# Web UI:      http://localhost:8081
# Health/Ready: http://localhost:8081/health (or /ready)
# Liveness:    http://localhost:8081/live
# Shorten API: POST http://localhost:8081/api/v1/shorten

# Stop containers while preserving PostgreSQL & Redis volumes
docker compose stop
# Or remove containers/networks without deleting volumes:
docker compose down
```

> **Warning:** Never run `docker compose down -v` unless you intend to permanently wipe PostgreSQL and Redis data.

## Database Migration Workflow

Migrations live in `backend/migrations/` as `NNNN_description.sql` files and are tracked in `schema_migrations` with SHA-256 checksums and PostgreSQL advisory locking (`pg_advisory_lock`).

- **Automatic execution:** On startup (`RUN_MIGRATIONS_ON_STARTUP=true`), `lifespan` runs `run_migrations()` before opening the connection pool and serving traffic.
- **Inspect status:**
  ```bash
  docker exec url-shortener-backend python -m app.db.migrate status
  ```
- **Apply manually:**
  ```bash
  docker exec url-shortener-backend python -m app.db.migrate up
  ```
- **Create a new migration:** Add `backend/migrations/0003_<name>.sql` using transactional DDL where possible. Never edit an already-applied migration (checksum verification will reject drift).
- **Recovery:** Create a `pg_dump` backup before migrating. If a migration fails mid-transaction, PostgreSQL rolls back the DDL atomically without recording the version in `schema_migrations`.

## Health & Readiness Behavior

- `GET /live`: Process liveness probe (`200 {"status": "alive"}`).
- `GET /health` & `GET /ready`: Check PostgreSQL (`SELECT 1`), migration completion (`schema_migrations` matches `backend/migrations/*.sql`), and Redis (`PING`).
  - If PostgreSQL or migrations fail: returns `503 Service Unavailable`.
  - If Redis is unavailable while PostgreSQL and migrations are healthy: returns `200` with `{"status": "degraded", "services": {..., "redis": "degraded"}}`, because shortening and redirection continue via PostgreSQL fallback.

## Testing Workflow

Integration tests refuse to run against the primary `urlshortener` database (`backend/tests/conftest.py`).

1. **Start isolated test stack (`tests/docker-compose.test.yml`, port `18080`):**
   ```bash
   docker compose -p url-shortener-test -f tests/docker-compose.test.yml up -d --build --wait
   ```
2. **Run unit, migration, and integration tests with coverage:**
   ```bash
   docker exec url-shortener-test-backend-1 pytest -v --cov=app --cov-report=term-missing
   ```
3. **Run isolated API & Playwright browser verification:**
   ```bash
   python tests/verify_isolated_api.py
   python tests/verify_browser.py
   ```
4. **Frontend lint and build:**
   ```bash
   cd frontend && npm ci && npm run lint && npm run build
   ```
5. **Tear down isolated test resources:**
   ```bash
   docker compose -p url-shortener-test -f tests/docker-compose.test.yml down -v
   ```

## Dependency Management

- **Backend:** Production dependencies are pinned in `backend/requirements.txt` (installed in Dockerfile `runtime` target without test tools). Dev/test/audit tools are pinned in `backend/requirements-dev.txt` (installed in Dockerfile `test` target). To update, test upgrades in `test` target, re-run `pytest` + `pip-audit -r requirements-dev.txt`, and rebuild.
- **Frontend:** Dependencies are locked in `frontend/package-lock.json` and installed via `npm ci`. Run `npm audit` after lockfile changes.

## Troubleshooting

- **Port `8081` busy:** Set `GATEWAY_PORT` and `SHORT_BASE_URL` (plus `CORS_ORIGINS`) in `.env` and run `docker compose up -d`.
- **Database auth failure on existing volume:** Ensure `POSTGRES_*` and `DATABASE_URL` in `.env` match the role/database initialized in `url-shortener_postgres_data`.
- **Migration checksum mismatch:** Restore the original SQL file or add a new forward migration instead of editing applied files.

## Known Limitations

- **Deferred Security Hardening (Phase 3):** Rate limiting currently keys on `request.url.path` (allowing enumeration across short codes), reads leftmost `X-Forwarded-For`, and uses non-atomic `INCR` + `EXPIRE`. SSRF/loopback/self-redirect filtering and Redis password authentication are not yet implemented.
- **Deferred Features:** Authentication, click analytics, custom aliases, expired-row purging, and QR codes are outside Phase 2 scope.
