# URL Shortener

A containerized URL shortening service built with FastAPI, React + Vite, PostgreSQL 17, Redis 7, and an Nginx reverse-proxy gateway.

See [SECURITY.md](SECURITY.md) for the STRIDE threat model, trust boundaries, and residual risks.

## Architecture Overview

- **Nginx Gateway (`nginx`)**: Non-root (`101:101`, `worker_processes 2`, read-only FS) edge proxy bound to `127.0.0.1:${GATEWAY_PORT:-8081}`. Uses dynamic DNS-resolved `upstream` pools with HTTP/1.1 `keepalive` (`resolve valid=5s`), gateway `gzip` compression, immutable caching on `/assets/` (`max-age=31536000, immutable`), overwrites `X-Real-IP` and `X-Forwarded-For` with `$remote_addr`, passes `$request_id` (`X-Request-ID`) cleanly, emits sanitized JSON stdout logs (omitting raw IP and query parameters), explicitly blocks `/metrics` and `/internal/` (`404`), enforces gateway `limit_req` (`15r/m` shorten, `30r/m` auth mutations, `180r/m` redirect, `429`), `16k` body limit, timeouts, `^~` prefix / reserved-namespace routing before custom-alias regex, and security headers.
- **Migrator (`migrator`)**: One-shot non-root (`10001:10001`, read-only FS) container running `python -m app.db.migrate up` using `MIGRATION_DATABASE_URL` (`urladmin`) and provisioning least-privilege roles (`shortener_app` for API, `shortener_worker` for analytics ingestion/pruning, and `shortener_monitor` with `pg_monitor` only).
- **Backend (`backend`)**: Non-root (`10001:10001`, read-only FS) FastAPI + multi-worker Uvicorn (`UVICORN_WORKERS=2`, `--timeout-keep-alive 30`) service running strictly with `shortener_app` runtime DB credentials, isolated primary vs bounded analytics PostgreSQL connection pools (`DB_POOL_MAX_SIZE=12`, `ANALYTICS_DB_POOL_MAX_SIZE=4`), bounded analytics concurrency admission (`ANALYTICS_MAX_CONCURRENT_QUERIES=2`), cached proxy CIDR & User-Agent parsing, striped single-flight cache-miss coalescing, a `2s` fail-open cache circuit breaker, bounded in-process `BackgroundTasks` stream ingestion (`2000` pending cap), multiprocess Prometheus `/metrics` (`PROMETHEUS_MULTIPROC_DIR`), and sanitized structured JSON logging (`X-Request-ID`).
  - `app/api/`: Route handlers (`health.py`, `redirect.py`, `v1/urls.py`, `v1/auth.py`, `v1/links.py`, `v1/analytics.py`).
  - `app/core/`: Validated `Settings` (`config.py`), Argon2id & session/CSRF crypto (`security.py`), auth/CSRF dependencies (`dependencies.py`), destination URL safety validator (`url_validator.py`), custom alias & reserved-namespace validator (`alias_validator.py`), privacy-conscious analytics pseudonymization & referrer/UA parser (`analytics_parser.py`), trusted-proxy atomic Redis Lua rate limiter (`rate_limiter.py`), domain exceptions (`exceptions.py`), and sanitized logging (`logging.py`).
  - `app/db/`: Connection pool & triple Redis clients (`connection.py`), versioned SQL migration runner (`migrate.py`), PostgreSQL URL, auth/session, and analytics repositories (`url_repository.py`, `auth_repository.py`, `analytics_repository.py`).
  - `app/schemas/` & `app/services/`: Request/response models (`url.py`, `auth.py`, `analytics.py`), business logic (`shortener.py`, `auth.py`, `analytics_ingest.py`, `analytics_query.py`), and positive + bounded negative caching (`cache.py`).
- **Analytics Worker (`analytics-worker`)**: Non-root (`10001:10001`, read-only FS) asynchronous background consumer (`app/workers/analytics_worker.py`) connecting strictly as `shortener_worker` (`SELECT, INSERT, DELETE` on `click_events` only; zero access to `users`, `user_sessions`, or `urls`). Consumes `analytics:clicks` from `redis-analytics` in idempotent batches (`ON CONFLICT (event_id) DO NOTHING`), recovers crashed consumer entries (`XAUTOCLAIM`), routes poisoned messages to a bounded DLQ (`analytics:clicks:dlq`), and prunes events older than `ANALYTICS_RETENTION_DAYS` (supports `--once` and `--prune-only`).
- **Frontend (`frontend`)**: Non-root (`101:101`, read-only FS) React 19 + Vite 8 SaaS SPA (`src/api/`, `src/components/`, `src/components/ui/`, `src/context/`, `src/hooks/`, `src/styles/`, `src/utils/`) supporting anonymous shortening, Light/Dark/System themes (`data-theme` + `prefers-color-scheme` + `localStorage` persistence with zero inline scripts or `[style]` attributes), collapsible authenticated workspace shell (`/dashboard`, `/links`, `/analytics`, `/analytics/:shortCode`, `/account`, `/settings`), responsive desktop `DataTable` + mobile card layout, accessible focus-trapped dialogs (`Dialog`, `ConfirmationDialog`), optional custom aliases (`3–32` chars), preset & custom expiration (`1–525600` min), client-side lazy-loaded QR generation/modal/downloads (PNG & sanitized SVG), interactive SVG analytics charts, formula-safe CSV/JSON exports, Web Share / clipboard sharing, and browser-local `localStorage` link history (`100`-entry cap, search filter, privacy opt-out, separate from account-owned links).
- **PostgreSQL 17 (`postgres`), Cache Redis (`redis`), Rate-Limit Redis (`redis-ratelimit`), & Analytics Redis (`redis-analytics`)**: Isolated on `shortener_network` (no host ports). URL cache Redis uses `--maxmemory 128mb --maxmemory-policy allkeys-lru`; rate-limit Redis uses `--maxmemory 64mb --maxmemory-policy noeviction`; analytics stream Redis uses `--maxmemory 64mb --maxmemory-policy noeviction` with AOF persistence (`analytics_redis_data`) and capped `MAXLEN ~ 50000` streams so neither cache churn nor rate-limit pressure disrupts click buffering or redirect availability.
- **Observability Stack (`--profile monitoring`)**: Optional Compose profile (`prometheus` v3.2.1 on `127.0.0.1:9090` with 15d/512MB retention, `grafana` 11.5.2 on `127.0.0.1:3000` with 5 provisioned dashboards `A–E` and mandatory auth, `postgres-exporter` v0.17.1 using `shortener_monitor`, and multi-target `redis-exporter` v1.69.0). Core services run with zero dependency on monitoring, zero Docker socket mounts, and zero privileged containers. See [docs/SLO.md](docs/SLO.md) and [docs/runbooks/README.md](docs/runbooks/README.md).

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
│   │   ├── 0003_support_custom_aliases.sql
│   │   ├── 0004_auth_sessions_and_link_ownership.sql
│   │   ├── 0005_click_analytics_events.sql
│   │   └── 0006_performance_indexes.sql
│   ├── app/
│   │   ├── main.py
│   │   ├── api/
│   │   ├── core/
│   │   ├── db/
│   │   ├── schemas/
│   │   ├── services/
│   │   └── workers/
│   └── tests/                  # Unit, migration, API, and security regression tests
├── frontend/
│   ├── Dockerfile
│   ├── nginx.conf
│   ├── package.json
│   ├── package-lock.json
│   └── src/
│       ├── api/
│       ├── components/
│       │   └── ui/             # Reusable accessible SaaS primitives & dialogs
│       ├── context/            # AuthContext & ThemeContext (Light/Dark/System)
│       ├── hooks/
│       ├── styles/             # Semantic CSS tokens & component stylesheets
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
  - `APP_DB_USER` / `APP_DB_PASSWORD` / `DATABASE_URL`: Least-privilege non-superuser role (`shortener_app`) with `SELECT, INSERT` and column-scoped `UPDATE` on `urls`, `SELECT, INSERT` and column-scoped `UPDATE` on `users`, session lifecycle grants on `user_sessions`, `SELECT` on `click_events` & `schema_migrations`, and sequence usage grants (`DELETE` prohibited on `urls`, `users`, and `click_events`).
  - `WORKER_DB_USER` / `WORKER_DB_PASSWORD` / `WORKER_DATABASE_URL`: Dedicated least-privilege role (`shortener_worker`) with `SELECT, INSERT, DELETE` on `click_events` and sequence usage on `click_events_id_seq` only (zero access to `users`, `user_sessions`, `urls`, or `schema_migrations`).
  - `MONITOR_DB_USER` / `MONITOR_DB_PASSWORD`: Dedicated `pg_monitor` role (`shortener_monitor`) used solely by `postgres-exporter` with zero table privileges on application data.
- **Observability & Admission Control:** `METRICS_ENABLED` (`true`), `LOG_FORMAT` (`json`), `LOG_LEVEL` (`INFO`), `ANALYTICS_MAX_CONCURRENT_QUERIES` (`2`), `ANALYTICS_ADMISSION_TIMEOUT_SECONDS` (`2.0`), `ANALYTICS_WORKER_METRICS_PORT` (`9101`), `PROMETHEUS_PORT` (`9090`), `GRAFANA_PORT` (`3000`), `GRAFANA_ADMIN_USER`, `GRAFANA_ADMIN_PASSWORD`.
- **Triple Redis & Trusted Proxy Rate Limiting:** `REDIS_URL` (`redis`, URL cache), `RATE_LIMIT_REDIS_URL` (`redis-ratelimit`, non-evicting counters), `ANALYTICS_REDIS_URL` (`redis-analytics`, Redis Stream click buffering), `TRUSTED_PROXY_CIDRS`, shorten/redirect/auth/link/analytics limits (`fail_closed=True` on shortening, auth, link management, and analytics endpoints; fail-open on analytics ingest during redirects).
- **Privacy-Conscious Click Analytics:** `ANALYTICS_ENABLED` (`true`), `ANALYTICS_HMAC_SECRET` (must differ from `CSRF_SECRET_KEY` and be >=32 chars in `production`), `ANALYTICS_INGEST_TIMEOUT_SECONDS` (`0.35`), `ANALYTICS_STREAM_MAXLEN` (`50000`), `ANALYTICS_BATCH_SIZE` (`500`), `ANALYTICS_RETENTION_DAYS` (`90`), `ANALYTICS_QUERY_TIMEOUT_MS` (`3000`), `ANALYTICS_QUERY_WORK_MEM_MB` (`32`), `ANALYTICS_DB_POOL_MAX_SIZE` (`4`), `MAX_ANALYTICS_RANGE_DAYS` (`90`), `RATE_LIMIT_ANALYTICS_LIMIT` (`60` / `60s`). Unique visitor estimates use daily UTC-rotated HMAC-SHA256 digests (`v1:{YYYY-MM-DD}:{ip}`); raw IPs, full UAs, query-bearing referrers, and auth cookies are never persisted. Single-CTE PostgreSQL aggregations keep redirect pools isolated cleanly.
- **Authentication, Sessions & CSRF (`local_dev` mode):** `CSRF_SECRET_KEY` (must be >=32 chars in `production`), `SESSION_IDLE_TTL_SECONDS`, `SESSION_ABSOLUTE_TTL_SECONDS`, `COOKIE_SECURE` (required `true` in production; HTTP exception on localhost development only). Notice local-dev mode validates email syntax only and does not verify email ownership or provide self-service password recovery until an external email delivery service is configured.
- **Destination Safety & Cache:** `MAX_DESTINATION_URL_LENGTH` (`2048`), `ALLOW_LOCAL_DESTINATION_URLS` (`false` default), `CACHE_NEGATIVE_TTL_SECONDS` (`30`), `DEFAULT_CACHE_TTL_SECONDS` (`604800`).
- **Docs & CORS:** `CORS_ORIGINS` (no wildcard `*`), `CORS_ALLOW_CREDENTIALS` (`false`), `ENABLE_API_DOCS` (disabled automatically when `APP_ENV=production` unless overridden).

## Local Startup Commands

```bash
# Build, run migrations + role provisioning, and start core services (monitoring disabled)
docker compose up -d --build --wait

# Optional: start lightweight observability profile (127.0.0.1:9090 & 127.0.0.1:3000)
docker compose --profile monitoring up -d --wait

# Validate Prometheus config & alert rules
docker run --rm --entrypoint /bin/promtool -v "${PWD}/infrastructure/monitoring/prometheus:/etc/prometheus:ro" -v "${PWD}/tests/prometheus:/tests:ro" prom/prometheus:v3.2.1 test rules /tests/alerts.test.yml

# Check container status and port bindings
docker compose ps

# Access primary endpoints
# Web UI:       http://localhost:8081  (/login, /register, /dashboard, /links, /analytics, /account, /settings)
# Health/Ready: http://localhost:8081/health (or /ready)
# Liveness:     http://localhost:8081/live
# Shorten API:  POST http://localhost:8081/api/v1/shorten
# Auth API:     /api/v1/auth/{csrf,me,register,login,logout,change-password,sessions}
# Links API:    /api/v1/links (GET list, GET/PATCH/DELETE /{short_code})
# Analytics:    /api/v1/analytics/{overview,links/{short_code},export}
# Prune CLI:    docker compose exec analytics-worker python -m app.workers.analytics_worker --prune-only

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
4. **Isolated Phase 8 benchmarks, load tests, resilience, and Lighthouse (`tests/docker-compose.bench.yml`, never against `:8081`):**
   ```bash
   docker compose -p url-shortener-bench -f tests/docker-compose.test.yml -f tests/docker-compose.bench.yml up -d --build --wait
   python tests/generate_synthetic_data.py --project url-shortener-bench --urls 10000 --events 100000 --reset
   python tests/benchmark_phase8.py --project url-shortener-bench --tag run --out-dir "$env:TEMP/phase8_bench"
   python tests/verify_phase8_resilience.py --out "$env:TEMP/phase8_bench/resilience.json"
   python tests/run_lighthouse_phase8.py --url "http://127.0.0.1:18080/" --runs 3 --out-dir "$env:TEMP/phase8_bench/lh"
   docker compose -p url-shortener-bench -f tests/docker-compose.test.yml -f tests/docker-compose.bench.yml down -v
   ```
5. **Frontend Vitest suite, lint, build, and audit:**
   ```bash
   cd frontend && npm ci && npm test && npm run lint && npm run build && npm audit
   ```
5. **Tear down isolated test resources:**
   ```bash
   docker compose -p url-shortener-test -f tests/docker-compose.test.yml down -v
   ```

## Known Limitations

- Syntactic URL validation cannot detect private DNS hostnames, DNS rebinding, or external phishing sites (see [SECURITY.md](SECURITY.md)).
- Localhost runs in `local_dev` HTTP mode (`8081`) without HSTS or outbound email delivery; public deployment requires HTTPS termination, HSTS, `COOKIE_SECURE=true`, unique `CSRF_SECRET_KEY` and `ANALYTICS_HMAC_SECRET`, email ownership verification, self-service password recovery, and Redis authentication (`--requirepass`).
- Unique visitor counts in analytics are upper-bound estimates partitioned by UTC day (`daily_rotated_hmac_upper_bound`) rather than cross-day tracking; scheduled expired-link cleanup and multi-region/external geo enrichment remain out of scope.
