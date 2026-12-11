# Security Policy & Threat Model (`SECURITY.md`)

**Scope:** URL Shortener platform (`nginx` gateway, `frontend` React SPA, `backend` FastAPI service, `analytics-worker`, `postgres` 17, `redis` cache, `redis-ratelimit` counters, `redis-analytics` stream buffer).  
**Environment Baseline:** Local containerized deployment bound to `127.0.0.1:8081` over HTTP (`local_dev` auth mode) supporting email/password user accounts, opaque server-side sessions, CSRF protection, personal link management, privacy-conscious click analytics & formula-safe CSV/JSON reporting, custom aliases, client-side QR codes, and browser-local guest history (email verification and geo enrichment remain deferred).

---

## 1. System Assets

| Asset | Sensitivity / Value | Storage / Transit |
| :--- | :--- | :--- |
| **PostgreSQL Database (`users`, `user_sessions`, `urls`, `click_events`)** | Account identities, Argon2id digests, SHA-256 session digests, per-session CSRF secrets, ownership & lifecycle state, pseudonymized click analytics events | `postgres` container (`url-shortener_postgres_data` volume) |
| **Database Credentials (`urladmin`, `shortener_app`, `shortener_worker`, `shortener_monitor`)** | High: `urladmin` owns schema/migrations; `shortener_app` holds table + column-scoped API grants; `shortener_worker` accesses `click_events` only; `shortener_monitor` holds `pg_monitor` metadata only with zero table grants | `.env` (gitignored), Compose runtime/worker/migrator/exporter env vars |
| **Cache (`url:*`), Rate-Limit (`ratelimit:*`), & Analytics Stream Redis** | Disposable URL cache separated from non-evicting rate-limit counters and bounded AOF-backed click event stream (`analytics:clicks`) | `redis` (`allkeys-lru`), `redis-ratelimit` (`noeviction`), & `redis-analytics` (`noeviction`) |
| **Cryptographic Keys (`CSRF_SECRET_KEY`, `ANALYTICS_HMAC_SECRET`)** | Independent HMAC keys separating request-forgery protection from daily-rotated visitor pseudonymization (`>=32` bytes validated in prod) | `.env` (gitignored), `backend` runtime env only |
| **Short-Code & Alias Namespace (`3–32` chars)** | Collision integrity, non-predictability of random Base62 (`[0-9a-zA-Z]{7}`, `62^7 ≈ 3.52 × 10^12`), and route non-shadowing | `secrets.choice` + `alias_validator.py` + `chk_urls_short_code_format` |
| **Browser-Local Link History** | Stored strictly on client (`localStorage`, max 100 entries, opt-out toggle) — never sent to backend except creation payloads | User browser storage (`urlShortener.linkHistory.v1`) |
| **Service Availability** | Resistance to flood, DB exhaustion, and Redis memory exhaustion | Nginx gateway + FastAPI + Postgres + Redis |

---

## 2. Trust Boundaries & Component Trust Relationships

```text
[Untrusted Client / Browser]
        |  HTTP (127.0.0.1:8081)
        v
=== TRUST BOUNDARY 1: Edge Gateway (nginx:alpine, non-root UID 101) ===
  - Overwrites X-Real-IP & X-Forwarded-For with $remote_addr
  - Enforces gateway limit_req, body/header limits, timeouts, CSP/security headers
        |  Internal Docker bridge (shortener_network)
        v
=== TRUST BOUNDARY 2: Application & Static Containers ===
  - frontend (nginx:alpine, non-root UID 101, read-only FS): serves static SPA only
  - backend (FastAPI, non-root appuser, read-only FS): validates peer IP against TRUSTED_PROXY_CIDRS
    before reading X-Real-IP; receives ONLY shortener_app runtime DB creds
  - analytics-worker (non-root appuser, read-only FS): consumes redis-analytics streams and writes
    ONLY to click_events using shortener_worker creds (no access to urls/users/user_sessions)
  - migrator (one-shot, non-root appuser): holds urladmin creds temporarily to run DDL migrations
        |  Internal Docker bridge (no host ports exposed)
        v
=== TRUST BOUNDARY 3: Data Stores ===
  - postgres:17-alpine: enforces scram-sha-256 over bridge network; separates urladmin, shortener_app & shortener_worker
  - redis:7-alpine (cache): bounded maxmemory (128MB, allkeys-lru) for disposable URL cache only
  - redis-ratelimit:7-alpine (rate limit): non-persistent bounded maxmemory (64MB, noeviction) for rate limits only
  - redis-analytics:7-alpine (stream buffer): AOF-backed bounded maxmemory (64MB, noeviction) for click event buffering
```

**How Trust Changes Behind an External CDN or Load Balancer:**
Currently Nginx sits directly at the edge (`127.0.0.1:8081`), so `$remote_addr` is the true TCP client IP and Nginx overwrites incoming `X-Real-IP` / `X-Forwarded-For` (`proxy_set_header X-Forwarded-For $remote_addr`). If a CDN or reverse proxy (e.g., Cloudflare, AWS ALB) is placed in front of Nginx later:
1. Configure Nginx `ngx_http_realip_module` with explicit `set_real_ip_from <CDN_CIDR>;`, `real_ip_header X-Forwarded-For;` (or `CF-Connecting-IP`), and `real_ip_recursive on;` — **never** `set_real_ip_from 0.0.0.0/0`.
2. Ensure origin firewalling blocks direct bypass traffic to Nginx so clients cannot reach Nginx directly and spoof the CDN's forwarding header.
3. Update `TRUSTED_PROXY_CIDRS` only for the internal Docker bridge / proxy hops between Nginx and Uvicorn.

---

## 3. STRIDE Threat Model

### Distinction: Redirect Behavior vs. Server-Side Request Forgery (SSRF)
This service returns HTTP `302 Found` with a `Location` header; **the backend never fetches destination URLs server-side**. Therefore, ordinary redirection does **not** constitute server-side SSRF. Syntactic destination filtering (rejecting loopback, private/link-local/unspecified literal IPs, embedded credentials, and self-referential loops) is implemented to protect end-user browsers from local-network probing/phishing tricks, prevent redirect loops, and harden the schema before any future link-preview fetcher is introduced.

| Category | Threat | Status | Mitigation & Residual Risk |
| :--- | :--- | :--- | :--- |
| **Spoofing** | Client sends forged `X-Forwarded-For` / `X-Real-IP` headers to bypass IP rate limits | **Demonstrated (Fixed in Phase 3)** | Nginx overwrites `X-Forwarded-For` and `X-Real-IP` with `$remote_addr`. Backend ignores forwarding headers unless `request.client.host` is inside explicit `TRUSTED_PROXY_CIDRS`. |
| **Tampering** | Race condition between Redis `INCR` and `EXPIRE` leaves `TTL=-1` (permanent lockout) or inconsistent counters | **Demonstrated (Fixed in Phase 3)** | Replaced with atomic Redis Lua script (`INCR` + `TTL` + `EXPIRE` if `1` or `ttl < 0`). |
| **Tampering** | Race between negative-cache write and concurrent link creation hides new link; TTL rounding serves expired link | **Mitigated in Phase 3** | Negative entries use `SET ... NX EX` so they cannot overwrite a concurrent positive entry, and `create_short_url` overwrites negative entries. Positive cache payloads embed exact `expires_at` timestamp. |
| **Tampering / Log Forging** | CR/LF or control characters in user-supplied URLs/paths inject forged log lines | **Mitigated in Phase 3** | URL validator rejects control chars (`< 0x20`, `0x7f`); log sanitizer strips control chars, credentials, queries, and fragments. |
| **Repudiation** | Abuse events go unnoticed without tracking rate limits or rejected payloads | **Mitigated in Phase 3** | Logs security rejections (`422` unsafe URL, `429` rate limit, DB/Redis errors) using hashed client IP (`sha256` prefix) and sanitized URLs without storing raw IPs or sensitive tokens. |
| **Information Disclosure** | Full destination URLs (with OAuth/reset tokens in query strings) logged at `INFO`; OpenAPI docs exposed in prod; internal stack traces leaked | **Demonstrated (Fixed in Phase 3)** | `sanitize_url_for_log` strips query/fragment/userinfo; docs gated by `ENABLE_API_DOCS` (disabled in production); global handlers return generic `503`/`500` messages; `server_tokens off`. |
| **Information Disclosure** | Unauthenticated short-code enumeration across `/[0-9a-zA-Z]{7}` | **Demonstrated (Fixed in Phase 3)** | Redirect rate-limit key scoped to `ratelimit:redirect:<ip>` (no `short_code` in key), enforcing `120 req/min` globally per IP across all codes, plus Nginx `limit_req` (`180r/m`). |
| **Denial of Service** | Cache penetration: repeated requests for nonexistent valid-format codes flood PostgreSQL | **Mitigated in Phase 3** | Bounded negative caching (`CACHE_NEGATIVE_TTL_SECONDS=30`) in Redis + `--maxmemory 128mb --maxmemory-policy allkeys-lru` prevents unbounded Redis growth. |
| **Denial of Service** | Oversized JSON bodies/headers, slowloris connections, fixed-window boundary bursts | **Partially Mitigated** | Nginx enforces `client_max_body_size 16k`, timeouts (`10s`/`15s`), and `limit_req`. **Residual:** Fixed-window counters permit up to `2x` burst across a 60s window boundary. |
| **Denial of Service** | Redis outage bypasses shortening rate limit or crashes redirects | **Explicit Policy** | `POST /api/v1/shorten` **fails closed** (`503`) when Redis is down; `GET /{short_code}` **fails open** to PostgreSQL while Nginx `limit_req` still bounds redirect traffic. |
| **Elevation of Privilege** | Backend runtime connects to PostgreSQL as superuser `urladmin` with full DDL/role access; migration creds in runtime env | **Demonstrated (Fixed in Phase 3)** | Dedicated non-superuser `shortener_app` role (`SELECT, INSERT` on `urls`, `USAGE, SELECT` on `urls_id_seq`, `SELECT` on `schema_migrations`). One-shot `migrator` executes DDL separately; `backend` never receives `urladmin` credentials. |
| **Elevation of Privilege** | Runtime containers run as `root` with writable root filesystems and Linux capabilities | **Demonstrated (Fixed in Phase 3)** | `backend`, `migrator`, `frontend`, and `nginx` run as non-root users (`appuser` / `nginx`) with `read_only: true`, `cap_drop: ["ALL"]`, `no-new-privileges:true`, and minimal `tmpfs` mounts. |
| **Tampering / Route Shadowing** | User picks custom alias colliding with `/api/*`, `/admin`, `/health`, `/assets/*`, path traversal, or existing/expired links | **Mitigated in Phase 4** | Enforced identically via `alias_validator.py` (`RESERVED_ALIASES` case-insensitive, strict `^[0-9a-zA-Z][0-9a-zA-Z_-]{1,30}[0-9a-zA-Z]$`), random generator skip check, Nginx `^~` + `(?i)` reserved route precedence, and atomic PostgreSQL `UNIQUE` (`409` on conflict; expired aliases never reused/overwritten). |
| **Tampering / XSS / Exfiltration (QR)** | External QR service leaks URLs; inline SVG rendering executes scripts; CSP weakened to `unsafe-inline` | **Mitigated in Phase 4** | Zero external QR calls (`qrcode` runs client-side). Preview renders sanitized PNG data URI (`img-src 'self' data: blob:` only; no `'unsafe-inline'` / `'unsafe-eval'`); SVG download passes DOM-based element/attribute allowlist sanitization (`qrGenerator.js`) into a `Blob` download. |
| **Information Disclosure / Injection (Export)** | Local history leaks on shared devices; CSV export executes spreadsheet formulas (`=`, `+`, `-`, `@`) | **Mitigated in Phase 4** | History stays in `localStorage` only (`100` entry cap, opt-out toggle, `Remove`, two-step `Clear all`). `serializeHistoryToCsv` neutralizes formula-leading characters with `'` prefix. |
| **Spoofing / Credential Stuffing / Timing** | Weak password storage, timing leaks on unknown emails, or brute-force login/registration floods | **Mitigated in Phase 5** | Passwords hashed with Argon2id (`time_cost=2`, `memory_cost=19456` KiB, `parallelism=1`, `12..128` chars, zero silent truncation). Missing accounts run constant-work dummy Argon2id verification; login errors return uniform `401` `"Invalid email or password."`. Dedicated `redis-ratelimit` enforces per-IP + per-account sliding limits (`fail_closed=True`) without permanent lockouts. |
| **Tampering / CSRF / Session Fixation & Hijacking** | Cross-site requests abuse session cookies; attacker fixes session before login; raw tokens stolen via XSS or localStorage | **Mitigated in Phase 5** | Opaque 256-bit `HttpOnly; SameSite=Lax; Path=/` session cookie (`Secure` mandatory in `production`), SHA-256 `token_hash` in PostgreSQL, rotation on login & password change, max `10` active sessions/user + bounded pruning. Dual-mode HMAC-signed `X-CSRF-Token` (bound to session `id`+`csrf_secret` when logged in or `HttpOnly` pre-CSRF cookie pre-login, TTL `12h`) plus `Origin`/`Referer` verification; sensitive responses send `Cache-Control: no-store`. |
| **Elevation of Privilege / IDOR / Broken Access Control** | User guesses another user's `short_code` or `session_id`, supplies forged `owner_id`, or claims anonymous links | **Mitigated in Phase 5** | Client-supplied `owner_id`/`user_id` rejected (`422`); ownership derived solely from authenticated server session (`urls.owner_id`, `user_sessions.user_id`) and enforced in every parameterized SQL query. Nonexistent, deleted, anonymous, and unauthorized resources all return HTTP `404` identically. Runtime role uses column-level `UPDATE` (excluding `short_code`, `owner_id`, `id`, `created_at`) and cannot `DELETE` from `urls` or `users` (note: application layer enforces per-user ownership because all connections share `shortener_app` without PostgreSQL RLS). |
| **Tampering / Cache Inconsistency (Mutable Links)** | Edited, deactivated, or deleted account links continue redirecting from stale positive Redis cache | **Mitigated in Phase 5** | Account-owned links (`owner_id IS NOT NULL`) bypass positive Redis caching and always read authoritative PostgreSQL state; mutations call best-effort `delete_cache_entry`, so Redis outages cannot leak stale positive redirects or block DB updates. Soft-deleted links permanently retain `short_code` uniqueness (`409` on reuse). Immutable anonymous links retain Redis positive/negative caching. |
| **Information Disclosure / Privacy (Analytics PII)** | Raw client IPs, full User-Agent strings, referrer query tokens, or session cookies persisted in click telemetry | **Mitigated in Phase 6** | Visitor uniqueness uses daily UTC-rotated HMAC-SHA256 (`v1:{YYYY-MM-DD}:{ip}` keyed by `ANALYTICS_HMAC_SECRET`, distinct from `CSRF_SECRET_KEY`); raw IPs, full UAs, query/fragment/userinfo referrer components, cookies, and session tokens are discarded before queueing. Retention pruner purges `click_events` older than `ANALYTICS_RETENTION_DAYS` (`90` days). |
| **Elevation of Privilege / IDOR / Formula Injection (Analytics)** | Unauthorized users query anonymous/other-account analytics; CSV exports trigger Excel/Sheets formula execution; heavy queries DoS Postgres | **Mitigated in Phase 6** | Analytics endpoints require authentication (`401`), scope every SQL aggregation by `u.owner_id = %s` (returning uniform `404` for nonexistent, anonymous, or foreign links), enforce `60/60s` rate limiting, `SET LOCAL statement_timeout = '3000ms'`, `90`-day range caps, `5000`-row export caps, and prefix `' ` formula neutralization (`=`, `+`, `-`, `@`, tab/CR). Frontend renders SVG charts and `<progress>` meters with zero inline `style={{}}` under `style-src 'self'`. |
| **Information Disclosure / Privacy (Frontend Themes & SaaS Shell)** | Inline theme scripts/styles weaken CSP; dark-mode QR contrast breaks camera decoding; UI leaks external asset requests or unconfirmed destructive actions | **Mitigated in Phase 7** | Themes use pure CSS variables (`data-theme` + `prefers-color-scheme`) with zero inline `<script>` tags or `[style]` attributes (`style-src 'self'` & `script-src 'self'` intact); QR previews preserve a static `#ffffff` quiet-zone frame in both light and dark modes; zero external runtime requests (`external_requests: []`); `Dialog`/`ConfirmationDialog` guard destructive actions and restore focus cleanly. |
| **Denial of Service** | Analytics query spikes exhaust PostgreSQL connections or cache outage causes cascading redirect timeouts | **Mitigated in Phase 8** | Dedicated bounded `analytics_db_pool` (`max_size=4`, `5s` wait, `3000ms` PG `statement_timeout`, `32MB` `work_mem`) isolates heavy analytics reports from redirect/auth `db_pool`; URL cache adds a per-process `2s` circuit breaker (auto-resets cleanly per client) so cache Redis outages fail open in ~`6 ms` instead of chaining `2s` timeouts; `redirect` runs click stream queuing in `BackgroundTasks`. |
| **Residual Risks & Explicit Non-Goals** | See section 4 below | — | — |

---

## 4. Residual Risks & Explicit Non-Goals

1. **Syntactic URL Validation Limits:** Rejecting literal private/loopback IPs and `localhost` does **not** prevent hostname-based internal DNS names (e.g. `intranet.corp`), DNS rebinding, or external phishing sites (no DNS lookup or external Safe Browsing API is called). A syntactically valid URL is **not** guaranteed safe.
2. **HTTP-Only Localhost Deployment:** TLS and HSTS are intentionally omitted for `http://localhost:8081` (`COOKIE_SECURE=false` localhost exception only). Public deployment **must** terminate TLS 1.2+ at a reverse proxy/ingress, enforce `COOKIE_SECURE=true`, configure a unique `CSRF_SECRET_KEY`, and enable `Strict-Transport-Security`.
3. **Internal Redis Without Authentication:** Cache, rate-limit, and analytics Redis instances (`redis`, `redis-ratelimit`, `redis-analytics`) run unauthenticated on the isolated `shortener_network` (no host port). Adding `--requirepass` + TLS is recommended before multi-tenant or cross-host deployment.
4. **Local-Development Authentication Mode Limits:** Because zero paid/external email infrastructure is configured, Phase 5 validates email syntax only without verifying email ownership or offering self-service password recovery (and duplicate email registration returns `409`). Public deployment requires email verification, rate-limited signed recovery tokens, and operational anomaly monitoring.
5. **Fixed-Window Burst:** Fixed 60s/300s counters allow up to `2x` limit right across window boundaries; sliding-window or token-bucket algorithms can replace the Lua script later if stricter smoothing is needed.
6. **Cache vs. Rate-Limit Eviction Separation:** Dedicated `redis-ratelimit` (`--maxmemory 64mb --maxmemory-policy noeviction`) isolates rate-limit counters from `redis` (`--maxmemory 128mb --maxmemory-policy allkeys-lru`). Under extreme memory exhaustion (`64mb` full), `redis-ratelimit` refuses new counter writes and triggers fail-closed `503` on sensitive auth/shorten routes rather than silently resetting attacker limits.
7. **Application-Enforced Per-User Ownership:** PostgreSQL runtime role `shortener_app` enforces table/column privilege boundaries (preventing `DELETE` on `urls`/`users` and updates to `short_code`/`owner_id`), while per-user row ownership (`WHERE owner_id = %s`) is enforced by application queries (PostgreSQL Row-Level Security is not enabled).

---

## 5. Security Assumptions for Local vs. Public Deployment

- **Local Development:** Bound strictly to `127.0.0.1:8081` (`gateway`), `127.0.0.1:9090` (`prometheus`), and `127.0.0.1:3000` (`grafana`, auth enabled, anonymous access disabled); `postgres` and `redis` ports are not published to the host; `/metrics` and `/internal/` return `404` on the public gateway; no Docker socket mount or privileged monitoring container is used; `.env` remains local and gitignored.
- **Future Public Deployment:** Requires HTTPS termination with HSTS (`docker-compose.prod.yml` + `nginx/nginx.prod.conf`), a real-IP trusted-CDN configuration, Redis password/ACL (`REDIS_URL` with auth), keeping Prometheus/Grafana/exporters on an internal VPN/management network rather than public ingress, external WAF/DDoS protection, email verification/account recovery, and phishing/malware URL reputation checks.
- **Vulnerability Disclosure & Governance:** Because this is a pre-release portfolio engineering repository with no hosted public service or chosen open-source license yet, no external security-contact email is published; security concerns should be reported through repository governance channels once published.
