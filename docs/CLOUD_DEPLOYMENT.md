# Free Cloud Deployment Guide (Portfolio Deployment — ₹0)

This guide documents deploying the **URL Shortener Platform** across four zero-cost cloud services without altering the local Docker Compose deployment (`docker-compose.yml`, port `8081`) or local Prometheus/Grafana monitoring stack.

**Live Portfolio Deployment (`deploy/free-cloud`):**
- **Frontend (Vercel Hobby):** `https://url-shortener-platform-bice.vercel.app`
- **Backend (Render Free, Oregon):** `https://url-shortener-backend-1oia.onrender.com`
- **Database (Neon PostgreSQL 18, Singapore)** & **Redis (Upstash Free TLS, Mumbai)**

---

## 1. Free-Tier Architecture & Provider Compatibility Audit

| Component | Provider / Plan | Verified Free-Tier Limits | Compatibility & Adaptation Notes |
|---|---|---|---|
| **Frontend (React + Vite)** | **Vercel Hobby** | `100 GB/mo` transfer, `1M` CDN & Function reqs/mo, `2,048` routes/deploy, `1` free WAF rate-limit rule (`1M` allowed reqs/mo) | Configured in [frontend/vercel.json](../frontend/vercel.json) with strict CSP, `no-store` on `/api/*`, immutable cache on `/assets/*`, SPA fallback (`/(.*) -> /index.html`), and authenticated Node.js serverless proxy [frontend/api/proxy.js](../frontend/api/proxy.js) for `/api/*`, `/health`, `/ready`, `/live`, and short-code routes. Static assets & SPA pages remain pure CDN (`0` function invocations). |
| **Backend API + Consumer** | **Render Free Web Service** | `512 MB` RAM, `0.1` vCPU, `750` instance hrs/mo, ephemeral FS, sleeps after `15 min` idle (~`30–60s` cold start) | Reuses hardened `python:3.14-alpine` [backend/Dockerfile](../backend/Dockerfile) (`0` HIGH/CRITICAL Trivy findings). Binds `0.0.0.0:$PORT` with `UVICORN_WORKERS=1`, smaller pools (`5 + 2` max conns), and pre-start migrations before Uvicorn starts (`preDeployCommand` is paid-only on Render). |
| **PostgreSQL** | **Neon Free** | PostgreSQL `14–18` (use PG `17`), `1 GB` storage, `100 CU-hr/mo`, auto-suspends after `5 min` idle (`0.5–2s` wake) | Supports TLS (`?sslmode=require`). Uses direct non-pooled DSN for `MIGRATION_DATABASE_URL` (`pg_advisory_lock` compatible), provisions least-privilege `shortener_app` & `shortener_worker` roles automatically, and skips `pg_monitor` (`MONITOR_DB_USER` unset). |
| **Redis (TLS)** | **Upstash Free** | **1 database/account**, `250 MB` RAM, **`500,000` commands/mo**, `10 GB/mo`, TLS (`rediss://`), supports Lua & `XAUTOCLAIM` | Single Upstash DB shared safely via non-overlapping prefixes (`url:*`, `ratelimit:*`, `analytics:*`). Uses cross-region TLS timeouts (`REDIS_SOCKET_TIMEOUT_SECONDS=5.0`, `ANALYTICS_REDIS_CONNECT_TIMEOUT_SECONDS=5.0`, `ANALYTICS_INGEST_TIMEOUT_SECONDS=2.0`), bounded readiness caching (`HEALTH_CHECK_REDIS_CACHE_TTL_SECONDS=60.0`), and event-driven `run_embedded_loop()` (`ANALYTICS_BACKLOG_METRICS_ENABLED=false`, `ANALYTICS_WORKER_POLL_INTERVAL_SECONDS=300`) instead of aggressive idle polling. |
| **Observability** | **Local Only** | Prometheus & Grafana kept local | `METRICS_ENABLED=false` returns `404` on `/metrics` publicly in cloud; Grafana & Prometheus remain in `docker-compose.yml --profile monitoring`. |

> **Email Verification & Live Registration Note (₹0 / No Custom Domain):** Free HTTPS transactional email APIs (e.g., Resend Free: `3,000` emails/month, `100`/day) require DNS verification (DKIM/SPF) on a custom domain before sending emails to arbitrary recipients. The template defaults to `REGISTRATION_MODE=invite_only` (or `disabled`) for restricted demos; the current live portfolio deployment has **open registration (`REGISTRATION_MODE=open`)** enabled by the owner, without email ownership verification or password recovery.

---

## 2. Cloud Runtime Security & Architecture Decisions

1. **Authenticated Edge Proxy & Trusted Client IP (`frontend/api/proxy.js` + `PROXY_TRUST_MODE=render_edge`):**
   - Static `vercel.json` external rewrites route through Vercel's rotating regional PoP egress IPs, which previously diluted Render's per-IP rate limiting across multiple egress IPs.
   - Instead, `/api/*`, `/health`, `/ready`, `/live`, and short-code routes rewrite to the zero-dependency Node.js serverless function [frontend/api/proxy.js](../frontend/api/proxy.js).
   - `proxy.js` **strips all spoofable client headers** (`X-Forwarded-For`, `X-Real-IP`, `True-Client-IP`, `CF-Connecting-IP`, `Forwarded`, `X-Edge-Proxy-Secret`, `X-Vercel-Forwarded-For`, `Host`, etc.), reads the real client IP strictly from Vercel's edge-overwritten `x-vercel-forwarded-for`, injects `X-Vercel-Forwarded-For` + `X-Edge-Proxy-Secret`, preserves multiple `Set-Cookie` headers (`getSetCookie()`), forwards `302` redirects manually (`redirect: "manual"`), enforces a `128 KB` body cap (`413`), and rejects invalid/traversal/`/api/proxy`/`/metrics` paths (`404`).
   - On Render, `rate_limiter.py` honors `X-Vercel-Forwarded-For` when `X-Edge-Proxy-Secret` matches (constant-time `hmac.compare_digest`), even if the platform load-balancer peer IP sits outside RFC1918 CIDRs. Enabling `REQUIRE_EDGE_PROXY_SECRET=true` on Render blocks direct `onrender.com` bypasses with HTTP `403` while keeping `/live`, `/ready`, and `/health` returning `200` for Render's internal health checks.
   - **Zero-downtime rollout sequence:** (1) Set `EDGE_PROXY_SECRET` on Render (`REQUIRE_EDGE_PROXY_SECRET=false`), (2) set identical `EDGE_PROXY_SECRET` (plus optional `BACKEND_ORIGIN` and `PROXY_REQUIRE_SECRET=true`) on Vercel and redeploy, (3) verify `10 req/min` enforcement via Vercel, (4) flip `REQUIRE_EDGE_PROXY_SECRET=true` on Render.
   - **Optional free defense-in-depth:** Vercel Hobby also includes `1` free WAF rate-limit rule (`1M` allowed reqs/mo); you can optionally add one on `POST /api/v1/shorten` as an outer layer alongside Redis rate limiting.
2. **Same-Origin Cookies & CSRF:**
   - All frontend API calls go same-origin through `https://<your-app>.vercel.app/api/...` (`VITE_API_BASE_URL` empty).
   - Backend sets `HttpOnly; Secure; SameSite=Lax` cookies with **no `Domain` attribute**, binding sessions strictly to your Vercel origin. `/api/(.*)` responses return `Cache-Control: no-store, no-cache, must-revalidate, private` from both FastAPI and `vercel.json`.
   - Public `/metrics`, `/docs`, `/redoc`, and `/openapi.json` are disabled (`404`).
3. **Database Least Privilege (`shortener_app` & `shortener_worker`):**
   - `MIGRATION_DATABASE_URL` (`neondb_owner`) runs migrations `0001`–`0006` on startup (`RUN_MIGRATIONS_BEFORE_START=true`) and creates/reconciles `shortener_app` (runtime API/auth, read-only on `click_events`, no `DELETE` on `urls`) and `shortener_worker` (`click_events` `SELECT, INSERT, DELETE` only, zero access to `users` or `user_sessions`).
   - Role reconciliation (`_reconcile_role` in `backend/app/db/migrate.py`) is **non-superuser safe and idempotent**: on repeated deploys under Neon (`neon_superuser`), it only emits `ALTER ROLE ... WITH PASSWORD ...` (plus non-privileged drift fixes) without attempting to alter `SUPERUSER`, `REPLICATION`, or `BYPASSRLS`, while failing closed if an existing role holds unexpected elevated attributes.
   - Backend HTTP handlers connect strictly via `DATABASE_URL` (`shortener_app`); the single supervised embedded consumer uses `WORKER_DATABASE_URL` (`shortener_worker`).
   - Never migrate or import existing local PostgreSQL records/backups into Neon. Start with a completely fresh cloud database.
4. **Upstash Quota-Safe Embedded Analytics (`EMBEDDED_ANALYTICS_WORKER_ENABLED=true`):**
   - Starts strictly **once** in `main.py` lifespan when `UVICORN_WORKERS=1`.
   - Reclaims any unacknowledged Redis Stream pending messages on startup (`XAUTOCLAIM` + `XREADGROUP`), then blocks in Python on an in-process wakeup `threading.Event` signaled upon redirect clicks (with a 300s fallback check) — consuming **~0 idle Upstash commands** instead of ~8.1M/month.
   - **Graceful fallback (Reduced Demo Mode):** If you ever wish to disable analytics completely, set `ANALYTICS_ENABLED=false` and `EMBEDDED_ANALYTICS_WORKER_ENABLED=false`; shortening, redirection, QR generation, and authentication remain 100% functional.

---

## 3. Complete Environment Variable Reference

See [cloud.env.example](../cloud.env.example) for a template with placeholders only. You can generate fresh cryptographic secrets locally with:

```powershell
python scripts/init_cloud_env.py --generate-secrets
```

| Variable | Provider / Source | Set On | Purpose |
|---|---|---|---|
| `MIGRATION_DATABASE_URL` | **Neon** (Direct owner connection string, `?sslmode=require`) | Render | Runs `0001`–`0006` migrations & provisions roles before Uvicorn binds `$PORT` |
| `POSTGRES_DB` | **Neon** (default `neondb`) | Render | Target database name for role grants |
| `APP_DB_USER` / `APP_DB_PASSWORD` | Operator-chosen strong password | Render | Least-privilege runtime PostgreSQL role (`shortener_app`) |
| `DATABASE_URL` | Derived from Neon host + `shortener_app` + `APP_DB_PASSWORD` (`?sslmode=require`) | Render | Runtime backend DB pool DSN |
| `WORKER_DB_USER` / `WORKER_DB_PASSWORD` | Operator-chosen distinct strong password | Render | Least-privilege analytics worker role (`shortener_worker`) |
| `WORKER_DATABASE_URL` | Derived from Neon host + `shortener_worker` + `WORKER_DB_PASSWORD` (`?sslmode=require`) | Render | Embedded consumer PostgreSQL DSN |
| `REDIS_URL` | **Upstash** (`rediss://default:<token>@<endpoint>.upstash.io:6379`) | Render | Single TLS Redis instance for cache, Lua rate limiting, and stream ingestion |
| `SHORT_BASE_URL` | **Vercel** (`https://<your-app>.vercel.app`) | Render | Public base URL embedded into shortened links and origin checks |
| `CORS_ORIGINS` | **Vercel** (`https://<your-app>.vercel.app`) | Render | Explicit HTTPS origin allowlist |
| `CSRF_SECRET_KEY` | Render `generateValue` or `init_cloud_env.py` (`>=32` chars) | Render | HMAC signing key for pre-login & session-bound CSRF tokens |
| `ANALYTICS_HMAC_SECRET` | Render `generateValue` or `init_cloud_env.py` (distinct `>=32` chars) | Render | Daily rotated HMAC secret for pseudonymous visitor hashing |
| `REGISTRATION_MODE` | `render.yaml` (`invite_only` or `disabled`) | Render | Prevents drive-by unverified account creation |
| `REGISTRATION_INVITE_CODE` | Operator-generated (`>=8` chars) | Render | Invite code shared with portfolio reviewers when `REGISTRATION_MODE=invite_only` |
| `PORT` | **Render** (injected automatically) | Render | Dynamic container listen port |
| `EDGE_PROXY_SECRET` | Operator-generated (`init_cloud_env.py`, `>=32` chars) | Render + Vercel | Shared secret authenticating `frontend/api/proxy.js` -> Render |
| `REQUIRE_EDGE_PROXY_SECRET` | `false` during rollout, then `true` | Render | Blocks direct `onrender.com` bypasses (`403`) while allowing `/live`, `/ready`, `/health` |
| `BACKEND_ORIGIN` | `https://<your-service>.onrender.com` | Vercel | Upstream Render origin for `frontend/api/proxy.js` |
| `PROXY_REQUIRE_SECRET` | `true` once `EDGE_PROXY_SECRET` is set | Vercel | Fails closed (`503`) if `EDGE_PROXY_SECRET` is accidentally removed |
| `VITE_API_BASE_URL` | Leave **unset / empty** | Vercel | Keeps frontend API requests same-origin via `/api/proxy` |

---

## 4. Known Free-Tier Limitations

- **Cold starts:** After 15 minutes of inactivity, Render spins the backend down (`~30–60s` first-request wake time). Neon may also suspend compute after 5 minutes of inactivity (`~0.5–2s` wake). Do **not** configure artificial keep-alive pingers, which violate fair-use intent and consume monthly hours/commands.
- **500k Upstash command ceiling:** Monitor Upstash dashboard usage periodically; set `ANALYTICS_ENABLED=false` + `EMBEDDED_ANALYTICS_WORKER_ENABLED=false` if traffic grows unexpectedly.
- **No public Prometheus/Grafana:** Observability stack runs locally only via Docker Compose `--profile monitoring`.
- **Single-process consumer:** `UVICORN_WORKERS` must remain `1` while `EMBEDDED_ANALYTICS_WORKER_ENABLED=true`.

---

## 5. Manual Credential Rotation & Rollback Instructions

### Credential Rotation (Zero Secrets in Git — Deferred Action Item)

> **Status:** Cloud credential rotation has been deferred by the project owner and remains an outstanding security maintenance task.

If any cloud credential was ever pasted into a chat, screenshot, log export, or shared note, rotate it directly in the provider dashboard (never commit credentials to Git):

1. **Neon `neondb_owner` password:** Rotate in Neon Console -> **Roles** -> `neondb_owner` -> **Reset password**, then update `MIGRATION_DATABASE_URL` in Render Environment.
2. **`shortener_app` & `shortener_worker` passwords:** Generate fresh URL-safe passwords locally (`python scripts/init_cloud_env.py --generate-secrets`). Update **both** `APP_DB_PASSWORD` + `DATABASE_URL` (and `WORKER_DB_PASSWORD` + `WORKER_DATABASE_URL`) together in Render Environment and redeploy; pre-start `migrate.py` rotates both role passwords idempotently under `neondb_owner` without altering `SUPERUSER`.
3. **Upstash Redis token (`REDIS_URL`):** Reset password/token in Upstash Console -> **Database Details**, copy the updated `rediss://` URI, and update `REDIS_URL` in Render Environment.
4. **Application secrets (`CSRF_SECRET_KEY`, `ANALYTICS_HMAC_SECRET`, `REGISTRATION_INVITE_CODE`):** Replace in Render Environment with fresh random values and redeploy (rotating `CSRF_SECRET_KEY` invalidates existing pre-login/session CSRF tokens cleanly; rotating `ANALYTICS_HMAC_SECRET` starts a new daily visitor-hash key).

### Rollback

1. **Disable analytics only (keep shortening/auth live):** Set `ANALYTICS_ENABLED=false` and `EMBEDDED_ANALYTICS_WORKER_ENABLED=false` in Render Dashboard -> Environment -> Save & redeploy.
2. **Disable public registration immediately:** Set `REGISTRATION_MODE=disabled` in Render Dashboard.
3. **Revert code / redeploy previous working revision:** Use Render Dashboard **Manual Deploy -> Deploy specific commit**, Vercel Dashboard **Deployments -> Instant Rollback**, or delete the `deploy/free-cloud` deployments and leave `main` (`v1.0.0`) cleanly unaffected.
