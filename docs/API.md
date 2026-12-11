# HTTP API Specification (`docs/API.md`)

Base URL (local deployment): `http://127.0.0.1:8081` (or `http://localhost:8081`)  
API version prefix: `/api/v1`

---

## 1. Conventions, Auth, CSRF & Rate Limits

- **Authentication:** Opaque 256-bit session cookie (`url_shortener_session`, `HttpOnly`, `SameSite=Lax`, `Path=/`; `Secure` mandatory when `APP_ENV=production` or HTTPS). Raw tokens are never returned in JSON or accepted in URLs.
- **CSRF Protection:** Cookie-authenticated state-changing requests (`POST`, `PATCH`, `DELETE`) and pre-session auth mutations (`POST /api/v1/auth/register`, `POST /api/v1/auth/login`) require:
  1. Valid same-origin `Origin` or `Referer` header (when sent by browsers), matching `CORS_ORIGINS` / `SHORT_BASE_URL`.
  2. Matching `X-CSRF-Token` header obtained from `GET /api/v1/auth/csrf` or `GET /api/v1/auth/me` (or login/register responses).
- **Rate Limits:** Enforced atomically in Redis (`redis-ratelimit`) via Lua fixed-window script and backed by Nginx defense-in-depth limits (`limit_req_status 429`). Exceeded limits return `HTTP 429` with `Retry-After` (seconds).
  - `POST /api/v1/shorten`: `10 / 60s` (`fail_closed=True` -> `503` if rate-limit Redis down)
  - `GET /{short_code}`: `120 / 60s` (`fail_closed=False` -> fails open, Nginx `180r/m` active)
  - `POST /api/v1/auth/register`: `5 / 300s` (`fail_closed=True`)
  - `POST /api/v1/auth/login`: `10 / 60s` per IP + `5 / 60s` per normalized email (`fail_closed=True`)
  - `POST /api/v1/auth/change-password`: `5 / 300s` (`fail_closed=True`)
  - `GET/DELETE /api/v1/auth/sessions*`: `30 / 60s` (`fail_closed=True`)
  - `/api/v1/links*`: `60 / 60s` (`fail_closed=True`)
  - `/api/v1/analytics*`: `60 / 60s` (`fail_closed=True`)
- **Correlation:** Gateway overwrites forwarding headers cleanly and sets `X-Request-ID`.

---

## 2. Health & Readiness Endpoints

### `GET /health` & `GET /ready`
Returns backend, PostgreSQL, schema migration, cache Redis, rate-limit Redis, and analytics Redis status. Returns `200 OK` (`healthy` or `degraded` when only optional cache/analytics Redis fails) or `503 Service Unavailable` (`unhealthy` when PostgreSQL or `rate_limiter` fails). Never exposes DSNs or secrets.

### `GET /live`
Lightweight process liveness probe returning `200 OK` (`{"status":"alive"}`).

> **Note:** `/metrics` and `/internal/*` return `404 Not Found` on the Nginx public gateway and are accessible only on internal `shortener_network` (`backend:8000/metrics`, `analytics-worker:9101/metrics`).

---

## 3. URL Shortening & Redirection

### `POST /api/v1/shorten`
Creates an anonymous link (if unauthenticated) or an owned link (if authenticated with cookie + `X-CSRF-Token`).

**Request JSON:**
```json
{
  "url": "https://example.org/docs/guide?ref=api",
  "custom_alias": "my-guide-2026",
  "expires_in_minutes": 1440,
  "title": "Architecture Guide"
}
```
- `url` (required): Valid `http`/`https` URL, max `2048` chars, no embedded credentials (`user:pass@`), no control chars, and no localhost/loopback/private/link-local literal IP or self-referential shortener loops.
- `custom_alias` (optional): `3–32` chars (`^[0-9a-zA-Z][0-9a-zA-Z_-]{1,30}[0-9a-zA-Z]$`), case-sensitive, reserved namespaces rejected case-insensitively (`422`).
- `expires_in_minutes` (optional): Integer `1`..`525600` (1 year). Omit for permanent links.
- `title` (optional): Max `120` chars (intended for authenticated links).

**Response (`201 Created`):**
```json
{
  "short_code": "my-guide-2026",
  "short_url": "http://localhost:8081/my-guide-2026",
  "original_url": "https://example.org/docs/guide?ref=api",
  "title": "Architecture Guide",
  "created_at": "2026-12-10T18:00:00Z",
  "expires_at": "2026-12-11T18:00:00Z",
  "is_owned": false
}
```
Errors: `409 Conflict` (alias already exists or previously existed), `422 Unprocessable Content`, `429 Too Many Requests`, `503 Service Unavailable`.

**Examples:**
```bash
curl -sS -X POST http://127.0.0.1:8081/api/v1/shorten \
  -H "Content-Type: application/json" \
  -d '{"url":"https://example.org/demo","custom_alias":"demo-alias"}'
```
```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8081/api/v1/shorten `
  -ContentType "application/json" `
  -Body '{"url":"https://example.org/demo","custom_alias":"demo-alias"}'
```

### `GET /{short_code}`
Resolves random Base62 codes or valid custom aliases.
- **Success:** `302 Found` with `Location: <original_url>` and `X-Cache: HIT | MISS` (`MISS` always for owned links due to cache bypass). Triggers non-blocking analytics event capture (`BackgroundTasks`).
- **Missing / Invalid / Expired / Deactivated / Deleted:** `404 Not Found` (`{"detail":"Short link not found"}`). Malformed paths are rejected without querying Redis or PostgreSQL; valid-format misses use bounded 30s negative caching.

---

## 4. Authentication & Session Endpoints

All auth responses set `Cache-Control: no-store, no-cache, must-revalidate, private`.

| Method & Path | Auth / CSRF | Description | Success Status |
|---|---|---|---|
| `GET /api/v1/auth/csrf` | None | Issues/returns pre-login CSRF token (`a.*`) or active session CSRF token (`s.*`) | `200` |
| `GET /api/v1/auth/me` | Optional | Returns `{authenticated, user, csrf_token, auth_mode}` | `200` |
| `POST /api/v1/auth/register` | Pre/Session CSRF | Registers normalized email + Argon2id password (`12–128` chars), sets session cookie | `201` |
| `POST /api/v1/auth/login` | Pre/Session CSRF | Constant-work login + session rotation; generic `401` on invalid creds | `200` |
| `POST /api/v1/auth/logout` | Cookie + CSRF | Revokes current session in PG, clears cookie, issues fresh pre-CSRF | `200` |
| `POST /api/v1/auth/change-password` | Cookie + CSRF | Verifies current password, updates hash, revokes all prior sessions, rotates current | `200` |
| `GET /api/v1/auth/sessions` | Cookie | Lists active sessions (`id`, timestamps, sanitized `user_agent`, `is_current`) | `200` |
| `DELETE /api/v1/auth/sessions/{session_id}` | Cookie + CSRF | Revokes owned session UUID (`404` if missing or owned by another user) | `200` |

**PowerShell Auth Session Example:**
```powershell
$csrf = (Invoke-RestMethod -Uri http://127.0.0.1:8081/api/v1/auth/csrf -SessionVariable webSession).csrf_token
$reg = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8081/api/v1/auth/register `
  -WebSession $webSession -Headers @{ "X-CSRF-Token" = $csrf } -ContentType "application/json" `
  -Body '{"email":"demo_user@example.invalid","password":"CorrectHorseBatteryStaple2026!"}'
```

---

## 5. Personal Link Management (`/api/v1/links`)

All routes require an active session cookie (`401`); writes require `X-CSRF-Token` (`403`). Cross-account, anonymous, nonexistent, and deleted codes return uniform `404`.

- `GET /api/v1/links?page=1&page_size=10&search=&status=all&sort_by=created_at&sort_order=desc`
  - `page`: `1..1000`, `page_size`: `1..50`
  - `status`: `all | active | expired | deactivated`
  - `sort_by`: `created_at | updated_at`, `sort_order`: `asc | desc`
  - Returns `{items, total, page, page_size, total_pages, counts: {all, active, expired, deactivated}}`.
- `GET /api/v1/links/{short_code}` -> Single `OwnedLinkResponse`.
- `PATCH /api/v1/links/{short_code}` -> Updates `url`, `title`, `expires_in_minutes` or `clear_expiration`, and/or `is_active`; invalidates any Redis cache entry.
- `DELETE /api/v1/links/{short_code}` -> Soft-deletes owned link (`deleted_at = NOW()`), permanently reserving `short_code` (`409` on reuse).

---

## 6. Click Analytics & Exports (`/api/v1/analytics`)

- `GET /api/v1/analytics/overview?start_date=2026-11-11&end_date=2026-12-10&granularity=auto&include_bots=true`
- `GET /api/v1/analytics/links/{short_code}?start_date=...&end_date=...&granularity=auto&include_bots=true`
- `GET /api/v1/analytics/export?format=csv&short_code=&start_date=...&end_date=...&include_bots=true`

**Query & Metric Rules:**
- Max window span: `90` days; `hourly` granularity capped at `7` days.
- `estimated_unique_visitors` reports distinct daily UTC-rotated HMAC-SHA256 digests (`unique_visitors_method: "daily_rotated_hmac_upper_bound"`).
- Heavy analytics queries run on dedicated bounded `analytics_db_pool` guarded by `ANALYTICS_MAX_CONCURRENT_QUERIES` (`2` per worker) + `3000ms` PostgreSQL `statement_timeout`; excess bursts fail gracefully with `HTTP 503` and `Retry-After: 2`.
- CSV exports cap at `5,000` aggregated rows (`date_utc`, `short_code`, `referrer_host`, `device`, `browser`, `os`, `clicks`, `bot_clicks`, `estimated_unique_visitors`) and prefix `'` before formula-leading characters (`=`, `+`, `-`, `@`, `\t`, `\r`). Raw client IPs and visitor hashes are never returned.
