# URL Shortener

A containerized URL shortening service built with FastAPI, React + Vite, PostgreSQL 17, Redis 7, and an Nginx reverse-proxy gateway.

See [SECURITY.md](SECURITY.md) for the STRIDE threat model, trust boundaries, and residual risks.

## Architecture Overview

- **Nginx Gateway (`nginx`)**: Non-root (`101:101`, read-only FS) edge proxy bound to `127.0.0.1:${GATEWAY_PORT:-8081}`. Overwrites `X-Real-IP` and `X-Forwarded-For` with `$remote_addr`, enforces gateway `limit_req` (`15r/m` shorten, `180r/m` redirect, `429`), `16k` body limit, timeouts, `^~` prefix / reserved-namespace routing precedence before the custom-alias regex, and security headers (CSP with `img-src 'self' data: blob:`, `nosniff`, `DENY`, `Referrer-Policy`, `Permissions-Policy`).
- **Migrator (`migrator`)**: One-shot non-root (`10001:10001`, read-only FS) container running `python -m app.db.migrate up` using `MIGRATION_DATABASE_URL` (`urladmin`) and provisioning the least-privilege `shortener_app` runtime role.
- **Backend (`backend`)**: Non-root (`10001:10001`, read-only FS) FastAPI + Uvicorn service running strictly with `shortener_app` runtime DB credentials (zero migration/admin credentials in its environment).
  - `app/api/`: Route handlers (`health.py`, `redirect.py`, `v1/urls.py`).
  - `app/core/`: Validated `Settings` (`config.py`), destination URL safety validator (`url_validator.py`), custom alias & reserved-namespace validator (`alias_validator.py`), trusted-proxy atomic Redis Lua rate limiter (`rate_limiter.py`), domain exceptions (`exceptions.py`), and sanitized logging (`logging.py`).
  - `app/db/`: Connection pool & Redis client (`connection.py`), versioned SQL migration runner (`migrate.py`), and PostgreSQL repository (`url_repository.py`).
  - `app/schemas/` & `app/services/`: Request/response models (`url.py`), business logic (`shortener.py`), and positive + bounded negative caching (`cache.py`).
- **Frontend (`frontend`)**: Non-root (`101:101`, read-only FS) modular React 19 + Vite 8 SPA (`src/api/`, `src/components/`, `src/hooks/`, `src/utils/`) supporting optional custom aliases (`3–32` chars), preset & custom expiration (`1–525600` min), client-side QR code preview/downloads (PNG & sanitized SVG), Web Share / clipboard sharing, and browser-local `localStorage` link history (`100`-entry cap, privacy opt-out, JSON/CSV export).
- **PostgreSQL 17 (`postgres`) & Redis 7 (`redis`)**: Isolated on `shortener_network` (no host ports). Redis is bounded with `--maxmemory 128mb --maxmemory-policy allkeys-lru`.

## Directory Structure

```text
.
├── .env.example
├── .gitignore
├── SECURITY.md
├── docker-compose.yml
├── backend/
│   ├── Dockerfile              # Multi-target: `runtime` (non-root 10001) and `test`
│   ├── pyproject.toml
│   ├── requirements.txt        # Pinned production runtime dependencies
│   ├── requirements-dev.txt    # Pinned test, coverage, and pip-audit tools
│   ├── migrations/
│   │   ├── 0001_initial_schema.sql
│   │   ├── 0002_optimize_indexes_and_constraints.sql
│   │   └── 0003_support_custom_aliases.sql
│   ├── app/
│   │   ├── main.py
│   │   ├── api/
│   │   ├── core/
│   │   ├── db/
│   │   ├── schemas/
│   │   └── services/
│   └── tests/                  # Unit, migration, API, and security regression tests
├── frontend/
│   ├── Dockerfile
│   ├── nginx.conf
│   ├── package.json
│   ├── package-lock.json
│   └── src/
│       ├── api/
│       ├── components/
│       ├── hooks/
│       ├── test/
│       └── utils/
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
- **Separated Database Roles:**
  - `POSTGRES_USER` / `POSTGRES_PASSWORD` / `MIGRATION_DATABASE_URL`: Administrative/migration role (`urladmin`) used only by `postgres` and the one-shot `migrator` container.
  - `APP_DB_USER` / `APP_DB_PASSWORD` / `DATABASE_URL`: Least-privilege non-superuser role (`shortener_app`) with `SELECT, INSERT` on `urls`, `USAGE, SELECT` on `urls_id_seq`, and `SELECT` on `schema_migrations`.
- **Trusted Proxy & Rate Limiting:** `TRUSTED_PROXY_CIDRS` (explicit proxy CIDRs; wildcard `*` rejected), `RATE_LIMIT_SHORTEN_LIMIT` (`10`/`60s`, fails closed `503` on Redis outage), `RATE_LIMIT_REDIRECT_LIMIT` (`120`/`60s`, fails open to DB + gateway `limit_req`).
- **Destination Safety & Cache:** `MAX_DESTINATION_URL_LENGTH` (`2048`), `ALLOW_LOCAL_DESTINATION_URLS` (`false` default), `CACHE_NEGATIVE_TTL_SECONDS` (`30`), `DEFAULT_CACHE_TTL_SECONDS` (`604800`).
- **Docs & CORS:** `CORS_ORIGINS` (no wildcard `*`), `CORS_ALLOW_CREDENTIALS` (`false`), `ENABLE_API_DOCS` (disabled automatically when `APP_ENV=production` unless overridden).

## Local Startup Commands

```bash
# Build, run migrations + role provisioning, and start all services
docker compose up -d --build --wait

# Check container status and port bindings
docker compose ps

# Access primary endpoints
# Web UI:       http://localhost:8081
# Health/Ready: http://localhost:8081/health (or /ready)
# Liveness:     http://localhost:8081/live
# Shorten API:  POST http://localhost:8081/api/v1/shorten
#   JSON body:  {"url": "https://example.com", "custom_alias": "my-link", "expires_in_minutes": 1440}
#   Returns HTTP 201, HTTP 409 on duplicate/conflicting alias, HTTP 422 on validation/reserved rejection

# Stop containers while preserving PostgreSQL & Redis volumes
docker compose stop
```

> **Warning:** Never run `docker compose down -v` unless you intend to permanently wipe PostgreSQL and Redis data.

## Database Migration & Role Provisioning Workflow

- **Automatic execution:** `docker compose up` runs `migrator` (`python -m app.db.migrate up`) before `backend` starts, applying pending SQL migrations and syncing `shortener_app` least-privilege grants.
- **Inspect status (using migration credentials):**
  ```bash
  docker compose run --rm migrator python -m app.db.migrate status
  ```
- **Rotate runtime password:** Update `APP_DB_PASSWORD` and `DATABASE_URL` in `.env`, run `docker compose up -d migrator` (which updates the role password via `ALTER ROLE`), then recreate `backend`.

## Testing Workflow

Integration tests refuse to run against the primary `urlshortener` database (`backend/tests/conftest.py`).

1. **Start isolated test stack (`tests/docker-compose.test.yml`, port `18080`):**
   ```bash
   docker compose -p url-shortener-test -f tests/docker-compose.test.yml up -d --build --wait
   ```
2. **Run unit, migration, API, and security regression tests with coverage:**
   ```bash
   docker exec url-shortener-test-backend-1 pytest -v --cov=app --cov-report=term-missing
   ```
3. **Run dependency audit, isolated API, and Playwright browser verification:**
   ```bash
   docker exec url-shortener-test-backend-1 pip-audit -r requirements.txt
   docker exec url-shortener-test-backend-1 pip-audit -r requirements-dev.txt
   python tests/verify_browser.py
   python tests/verify_isolated_api.py
   ```
4. **Frontend Vitest suite, lint, build, and audit:**
   ```bash
   cd frontend && npm ci && npm test && npm run lint && npm run build && npm audit
   ```
5. **Tear down isolated test resources:**
   ```bash
   docker compose -p url-shortener-test -f tests/docker-compose.test.yml down -v
   ```

## Known Limitations

- Syntactic URL validation cannot detect private DNS hostnames, DNS rebinding, or external phishing sites (see [SECURITY.md](SECURITY.md)).
- Localhost runs over HTTP (`8081`) without HSTS; public deployment requires TLS termination, HSTS, and Redis authentication (`--requirepass`).
- Authentication, analytics, server-side link management/history, and expired-row purging are not yet implemented.
