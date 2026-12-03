# Comprehensive Read-Only Project Audit: URL Shortener

**Audit Date:** 2026-12-04  
**Workspace Root:** `d:\VS code\url-shortener`  
**Audit Scope:** Full read-only inspection of backend, frontend, database schema/state, Docker/Nginx infrastructure, security posture, tests, and runtime logs.  
**Audit Constraints Observed:** Zero modifications to existing project files, zero dependency installations/upgrades, zero destructive Docker/DB operations, and all `.env` secret values redacted.

---

## Executive Summary

The **URL Shortener** project is a containerized 5-service web application (React + Vite frontend, FastAPI backend, PostgreSQL 17 persistence, Redis 7 cache/rate-limiter, and Nginx reverse-proxy gateway) designed to shorten HTTP/HTTPS URLs into 7-character Base62 codes with optional TTL expiration and IP-based rate limiting.

At the time of this audit, **the deployed Docker stack is non-functional** due to two fatal startup blockers and several integration mismatches:

1. **Gateway (`url-shortener-gateway`) Crash-Loop (`Exited (1)`):** `nginx/nginx.conf:39` contains an unquoted regex quantifier (`location ~ ^/[0-9a-zA-Z]{7}$ {`), causing Nginx's parser to fail immediately on startup with `nginx: [emerg] unknown directive "7}$" in /etc/nginx/nginx.conf:39`.
2. **Backend (`url-shortener-backend`) Startup Crash (`Exited (3)`):** Persistent volume `url-shortener_postgres_data` was originally initialized with PostgreSQL role `urladmin` and database `urlshortener` (matching `.env.example`), whereas `docker-compose.yml` and `.env` currently specify `shortener_user` and `shortener_db`. Because PostgreSQL skips `initdb` on an existing data volume, `shortener_user` does not exist; `backend` fails authentication for 30 seconds and crashes with `psycopg_pool.PoolTimeout` + `PythonFinalizationError`.
3. **Frontend-to-Gateway Wiring Mismatch (Verified in Built Image):** `frontend/.env` sets `VITE_API_BASE_URL=` (empty string), and `frontend/src/App.jsx:5` uses `import.meta.env.VITE_API_BASE_URL || "http://localhost:8000"`. Because `""` is falsy in JavaScript, the compiled Nginx static bundle (`url-shortener-frontend`) hardcodes `http://localhost:8000` instead of relative `/api/...` paths. Even if the gateway and backend were healthy, port `8000` is not published to the host and backend CORS only allows port `5173`.
4. **Base URL Port Mismatch:** Backend `.env` sets `SHORT_BASE_URL=http://localhost` (16 chars), omitting the gateway's published port `:8080`.
5. **Broken CSS Cascade in Frontend:** `frontend/src/main.jsx` imports the unmodified Vite starter `frontend/src/index.css` alongside `frontend/src/App.css`, causing `#root` width/border/font/alignment collisions.
6. **Per-Short-Code Rate Limit Bypass:** `backend/app/core/rate_limiter.py:21` includes `request.url.path` in the Redis key (`ratelimit:{ip}:{path}`), meaning `GET /{short_code}` is rate-limited *per unique code* rather than globally, allowing unlimited brute-force enumeration across codes.

---

## 1. Project Overview

### 1.1 Purpose and Intended Functionality

The project implements a single-purpose URL shortening service with:
- Shortening valid `http://` and `https://` URLs into randomly generated 7-character Base62 short codes (`0-9a-zA-Z`).
- Optional link expiration (`expires_in_minutes >= 1`), enforced in both PostgreSQL (`expires_at`) and Redis (`EX` TTL).
- Cache-aside redirection (`302 Found`) using Redis in front of PostgreSQL.
- IP-based fixed-window rate limiting backed by Redis (`10 req/min` for shortening, `120 req/min` for redirection).
- Minimalist web UI for entering a destination URL, selecting preset expiration intervals, copying the generated short link, and opening it in a new tab.

### 1.2 Complete Technology Stack (With Verified Versions)

| Layer | Technology | Declared Version | Verified Runtime / Lockfile Version | Evidence Source |
| :--- | :--- | :--- | :--- | :--- |
| **Backend Language** | Python | `python:3.14-slim` | `3.14.10` (container) / `3.14.3` (host) | `backend/Dockerfile`, `docker inspect`, `python --version` |
| **Backend Framework** | FastAPI | Unpinned (`fastapi`) | `0.141.1` (host) / container version unverified | `backend/requirements.txt`, `pip list` |
| **ASGI Server** | Uvicorn (`[standard]`) | Unpinned | `0.52.4` (host) / container version unverified | `backend/requirements.txt`, `pip list` |
| **PostgreSQL Driver** | `psycopg[binary]` + `psycopg-pool` | Unpinned | Not installed on host; installed in Docker image | `backend/requirements.txt`, `pytest` error |
| **Redis Client** | `redis` | Unpinned | Not installed on host; installed in Docker image | `backend/requirements.txt` |
| **Config Management** | `pydantic-settings` | Unpinned | `2.15.0` (host) | `backend/requirements.txt`, `pip list` |
| **Backend Testing** | `pytest` + `httpx` | Unpinned | `pytest 9.1.1`, `httpx 0.28.1` (host) | `backend/requirements.txt`, `pip list` |
| **Frontend Runtime** | React + React DOM | `^19.3.1` | `19.3.1` | `frontend/package.json`, `frontend/package-lock.json` |
| **Icons** | `lucide-react` | `^1.71.0` | `1.71.0` | `frontend/package.json`, `frontend/package-lock.json` |
| **Frontend Build Tool** | Vite + `@vitejs/plugin-react` | `^8.3.6` / `^6.1.2` | `8.3.6` / `6.2.1` | `frontend/package.json`, `frontend/package-lock.json` |
| **Frontend Linter** | `oxlint` | `^1.90.0` | `1.91.0` | `frontend/package.json`, `frontend/package-lock.json` |
| **Frontend Build Base** | Node.js | `node:20-alpine` | `v24.14.0` (host) / `20-alpine` (Docker build) | `frontend/Dockerfile`, `node --version` |
| **Database** | PostgreSQL | `postgres:17-alpine` | `17.11` (PG_MAJOR `17`) | `docker-compose.yml`, `docker inspect` |
| **Cache / Rate Store** | Redis | `redis:7-alpine` | `7.4.12` | `docker-compose.yml`, `redis-cli INFO server` |
| **Gateway / Static Web** | Nginx | `nginx:alpine` | `1.31.8` | `docker-compose.yml`, `frontend/Dockerfile`, container logs |
| **Orchestration** | Docker Compose | Compose v2 format | Running 3 of 5 services | `docker-compose.yml`, `docker compose ls` |

### 1.3 Filtered Directory Structure

Excludes `node_modules/`, `.git/`, `__pycache__/`, `.venv/`, `venv/`, and build caches:

```text
d:\VS code\url-shortener\
├── .env                          # Local runtime env vars (UTF-8 BOM, CRLF; gitignored)
├── .env.example                  # Template env vars (uses urladmin/urlshortener)
├── .gitignore                    # Git ignore rules
├── docker-compose.yml            # 5-service orchestration (UTF-8 BOM, LF)
├── backend/
│   ├── Dockerfile                # python:3.14-slim image (no .dockerignore)
│   ├── requirements.txt          # Unpinned Python dependencies (includes test deps)
│   ├── app/
│   │   ├── main.py               # FastAPI app, lifespan, CORS middleware
│   │   ├── api/
│   │   │   └── v1/
│   │   │       └── endpoints.py  # /, /health, /api/v1/shorten, /{short_code}
│   │   ├── core/
│   │   │   ├── config.py         # Pydantic BaseSettings
│   │   │   ├── database.py       # psycopg_pool + redis_client + DDL init
│   │   │   └── rate_limiter.py   # Redis IP rate-limit FastAPI dependency
│   │   ├── schemas/
│   │   │   └── url.py            # ShortenRequest, ShortenResponse
│   │   └── services/
│   │       ├── cache.py          # Redis get/set wrappers
│   │       └── shortener.py      # Base62 codegen, DB insert/resolve
│   └── tests/
│       └── test_api.py           # 5 integration tests (hit real DB/Redis via lifespan)
├── frontend/
│   ├── .dockerignore             # Excludes node_modules, dist, .git
│   ├── .env                      # Sets VITE_API_BASE_URL= (empty; UTF-8 BOM)
│   ├── .gitignore                # Frontend ignore rules
│   ├── .oxlintrc.json            # Oxlint config (react, oxc plugins)
│   ├── Dockerfile                # Multi-stage node:20-alpine -> nginx:alpine
│   ├── README.md                 # Default Vite React template README
│   ├── index.html                # HTML shell (<title>frontend</title>)
│   ├── nginx.conf                # Static SPA Nginx config (port 80)
│   ├── package.json              # Scripts & dependencies
│   ├── package-lock.json         # Locked npm dependency tree
│   ├── vite.config.js            # Basic Vite React plugin config
│   ├── public/
│   │   ├── favicon.svg           # Default Vite/template asset
│   │   └── icons.svg             # Unused template SVG sprite
│   └── src/
│       ├── App.css               # Dark-theme card UI styles
│       ├── App.jsx               # Main (and only) React component
│       ├── index.css             # Unmodified Vite starter CSS (conflicts with App.css)
│       ├── main.jsx              # ReactDOM root mount
│       └── assets/               # Unused template assets (hero.png, react.svg, vite.svg)
├── infrastructure/               # Empty directory
└── nginx/
    └── nginx.conf                # Reverse-proxy gateway config (syntax error on line 39)
```

*(Note: No `__init__.py` files exist anywhere under `backend/`; Python relies on PEP 420 implicit namespace packages. Git repository is initialized on `main` with no commits yet.)*

### 1.4 Architecture and Component Communication

**Intended Architecture:**
- External traffic enters via host port `8080` mapped to `url-shortener-gateway` (`nginx:alpine`, port `80`).
- Nginx routes:
  - `/api/*` → `http://backend:8000`
  - `= /health` → `http://backend:8000/health`
  - `~ "^/[0-9a-zA-Z]{7}$"` → `http://backend:8000`
  - `/` (and all other paths, including SPA assets) → `http://frontend:80`
- `url-shortener-backend` (`uvicorn app.main:app --host 0.0.0.0 --port 8000`) communicates over `url-shortener_shortener_network` with:
  - `url-shortener-postgres` (`postgres:17-alpine`, port `5432`) via `psycopg_pool.ConnectionPool` (`min_size=4`, `max_size=20`).
  - `url-shortener-redis` (`redis:7-alpine`, port `6379`) via `redis.Redis.from_url`.

**Actual Observed State (Verified):**
- `url-shortener-gateway` is **exited (`ExitCode=1`)** — port `8080` is not listening on the host.
- `url-shortener-backend` is **exited (`ExitCode=3`)** — fails DB auth on startup.
- `url-shortener-frontend` is **running** internally on `80/tcp`, serving static assets where `API_BASE_URL` is compiled as `"http://localhost:8000"`.
- `url-shortener-postgres` is **running (`healthy` false positive)** with database `urlshortener` and role `urladmin` (not `shortener_db`/`shortener_user`).
- `url-shortener-redis` is **running (`healthy`)** with `DBSIZE = 0`.

### 1.5 Mermaid Architecture Diagram

```mermaid
flowchart LR
    User["User Browser / Client"] -->|"Intended: http://localhost:8080 (Currently DOWN - Exit 1)"| GW["url-shortener-gateway<br/>nginx:alpine :8080->80<br/>BROKEN: nginx.conf line 39"]
    
    GW -->|"/api/* , =/health , /[0-9a-zA-Z]{7}"| BE["url-shortener-backend<br/>FastAPI + Uvicorn :8000<br/>BROKEN: Exit 3 PoolTimeout"]
    GW -->|"/* (SPA static files)"| FE["url-shortener-frontend<br/>nginx:alpine :80 (UP)<br/>Built JS calls http://localhost:8000"]

    FE -.->|"Broken Browser Fetch<br/>http://localhost:8000 (not exposed + CORS)"| BE

    BE -->|"psycopg_pool (min 4, max 20)<br/>Fails: role shortener_user missing"| PG[("url-shortener-postgres<br/>postgres:17-alpine :5432 (UP)<br/>Actual DB: urlshortener / urladmin")]
    BE -->|"redis-py (cache + rate limit)<br/>Key: url:code & ratelimit:ip:path"| RD[("url-shortener-redis<br/>redis:7-alpine :6379 (UP)<br/>DBSIZE: 0")]
```

---

## 2. Backend Audit

### 2.1 Services, Modules, Routes, and API Endpoints

All routes are defined in a single `APIRouter` in `backend/app/api/v1/endpoints.py` and mounted at root in `backend/app/main.py`:

| Method | Path | Handler | Rate Limit | Status Codes | Purpose |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `GET` | `/` | `root()` | None | `200` | Returns API banner and version `"1.0.0"`. |
| `GET` | `/health` | `health_check()` | None | `200`, `503` | Executes `SELECT 1` on PostgreSQL and `PING` on Redis. |
| `POST` | `/api/v1/shorten` | `shorten_url(payload)` | `10 / 60s` per IP | `201`, `422`, `429`, `503` | Validates URL, generates 7-char Base62 code, inserts into PG, caches in Redis. |
| `GET` | `/{short_code}` | `redirect_to_url(short_code)` | `120 / 60s` per IP **per path** | `302`, `404`, `429` | Checks Redis, falls back to PG, enforces `expires_at`, populates Redis, redirects. |

### 2.2 Request and Response Formats

From `backend/app/schemas/url.py`:

```python
class ShortenRequest(BaseModel):
    url: AnyHttpUrl
    expires_in_minutes: Optional[int] = Field(
        default=None,
        ge=1,
        description="Optional duration in minutes after which the short URL expires.",
    )

    @field_validator("url")
    @classmethod
    def validate_http_url(cls, value: AnyHttpUrl):
        if value.scheme not in {"http", "https"}:
            raise ValueError("Only HTTP and HTTPS URLs are supported.")
        return value


class ShortenResponse(BaseModel):
    short_code: str
    short_url: str
    original_url: str
    created_at: datetime
    expires_at: Optional[datetime] = None
```

- **`POST /api/v1/shorten` Request:** `{"url": "https://example.com/...", "expires_in_minutes": 60}` (`expires_in_minutes` optional, integer `>= 1`).
- **`POST /api/v1/shorten` Response (`201 Created`):**
  ```json
  {
    "short_code": "aB3xY9z",
    "short_url": "http://localhost/aB3xY9z",
    "original_url": "https://example.com/...",
    "created_at": "2026-12-04T00:00:00Z",
    "expires_at": "2026-12-04T01:00:00Z"
  }
  ```
- **`GET /{short_code}` Response:**
  - `302 Found` with `Location: <original_url>` and `X-Cache: HIT` or `X-Cache: MISS`.
  - `404 Not Found` with `{"detail": "Short URL not found or expired"}`.
- **`GET /health` Response:**
  - `200 OK`: `{"status": "healthy", "services": {"api": "healthy", "database": "healthy", "redis": "healthy"}}`
  - `503 Service Unavailable`: `{"detail": {"status": "unhealthy", "services": {...}}}`
- **`429 Too Many Requests`:** `{"detail": "Rate limit exceeded. Please try again later."}` with `Retry-After: <seconds>` header.

### 2.3 URL Shortening and Unique ID Generation Algorithm

In `backend/app/services/shortener.py`:
- Uses `secrets.choice(BASE62_ALPHABET)` with `length=7` (`62^7 = 3,521,614,606,208` possible codes).
- Cryptographically random (`secrets`), avoiding sequential ID predictability.
- Collision handling: loops up to `5` attempts (`for attempt in range(5):`), catching `psycopg.errors.UniqueViolation`. Returns `None` if all 5 fail → endpoint returns HTTP `503`.
- **Observations:**
  - No deduplication: submitting the same `original_url` multiple times always creates distinct `short_code` rows.
  - No custom alias / vanity slug support.
  - `short_code` column is `VARCHAR(10)` while generated codes are 7 chars.
  - Inside the retry loop, `with get_db_connection() as connection:` acquires and returns a pool connection per attempt instead of reusing one connection across retries.

### 2.4 Redirection Mechanism

In `backend/app/api/v1/endpoints.py:76-102` and `backend/app/services/shortener.py:66-94`:
1. Calls `cache_service.get_cached_url(short_code)` (`GET url:{short_code}` in Redis).
2. On cache hit: logs `original_url` and returns `RedirectResponse(url=cached_url, status_code=302, headers={"X-Cache": "HIT"})`.
3. On cache miss: queries PostgreSQL `SELECT original_url, expires_at FROM urls WHERE short_code = %s;`.
4. If no row or `datetime.now(timezone.utc) >= expires_at`, returns `404`.
5. Computes `cache_ttl = max(1, min(remaining_seconds, settings.DEFAULT_CACHE_TTL_SECONDS))` (or `DEFAULT_CACHE_TTL_SECONDS` = 7 days if `expires_at` is `None`), sets Redis key `url:{short_code}`, and returns `302` with `X-Cache: MISS`.

**Issues Identified:**
- **Unvalidated `short_code` path parameter:** `redirect_to_url(short_code: str)` accepts any path string (e.g., `/robots.txt`, `/admin`, `/1000-char-string`). When hit directly without Nginx's regex filter, arbitrary invalid paths hit Redis and PostgreSQL (`WHERE short_code = %s`), though `VARCHAR(10)` prevents indexing issues, it wastes DB/Redis round-trips.
- **No negative caching:** Repeated requests for nonexistent `short_code` values always miss Redis and hit PostgreSQL (cache penetration risk).
- **`timedelta` overflow bug:** `expires_in_minutes` only has `ge=1` (no `le` upper bound). Passing a large integer (e.g., `10**10`) raises an unhandled `OverflowError` in `datetime.now(timezone.utc) + timedelta(minutes=expires_in_minutes)` → HTTP `500`.

### 2.5 Database Interactions

In `backend/app/core/database.py`:
- Uses synchronous `psycopg_pool.ConnectionPool` (`min_size=4`, `max_size=20`, `open=False`).
- `lifespan()` in `backend/app/main.py` calls `db_pool.open()` and `initialize_database()` at startup and `db_pool.close()` on shutdown.
- **Startup Failure Cleanup Bug:** `db_pool.open()` spawns background threads; if `initialize_database()` raises `PoolTimeout` before `yield`, `db_pool.close()` is never executed, producing `PythonFinalizationError: cannot join thread at interpreter shutdown` in container logs.
- **Concurrency Mismatch:** Endpoints are synchronous `def` functions, which FastAPI executes in AnyIO's 40-thread worker pool while `db_pool` caps at `max_size=20`. Under >20 concurrent cache-miss/shorten requests, worker threads block waiting up to 30s for a DB connection.

### 2.6 Authentication and Authorization

- **None implemented.** There are no user accounts, API keys, JWTs, sessions, RBAC, or ownership checks. Any unauthenticated client can create links (subject to rate limits).

### 2.7 Validation and Error Handling

- `ShortenRequest` validates `url` via Pydantic `AnyHttpUrl` + explicit `scheme in {"http", "https"}` check and `expires_in_minutes >= 1`.
- **Gaps:**
  - `AnyHttpUrl` allows URLs with embedded credentials (`https://user:pass@host`), internal IPs (`127.0.0.1`, `169.254.169.254`), and self-referential shortener URLs.
  - No `max_length` constraint on `url`.
  - No upper bound (`le`) on `expires_in_minutes`.
  - No global exception handler for unexpected `psycopg.Error` (DB outage during `POST /api/v1/shorten` or `GET /{short_code}` returns an unhandled 500 traceback instead of structured 503).

### 2.8 Caching and Rate Limiting

- **Caching (`backend/app/services/cache.py`):**
  - Keys: `url:{short_code}` storing `original_url` string.
  - Write-through on creation + lazy population on redirect miss.
  - `redis_client` configured with `socket_connect_timeout=2, socket_timeout=2`.
  - Gracefully degrades (logs warning, falls back to DB) if Redis is unavailable.
  - **Missing:** No cache eviction/invalidation API (no update/delete endpoints), no negative caching.
- **Rate Limiting (`backend/app/core/rate_limiter.py`):**
  - Redis key: `f"ratelimit:{client_ip}:{endpoint_tag}"` where `endpoint_tag = request.url.path`.
  - **Critical Flaw 1 (Key Scope Bug):** Because `endpoint_tag` is `request.url.path` rather than the FastAPI route template (`/api/v1/shorten` vs `/{short_code}`), `GET /{short_code}` creates a separate counter *for every distinct `short_code`*. An attacker can probe millions of short codes at 120 requests/min *per code* without ever hitting 429.
  - **Critical Flaw 2 (`X-Forwarded-For` Spoofing):** `client_ip = forwarded_for.split(",")[0].strip()` trusts the leftmost, client-controlled IP in `X-Forwarded-For`. Even behind Nginx (`proxy_add_x_forwarded_for`), a client sending `X-Forwarded-For: <random>` bypasses rate limiting completely.
  - **Flaw 3 (Non-Atomic `INCR` + `EXPIRE`):** Lines 25–28 run two separate Redis commands; a failure between `INCR` (count=1) and `EXPIRE` leaves a permanent key (`TTL = -1`) that permanently locks out that IP (`Retry-After: 1` due to `max(ttl, 1)`).

### 2.9 Analytics Implementation

- **Not implemented.** Neither PostgreSQL (`urls` table) nor Redis tracks click counts, timestamps, referrers, user agents, or IP geolocation, and no stats/analytics endpoint exists.

### 2.10 Incomplete, Broken, Duplicate, or Unused Code

| Location | Finding | Classification |
| :--- | :--- | :--- |
| `backend/app/core/config.py:1` | `import os` is never used. | Unused import |
| `backend/app/services/shortener.py:6` | `import psycopg` is unused (`UniqueViolation` imported separately on line 7). | Unused import |
| `backend/app/api/v1/endpoints.py` | Root `/`, `/health`, and `/{short_code}` mixed inside `api/v1/endpoints.py`. | Architectural smell |
| `backend/app/` (all subdirs) | Missing `__init__.py` files (relies on namespace packages). | Incomplete packaging |
| `backend/app/main.py`, `core/*`, `services/*`, `schemas/*`, `tests/*` | All `.py` files contain UTF-8 BOM (`0xEF 0xBB 0xBF`) and CRLF line endings; `ast.parse(file.read_text(encoding='utf-8'))` fails with `SyntaxError: invalid non-printable character U+FEFF`. | Tooling/encoding defect |
| `backend/requirements.txt` | Lists `pytest` and `httpx` (test dependencies) for production Docker image; omits `anyio` explicitly used by `test_api.py`; all packages unpinned. | Packaging defect |

---

## 3. Frontend Audit

### 3.1 Framework, Libraries, Pages, Routes, and Components

- **Stack:** React `19.3.1` + Vite `8.3.6` + `lucide-react` `1.71.0`, plain JavaScript (`.jsx`).
- **Routing:** None (single view rendered directly by `App` in `frontend/src/App.jsx`).
- **Components:** Monolithic single component `App()` (149 lines) handling form state, API fetch, clipboard copy, error banner, and result display.

### 3.2 State Management and API Integration

In `frontend/src/App.jsx`:
- Local React `useState` hooks: `url`, `expiresInMinutes`, `loading`, `error`, `result`, `copied`.
- **Critical Integration Bug (`frontend/src/App.jsx:5` & `frontend/.env:1`):**
  ```js
  const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || "http://localhost:8000";
  ```
  `frontend/.env` contains `\xef\xbb\xbfVITE_API_BASE_URL=` (empty string with UTF-8 BOM). In JavaScript, `"" || "http://localhost:8000"` evaluates to `"http://localhost:8000"`.
  - **Runtime Verification:** Inspecting `/usr/share/nginx/html/assets/index-BE7d1gUV.js` inside running container `url-shortener-frontend` confirmed the compiled bundle contains `xe="http://localhost:8000"` and executes `fetch(`${xe}/api/v1/shorten`)`.
  - Because `backend` is not exposed on host port `8000` in `docker-compose.yml` and backend CORS only allows `http://localhost:5173` / `http://127.0.0.1:5173`, the containerized frontend cannot reach the backend at all.

### 3.3 Implemented vs. Missing Features

- **Implemented:**
  - Destination URL input (`type="url"`, HTML5 `required`).
  - Expiration preset `<select>`: Never, 5 Minutes, 1 Hour, 24 Hours, 7 Days.
  - Submit button with loading state (`"Generating..."` + `disabled={loading}`).
  - Error banner for HTTP errors (including specific `429` message).
  - Result card showing `short_url`, Copy button (`navigator.clipboard.writeText`), Visit external link (`target="_blank" rel="noreferrer"`), `short_code`, and expiration label.
- **Missing:**
  - Custom alias/slug input.
  - Recent links history (even `localStorage`-backed).
  - Link management (list, inspect, delete, edit expiration).
  - Analytics / click-count display.
  - QR code generation.
  - Original URL preview/display in `.result-card` (input clears on submit, and `result.original_url` is never rendered).
  - Client-side validation feedback beyond native browser `type="url"` tooltip.

### 3.4 UI/UX Quality, CSS Bugs, and Responsiveness

1. **CSS Stylesheet Collision (`frontend/src/main.jsx` + `frontend/src/index.css` + `frontend/src/App.css`):**
   - `main.jsx` imports `./index.css` (unmodified Vite template stylesheet) and `App.jsx` imports `./App.css`.
   - `index.css` defines `#root { width: 1126px; max-width: 100%; margin: 0 auto; text-align: center; border-inline: 1px solid var(--border); min-height: 100svh; display: flex; flex-direction: column; }`, light-mode `--bg: #fff` / `@media (prefers-color-scheme: dark)` variables, and `h1 { font-size: 56px; margin: 32px 0; }`.
   - `App.css` defines `body { background-color: var(--bg); display: flex; justify-content: center; align-items: center; }`, `.container { max-width: 600px; }`, and `.header h1 { font-size: 1.85rem; }`.
   - Because `#root` is forced to `1126px` wide, full viewport height (`min-height: 100svh`), flex-column without centering, and wrapped in vertical side borders, `.container` is not properly centered and inherits conflicting typography/color variables from `index.css`.
2. **Misleading / Incomplete UI Text:**
   - `<title>frontend</title>` in `frontend/index.html:7` (default Vite scaffold title).
   - `<option value="">Never (7-day default cache)</option>` (`App.jsx:95`) exposes internal Redis caching TTL to end users.
   - Expiration display (`App.jsx:139`) uses `toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })` — **omits the date**, so a link expiring in 24 hours or 7 days only displays e.g. `Expires: 04:55 AM`.
3. **Mobile Responsiveness:**
   - `App.css` has no `@media` breakpoints. On narrow mobile viewports (`< 480px`), `.container` (`padding: 2.5rem`) and `.result-row` (single-line flex row with URL + Copy + Visit buttons) can cramp the URL display.
4. **Unused Template Assets Left in Repo & Bundle:**
   - `frontend/public/icons.svg`, `frontend/src/assets/hero.png`, `frontend/src/assets/react.svg`, `frontend/src/assets/vite.svg`, `frontend/README.md`.

### 3.5 Loading, Success, Empty, and Error States

- **Loading:** Button disables and displays `"Generating..."`; inputs remain enabled during request.
- **Success:** Renders `.result-card` and clears URL input; `copied` state toggles for 2.5s (`setTimeout` is not cleaned up on unmount).
- **Empty:** Initial render shows only the form (no empty-state history list since history is not implemented).
- **Error:**
  - **Non-JSON Response Crash (`App.jsx:40`):** `const data = await res.json();` executes *before* `if (!res.ok)`. If Nginx returns HTML (`502 Bad Gateway`, `504 Gateway Timeout`, `404`), `res.json()` throws `SyntaxError: Unexpected token '<'`, hiding the real HTTP status.
  - **Unsafe Clipboard Call (`App.jsx:63`):** `navigator.clipboard.writeText(...)` is not wrapped in `try/catch` or `await`ed; fails silently/unhandled over plain HTTP on non-`localhost` LAN IPs or denied permissions.

### 3.6 Hardcoded Values and Mock Data

- **Hardcoded Fallback URL:** `"http://localhost:8000"` in `frontend/src/App.jsx:5` (active in Docker build due to empty `VITE_API_BASE_URL=`).
- **Hardcoded Expiry Presets:** `5`, `60`, `1440`, `10080` minutes in `App.jsx:96-99`.
- **Mock Data:** None observed.

---

## 4. Database Audit

### 4.1 Database Technology and Live Schema (Verified via `psql`)

- **Engine:** PostgreSQL `17.11` (`postgres:17-alpine`) running in container `url-shortener-postgres` backed by volume `url-shortener_postgres_data`.
- **Actual Roles & Databases Observed in Running Container:**
  - Role: `urladmin` (`rolsuper = t`, `rolcanlogin = t`). Role `shortener_user` **does not exist**.
  - Databases: `postgres`, `urlshortener`. Database `shortener_db` **does not exist**.
- **Existing Data Observed (`urlshortener.public.urls`):** `7` total rows (`3` with `expires_at` populated, `4` permanent).

### 4.2 Tables, Columns, Constraints, and Indexes

Defined in `backend/app/core/database.py:45-53` and verified live in `urlshortener`:

| Column | PostgreSQL Type | Nullable | Default | Constraints / Notes |
| :--- | :--- | :--- | :--- | :--- |
| `id` | `bigint` (`BIGSERIAL`) | `NO` | `nextval('urls_id_seq'::regclass)` | `PRIMARY KEY (id)` (`urls_pkey`) |
| `short_code` | `character varying(10)` | `NO` | — | `UNIQUE (short_code)` (`urls_short_code_key`) |
| `original_url` | `text` | `NO` | — | Stores full URL |
| `created_at` | `timestamp with time zone` | `NO` | `CURRENT_TIMESTAMP` | Creation UTC timestamp |
| `expires_at` | `timestamp with time zone` | `YES` | `NULL` | Optional expiration timestamp |

**Live Indexes Observed (`pg_indexes`):**
1. `urls_pkey`: `CREATE UNIQUE INDEX urls_pkey ON public.urls USING btree (id)`
2. `urls_short_code_key`: `CREATE UNIQUE INDEX urls_short_code_key ON public.urls USING btree (short_code)`
3. `idx_urls_short_code`: `CREATE INDEX idx_urls_short_code ON public.urls USING btree (short_code)`

### 4.3 Migrations and Initialization Scripts

- **No migration tool (e.g., Alembic) or SQL migration files exist.**
- Schema initialization relies entirely on `CREATE TABLE IF NOT EXISTS` inside `initialize_database()` (`backend/app/core/database.py:39-56`) executed at FastAPI startup. Any future schema evolution (`ALTER TABLE`) will not run automatically against existing databases.

### 4.4 Data Integrity and Performance Issues

1. **Duplicate Index on `short_code`:** PostgreSQL automatically creates unique index `urls_short_code_key` for the `UNIQUE` constraint. Explicitly running `CREATE INDEX IF NOT EXISTS idx_urls_short_code ON urls (short_code);` creates an identical, redundant B-tree index on the same column, increasing `INSERT` overhead and storage for zero query benefit.
2. **Unbounded Expired Rows:** Expired records are never deleted or archived, and there is no index on `expires_at` (e.g., partial index `WHERE expires_at IS NOT NULL`) to support efficient cleanup jobs.
3. **No `CHECK` Constraints:** Missing DB-level checks (e.g., `char_length(short_code) > 0`, `expires_at IS NULL OR expires_at > created_at`).
4. **No Referential Integrity / Analytics Tables:** Only a single standalone `urls` table exists.

---

## 5. Docker and Infrastructure Audit

### 5.1 Dockerfiles and Compose Configuration

#### `docker-compose.yml` (87 lines)
- Defines 5 services (`postgres`, `redis`, `backend`, `frontend`, `nginx`), 2 named volumes (`postgres_data`, `redis_data`), and 1 bridge network (`shortener_network`).
- **Port mappings:** Only `nginx` exposes a host port (`"8080:80"`). `postgres`, `redis`, `backend`, and `frontend` are internal to `shortener_network`.

#### `backend/Dockerfile` (18 lines)
- Base image: `FROM python:3.14-slim` (unpinned patch version).
- Installs `requirements.txt` (including `pytest` and `httpx`), copies `app/` and `tests/`.
- Runs as `root` (verified via `docker image inspect`: `User=""`).
- **Missing `backend/.dockerignore`** (though `COPY` instructions only copy `requirements.txt`, `app/`, `tests/`).

#### `frontend/Dockerfile` (22 lines)
- Multi-stage build: `FROM node:20-alpine AS build` → `npm ci` → `npm run build` → `FROM nginx:alpine`.
- Copies `/app/dist` and `frontend/nginx.conf` (SPA `try_files $uri $uri/ /index.html;` on port `80`).
- Runs as `root` (`User=""`).
- `frontend/.dockerignore` excludes `node_modules`, `dist`, `.git` (note: does **not** exclude `.env`, so `frontend/.env` is copied into the build stage and baked into the JS bundle).

### 5.2 Gateway & Nginx Configurations

#### `nginx/nginx.conf` (57 lines)
```nginx
        # 3. Short URL redirection (7-character Base62 code) -> FastAPI backend
        location ~ ^/[0-9a-zA-Z]{7}$ {
            proxy_pass http://backend:8000;
```
- **Fatal Syntax Error (Line 39):** `{7}` inside an unquoted `location ~` regex is parsed by Nginx as a block delimiter `{`, causing immediate termination with `unknown directive "7}$"`.
- **Static Upstream Resolution Risk:** Defines `resolver 127.0.0.11 valid=10s ipv6=off;` at line 13, but uses static `proxy_pass http://backend:8000;` and `proxy_pass http://frontend:80;`. In Nginx, `resolver` only applies when `proxy_pass` uses a variable (e.g., `set $backend_upstream http://backend:8000;`); with static hostnames, Nginx resolves DNS once at startup and refuses to start if either upstream is temporarily unresolvable.
- **Routing Side Effects:**
  - Requests to `/docs`, `/redoc`, `/openapi.json` go to `frontend:80` (SPA fallback returning `index.html`) rather than `backend`.
  - Short codes of length != 7 (note DB column is `VARCHAR(10)`) would fall through to `frontend:80` instead of `backend:8000`.
  - `location = /health` lacks `proxy_set_header X-Forwarded-Proto $scheme;`.

#### `frontend/nginx.conf` (14 lines)
- Valid syntax (`nginx -t` verified passing inside `url-shortener-frontend`). Serves SPA with gzip enabled and `try_files $uri $uri/ /index.html;`.

### 5.3 Container Status, Networking, Volumes, and Healthchecks (Verified Live)

Output of `docker inspect` across project containers:

| Container Name | Image | Status | ExitCode | Health | Networks | Host Ports |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `url-shortener-gateway` | `nginx:alpine` | `exited` | `1` | `none` | `url-shortener_shortener_network` | `{}` (intended `8080->80`) |
| `url-shortener-backend` | `url-shortener-backend` | `exited` | `3` | `unhealthy` | `url-shortener_shortener_network` | `{}` |
| `url-shortener-frontend` | `url-shortener-frontend` | `running` | `0` | `none` | `url-shortener_shortener_network` | `80/tcp` (internal) |
| `url-shortener-postgres` | `postgres:17-alpine` | `running` | `0` | `healthy` *(false positive)* | `url-shortener_shortener_network` | `5432/tcp` (internal) |
| `url-shortener-redis` | `redis:7-alpine` | `running` | `0` | `healthy` | `url-shortener_shortener_network` | `6379/tcp` (internal) |

- **Orphaned/Unused Network:** `docker network ls` shows both `url-shortener_shortener_network` and an unused `url-shortener_default` bridge network.
- **Unused Directory:** `infrastructure/` exists at workspace root and is completely empty.
- **Compose `depends_on` Gaps:** `frontend` and `nginx` depend on `backend` with default `condition: service_started` rather than `condition: service_healthy`. Neither `frontend` nor `nginx` has a `healthcheck` block.

### 5.4 Root Cause Investigation: `url-shortener-gateway` and `url-shortener-backend` Failures

#### Why `url-shortener-gateway` repeatedly fails/restarts:
Observed `docker logs --tail 50 url-shortener-gateway`:
```text
2026/12/03 23:22:44 [emerg] 1#1: unknown directive "7}$" in /etc/nginx/nginx.conf:39
nginx: [emerg] unknown directive "7}$" in /etc/nginx/nginx.conf:39
2026/12/03 23:22:45 [emerg] 1#1: unknown directive "7}$" in /etc/nginx/nginx.conf:39
2026/12/03 23:22:47 [emerg] 1#1: unknown directive "7}$" in /etc/nginx/nginx.conf:39
2026/12/03 23:22:51 [emerg] 1#1: unknown directive "7}$" in /etc/nginx/nginx.conf:39
2026/12/03 23:23:27 [emerg] 1#1: unknown directive "7}$" in /etc/nginx/nginx.conf:39
```
- **Root Cause:** In `nginx/nginx.conf:39`, `location ~ ^/[0-9a-zA-Z]{7}$ {` is unquoted. Any regex containing `{n}` in Nginx must be enclosed in quotes (`location ~ "^/[0-9a-zA-Z]{7}$" {`), otherwise `{` terminates the `location` match argument and starts a block, making `7}$` an invalid directive. With `restart: unless-stopped`, Nginx crashes immediately on every start attempt.

#### Why `url-shortener-backend` fails (`Exited (3)`):
Observed `docker logs --tail 50 url-shortener-backend` and `url-shortener-postgres`:
```text
# Backend:
2026-12-03 23:23:35,465 [WARNING] error connecting in 'pool-1': connection failed: connection to server at "172.20.0.2", port 5432 failed: FATAL:  password authentication failed for user "shortener_user"
...
  File "/app/app/main.py", line 20, in lifespan
    initialize_database()
  File "/app/app/core/database.py", line 41, in initialize_database
    with get_db_connection() as connection:
...
psycopg_pool.PoolTimeout: couldn't get a connection after 30.00 sec
ERROR:    Application startup failed. Exiting.
PythonFinalizationError: cannot join thread at interpreter shutdown

# Postgres:
2026-12-03 23:23:43.273 UTC [63] DETAIL:  Role "shortener_user" does not exist.
```
- **Root Cause:** `docker-compose.yml` sets `POSTGRES_USER: shortener_user` and `POSTGRES_DB: shortener_db`, and `.env` sets `DATABASE_URL` to match `shortener_user`/`shortener_db`. However, volume `url-shortener_postgres_data` was already initialized on an earlier run with `urladmin` and `urlshortener` (the defaults in `.env.example`), and `postgres:17-alpine` ignores `POSTGRES_*` env vars when `/var/lib/postgresql/data` is non-empty.
- **Misleading Healthcheck:** `pg_isready -U shortener_user -d shortener_db` exits `0` because PostgreSQL is accepting connections, marking `postgres` as `healthy` even while logging `FATAL: role "shortener_user" does not exist` every 10 seconds.

### 5.5 Configuration Mismatches Summary

1. **PostgreSQL Credentials/DB Drift:** `.env` & `docker-compose.yml` (`shortener_user`/`shortener_db`) vs. initialized `postgres_data` volume (`urladmin`/`urlshortener`) vs. `.env.example` (`urladmin`/`urlshortener`).
2. **`SHORT_BASE_URL` Port Drift:** Backend container env has `SHORT_BASE_URL=http://localhost`, while Nginx gateway publishes port `8080:80` (generated short URLs would be `http://localhost/<code>` instead of `http://localhost:8080/<code>`).
3. **Frontend API URL Drift:** `frontend/.env` has `VITE_API_BASE_URL=` (empty), causing `App.jsx` (`|| "http://localhost:8000"`) to bake `http://localhost:8000` into the production bundle instead of `""` (relative path via Nginx gateway).
4. **CORS Drift:** `backend/app/main.py:36` only allows `http://localhost:5173` and `http://127.0.0.1:5173`, excluding gateway origin `http://localhost:8080`.
5. **UTF-8 BOM in Config Files:** `.env`, `frontend/.env`, `docker-compose.yml`, both `Dockerfiles`, and `requirements.txt` all start with UTF-8 BOM bytes (`\xef\xbb\xbf`).

---

## 6. Security Audit

| Area | Current State | Risk / Severity | Evidence & Details |
| :--- | :--- | :--- | :--- |
| **URL Validation & Open Redirect / SSRF** | Partial (`AnyHttpUrl`, `http`/`https` only) | **Medium** | Blocks `javascript:`, `data:`, `ftp:`. However, allows `localhost`, `127.0.0.1`, RFC1918/link-local IPs (`169.254.169.254`), internal Docker hostnames (`backend`, `postgres`), embedded credentials (`user:pass@host`), self-shortening redirect loops (`http://localhost:8080/...`), and arbitrarily huge URLs (no `max_length`). |
| **Phishing / Malicious URLs** | Missing | **Medium** | No domain blocklist, Safe Browsing check, or preview/interstitial warning for 302 redirects. |
| **SQL Injection** | Mitigated | **Low** | `shortener.py` uses parameterized `psycopg` queries (`%s` placeholders). |
| **XSS** | Mitigated (React escaping) | **Low** | `App.jsx` renders text via JSX interpolation; `<a href={result.short_url}>` relies on `SHORT_BASE_URL` + Base62 code. |
| **CSRF** | Not Applicable / Partial | **Low** | No cookies or session auth exist. If auth or permissive CORS is added later, CSRF protections will be needed. |
| **Authentication & Authorization** | Missing | **Medium** | Public, unauthenticated URL creation with no API keys, user accounts, or link ownership. |
| **CORS Configuration** | Misconfigured | **Medium** | `main.py:34-40` sets `allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"]`, `allow_credentials=True`, `allow_methods=["*"]`, `allow_headers=["*"]`. `allow_credentials=True` is unnecessary without cookies/auth, and `:8080` is missing. |
| **Rate Limiting & Abuse Prevention** | Broken on Redirect | **High** | 1) `ratelimit:{ip}:{request.url.path}` scopes redirect limits *per short code*, permitting unlimited short-code enumeration.<br>2) `X-Forwarded-For.split(",")[0]` trusts spoofable client header.<br>3) Non-atomic `INCR` + `EXPIRE` can cause permanent IP lockout (`TTL=-1`).<br>4) No Nginx `limit_req` or `client_max_body_size` hardening. |
| **Secret Management** | Weak | **High** | `docker-compose.yml:7-9` hardcodes `POSTGRES_DB`, `POSTGRES_USER`, and `POSTGRES_PASSWORD` in plaintext in version-controlled Compose config. Redis runs with no password (`--requirepass` unset). `.env` is properly gitignored (credentials not printed in this audit). |
| **Information Disclosure** | Minor Leaks | **Low–Medium** | `.env` sets `APP_ENV=production`, yet FastAPI leaves `/docs`, `/redoc`, `/openapi.json` enabled. `shortener.py:49` and `endpoints.py:83` log full `original_url` (which may contain tokens/PII) at `INFO` level. Containers run as `root`. |
| **Dependency Vulnerabilities** | Frontend Clean / Backend Unverified | **Unknown (Backend)** | `npm audit --json` found `0` vulnerabilities in 68 frontend packages. Backend `requirements.txt` has unpinned versions and could not be audited with `pip-audit` (not installed; backend deps not installed on host). |

---

## 7. Testing and Runtime Verification

### 7.1 Existing Test Inventory

- **Backend (`backend/tests/test_api.py`, 64 lines):** 5 `@pytest.mark.anyio` tests using `httpx.AsyncClient` + `ASGITransport(app=app)` and a session-scoped `lifespan(app)` fixture:
  1. `test_root_endpoint` — verifies `GET /` returns 200 and `version == "1.0.0"`.
  2. `test_health_check` — verifies `GET /health` returns 200 and DB/Redis `"healthy"`.
  3. `test_shorten_and_redirect_flow` — **mutates live DB & Redis** via `POST /api/v1/shorten` (`https://example.com/test-endpoint`), then verifies `GET /{short_code}` returns 302.
  4. `test_invalid_url_validation` — verifies `ftp://bad-url.com` returns 422.
  5. `test_nonexistent_url_returns_404` — verifies `GET /nonEx1st` returns 404.
- **Missing Test Coverage:** Zero unit tests (mocked DB/Redis), zero tests for `expires_in_minutes`/expired URLs, zero tests for Redis cache HIT vs MISS (`X-Cache` header), zero tests for rate limiting (`429`), zero tests for collision retries, and zero frontend tests.

### 7.2 Non-Destructive Commands Executed and Observed Results

| Check | Exact Command | Result | Details / Observations |
| :--- | :--- | :--- | :--- |
| **Frontend Lint** | `Set-Location "d:\VS code\url-shortener\frontend"; npm run lint` | **PASS** (exit 0) | `oxlint`: `Found 0 warnings and 0 errors. Finished in 88ms on 3 files with 104 rules`. |
| **Frontend Vulnerability Scan** | `npm audit --json` (in `frontend/`) | **PASS** (exit 0) | `0` vulnerabilities (`info: 0, low: 0, moderate: 0, high: 0, critical: 0`) across `68` dependencies (`7` prod, `62` dev). |
| **Frontend Nginx Config & HTTP** | `docker exec url-shortener-frontend nginx -t` & `wget -qSO- http://127.0.0.1/` | **PASS** | `nginx: configuration file /etc/nginx/nginx.conf test is successful`; returns `HTTP/1.1 200 OK` serving Vite `index.html`. |
| **Frontend Built Bundle Inspection** | `docker exec url-shortener-frontend sh -c "grep -o '.\{0,25\}localhost:8000.\{0,25\}' /usr/share/nginx/html/assets/*.js"` | **FAIL (Bug Confirmed)** | Verified `xe="http://localhost:8000"` is baked into `/assets/index-BE7d1gUV.js`. |
| **Backend Python AST Parse (Unicode text)** | `ast.parse(f.read_text(encoding='utf-8'))` across 10 `.py` files | **FAIL** (exit 1) | `backend\app\main.py` line 1: `SyntaxError: invalid non-printable character U+FEFF` (UTF-8 BOM present on all 10 `.py` files). |
| **Backend Python AST Parse (Raw bytes)** | `ast.parse(f.read_bytes())` across 10 `.py` files | **PASS** (exit 0) | All 10 `.py` files parse cleanly when Python processes raw bytes with UTF-8 BOM. |
| **Backend Pytest Collection (Host)** | `python -B -m pytest --collect-only` (in `backend/`) | **ERROR** (exit 1) | `ModuleNotFoundError: No module named 'psycopg'` on host Python (`psycopg`, `psycopg-pool`, `redis` only exist inside Docker image). Live tests also intentionally skipped because `test_shorten_and_redirect_flow` mutates DB/Redis. |
| **Docker Compose Validation** | `docker compose config --no-interpolate` | **PASS** (exit 0) | Valid Compose YAML structure; confirms `backend` env_file `.env` and `nginx` bind mount `./nginx/nginx.conf`. |
| **PostgreSQL State Inspection** | `docker exec url-shortener-postgres psql -U urladmin -d urlshortener -c "..."` | **PASS** (exit 0) | Verified role `urladmin`, DB `urlshortener`, table `urls` (7 rows, 3 expiring), and 3 indexes (`urls_pkey`, `urls_short_code_key`, `idx_urls_short_code`). |
| **Redis State Inspection** | `docker exec url-shortener-redis redis-cli DBSIZE` / `KEYS "*"` | **PASS** (exit 0) | `redis_version:7.4.12`, `DBSIZE: 0`. |
| **Host Listening Ports** | `Get-NetTCPConnection -LocalPort 8080,8000,5173,5432,6379` | **NONE LISTENING** | Exit 1 / empty output — no project services reachable on host ports. |

### 7.3 Explicitly Unverified Items

- **Live Backend HTTP Endpoints (`/`, `/health`, `/api/v1/shorten`, `/{short_code}`):** Not verified at runtime because `url-shortener-backend` exits on startup due to PostgreSQL credential/volume mismatch, and host Python lacks `psycopg`/`redis`.
- **Gateway End-to-End Proxy Routing:** Not verified at runtime because `url-shortener-gateway` exits immediately due to `nginx.conf:39` syntax error.
- **Backend Dependency CVEs (`pip-audit` / `safety`):** Not verified because backend packages are only installed inside the container image and no vulnerability scanner is installed.
- **Live Frontend Build (`npm run build`):** Not re-run locally to avoid generating a `frontend/dist/` directory in the workspace under strict read-only rules (verified existing built image inside `url-shortener-frontend` instead).

---

## 8. Feature Completion Matrix

Allowed statuses used: `Complete`, `Partial`, `Broken`, `Missing`, `Unknown`.

| Feature | Implementation Status | Runtime Verification Status | Relevant Files | Known Issues | Required Improvements |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **URL Shortening (`POST /api/v1/shorten`)** | `Complete` (code) / `Broken` (deploy) | **Unverified** (backend down) | `backend/app/api/v1/endpoints.py`, `backend/app/services/shortener.py`, `backend/app/schemas/url.py` | Backend fails DB auth on startup; `SHORT_BASE_URL` omits `:8080`; no URL max length/SSRF guard; `timedelta` overflow on huge expiry; acquires DB connection inside retry loop. | Fix DB credentials/volume; set `SHORT_BASE_URL=http://localhost:8080`; add URL length/IP/self-loop validation and `expires_in_minutes` upper bound. |
| **URL Redirection (`GET /{short_code}`)** | `Partial` | **Unverified** (backend down) | `backend/app/api/v1/endpoints.py`, `backend/app/services/shortener.py`, `nginx/nginx.conf` | Nginx regex line 39 crashes gateway; backend route lacks `short_code` format validation; no negative caching; logs full `original_url`. | Quote Nginx regex; validate `^[0-9a-zA-Z]{7}$` in FastAPI; add short negative-cache TTL or Bloom/format filter; sanitize logs. |
| **Link Expiration (TTL)** | `Complete` (code) | **Unverified** | `backend/app/services/shortener.py`, `backend/app/schemas/url.py`, `frontend/src/App.jsx` | No upper bound on `expires_in_minutes`; expired rows never purged from PostgreSQL; frontend displays only time without date. | Add `le` bound (e.g. `525600` = 1 year); add scheduled DB cleanup or partial index; format full date+time in UI. |
| **Redis Caching** | `Partial` | **Redis UP (`DBSIZE 0`)**; cache logic **Unverified** | `backend/app/services/cache.py`, `backend/app/core/database.py` | No cache invalidation/delete; no negative caching; fail-open fallback works by inspection. | Add delete/invalidation if link management is added; consider short negative cache for 404s. |
| **IP Rate Limiting** | `Broken` (security flaw) | **Unverified** (backend down) | `backend/app/core/rate_limiter.py` | Uses `request.url.path` so redirect limit is per-code (allows enumeration); trusts spoofable leftmost `X-Forwarded-For`; non-atomic `INCR`+`EXPIRE` can lock IPs permanently. | Normalize key by route template (`/{short_code}`), use atomic Lua script, extract IP from `X-Real-IP` / rightmost trusted proxy, add Nginx `limit_req`. |
| **Health Checks** | `Broken` (Postgres false positive) | **Verified Broken** | `docker-compose.yml`, `backend/app/api/v1/endpoints.py` | `pg_isready -U shortener_user -d shortener_db` passes even though user/DB don't exist; `frontend` and `nginx` lack healthchecks; `depends_on` doesn't wait for backend health. | Fix DB credentials and use `pg_isready` accurately or SQL check; add `frontend`/`nginx` healthchecks and `condition: service_healthy` for `backend`. |
| **Frontend UI & API Integration** | `Broken` | **Verified Broken** (static JS inspected) | `frontend/src/App.jsx`, `frontend/.env`, `frontend/src/index.css`, `frontend/src/App.css`, `frontend/index.html` | Hardcodes `http://localhost:8000` in Docker build; `index.css` breaks layout/theme; non-JSON error responses crash `res.json()`; unguarded clipboard call; `<title>frontend</title>`. | Fix `??` vs `||` for `VITE_API_BASE_URL` (use relative `/api/v1/shorten`); remove Vite starter `index.css` & unused assets; guard `res.json()` and clipboard API; update HTML title. |
| **Nginx Reverse-Proxy Gateway** | `Broken` | **Verified Crashed (`Exit 1`)** | `nginx/nginx.conf`, `docker-compose.yml` | Unquoted `{7}` on line 39 causes immediate crash; static `proxy_pass` ignores `resolver`; missing security headers & body size limit. | Quote `location ~ "^/[0-9a-zA-Z]{7}$"`; use dynamic upstream vars if needed; add security headers and `client_max_body_size`. |
| **Database Schema & Migrations** | `Partial` | **Verified Live** (`urlshortener.urls`) | `backend/app/core/database.py` | Redundant `idx_urls_short_code` index alongside `UNIQUE`; no Alembic migrations; DB/role mismatch with Compose/volume. | Integrate Alembic; drop redundant `idx_urls_short_code`; align DB name/user across Compose, `.env`, and volume. |
| **Authentication & Authorization** | `Missing` | N/A | — | No users, API keys, or link ownership. | Add optional API key or JWT auth if multi-user/management features are desired. |
| **Click Analytics & Stats** | `Missing` | N/A | — | No click counter, event log, or stats API/UI. | Add async/buffered click tracking (Redis `INCR` + batch flush or PG `clicks` / `click_events`) and `/api/v1/stats/{short_code}`. |
| **Custom Aliases & Link Management** | `Missing` | N/A | — | No custom slug input, list, edit, or delete API/UI. | Add optional validated `custom_code`, plus `GET/DELETE /api/v1/urls` (with auth). |
| **Automated Testing** | `Partial` | **Collection Failed on Host** | `backend/tests/test_api.py` | No unit tests; integration tests write to real DB; zero frontend tests. | Add mocked unit tests + isolated test DB/Docker test profile + Vitest/RTL frontend tests. |

---

## 9. Code Quality and Production Readiness

- **Architecture Quality & Separation of Concerns:** The backend cleanly separates `api/v1`, `schemas`, `services`, and `core` layers, though `endpoints.py` mixes v1 JSON endpoints with root/health/redirect routes, and `app/main.py` lacks structured lifespan error handling. The frontend is small enough for one file right now, but needs component/API-client separation before adding features.
- **Maintainability:** Code is readable and concise, but hindered by UTF-8 BOMs across almost all source/config files, missing `__init__.py` files, unpinned Python dependencies, leftover Vite template files (`index.css`, `README.md`, `icons.svg`, `hero.png`), and an empty `infrastructure/` directory.
- **Scalability & Performance Bottlenecks:**
  - *Positive:* Redis cache-aside on redirects (`O(1)` lookup), `psycopg_pool` connection pooling, and Base62 random codes avoid sequential counter contention.
  - *Bottlenecks:* Synchronous `def` endpoints cap DB concurrency at `max_size=20` connections across 40 AnyIO worker threads; duplicate B-tree index on `short_code` slows inserts; no negative caching allows cache-penetration DB hits; uncleaned expired rows grow table size indefinitely.
- **Logging & Observability:** Basic `logging.basicConfig` stdout logging exists, but lacks structured JSON logs, request correlation IDs, Prometheus/OpenTelemetry metrics, and redaction of sensitive query parameters in logged `original_url`s.
- **Deployment Readiness:** **Not ready for deployment.** Both `gateway` and `backend` fail to start in Docker Compose, `frontend` points to the wrong backend URL, containers run as `root`, secrets are hardcoded in `docker-compose.yml`, and dependencies are unpinned.
- **Documentation Quality:** Root `README.md` is completely missing; only the boilerplate Vite `frontend/README.md` exists.

---

## 10. Recommended Roadmap

### Phase 0: Critical Fixes & Restoring Functionality (Immediate)

1. **Fix Nginx Gateway Crash-Loop**
   - **Severity:** Critical
   - **Evidence:** `url-shortener-gateway` `Exited (1)` with `nginx: [emerg] unknown directive "7}$" in /etc/nginx/nginx.conf:39`.
   - **Affected Files:** `nginx/nginx.conf`
   - **Root Cause:** Unquoted `{7}` quantifier in `location ~ ^/[0-9a-zA-Z]{7}$ {`.
   - **Recommended Solution:** Quote the regex pattern: `location ~ "^/[0-9a-zA-Z]{7}$" {`.

2. **Resolve PostgreSQL Credential / Volume Mismatch**
   - **Severity:** Critical
   - **Evidence:** `url-shortener-backend` `Exited (3)` (`PoolTimeout`); Postgres logs `FATAL: password authentication failed for user "shortener_user"` / `Role "shortener_user" does not exist.` while `urladmin`/`urlshortener` exist in `url-shortener_postgres_data`.
   - **Affected Files:** `docker-compose.yml`, `.env`, `.env.example`
   - **Root Cause:** Compose/env credentials were changed after the persistent volume was initialized with `urladmin`/`urlshortener`.
   - **Recommended Solution:** Decide on one canonical DB user/name (either align `.env` & `docker-compose.yml` to `urladmin`/`urlshortener` via env interpolation to preserve the 7 existing rows, or create the new role/DB / reinitialize volume cleanly), and parameterize `docker-compose.yml` using `${POSTGRES_USER}`, `${POSTGRES_DB}`, `${POSTGRES_PASSWORD}` instead of hardcoded credentials.

3. **Fix Frontend API Base URL & Backend `SHORT_BASE_URL` / CORS**
   - **Severity:** Critical
   - **Evidence:** Compiled JS in `url-shortener-frontend` contains `xe="http://localhost:8000"`; `.env` has `SHORT_BASE_URL=http://localhost` (missing `:8080`); `main.py` CORS omits `:8080`.
   - **Affected Files:** `frontend/src/App.jsx`, `frontend/.env`, `.env`, `backend/app/main.py`
   - **Root Cause:** JS `||` fallback treats empty `VITE_API_BASE_URL=""` as falsy; `SHORT_BASE_URL` lacks gateway port `:8080`.
   - **Recommended Solution:** Change `App.jsx:5` to `const API_BASE_URL = import.meta.env.VITE_API_BASE_URL ?? "";` (defaulting to relative `/api/v1/shorten` through Nginx), set `SHORT_BASE_URL=http://localhost:8080` in `.env`, and configure CORS origins from `settings` (`http://localhost:8080`, `http://localhost:5173`).

4. **Strip UTF-8 BOMs Across Source and Config Files**
   - **Severity:** High
   - **Evidence:** `ast.parse(read_text(encoding='utf-8'))` fails with `U+FEFF` on `backend/app/main.py`; `.env`, `frontend/.env`, `docker-compose.yml`, Dockerfiles, `requirements.txt`, and all `.py`/`.jsx`/`.css` files contain `0xEF 0xBB 0xBF`.
   - **Affected Files:** `.env`, `frontend/.env`, `docker-compose.yml`, `backend/**`, `frontend/Dockerfile`, `frontend/.dockerignore`, `frontend/src/App.*`
   - **Root Cause:** Files were saved with UTF-8 with BOM encoding (common on Windows editors).
   - **Recommended Solution:** Re-save all files as UTF-8 without BOM (LF line endings for shell/Docker/Nginx/YAML/env files).

---

### Phase 1: Completing Core Features

5. **Add Click Analytics (Counter + Stats Endpoint)**
   - **Severity:** Medium
   - **Evidence:** No click tracking columns, tables, or stats endpoints exist in `backend/` or `urls` table.
   - **Affected Files:** `backend/app/core/database.py`, `backend/app/api/v1/endpoints.py`, `backend/app/services/shortener.py`, `frontend/src/App.jsx`
   - **Recommended Solution:** Add `click_count BIGINT NOT NULL DEFAULT 0` (and optionally a `click_events` table) using Redis `INCR` + background flush or FastAPI `BackgroundTasks` so redirect latency stays low, plus `GET /api/v1/urls/{short_code}/stats`.

6. **Support Custom Aliases & Recent Link History**
   - **Severity:** Low–Medium
   - **Evidence:** `ShortenRequest` only accepts `url` and `expires_in_minutes`; `App.jsx` shows only the last created link.
   - **Affected Files:** `backend/app/schemas/url.py`, `backend/app/services/shortener.py`, `nginx/nginx.conf`, `frontend/src/App.jsx`
   - **Recommended Solution:** Add optional validated `custom_code` (`^[0-9a-zA-Z_-]{3,10}$`, reserving `api`, `health`, `docs`, etc.), update Nginx regex to allow `3,10` chars, and add `localStorage`-backed link history (and QR code download) in the UI.

---

### Phase 2: Architecture & Code Quality Improvements

7. **Adopt Database Migrations (Alembic) & Drop Redundant Index**
   - **Severity:** Medium
   - **Evidence:** `urls` has both `urls_short_code_key` (unique) and `idx_urls_short_code` (non-unique) on `short_code`; schema is created via `CREATE TABLE IF NOT EXISTS`.
   - **Affected Files:** `backend/app/core/database.py`, `backend/requirements.txt`
   - **Recommended Solution:** Add Alembic migrations, drop `idx_urls_short_code`, and add an expired-URL cleanup job + partial index on `expires_at`.

8. **Fix Package Structure, Dependencies, and Unused Imports/Files**
   - **Severity:** Low–Medium
   - **Evidence:** Missing `__init__.py` files; unused `import os` (`config.py:1`) and `import psycopg` (`shortener.py:6`); unpinned `requirements.txt` mixing test deps into prod; empty `infrastructure/` dir; unused Vite template assets (`index.css`, `icons.svg`, `hero.png`, `react.svg`, `vite.svg`, `frontend/README.md`).
   - **Affected Files:** `backend/requirements.txt`, `backend/app/**`, `frontend/src/**`, `frontend/public/**`, `infrastructure/`
   - **Recommended Solution:** Pin versions (e.g., `requirements.txt` + `requirements-dev.txt`), add `__init__.py` files, remove unused imports and boilerplate assets, and separate `api/v1` router from root/redirect routes.

9. **Harden FastAPI Lifespan & Docker Compose Health Dependencies**
   - **Severity:** Medium
   - **Evidence:** `PythonFinalizationError` on failed startup (`main.py`); `depends_on` for `nginx`/`frontend` lacks `condition: service_healthy`; `nginx`/`frontend` lack healthchecks.
   - **Affected Files:** `backend/app/main.py`, `docker-compose.yml`
   - **Recommended Solution:** Wrap `initialize_database()` in `try/except/finally` to ensure `db_pool.close()` runs on startup failure; add `healthcheck` to `frontend` and `nginx`; wait on `backend: condition: service_healthy`.

---

### Phase 3: Security & Reliability

10. **Fix Rate Limiter Enumeration Bypass, IP Spoofing, and Atomic TTL Race**
    - **Severity:** High
    - **Evidence:** `backend/app/core/rate_limiter.py:15-28` uses `request.url.path`, trusts `X-Forwarded-For` index 0, and separates `INCR` and `EXPIRE`.
    - **Affected Files:** `backend/app/core/rate_limiter.py`, `nginx/nginx.conf`
    - **Recommended Solution:** Key by route pattern (e.g., `request.scope["route"].path`), use an atomic Redis Lua script (`INCR` + `EXPIRE` when 1), read client IP from trusted `X-Real-IP` (or configure Uvicorn `--proxy-headers --forwarded-allow-ips`), and add Nginx `limit_req_zone`.

11. **Prevent SSRF / Self-Redirect Loops / `timedelta` Overflow / Unbounded URLs**
    - **Severity:** Medium
    - **Evidence:** `backend/app/schemas/url.py`, `backend/app/services/shortener.py:29`.
    - **Affected Files:** `backend/app/schemas/url.py`, `backend/app/services/shortener.py`, `backend/app/api/v1/endpoints.py`
    - **Recommended Solution:** Enforce `max_length` (e.g. 2048) on URLs, `le=525600` on `expires_in_minutes`, reject embedded credentials, reject loopback/private/link-local hosts and the shortener's own `SHORT_BASE_URL` host, and validate `short_code` regex on `GET /{short_code}`.

12. **Harden Secrets, Containers, and Production Settings**
    - **Severity:** High
    - **Evidence:** Plaintext DB creds in `docker-compose.yml`; Redis unauthenticated; containers run as `root`; `/docs` exposed with `APP_ENV=production`; full URLs logged at `INFO`.
    - **Affected Files:** `docker-compose.yml`, `backend/Dockerfile`, `frontend/Dockerfile`, `backend/app/main.py`, `backend/app/services/shortener.py`, `backend/app/api/v1/endpoints.py`
    - **Recommended Solution:** Move all DB/Redis credentials to `.env`/secrets, enable Redis password (`--requirepass`), run containers as non-root users, disable `/docs` & `/redoc` when `APP_ENV == "production"`, and redact query strings from logged URLs.

---

### Phase 4: UI/UX Improvements

13. **Fix CSS Cascade Conflict, Error Handling, Date Formatting, and Accessibility**
    - **Severity:** Medium
    - **Evidence:** `main.jsx` loads Vite's `index.css` alongside `App.css`; `App.jsx:40` calls `res.json()` before `res.ok`; `App.jsx:63` clipboard call is unguarded; `App.jsx:139` omits expiration date; `index.html` title is `"frontend"`.
    - **Affected Files:** `frontend/src/main.jsx`, `frontend/src/index.css`, `frontend/src/App.css`, `frontend/src/App.jsx`, `frontend/index.html`
    - **Recommended Solution:** Remove `index.css` template rules, add mobile `@media` rules, safely parse non-JSON error responses (`res.text()` fallback), wrap `navigator.clipboard.writeText` in `try/catch` with `await`, display `toLocaleString()` for `expires_at`, show `original_url` in the result card, remove internal `"7-day default cache"` wording, and update `<title>`.

---

### Phase 5: Testing, Performance, and Production Readiness

14. **Build Isolated Test Suites & CI Quality Gates**
    - **Severity:** Medium
    - **Evidence:** `backend/tests/test_api.py` mutates live DB/Redis and lacks coverage for caching, expiry, collisions, and rate limiting; frontend has zero tests.
    - **Affected Files:** `backend/tests/test_api.py`, `frontend/package.json`
    - **Recommended Solution:** Separate unit tests (mocked DB/Redis) from integration tests using an isolated test DB/transaction rollback, test `X-Cache: HIT/MISS`, expiry, `429` rate limits, and validation edge cases, and add Vitest + React Testing Library tests for `App.jsx`.

15. **Add Observability, CI/CD, and Documentation**
    - **Severity:** Low–Medium
    - **Evidence:** No root `README.md`, no structured logging or metrics, no `backend/.dockerignore`, unpinned base images.
    - **Affected Files:** `README.md` (to create), `backend/.dockerignore` (to create), `backend/Dockerfile`, `frontend/Dockerfile`, `backend/app/main.py`
    - **Recommended Solution:** Add root `README.md` documenting setup/env/architecture, add `backend/.dockerignore`, pin Docker image tags and dependency versions, add structured JSON logging + request IDs, and evaluate switching backend DB/Redis clients to async (`psycopg.AsyncConnectionPool` + `redis.asyncio`) if high-concurrency throughput is required.

---

## Appendix: Key Source & Configuration Excerpts (For Offline AI Context)

*(All `.env` credential values and Compose password literals are redacted.)*

### A.1 `docker-compose.yml`
```yaml
services:
  postgres:
    image: postgres:17-alpine
    container_name: url-shortener-postgres
    restart: unless-stopped
    environment:
      POSTGRES_DB: shortener_db
      POSTGRES_USER: shortener_user
      POSTGRES_PASSWORD: <REDACTED>
    volumes:
      - postgres_data:/var/lib/postgresql/data
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U shortener_user -d shortener_db"]
      interval: 10s
      timeout: 5s
      retries: 5
    networks:
      - shortener_network

  redis:
    image: redis:7-alpine
    container_name: url-shortener-redis
    restart: unless-stopped
    command: ["redis-server", "--appendonly", "yes"]
    volumes:
      - redis_data:/data
    healthcheck:
      test: ["CMD", "redis-cli", "ping"]
      interval: 10s
      timeout: 5s
      retries: 5
    networks:
      - shortener_network

  backend:
    build:
      context: ./backend
      dockerfile: Dockerfile
    container_name: url-shortener-backend
    restart: unless-stopped
    env_file:
      - .env
    depends_on:
      postgres:
        condition: service_healthy
      redis:
        condition: service_healthy
    healthcheck:
      test: ["CMD-SHELL", "python -c \"import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health')\""]
      interval: 10s
      timeout: 5s
      retries: 5
    networks:
      - shortener_network

  frontend:
    build:
      context: ./frontend
      dockerfile: Dockerfile
    container_name: url-shortener-frontend
    restart: unless-stopped
    depends_on:
      - backend
    networks:
      - shortener_network

  nginx:
    image: nginx:alpine
    container_name: url-shortener-gateway
    restart: unless-stopped
    ports:
      - "8080:80"
    volumes:
      - ./nginx/nginx.conf:/etc/nginx/nginx.conf:ro
    depends_on:
      - backend
      - frontend
    networks:
      - shortener_network
```

### A.2 `.env` (Keys Only — Values Redacted)
```dotenv
DATABASE_URL=<REDACTED_LEN_73>   # Points to postgres:5432/shortener_db with shortener_user
REDIS_URL=<REDACTED_LEN_20>      # redis://redis:6379/0
SHORT_BASE_URL=<REDACTED_LEN_16> # http://localhost (missing :8080)
APP_ENV=<REDACTED_LEN_10>        # production
```

### A.3 `nginx/nginx.conf`
```nginx
events {
    worker_connections 1024;
}

http {
    include       /etc/nginx/mime.types;
    default_type  application/octet-stream;

    sendfile        on;
    keepalive_timeout 65;

    # Docker internal DNS resolver
    resolver 127.0.0.11 valid=10s ipv6=off;

    server {
        listen 80;
        server_name localhost;

        location /api/ {
            proxy_pass http://backend:8000;
            proxy_http_version 1.1;
            proxy_set_header Host $host;
            proxy_set_header X-Real-IP $remote_addr;
            proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
            proxy_set_header X-Forwarded-Proto $scheme;
        }

        location = /health {
            proxy_pass http://backend:8000/health;
            proxy_http_version 1.1;
            proxy_set_header Host $host;
            proxy_set_header X-Real-IP $remote_addr;
            proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        }

        # LINE 39 BUG: unquoted {7} breaks Nginx config parsing
        location ~ ^/[0-9a-zA-Z]{7}$ {
            proxy_pass http://backend:8000;
            proxy_http_version 1.1;
            proxy_set_header Host $host;
            proxy_set_header X-Real-IP $remote_addr;
            proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
            proxy_set_header X-Forwarded-Proto $scheme;
        }

        location / {
            proxy_pass http://frontend:80;
            proxy_http_version 1.1;
            proxy_set_header Host $host;
            proxy_set_header X-Real-IP $remote_addr;
            proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        }
    }
}
```

### A.4 `backend/app/main.py` & `backend/app/core/rate_limiter.py`
```python
# backend/app/main.py (lines 16-42)
@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Opening database connection pool...")
    db_pool.open()
    initialize_database()
    yield
    logger.info("Closing database connection pool...")
    db_pool.close()

app = FastAPI(
    title="URL Shortener API",
    description="A scalable, production-grade URL shortening service.",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(router)
```

```python
# backend/app/core/rate_limiter.py (lines 8-44)
def rate_limit(limit: int, window_seconds: int = 60):
    def dependency(request: Request):
        forwarded_for = request.headers.get("X-Forwarded-For")
        if forwarded_for:
            client_ip = forwarded_for.split(",")[0].strip()
        else:
            client_ip = request.client.host if request.client else "unknown"

        endpoint_tag = request.url.path  # BUG: includes /{short_code} path param!
        rate_key = f"ratelimit:{client_ip}:{endpoint_tag}"

        try:
            current_count = redis_client.incr(rate_key)
            if current_count == 1:
                redis_client.expire(rate_key, window_seconds)

            if current_count > limit:
                ttl = redis_client.ttl(rate_key)
                logger.warning(f"Rate limit exceeded for IP {client_ip} on {endpoint_tag}")
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Rate limit exceeded. Please try again later.",
                    headers={"Retry-After": str(max(ttl, 1))},
                )
        except HTTPException:
            raise
        except Exception as exc:
            logger.error(f"Rate limiter Redis error: {exc}")

    return dependency
```

### A.5 `frontend/src/App.jsx` (Key Excerpts)
```jsx
const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || "http://localhost:8000";
// ...
      const res = await fetch(`${API_BASE_URL}/api/v1/shorten`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });

      const data = await res.json(); // BUG: runs before res.ok check
// ...
                Expires: {new Date(result.expires_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}
```
