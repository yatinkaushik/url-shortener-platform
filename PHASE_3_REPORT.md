# Phase 3 Report: Security Hardening and Abuse Prevention

**Date:** 2026-12-07  
**Workspace:** `d:\VS code\url-shortener`  
**Previous Commit (Phase 2):** `30c50fc` (`refactor: establish versioned migrations and backend engineering foundation`)

---

## 1. Executive Summary

Phase 3 hardened the URL Shortener platform across all trust boundaries while preserving all 8 existing PostgreSQL records, keeping the primary gateway on `127.0.0.1:8081`, and leaving unrelated host services untouched.

**Key Security Outcomes:**
- **STRIDE Threat Model:** Documented assets, trust boundaries, threats, controls, and residual risks in [SECURITY.md](SECURITY.md).
- **Trusted Proxy & Atomic Rate Limiting:** Eliminated `X-Forwarded-For` spoofing (Nginx overwrites forwarding headers with `$remote_addr`; backend checks peer IP against `TRUSTED_PROXY_CIDRS`), removed `short_code` from redirect rate-limit keys (closing enumeration bypass), replaced `INCR`+`EXPIRE` with an atomic Redis Lua script with legacy `TTL=-1` self-healing, and enforced fail-closed (`503`) on `/api/v1/shorten` vs. fail-open + Nginx `limit_req` on `/{short_code}`.
- **Gateway Defense-in-Depth & Security Headers:** Added Nginx `limit_req_zone` (`15r/m` shorten, `180r/m` redirect, `429`), `16k` body limit, timeouts, `server_tokens off`, strict CSP (`script-src 'self'`, `style-src 'self'`, `frame-ancestors 'none'`), `nosniff`, `DENY`, `Referrer-Policy`, and `Permissions-Policy` (without HSTS on HTTP localhost).
- **Destination URL Safety & Negative Caching:** Added syntactic URL validation (length `<= 2048`, control-char rejection, no embedded credentials, no `localhost`/loopback/private/link-local/unspecified/IPv4-mapped IPv6/integer/hex/octal IPs, no self-referential loops) and bounded `SET NX` negative caching (`30s`) with embedded exact expiration timestamps in positive cache payloads.
- **Database Least Privilege & Container Hardening:** Separated `urladmin` (one-shot `migrator` only) from non-superuser `shortener_app` (`SELECT, INSERT` on `urls`, `USAGE, SELECT` on `urls_id_seq`, `SELECT` on `schema_migrations`), removed all migration/admin credentials from `url-shortener-backend`'s environment, and ran `migrator`, `backend`, `frontend`, and `nginx` as non-root users (`10001:10001` / `101:101`) with `read_only: true`, `cap_drop: ["ALL"]`, and `no-new-privileges:true`.
- **Verification:** **70/70 backend tests passed (`92%` coverage)**, `pip-audit` & `npm audit` found 0 known advisories, isolated API (`7/7`) and Playwright browser checks on both `:8081` (read-only) and `:18080` (E2E) passed, and all 8 primary DB rows matched the pre-Phase-3 backup (`SHA256` identical).

---

## 2. Threat Model & Vulnerabilities Identified

Full STRIDE analysis is documented in [SECURITY.md](SECURITY.md). Summarized demonstrated vulnerabilities resolved in Phase 3:

| ID | Vulnerability | Before (Phase 2) | After (Phase 3) |
| :--- | :--- | :--- | :--- |
| **V1** | `X-Forwarded-For` spoofing | Nginx appended `$proxy_add_x_forwarded_for`; backend blindly trusted leftmost IP `split(",")[0]` | Nginx overwrites `X-Real-IP` & `X-Forwarded-For` with `$remote_addr`; backend honors forwarding headers only from `TRUSTED_PROXY_CIDRS` |
| **V2** | Redirect enumeration bypass | `ratelimit:{ip}:{request.url.path}` created a separate 120/min bucket per `short_code` | Key scoped to `ratelimit:redirect:{client_ip}` across all codes (`120/60s`) + Nginx `180r/m` |
| **V3** | Non-atomic `INCR` + `EXPIRE` race | Crash between `INCR` and `EXPIRE` left `TTL=-1` permanent lockouts | Single atomic Redis Lua script (`INCR` + `TTL` + `EXPIRE` when `1` or `ttl < 0`) |
| **V4** | Redis outage unthrottled creation | `POST /api/v1/shorten` failed open if Redis was down | Shortening fails closed (`503`); redirects fail open to DB protected by Nginx `limit_req` |
| **V5** | Unsafe destination URLs | Accepted `localhost`, `127.0.0.1`, `169.254.169.254`, `user:pass@`, integer/hex IPs, self-loops, multi-MB strings, control chars | `validate_destination_url` rejects all disallowed literal/encoded IPs, embedded creds, self-loops, control chars, and `> 2048` chars (`422`) |
| **V6** | Cache penetration & sub-second rounding | Missing codes always hit PostgreSQL; sub-second remaining expiry rounded up to `1s` | Bounded `30s` negative cache via `SET ... NX EX`; positive payloads embed exact `expires_at` epoch; `<1s` expiry skips Redis |
| **V7** | Over-privileged DB runtime role | `backend` connected as superuser `urladmin` with `POSTGRES_PASSWORD` in container env | `backend` connects as non-superuser `shortener_app`; `urladmin` used only by one-shot `migrator` |
| **V8** | Root containers & writable rootfs | `backend`, `frontend`, `nginx` ran as `root` with writable filesystems and default caps | All 4 app/gateway/migrator containers run non-root (`10001`/`101`) with `read_only: true`, `cap_drop: [ALL]`, `no-new-privileges:true` |
| **V9** | Missing gateway limits & headers | No Nginx `limit_req`, no `client_max_body_size` cap, default `Server: nginx/1.x`, no CSP/security headers, `allow_credentials=True` | `16k` body limit, timeouts, `limit_req`, `server_tokens off`, strict CSP/security headers on all responses, `CORS_ALLOW_CREDENTIALS=false` |

---

## 3. Exact Mitigation Details

### 3.1 Rate-Limiter Algorithm & Failure Policy (`backend/app/core/rate_limiter.py`)
- **Lua Script:** Atomically executes `INCR` on `ratelimit:{scope}:{client_ip}`, reads `TTL`, and sets `EXPIRE` when `current == 1 or ttl < 0` (recovering legacy keys without TTLs), returning `{current, ttl}`.
- **Scopes & Defaults:**
  - `shorten`: `10` requests / `60s`, `fail_closed=True` (HTTP `503` if Redis is unavailable).
  - `redirect`: `120` requests / `60s`, `fail_closed=False` (preserves redirect availability via DB while Nginx `limit_req zone=redirect_limit rate=180r/m burst=60` guards against floods).
- **Limitation:** Fixed-window counters permit up to `2×` limit across a minute boundary.

### 3.2 Trusted-Proxy Configuration (`nginx/nginx.conf`, `backend/app/core/config.py`)
- Nginx sets `proxy_set_header X-Real-IP $remote_addr;` and `proxy_set_header X-Forwarded-For $remote_addr;` on all proxied routes.
- Backend `extract_client_ip(request)` validates `request.client.host` against `TRUSTED_PROXY_CIDRS` (defaulting to loopback + Docker private RFC1918 CIDRs; wildcard `*` and `0.0.0.0/0` rejected at startup). Direct untrusted peers cannot spoof forwarding headers. IPv4-mapped IPv6 (`::ffff:x.x.x.x`) and IPv6 addresses are normalized via `ipaddress`.

### 3.3 Gateway Limits & Security Headers (`nginx/nginx.conf`)
- `client_max_body_size 16k;`, `client_body_timeout 10s;`, `client_header_timeout 10s;`, `send_timeout 10s;`, `proxy_read_timeout 15s;`, `server_tokens off;`.
- `limit_req_zone ... zone=shorten_limit:10m rate=15r/m;` (`burst=10 nodelay`) and `zone=redirect_limit:10m rate=180r/m;` (`burst=60 nodelay`), `limit_req_status 429;`. Thresholds sit slightly above backend limits (`10/m`, `120/m`) so FastAPI remains authoritative for normal `429` + `Retry-After` responses while Nginx absorbs high-rate abuse. `/health`, `/live`, `/ready`, and static assets `/` are unthrottled.
- Headers applied with `always` (including `4xx`/`5xx`):
  - `Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none';`
  - `X-Content-Type-Options: nosniff`
  - `Referrer-Policy: strict-origin-when-cross-origin`
  - `X-Frame-Options: DENY`
  - `Permissions-Policy: camera=(), microphone=(), geolocation=(), payment=(), usb=()`
  - HSTS intentionally omitted on HTTP localhost (required alongside TLS 1.2+ in future public deployment).

### 3.4 Destination URL Validation Policy (`backend/app/core/url_validator.py`)
- Enforces `http`/`https`, `<= 2048` chars, no control characters, no embedded credentials, no `localhost`/`*.localhost`, no self-referential `SHORT_BASE_URL` host+port, and no non-public IP literals (including IPv4-mapped IPv6, 6to4/Teredo, and integer/hex/octal IPv4 via `socket.inet_aton`).
- Preserves valid paths, queries, and fragments. Existing 8 DB rows were inspected (0 policy violations).
- **Important:** No DNS lookup or server-side fetch is performed; hostname-based private DNS, DNS rebinding, and external phishing cannot be blocked syntactically.

### 3.5 Cache Security Changes (`backend/app/services/cache.py`, `shortener.py`)
- Positive entries serialize `{"u": original_url, "e": expires_at_ts}` (with sub-second `<1s` expiry skipping Redis write, and cache-hit timestamp check rejecting expired entries even before Redis eviction).
- Missing/expired DB lookups store `NEGATIVE_CACHE_SENTINEL` with `SET ... EX 30 NX` (cannot overwrite a concurrent newly created positive entry); `create_short_url` overwrites negative entries immediately.
- Redis runs with `--maxmemory 128mb --maxmemory-policy allkeys-lru`.

### 3.6 Database Privilege Model (`docker-compose.yml`, `backend/app/db/migrate.py`)
- **`urladmin` (`rolsuper = t`):** Retained for `postgres` initialization, `migrator` DDL, and backup/recovery.
- **`shortener_app` (`rolsuper = f, rolcreaterole = f, rolcreatedb = f`):** Granted `CONNECT`, `USAGE` on `public`, `SELECT, INSERT` on `urls`, `USAGE, SELECT` on `urls_id_seq`, and `SELECT` on `schema_migrations`. Verified `url-shortener-backend` env contains only `DATABASE_URL` (`shortener_app`) and zero `urladmin` / `MIGRATION_DATABASE_URL` / `POSTGRES_PASSWORD` values.

### 3.7 Container Security Configuration
- `backend`, `migrator`: `USER 10001:10001`, `read_only: true`, `tmpfs: [/tmp]`, `cap_drop: [ALL]`, `no-new-privileges:true`.
- `frontend`, `nginx`: `USER 101:101`, `listen 8080` (non-privileged), `read_only: true`, `tmpfs: [/var/cache/nginx:uid=101,gid=101, /run:uid=101,gid=101, /tmp:uid=101,gid=101]`, `cap_drop: [ALL]`, `no-new-privileges:true`.
- `postgres`, `redis`: `no-new-privileges:true`, no host ports exposed. Retain default entrypoint/image user & capabilities required for `/var/lib/postgresql/data` and `/data` volume ownership.

---

## 4. Test Results, Coverage, and Dependency Scans

### 4.1 Backend Test Suite (`pytest -v --cov=app --cov-report=term-missing`)
- **Result:** **`70 passed in 1.53s`** (0 failed, 0 skipped) inside isolated `url-shortener-test-backend-1`.
- **Coverage:** **`92%`** across **`783`** statements (`63` missed):
  - `100%`: `app/api/health.py`, `app/api/redirect.py`, `app/api/v1/urls.py`, `app/core/config.py`, `app/db/url_repository.py`, `app/services/shortener.py`
  - `98%`: `app/core/rate_limiter.py`
  - `95%`: `app/schemas/url.py`
  - `91%`: `app/core/exceptions.py`
  - `89%`: `app/main.py`
  - `88%`: `app/core/url_validator.py`
  - `87%`: `app/core/logging.py`, `app/services/cache.py`
  - `85%`: `app/db/migrate.py`
  - `84%`: `app/db/connection.py`

### 4.2 Gateway, Browser, and Frontend Checks
- `tests/verify_browser.py` (Playwright Chromium):
  - Primary `http://localhost:8081` (read-only): `PASS` (`title: 'URL Shortener'`, `health: healthy`, desktop `1280×800` centered, mobile `375×812` zero overflow, zero CSP/console/network errors).
  - Isolated `http://localhost:18080` (E2E): `PASS` (same-origin `POST /api/v1/shorten` `201`, clipboard copy, `302` Visit redirect, mobile `375×812` zero overflow, zero CSP/console errors).
- `tests/verify_isolated_api.py` (`:18080`): **`7/7 PASS`** (headers + `/openapi.json`, shorten `201`, cache HIT->MISS->HIT, unsafe URLs `422` + `413` oversized body, expired link `404`, negative caching + invalid format skip, forged `X-Forwarded-For`/`X-Real-IP` blocked at `10× 201 + 429`).
- Frontend `oxlint`: `0` warnings, `0` errors (`85ms`); `vite build`: `703ms`.

### 4.3 Dependency & Secret Scans
- `pip-audit -r requirements.txt` & `pip-audit -r requirements-dev.txt`: `No known vulnerabilities found` *(limitation: covers PyPI advisory DB only, not OS/Debian/Alpine base packages)*.
- `npm audit --json`: `0` vulnerabilities across `68` dependencies.
- Git history & tracked-file scan (`64` tracked files + all commit diffs): zero `.env` files, zero credentials, zero SQL backups, and zero DB records found.
- Unrelated Docker image scanning (`trivy`/`grype`) was not available on host and is noted as a scanner limitation.

---

## 5. Data Preservation & Restart Verification

- **Pre-Phase-3 Backup:** `C:\Users\kaush\.gemini\antigravity\brain\c8df637b-6e51-4431-99a6-f6b8bdb915aa\scratch\urlshortener_pre_phase3_backup_20261207.sql` (`5,114` bytes).
- **Post-Deployment SHA-256 Match:** `Backup rows=8, Live rows=8, Exact SHA256 match=True` (`8be180f7079f06f767c58ccce80a5ac1371166ec53e8438e0620e8dcdbc94e0a`).
- **Controlled Restart (`docker compose restart backend nginx`):** All 5 primary containers healthy, `127.0.0.1:8081->8080/tcp` persisted, `GET http://localhost:8081/health` returned `200` with all security headers verified.
- **Cleanup & Unrelated Resources:** `url-shortener-test` stack torn down (`0` remaining test containers/networks/volumes); unrelated containers/volumes untouched.

---

## 6. Remaining Risks & Limitations

1. Hostname-based internal DNS targets, DNS rebinding, and phishing destinations cannot be prevented via syntactic URL checks alone.
2. Localhost runs over HTTP without TLS/HSTS; Redis runs unauthenticated on the isolated bridge network.
3. Fixed-window rate limits permit up to `2×` burst across minute boundaries.
4. No user authentication, custom aliases, click analytics, or automatic expired-row cleanup yet.

---

## 7. Modified and Created Files

### Created
- `SECURITY.md`, `PHASE_3_REPORT.md`
- `backend/app/core/url_validator.py`
- `backend/tests/test_security.py`

### Modified
- `.env` *(gitignored)*, `.env.example`, `README.md`, `docker-compose.yml`
- `nginx/nginx.conf`, `frontend/Dockerfile`, `frontend/nginx.conf`
- `backend/Dockerfile`, `backend/app/main.py`
- `backend/app/core/config.py`, `backend/app/core/exceptions.py`, `backend/app/core/logging.py`, `backend/app/core/rate_limiter.py`
- `backend/app/db/migrate.py`
- `backend/app/schemas/url.py`, `backend/app/services/cache.py`, `backend/app/services/shortener.py`
- `backend/app/api/v1/urls.py`, `backend/app/api/redirect.py`
- `backend/tests/test_config.py`, `backend/tests/test_migrations.py`, `backend/tests/test_unit_shortener.py`
- `tests/docker-compose.test.yml`, `tests/verify_isolated_api.py`

---

## 8. Git Commit

- Local commit created on `main` immediately following this report: `security: harden rate limiting, URL validation and infrastructure trust boundaries` (no remote configured or pushed).
