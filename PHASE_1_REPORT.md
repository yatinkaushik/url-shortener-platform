# Phase 1 & Phase 1.1 Restoration Report: URL Shortener

**Date:** 2026-12-04  
**Workspace:** `d:\VS code\url-shortener`  
**Phase Goal:** Restore a fully functional, reproducible, host-accessible containerized URL Shortener application while preserving the existing architecture, persistent volumes, original PostgreSQL records, and unrelated projects on the host.

---

## 1. Executive Summary

Phase 1 and Phase 1.1 fully restored the URL Shortener stack from a non-functional state to a healthy, host-accessible 5-container Docker Compose deployment bound to `127.0.0.1:8081`.

**Key Outcomes:**
- **Host Port Conflict Resolved (Phase 1.1):** An unrelated local Word Finder Java process (`PID 16048`, `word-finder-api-0.0.1-SNAPSHOT.jar`) occupies host port `8080`. Without interfering with Word Finder, port `8081` was verified free and assigned to the URL Shortener gateway via configurable `GATEWAY_BIND_IP=127.0.0.1` and `GATEWAY_PORT=8081`, with `SHORT_BASE_URL=http://localhost:8081` and matching `CORS_ORIGINS`.
- **Primary Deployment Verified from Host:** `http://localhost:8081` and `http://127.0.0.1:8081` serve the URL Shortener React SPA (`200 OK`) and `/health` (`200 OK`, all services `"healthy"`), confirmed via both HTTP checks and Playwright Chromium browser verification.
- **Database Preserved & Verified Against Backup:** All 7 original records in `urlshortener.public.urls` match the pre-change backup (`urlshortener_backup_20261204.sql`) identically. (An 8th row was subsequently added at `23:49:58 UTC` via Chrome `158.0.0.0` testing the restored `:8081` gateway, with its `302` redirect observed in gateway logs.)
- **Restart Recovery & Port Persistence Verified:** Controlled restart (`docker compose restart backend nginx`) brought both containers back to `Up (healthy)` with `127.0.0.1:8081->80/tcp` intact.
- **Isolated Test Suite & Reusable Scripts:** All mutating backend `pytest` (`6 passed`), isolated API (`7/7`), and browser E2E (`http://localhost:18080`) checks passed against isolated ephemeral containers, which were cleanly removed afterward. Reusable test scripts are retained under `tests/`.

> **Security Note:** Known rate-limiter security vulnerabilities (`request.url.path` enumeration scope, spoofable `X-Forwarded-For`, non-atomic `INCR`+`EXPIRE`) and missing SSRF/auth protections remain deferred to Phase 2. **Do not treat this application as security-hardened for untrusted public traffic yet.**

---

## 2. Root Causes Resolved

| Component | Root Cause | Resolution |
| :--- | :--- | :--- |
| **Gateway (`url-shortener-gateway`)** | Unquoted `{7}` regex quantifier in `nginx/nginx.conf:39` caused `nginx: [emerg] unknown directive "7}$"`. | Quoted regex (`location ~ "^/[0-9a-zA-Z]{7}$"`) and switched `proxy_pass` to variables with `resolver 127.0.0.11`. |
| **Host Port `8080` Collision** | Unrelated Word Finder Java process (`PID 16048`) holds `0.0.0.0:8080` and `[::]:8080` on the Windows host, intercepting requests and blocking port re-binding on restart. | Verified `8081` free; configured `docker-compose.yml` to bind `${GATEWAY_BIND_IP:-127.0.0.1}:${GATEWAY_PORT:-8081}:80` and updated `SHORT_BASE_URL=http://localhost:8081`. |
| **PostgreSQL & Backend Auth** | Persistent volume `url-shortener_postgres_data` held `urladmin`/`urlshortener`, while `.env` and `docker-compose.yml` used `shortener_user`/`shortener_db`. `pg_isready` falsely reported `(healthy)`. | Standardized on `urladmin`/`urlshortener`, rotated `urladmin` password with user approval, parameterized `docker-compose.yml` via env vars, and replaced `pg_isready` with an authenticated `psql` `SELECT 1` check over container IP. |
| **Backend Lifespan Cleanup** | `db_pool.open()` ran without `wait=True` and `db_pool.close()` was skipped when `initialize_database()` failed before `yield`, causing `PoolTimeout` (30s) + `PythonFinalizationError`. | Added `timeout=10.0`, `connect_timeout=5`, `try/except/finally` cleanup for `db_pool.close()` and `redis_client.close()`, and safe exception logging without credential disclosure. |
| **Frontend API URL** | `VITE_API_BASE_URL=` (empty) fell back via `||` to `"http://localhost:8000"` in compiled JS. | Changed fallback to `?? ""`, added Vite dev proxy targeting `http://localhost:8081` in `vite.config.js`, and made `CORS_ORIGINS` configurable. |
| **Frontend CSS & UX** | Vite starter `index.css` broke `#root` width/borders/centering; non-JSON responses crashed `res.json()`; clipboard was unawaited; expiry omitted date; title was `"frontend"`. | Removed starter `index.css` rules, added `#root` centering + mobile `@media` rules, guarded JSON parsing + clipboard API, formatted full date+time, displayed `original_url`, and updated `<title>`. |
| **Validation Gaps** | Unbounded `expires_in_minutes` could trigger `timedelta` `OverflowError` (500); invalid `short_code` hit Redis/PostgreSQL unnecessarily. | Added `le=525600` (1 year) on `ShortenRequest.expires_in_minutes` and pre-validated `^[0-9a-zA-Z]{7}$` in `redirect_to_url`. |
| **File Encodings & Git Hygiene** | Source/config files contained UTF-8 BOM (`0xEF 0xBB 0xBF`) and/or CRLF line endings; `.gitignore` lacked backup patterns. | Normalized all text source/config files to UTF-8 (no BOM) with LF line endings; added `*.sql`, `*.dump`, `*.bak`, `backups/` to `.gitignore`. |

---

## 3. Complete List of Modified and Created Files

### Modified Files
- `.env` *(gitignored; UTF-8 no BOM, LF; rotated DB creds, `GATEWAY_BIND_IP=127.0.0.1`, `GATEWAY_PORT=8081`, `SHORT_BASE_URL=http://localhost:8081`, updated `CORS_ORIGINS`)*
- `.env.example` *(standardized `urladmin`/`urlshortener`, added `GATEWAY_BIND_IP`, `GATEWAY_PORT`, `SHORT_BASE_URL`, `CORS_ORIGINS`)*
- `.gitignore` *(added `*.sql`, `*.dump`, `*.bak`, `backups/`, normalized LF)*
- `docker-compose.yml` *(parameterized gateway binding `127.0.0.1:8081:80`, removed hardcoded DB password, added authenticated PG check and `frontend`/`nginx` healthchecks, waited on `service_healthy`)*
- `nginx/nginx.conf` *(quoted `{7}` regex, dynamic DNS variable upstreams, consistent proxy headers)*
- `backend/Dockerfile`, `backend/requirements.txt` *(normalized BOM + CRLF)*
- `backend/app/core/config.py` *(removed unused `os`, added `POSTGRES_*` fallback with `urllib.parse.quote`, updated `SHORT_BASE_URL` and `CORS_ORIGINS` defaults to `8081`)*
- `backend/app/core/database.py`, `backend/app/core/rate_limiter.py`, `backend/app/services/cache.py` *(bounded pool timeouts, normalized encodings)*
- `backend/app/main.py` *(guaranteed resource cleanup in `lifespan`, configurable CORS)*
- `backend/app/schemas/url.py` *(added `MAX_EXPIRATION_MINUTES = 525_600`)*
- `backend/app/services/shortener.py` *(removed unused `import psycopg`, normalized encoding)*
- `backend/app/api/v1/endpoints.py` *(added 7-char Base62 regex guard, structured 503 handling on DB errors)*
- `backend/tests/test_api.py` *(added `test_excessive_expiration_validation`)*
- `frontend/.dockerignore`, `frontend/.env`, `frontend/Dockerfile` *(normalized BOM + CRLF)*
- `frontend/index.html` *(updated `<title>URL Shortener</title>`)*
- `frontend/vite.config.js` *(added `/api` and `/health` dev proxy defaulting to `http://localhost:8081`)*
- `frontend/src/main.jsx`, `frontend/src/index.css`, `frontend/src/App.css`, `frontend/src/App.jsx` *(fixed CSS cascade, relative API fetch, error/clipboard handling, date+time expiry, destination URL, responsiveness)*

### Newly Created Files
- `backend/.dockerignore`
- `README.md`
- `PHASE_1_REPORT.md`
- `tests/docker-compose.test.yml` *(isolated test stack on `127.0.0.1:18080:80`)*
- `tests/verify_isolated_api.py` *(reusable isolated API + cache + rate-limit verification script)*
- `tests/verify_browser.py` *(reusable Playwright browser verification for primary `:8081` read-only + isolated `:18080` E2E)*

---

## 4. Host Port Binding, Container Health, and Restart Recovery

### Actual Host Port Bindings (Verified via `docker ps`, `docker inspect`, and `netstat`)
- `docker inspect url-shortener-gateway --format '{{json .NetworkSettings.Ports}}'` → `{"80/tcp":[{"HostIp":"127.0.0.1","HostPort":"8081"}]}`
- `netstat -ano | findstr :8081` → `TCP 127.0.0.1:8081 0.0.0.0:0 LISTENING 3584`
- Unrelated Word Finder (`PID 16048` on `:8080` and `word-finder-mysql` on `:3308`) remained running and unaffected.

### Container Health Status (`docker ps --filter "name=url-shortener"`)
| Container | Image | Status | Ports |
| :--- | :--- | :--- | :--- |
| `url-shortener-gateway` | `nginx:alpine` | `Up (healthy)` | `127.0.0.1:8081->80/tcp` |
| `url-shortener-backend` | `url-shortener-backend` | `Up (healthy)` | `8000/tcp` |
| `url-shortener-frontend` | `url-shortener-frontend` | `Up (healthy)` | `80/tcp` |
| `url-shortener-postgres` | `postgres:17-alpine` | `Up (healthy)` | `5432/tcp` |
| `url-shortener-redis` | `redis:7-alpine` | `Up (healthy)` | `6379/tcp` |

### Controlled Restart Recovery
- Executed `docker compose restart backend nginx`.
- Both `url-shortener-backend` and `url-shortener-gateway` recovered to `Up (healthy)` within 15 seconds.
- Verified `NetworkSettings.Ports` remained `{"80/tcp":[{"HostIp":"127.0.0.1","HostPort":"8081"}]}` after the restart.

---

## 5. Database Backup & Preservation Verification

- **Backup Location (outside Git tree):** `C:\Users\kaush\.gemini\antigravity\brain\c8df637b-6e51-4431-99a6-f6b8bdb915aa\scratch\urlshortener_backup_20261204.sql` (`7,098` bytes).
- **Backup Integrity Comparison:** Parsed all 7 `COPY public.urls` rows from the backup (UTF-16LE) and compared against live `COPY (SELECT id, short_code, original_url, created_at, expires_at FROM public.urls ORDER BY id) TO STDOUT`.
  - Result: `Backup row count=7`, `All 7 backup rows still identically present in live DB: True` (`id` `1..7` preserved identically; `id=8` created at `2026-12-03 23:49:58.470443+00` via Chrome user check on `:8081`).

---

## 6. Verification Results

### 6.1 Primary Gateway (`http://localhost:8081` & `http://127.0.0.1:8081`)
- `GET http://localhost:8081/` → `200 OK`, `<title>URL Shortener</title>`
- `GET http://127.0.0.1:8081/` → `200 OK`, `<title>URL Shortener</title>`
- `GET http://localhost:8081/health` → `200 OK`, `{"status":"healthy","services":{"api":"healthy","database":"healthy","redis":"healthy"}}`
- `GET http://127.0.0.1:8081/health` → `200 OK`, all services `"healthy"`
- `url-shortener-backend` runtime settings: `SHORT_BASE_URL=http://localhost:8081`, `CORS_ORIGINS=['http://localhost:8081', 'http://127.0.0.1:8081', 'http://localhost:5173', 'http://127.0.0.1:5173']`

### 6.2 Browser Verification (`tests/verify_browser.py` via Playwright Chromium `159.0.8154.6`)
- **Primary Gateway (`http://localhost:8081`, read-only):**
  - Title `"URL Shortener"`, `"Never"` option label, same-origin `fetch('/health')` `200` healthy.
  - Desktop (`1280×800`): `rgb(15, 23, 42)` background, `0px` `#root` border, centered `600px` card (`left: 340`, `right: 940`), zero horizontal overflow.
  - Mobile (`375×812`): `scrollWidth: 375` (zero overflow), zero console/page/network errors.
- **Isolated Stack (`http://localhost:18080`, full E2E):**
  - Shortened `https://example.com/playwright-e2e-test` (`1 Hour` expiry) via same-origin `http://localhost:18080/api/v1/shorten` (`201`) → `http://localhost:18080/JlAmyZW`.
  - Displayed destination URL, 7-char code, and full date+time (`Expires: Dec 4, 2026, 6:22 AM`).
  - Clipboard copy (`Copied`, clipboard content matched), `302` Visit redirect verified, mobile (`375×812`) zero overflow, zero console/page errors.

### 6.3 Backend `pytest` & Isolated API Suite (`http://localhost:18080`)
- `docker exec url-shortener-test-backend-1 pytest -v`: **`6 passed in 0.88s`** (`test_root_endpoint`, `test_health_check`, `test_shorten_and_redirect_flow`, `test_invalid_url_validation`, `test_excessive_expiration_validation`, `test_nonexistent_url_returns_404`).
- `python -B tests/verify_isolated_api.py`: **`7/7 PASS`** (permanent `201` with configured base URL, `302` Location with query string, Redis `X-Cache: HIT`/`MISS` cycle, expired link `404`, invalid-format short code `404` skipping DB/cache lookup, `10× 201 + 11th 429` rate limiting, gateway query string check).

### 6.4 Temporary Cleanup Investigation & Final State
- **Why the earlier `down -v` command reported exit code 1:** PowerShell 5.1 wrapped Docker Compose's stderr progress messages (`Container ... Removed`, `Network ... Removed`) as `NativeCommandError` when `2>&1` was used; the cleanup itself had succeeded completely.
- **Confirmed clean after Phase 1.1 test run:** `docker ps -a --filter "name=url-shortener-test"` and `docker network ls --filter "name=url-shortener-test"` returned empty, and `docker volume ls` confirmed only `3tier_mysql-data`, `trie_word_finder_mysql_data`, `url-shortener_postgres_data`, and `url-shortener_redis_data` remain.
- Obsolete scratch scripts were removed; only the verified backup `urlshortener_backup_20261204.sql` remains outside the repository.

---

## 7. Remaining Known Security & Architecture Issues

1. **Rate Limiter Vulnerabilities (Phase 2):** `backend/app/core/rate_limiter.py` keys by `request.url.path` (allowing enumeration across short codes), reads spoofable leftmost `X-Forwarded-For`, and uses non-atomic `INCR` + `EXPIRE`.
2. **Missing SSRF / Self-Redirect / URL Length Validation (Phase 2):** `ShortenRequest` does not block private/loopback/link-local IPs, embedded credentials, self-referential `SHORT_BASE_URL` loops, or oversized URLs.
3. **Database Migrations & Indexing (Phase 2):** Redundant `idx_urls_short_code` index alongside `UNIQUE (short_code)`; no Alembic migrations or expired-row purge job.
4. **Container & Runtime Hardening (Phase 2):** Containers run as `root`, Redis has no password, `backend/requirements.txt` is unpinned and includes test packages, and `/docs` is not gated by `APP_ENV`.
5. **Missing Product Features (Later Phases):** Click analytics/stats, custom aliases, link management/history, and authentication.
