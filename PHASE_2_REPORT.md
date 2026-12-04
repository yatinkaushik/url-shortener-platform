# Phase 2 Report: Backend Architecture, Database Migrations, and Engineering Foundation

**Date:** 2026-12-04  
**Workspace:** `d:\VS code\url-shortener`  
**Baseline Commit:** `7da97cbd358b9baaea55bacf62a06033ebae1658` (`chore: establish stable URL shortener baseline`)

---

## 1. Executive Summary

Phase 2 established a clean, modular backend architecture, versioned transactional SQL migrations, reproducible pinned production/test Docker targets, validated configuration, structured error handling with sanitized URL logging, operational liveness/readiness reporting, and an automated unit + integration test suite achieving **92% backend coverage (`29 passed in 1.19s`)**.

All 8 pre-existing records in the primary `urlshortener` PostgreSQL database were preserved with an exact SHA-256 match against the pre-Phase-2 backup, and the primary gateway at `http://localhost:8081` (`127.0.0.1:8081`) remained healthy and verified end-to-end.

---

## 2. Architectural Decisions and Trade-Offs

1. **Versioned SQL Migration Runner (`app/db/migrate.py`) vs. Alembic**
   - **Decision:** Implemented a lightweight, versioned SQL migration runner directly on `psycopg` 3 rather than adding Alembic + SQLAlchemy + Mako.
   - **Trade-offs:** Avoids introducing an unused ORM stack into a `psycopg` codebase, adds native SHA-256 checksum drift detection, uses PostgreSQL advisory locks (`pg_advisory_lock`) for concurrency safety, and performs strict column/constraint verification before adopting an existing pre-migration schema. Trade-off is manual forward-only SQL authoring (no autogenerate).
2. **Synchronous `psycopg_pool` Retained**
   - **Decision:** Retained synchronous `psycopg_pool.ConnectionPool` and FastAPI `def` endpoints (executed on Starlette's worker threadpool).
   - **Trade-offs:** Zero unnecessary rewrite of working DB/Redis code; straightforward transactional migration code. Trade-off is concurrency bounded by `DB_POOL_MAX_SIZE` (20) and threadpool size.
3. **Readiness & Degraded Redis Mode (`/health`, `/ready`, `/live`)**
   - **Decision:** Separated `/live` (process liveness) from `/ready` and `/health` (PostgreSQL connectivity + `schema_migrations` currency + Redis ping). PostgreSQL or migration failure returns `503`; Redis unavailability returns `200` with `status: "degraded"` (`services.redis: "degraded"`).
   - **Trade-offs:** Preserves compatibility with existing `test_health_check` when all services are up while reflecting the actual degraded behavior (caching & rate limiting fail open, core URL shortening and redirection continue via PostgreSQL).
4. **Multi-Target `backend/Dockerfile` (`base` → `test` → `runtime`)**
   - **Decision:** Separated `requirements.txt` (runtime only) from `requirements-dev.txt` (`pytest`, `pytest-cov`, `httpx`, `anyio`, `pip-audit`). Default `runtime` stage omits all test tooling and `tests/`.

---

## 3. Before-and-After Architecture

- **Before (Phase 1):**
  - `app/core/database.py` mixed pool creation with `CREATE TABLE IF NOT EXISTS` DDL on startup.
  - `app/api/v1/endpoints.py` mixed `/`, `/health`, `/api/v1/shorten`, and `/{short_code}` in one file.
  - No dedicated exception hierarchy or global handlers; full destination URLs (including query tokens) were logged at `INFO`.
  - `backend/requirements.txt` was unpinned and bundled `pytest` + `httpx` into the production image.
- **After (Phase 2):**
  - **Routing:** Split into `app/api/health.py` (`/`, `/live`, `/ready`, `/health`), `app/api/v1/urls.py` (`/api/v1/shorten`), and `app/api/redirect.py` (`/{short_code}`).
  - **Core:** `app/core/config.py` (validated `Settings`), `app/core/exceptions.py` (`AppError` hierarchy + global FastAPI handlers), `app/core/logging.py` (`sanitize_url_for_log`), `app/core/rate_limiter.py`.
  - **Persistence & Migrations:** `app/db/connection.py`, `app/db/url_repository.py`, `app/db/migrate.py`, `backend/migrations/0001_initial_schema.sql`, `backend/migrations/0002_optimize_indexes_and_constraints.sql`.
  - **Services:** `app/services/shortener.py` and `app/services/cache.py`.

---

## 4. Modified and Newly Created Files

### Created
- `backend/migrations/0001_initial_schema.sql`
- `backend/migrations/0002_optimize_indexes_and_constraints.sql`
- `backend/requirements-dev.txt`, `backend/pyproject.toml`
- `backend/app/__init__.py`, `backend/app/api/__init__.py`, `backend/app/api/v1/__init__.py`, `backend/app/core/__init__.py`, `backend/app/db/__init__.py`, `backend/app/schemas/__init__.py`, `backend/app/services/__init__.py`, `backend/tests/__init__.py`
- `backend/app/core/exceptions.py`, `backend/app/core/logging.py`
- `backend/app/db/connection.py`, `backend/app/db/migrate.py`, `backend/app/db/url_repository.py`
- `backend/app/api/health.py`, `backend/app/api/redirect.py`, `backend/app/api/v1/urls.py`
- `backend/tests/conftest.py`, `backend/tests/test_config.py`, `backend/tests/test_migrations.py`, `backend/tests/test_unit_shortener.py`
- `PHASE_2_REPORT.md`

### Modified
- `.gitignore`, `.env.example`, `docker-compose.yml`, `README.md`
- `backend/Dockerfile`, `backend/requirements.txt`
- `backend/app/main.py`, `backend/app/core/config.py`, `backend/app/core/rate_limiter.py`, `backend/app/schemas/url.py`, `backend/app/services/cache.py`, `backend/app/services/shortener.py`
- `backend/tests/test_api.py`
- `tests/docker-compose.test.yml`, `tests/verify_isolated_api.py`

### Removed (Replaced by Modular Equivalents)
- `backend/app/core/database.py` (replaced by `app/db/connection.py` + `app/db/migrate.py`)
- `backend/app/api/v1/endpoints.py` (split into `app/api/health.py`, `app/api/v1/urls.py`, `app/api/redirect.py`)

---

## 5. Database Migration History & Schema Verification

Applied on primary `urlshortener` database (and tested beforehand on both empty DBs and a restored copy `restore_copy_test` of the primary backup):

| Version | Name | Action on Primary | Execution (ms) | Changes |
| :--- | :--- | :--- | :---: | :--- |
| `0001` | `initial_schema` | Adopted existing verified `public.urls` schema | `0` | Verified columns, PK, and UNIQUE constraint before recording baseline |
| `0002` | `optimize_indexes_and_constraints` | Executed inside transaction | `4` | Dropped redundant `idx_urls_short_code`; created partial index `idx_urls_expires_at_active`; added `chk_urls_short_code_format`, `chk_urls_expires_after_created`, `chk_urls_original_url_nonempty` |

- **Verified Catalog State (`pg_indexes`):** `urls_pkey`, `urls_short_code_key` (`UNIQUE`), `idx_urls_expires_at_active` (`WHERE expires_at IS NOT NULL`). Redundant `idx_urls_short_code` confirmed removed.
- **Verified Constraints (`pg_constraint`):** `urls_pkey`, `urls_short_code_key`, `chk_urls_short_code_format`, `chk_urls_expires_after_created`, `chk_urls_original_url_nonempty`.
- **`EXPLAIN` Observation:** `EXPLAIN SELECT original_url, expires_at FROM urls WHERE short_code = 'AbCd123';` showed `Seq Scan on urls (cost=0.00..1.10 rows=1)` as expected on an 8-row single-page table (no performance claims extrapolated from small table size).

---

## 6. Backup and Data Preservation Verification

- **Pre-Phase-2 Backup:** `C:\Users\kaush\.gemini\antigravity\brain\c8df637b-6e51-4431-99a6-f6b8bdb915aa\scratch\urlshortener_pre_phase2_backup_20261204.sql` (`3,525` bytes, UTF-8).
- **Post-Migration Data Verification:** Compared all rows via `COPY (SELECT id, short_code, original_url, created_at, expires_at FROM public.urls ORDER BY id) TO STDOUT`:
  - `Backup rows=8, Live rows=8, Exact SHA256 match=True` (`8be180f7079f06f767c58ccce80a5ac1371166ec53e8438e0620e8dcdbc94e0a`).

---

## 7. Dependency Versions & Vulnerability Scan Results

- **Backend Production Runtime (`backend/requirements.txt`):** `fastapi==0.165.1`, `uvicorn[standard]==0.55.0`, `psycopg[binary]==3.3.9`, `psycopg-pool==3.3.3`, `redis==8.2.0`, `pydantic==2.14.4`, `pydantic-settings==2.16.4`. Verified `url-shortener-backend` image contains zero test packages (`pytest`, `httpx`, `pip-audit` absent).
- **Backend Dev/Test (`backend/requirements-dev.txt`):** `pytest==9.2.0`, `pytest-cov==7.1.0`, `httpx==0.29.0`, `anyio==4.16.0`, `pip-audit==2.10.1`.
- **Vulnerability Scans:**
  - `pip-audit -r requirements.txt`: `No known vulnerabilities found`.
  - `pip-audit -r requirements-dev.txt`: `No known vulnerabilities found`.
  - `npm audit --json` (`frontend/`): `0` vulnerabilities across `68` dependencies (`7` prod, `62` dev).
- **Frontend Node Compatibility:** `vite@8.3.6` declares `engines.node: "^20.19.0 || >=22.12.0"`; `frontend/Dockerfile` (`node:20-alpine`) and host Node `v24.14.0` build cleanly (`788ms`). *(Limitation: `pip-audit` covers PyPI advisory DBs for pinned Python packages and does not scan OS/Alpine apt packages.)*

---

## 8. Test Suite & Coverage Report

Executed inside isolated `url-shortener-test-backend-1` (`pytest -v --cov=app --cov-report=term-missing`):

- **Result:** **`29 passed in 1.19s`** (0 failed, 0 skipped).
  - `tests/test_api.py`: 7 integration tests (root, `/health`, `/live`, `/ready`, shorten + cache HIT/MISS cycle, invalid URL `422`, excessive expiry `422`, nonexistent/invalid-format `404`).
  - `tests/test_config.py`: 9 unit tests (special-character password encoding, secret redaction in `repr`, invalid config validation, missing DB config, production docs disablement).
  - `tests/test_migrations.py`: 4 integration tests (fresh DB + idempotency, existing-schema adoption preserving IDs/data/sequence, incompatible schema refusal, failed DDL rollback + checksum drift detection).
  - `tests/test_unit_shortener.py`: 9 unit tests (Base62 codegen, URL log sanitization, collision retry & exhaustion, cache HIT/MISS, missing/expired links, Redis fail-open fallback, `503`/`500` error handling without detail leaks, degraded `/ready` when Redis is down).

### Coverage Summary (`537` statements, `92%` total)
- `100%`: `app/api/health.py`, `app/api/redirect.py`, `app/api/v1/urls.py`, `app/core/config.py`, `app/db/url_repository.py`, `app/services/cache.py`, `app/services/shortener.py`
- `93%`: `app/schemas/url.py`
- `91%`: `app/main.py`
- `90%`: `app/core/exceptions.py`
- `85%`: `app/db/migrate.py` (untested lines are CLI `__main__` entrypoint & edge unlock paths)
- `84%`: `app/db/connection.py`
- `83%`: `app/core/logging.py`
- `80%`: `app/core/rate_limiter.py`

---

## 9. Runtime Verification & Skipped/Limitations Notes

- **All 5 Primary Services Healthy:** `url-shortener-gateway` (`127.0.0.1:8081->80/tcp`), `url-shortener-backend`, `url-shortener-frontend`, `url-shortener-postgres`, `url-shortener-redis` all `Up (healthy)`, including after `docker compose restart backend nginx`.
- **Primary Gateway HTTP & Browser Check:** `http://localhost:8081/health` returns `200` (`{"status":"healthy","services":{"api":"healthy","database":"healthy","migrations":"healthy","redis":"healthy"}}`); Playwright Chromium read-only check passed on `http://localhost:8081` (desktop `1280×800` + mobile `375×812`, `0` console/page/network errors).
- **Isolated API & Browser E2E (`http://localhost:18080`):** `tests/verify_isolated_api.py` (`7/7 PASS`) and `tests/verify_browser.py` (`ISOLATED E2E PASS`) succeeded; all `url-shortener-test` containers/networks/volumes were torn down afterward (`0` remaining).
- **Frontend Lint & Build:** `oxlint` (`0` warnings, `0` errors) and `vite build` (`788ms`) passed.
- **Unrelated Resources Untouched:** `word-finder-mysql` (`:3308`) and host Word Finder (`PID 16048` on `:8080`) unaffected.
- **Host `pytest` Note:** `pytest` was not run directly on the Windows host Python environment because `psycopg` and `redis` are intentionally installed only inside the containerized Python environment (`target: test`).

---

## 10. Remaining Technical Debt & Known Security Vulnerabilities

1. **Rate Limiter Security Defects (Deferred to Phase 3):** `backend/app/core/rate_limiter.py` still keys by `request.url.path` (allowing enumeration across short codes on `GET /{short_code}`), trusts leftmost `X-Forwarded-For`, and executes non-atomic `INCR` + `EXPIRE`.
2. **Missing SSRF / Self-Redirect / Max URL Length Validation (Deferred to Phase 3):** `ShortenRequest` does not block loopback/private/link-local IPs, embedded credentials, self-referential `SHORT_BASE_URL` loops, or excessively long URLs.
3. **Container & Service Hardening (Deferred to Phase 3):** Containers run as `root`, Redis has no password, and Nginx lacks gateway-level `limit_req` / security headers.
4. **Product Features (Later Phases):** Authentication, click analytics, custom aliases, expired-link cleanup job, and frontend automated tests.

---

## 11. Git Commit Hashes

- **Baseline Commit:** `7da97cbd358b9baaea55bacf62a06033ebae1658` (`chore: establish stable URL shortener baseline`)
- **Phase 2 Commit:** Created on `main` immediately following this report (`refactor: establish versioned migrations and backend engineering foundation`).

---

## 12. Recommended Next Phase

**Phase 3 — Security Hardening & Abuse Prevention:**
1. Fix rate-limiter route-template keying (`/{short_code}`), trusted proxy IP resolution, and atomic Redis Lua `INCR`/`EXPIRE` + Nginx `limit_req_zone` and security headers.
2. Add URL length limits, embedded-credential rejection, SSRF/loopback/private-IP blocking, and self-redirect loop prevention.
3. Run containers as non-root users, enable Redis authentication (`--requirepass`), and add security regression tests.
