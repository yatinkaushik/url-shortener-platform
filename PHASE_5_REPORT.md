# Phase 5 Report: Authentication, Authorization and Personal Link Management

**Date:** 2026-12-07  
**Workspace:** `d:\VS code\url-shortener`  
**Previous Commit (Phase 4):** `2d28f55`  

---

## 1. Executive Summary

Phase 5 added first-party email/password user accounts, opaque server-side sessions, session-bound CSRF protection, ownership-based personal link management, a protected dashboard/account frontend, and dedicated rate-limit Redis isolation — while preserving backward-compatible anonymous link shortening, leaving all 8 primary PostgreSQL records (`owner_id = NULL`, `SHA256` prefix `687363931619953c`) untouched, and keeping the primary gateway on `127.0.0.1:8081`.

**Resolved Task 1 Baseline Notes:**
- **Pytest Warning Investigation:** Both warnings observed in Phase 4 pytest output originate inside third-party packages (`fastapi/telemetry/_api.py` importing `opentelemetry._logs` and `fastapi/testclient.py` Starlette `httpx2` notice); zero warnings originate in application code (`app/*`). Kept visible so application warnings remain detectable.
- **QR Independent Decode Verification:** Strengthened `App.test.jsx` to decode the actual `generateQrAssets(targetUrl)` 8-bit RGBA PNG output buffer using Node `zlib.inflateSync` -> `jsQR`, and extended `verify_browser.py` to decode Chromium's live rendered `img.qr-image` `data:image/png;base64,...` data URI directly with `jsQR`.

---

## 2. Authentication Architecture, Password Hashing & Session Lifecycle

- **Password Hashing ([security.py](backend/app/core/security.py)):**
  - Library: `argon2-cffi==25.1.0` (`Type.ID`, Argon2id).
  - Parameters (configured in [config.py](backend/app/core/config.py)): `time_cost = 2`, `memory_cost = 19456` KiB (~19 MiB), `parallelism = 1`, `hash_len = 32`, `salt_len = 16`.
  - Policy: `12`–`128` characters (<= 512 UTF-8 bytes), no silent truncation, no arbitrary composition rules (supports long passphrases and password managers), normalized lowercase trimmed email (`3–254` chars, syntax-validated only without claiming ownership).
  - Enumeration / Timing Mitigation: Login always executes Argon2id verification against `DUMMY_PASSWORD_HASH` for unknown accounts and returns an identical HTTP `401` `{"detail": "Invalid email or password."}`.
- **Session Lifecycle ([auth_repository.py](backend/app/db/auth_repository.py), [auth.py](backend/app/services/auth.py)):**
  - Opaque 256-bit `secrets.token_urlsafe(32)` session token stored as SHA-256 `token_hash` (`CHAR(64)`) in `user_sessions` (never plaintext, never returned in JSON, never stored in `localStorage`).
  - `HttpOnly`, `SameSite=Lax`, `Path=/`, no `Domain`; `Secure` enabled automatically in production or HTTPS (`COOKIE_SECURE=false` permitted only on local HTTP development).
  - Idle timeout `7` days (`SESSION_IDLE_TTL_SECONDS = 604800`, throttled sliding refresh every `300s`), hard absolute cap `30` days (`SESSION_ABSOLUTE_TTL_SECONDS = 2592000`), max `10` active sessions per user, and bounded expired/stale batch pruning (`LIMIT 100`/`200`).
  - Login and registration rotate any prior session (revoking old incoming session tokens to prevent fixation); password changes atomically update `password_hash` and revoke all prior sessions; `POST /api/v1/auth/logout` and `DELETE /api/v1/auth/sessions/{id}` revoke server records immediately.

---

## 3. CSRF Protection Design ([dependencies.py](backend/app/core/dependencies.py), [security.py](backend/app/core/security.py))

- Uses HMAC-SHA256 tokens signed with `CSRF_SECRET_KEY` (enforced >= 32 chars in `production`) carrying an explicit issue timestamp (`CSRF_TOKEN_TTL_SECONDS = 43200`, 12 hours).
- **Authenticated requests (`s.<ts>.<hmac>`):** Cryptographically bound to `(session.id, session.csrf_secret)`. Missing, tampered, expired, or cross-session tokens fail with HTTP `403`.
- **Pre-login requests (`a.<ts>.<hmac>`):** Bound to a dedicated `HttpOnly; SameSite=Lax; Path=/` random cookie nonce (`url_shortener_pre_csrf`) issued on `GET /api/v1/auth/csrf` / `me` to stop Login/Register CSRF.
- **Origin/Referer Validation:** State-changing endpoints reject mismatches against `settings.allowed_origins_set` when `Origin` or `Referer` headers are present.
- **CSP Compatibility:** Tokens live solely in React context memory (`AuthContext.jsx`) and travel via `X-CSRF-Token` headers on `POST`/`PATCH`/`DELETE` `credentials: "same-origin"` requests (zero `'unsafe-inline'`, zero `localStorage`). Anonymous `POST /api/v1/shorten` remains API-compatible without forcing pre-login CSRF cookies unless authenticated.

---

## 4. Database Schema, Migrations & Runtime Privileges

- **New Migration ([0004_auth_sessions_and_link_ownership.sql](backend/migrations/0004_auth_sessions_and_link_ownership.sql)):**
  - `users`: `id`, `email` (unique normalized lowercase CHECK), `password_hash`, `is_active`, `created_at`, `updated_at`, `password_changed_at`.
  - `user_sessions`: `id` (UUID PK), `user_id` FK (`ON DELETE CASCADE`), `token_hash` (unique `CHAR(64)`), `csrf_secret` (`CHAR(64)`), `created_at`, `last_seen_at`, `idle_expires_at`, `absolute_expires_at`, `revoked_at`, `user_agent`, plus expiry/order constraints and partial index `idx_user_sessions_active_expiry`.
  - `urls` extensions: nullable `owner_id` (`REFERENCES users(id) ON DELETE SET NULL`), nullable `title` (`VARCHAR(120)`), `updated_at`, `deactivated_at`, `deleted_at`, and partial ownership indexes (`idx_urls_owner_created`, `idx_urls_owner_updated`).
  - **Rollback Limitation:** Reverting `0004` after production auth traffic would discard user accounts, sessions, and ownership/title metadata; restore from a pre-migration backup (`urlshortener_pre_phase5_backup_20261207.sql`).
- **Least-Privilege Runtime Role ([migrate.py](backend/app/db/migrate.py)):**
  - `shortener_app` remains non-superuser (`rolsuper=f`) and receives:
    - `urls`: `SELECT, INSERT`, column-level `UPDATE (original_url, title, expires_at, updated_at, deactivated_at, deleted_at)` (`short_code`, `owner_id`, `id`, `created_at` non-updatable by runtime role), `DELETE` revoked.
    - `users`: `SELECT, INSERT`, column-level `UPDATE (email, password_hash, updated_at, password_changed_at)`, `DELETE` revoked.
    - `user_sessions`: `SELECT, INSERT, DELETE` (for bounded expired-session pruning), column-level `UPDATE (last_seen_at, idle_expires_at, revoked_at)`.
  - Per-user ownership authorization is enforced by parameterized application queries (`WHERE owner_id = %s AND deleted_at IS NULL`); PostgreSQL RLS is not enabled on `shortener_app`.

---

## 5. Ownership, API Contracts & Cache Consistency

- **API Endpoints:**
  - Auth ([auth.py](backend/app/api/v1/auth.py)): `GET /api/v1/auth/csrf`, `GET /api/v1/auth/me`, `POST /api/v1/auth/register`, `POST /api/v1/auth/login`, `POST /api/v1/auth/logout`, `POST /api/v1/auth/change-password`, `GET /api/v1/auth/sessions`, `DELETE /api/v1/auth/sessions/{session_id}` (all setting `Cache-Control: no-store, no-cache, must-revalidate, private`).
  - Shortening ([urls.py](backend/app/api/v1/urls.py)): `POST /api/v1/shorten` (`extra="forbid"` rejects client-supplied `owner_id`/`user_id` with `422`; anonymous callers retain `owner_id=NULL`; authenticated callers bind `owner_id` solely from session).
  - Personal Link Management ([links.py](backend/app/api/v1/links.py)): `GET /api/v1/links` (pagination `page_size<=50`, escaped `ILIKE` search, `active|expired|deactivated|all`, sort by `created_at|updated_at`), `GET /api/v1/links/{short_code}`, `PATCH /api/v1/links/{short_code}` (title, destination re-validated by URL safety rules, `expires_in_minutes` up to 1 year from update time or `clear_expiration=true`, `is_active`), `DELETE /api/v1/links/{short_code}` (soft delete keeping alias permanently reserved). All return HTTP `404` for nonexistent, deleted, anonymous, or cross-account resources.
- **Correctness-First Cache Strategy ([shortener.py](backend/app/services/shortener.py), [cache.py](backend/app/services/cache.py)):**
  - Immutable anonymous links (`owner_id IS NULL`) keep full Redis positive + bounded negative caching (`X-Cache: HIT/MISS`).
  - Mutable account-owned links (`owner_id IS NOT NULL`) **bypass positive Redis caching entirely**, reading authoritative PostgreSQL on redirects so edits, expirations, deactivations, and soft deletions apply immediately without relying on TTL or global flushes, and Redis outages during DB mutations cannot leave stale positive entries.
  - Trade-off: Redirects for account-owned links incur one primary-key/unique-index PostgreSQL read per request instead of a Redis positive cache hit.

---

## 6. Rate Limiting & Container Topology ([docker-compose.yml](docker-compose.yml), [nginx.conf](nginx/nginx.conf))

- Added dedicated private Redis container `redis-ratelimit` (`redis:7-alpine`, `--save "" --appendonly no --maxmemory 64mb --maxmemory-policy noeviction`) solely for atomic rate-limit counters (`shorten`, `redirect`, `auth_register`, `auth_login_ip`, `auth_login_acct`, `auth_password`, `auth_sessions`, `links_manage`), preventing `allkeys-lru` URL cache churn from evicting rate limits. Sensitive auth/shorten/management routes fail closed (`503`).
- Checked existing DB aliases: `0` collisions with `login`, `register`, `dashboard`, `account`, `settings`. Added `auth_limit` (`30r/m`) in [nginx.conf](nginx/nginx.conf) on `/api/v1/auth/{login,register,change-password}` while keeping SPA routes served cleanly on direct navigation.

---

## 7. Frontend Auth & Dashboard ([frontend/src](frontend/src))

- Added `AuthContext` (`in-memory` state, zero `localStorage` tokens/passwords), History-API routing (`/`, `/login`, `/register`, `/dashboard`, `/account`, `/settings`), [Navbar.jsx](frontend/src/components/Navbar.jsx), [AuthPages.jsx](frontend/src/components/AuthPages.jsx), and [DashboardPage.jsx](frontend/src/components/DashboardPage.jsx).
- Dashboard provides real account counts (no fake analytics), create-link toggle, search, status filters, sorting, pagination, QR preview/download, inline title/URL/expiration edits, pause/reactivate, and confirmed delete. Guest browser-local history stays strictly separated from account-owned links with explicit UI explanations.

---

## 8. Verification, Coverage, Scans & Database Preservation

| Check | Outcome | Observed Result |
| :--- | :--- | :--- |
| **Backend Pytest + Coverage (Isolated)** | Passed | **137 passed, 2 third-party warnings**, **92% coverage** (`links.py` `100%`, `urls.py` `100%`, `alias_validator.py` `100%`, `schemas/auth.py` `100%`, `config.py` `98%`, `rate_limiter.py` `98%`, `url_repository.py` `98%`, `shortener.py` `98%`, `dependencies.py` `94%`, `services/auth.py` `94%`) |
| **Frontend Vitest, Lint & Build** | Passed | **2 files, 12 passed** (`App.test.jsx` 8 including real `generateQrAssets` PNG->`jsQR` decode; `AuthDashboard.test.jsx` 4); `oxlint`: **0 warnings, 0 errors** on 20 files; `vite build`: `299.25 kB` JS (`built in 1.11s`) |
| **Restored-Backup Migration (`0004`)** | Passed | Applied `0004` on restored `urlshortener_pre_phase5_backup_20261207.sql` in `19ms`; `8` rows preserved (`owner_id=NULL`); `test_app` least privilege verified |
| **Isolated API & Playwright E2E (`:18080`)** | Passed | `verify_isolated_api.py` (**9/9 sections PASS**); `verify_browser.py` passed all guest + multi-account Auth/Dashboard/CSRF/revocation/QR decode/mobile `375x812` flows (`0` console/page errors excluding expected `409`); `url-shortener-test` stack and volumes removed (`0` leftover) |
| **Dependency Scans** | Passed | `pip-audit -r requirements.txt` & `requirements-dev.txt`: **No known vulnerabilities found**; `npm audit --json`: **0 total vulnerabilities** *(Limitation: covers pinned PyPI/npm packages only, not OS base image CVEs or application logic)* |
| **Primary Stack & DB Preservation (`:8081`)** | Passed | All **6 runtime containers** `Up (healthy)`, `migrator Exited (0)`, `127.0.0.1:8081->8080/tcp`, controlled `backend` + `nginx` restart recovered, `migrate status` shows `['0001', '0002', '0003', '0004']` (`checksum_mismatches: []`), backend env free of admin credentials, `8` pre-existing DB rows verified identical (`SHA256` prefix `687363931619953c`, `0` users/sessions), `verify_browser.py` read-only check & direct SPA routes passed |

**Failed or Skipped Checks:** None (on isolated E2E, the primary check was executed separately via `SKIP_ISOLATED_E2E=1` after primary deployment rather than mutating primary).

---

## 9. Remaining Risks & Public-Deployment Prerequisites

- Public internet deployment remains blocked without: HTTPS termination + HSTS, `APP_ENV=production` + `COOKIE_SECURE=true`, Redis `--requirepass` + TLS, external email delivery for email ownership verification & password recovery, account-lifecycle email alerts, and operational abuse/WAF monitoring.
- See [SECURITY.md](SECURITY.md) for full STRIDE analysis and scanner limitations.

---

## 10. Modified / Added Files & Local Git Commit

- **Modified:** `README.md`, `SECURITY.md`, `.env.example`, `docker-compose.yml`, `nginx/nginx.conf`, `backend/requirements.txt`, `backend/app/main.py`, `backend/app/core/config.py`, `backend/app/core/exceptions.py`, `backend/app/core/rate_limiter.py`, `backend/app/db/connection.py`, `backend/app/db/migrate.py`, `backend/app/db/url_repository.py`, `backend/app/schemas/url.py`, `backend/app/services/cache.py`, `backend/app/services/shortener.py`, `backend/app/api/health.py`, `backend/app/api/v1/urls.py`, `backend/tests/test_aliases.py`, `backend/tests/test_api.py`, `backend/tests/test_migrations.py`, `backend/tests/test_security.py`, `backend/tests/test_unit_shortener.py`, `frontend/src/App.jsx`, `frontend/src/App.css`, `frontend/src/api/urlShortenerApi.js`, `frontend/src/components/ShortenForm.jsx`, `frontend/src/utils/validation.js`, `frontend/src/test/App.test.jsx`, `tests/docker-compose.test.yml`, `tests/verify_isolated_api.py`, `tests/verify_browser.py`
- **Added:** `PHASE_5_REPORT.md`, `backend/migrations/0004_auth_sessions_and_link_ownership.sql`, `backend/app/core/security.py`, `backend/app/core/dependencies.py`, `backend/app/db/auth_repository.py`, `backend/app/schemas/auth.py`, `backend/app/services/auth.py`, `backend/app/api/v1/auth.py`, `backend/app/api/v1/links.py`, `backend/tests/test_auth.py`, `backend/tests/test_links.py`, `frontend/src/context/authState.js`, `frontend/src/context/AuthContext.jsx`, `frontend/src/components/Navbar.jsx`, `frontend/src/components/AuthPages.jsx`, `frontend/src/components/DashboardPage.jsx`, `frontend/src/test/AuthDashboard.test.jsx`
- **Local Git Commit:** Created immediately following this report with message `feat: add secure authentication and ownership-based link management` (no Git remote or push).
