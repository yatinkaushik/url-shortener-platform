# Security Policy & Threat Model (`SECURITY.md`)

**Scope:** URL Shortener platform (`nginx` gateway, `frontend` React SPA, `backend` FastAPI service, `postgres` 17, `redis` 7).  
**Environment Baseline:** Local containerized deployment bound to `127.0.0.1:8081` over HTTP supporting custom aliases, client-side QR codes, and browser-local link history (authentication, server-side user history, and analytics are not yet implemented).

---

## 1. System Assets

| Asset | Sensitivity / Value | Storage / Transit |
| :--- | :--- | :--- |
| **PostgreSQL Database (`urlshortener.urls`)** | Integrity & availability of short-code-to-URL mappings; destination URLs may contain query tokens or user links | `postgres` container (`url-shortener_postgres_data` volume) |
| **Database Credentials (`urladmin`, `shortener_app`)** | High: `urladmin` owns schema/migrations; `shortener_app` holds runtime `SELECT`/`INSERT` privileges | `.env` (gitignored), Compose runtime/migrator env vars |
| **Redis State (`url:*`, `ratelimit:*`)** | Availability & abuse enforcement (cache + rate-limit counters) | `redis` container (`url-shortener_redis_data` volume) |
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
  - migrator (one-shot, non-root appuser): holds urladmin creds temporarily to run DDL migrations
        |  Internal Docker bridge (no host ports exposed)
        v
=== TRUST BOUNDARY 3: Data Stores ===
  - postgres:17-alpine: enforces scram-sha-256 over bridge network; separates urladmin vs shortener_app
  - redis:7-alpine: bounded maxmemory (128MB, allkeys-lru); caches & rate limits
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

---

## 4. Residual Risks & Explicit Non-Goals

1. **Syntactic URL Validation Limits:** Rejecting literal private/loopback IPs and `localhost` does **not** prevent hostname-based internal DNS names (e.g. `intranet.corp`), DNS rebinding, or external phishing sites (no DNS lookup or external Safe Browsing API is called). A syntactically valid URL is **not** guaranteed safe.
2. **HTTP-Only Localhost Deployment:** TLS and HSTS are intentionally omitted for `http://localhost:8081`. Public deployment **must** terminate TLS 1.2+ at a reverse proxy/ingress and enable `Strict-Transport-Security`.
3. **Internal Redis Without Authentication:** Redis runs unauthenticated on the isolated `shortener_network` (no host port). Adding `--requirepass` + TLS is recommended before multi-tenant or cross-host deployment.
4. **No User Authentication / Authorization:** Anyone able to reach the gateway can shorten URLs (bounded by rate limits). Authentication, link ownership, and abuse reporting belong to a future phase.
5. **Fixed-Window Burst:** Fixed 60s counters allow up to `2x` limit right across minute boundaries; sliding-window or token-bucket algorithms can replace the Lua script later if stricter smoothing is needed.
6. **Redis `allkeys-lru` Cache & Rate-Limit Eviction Risk:** Redis currently uses `--maxmemory 128mb --maxmemory-policy allkeys-lru` to bound cache memory (`url:*`), which shares the same keyspace as `ratelimit:*` counters. Under heavy memory pressure, LRU eviction could evict active rate-limit counters early. For multi-node/public production, separate cache and rate-limit Redis databases/instances (using `noeviction` for rate-limit state).

---

## 5. Security Assumptions for Local vs. Public Deployment

- **Local Development:** Bound strictly to `127.0.0.1:8081`; `postgres` and `redis` ports are not published to the host; `.env` remains local and gitignored.
- **Future Public Deployment:** Requires HTTPS termination with HSTS, a real-IP trusted-CDN configuration, Redis password/ACL (`REDIS_URL` with auth), external WAF/DDoS protection, and phishing/malware URL reputation checks.
