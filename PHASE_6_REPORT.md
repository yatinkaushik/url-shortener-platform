# Phase 6 Report — Click Analytics, Event Processing, and Reporting Dashboard

## 1. Executive Summary

Phase 6 introduces privacy-conscious click telemetry, asynchronous Redis Streams event processing via a dedicated least-privilege worker, owner-scoped analytics APIs with formula-safe CSV/JSON exports, and a responsive, CSP-compliant React reporting dashboard while preserving all eight historical database records (`id` `1..8`, `owner_id=NULL`) and maintaining primary service availability on `http://localhost:8081`.

## 2. Implemented Architecture & Data Flow

```text
GET /{short_code} ──► FastAPI Redirect (resolve URL + url_id)
                           │
                           ├─► 302 Found immediately (short 0.35s ingest timeout, fails open)
                           │
                           └─► Non-blocking XADD analytics:clicks (redis-analytics, MAXLEN ~50000)
                                    │
                                    ▼
                        analytics-worker (shortener_worker role)
                          - XREADGROUP + XAUTOCLAIM pending recovery
                          - Batch PostgreSQL INSERT ... ON CONFLICT (event_id) DO NOTHING
                          - Poison-row isolation -> analytics:clicks:dlq
                          - Periodic retention pruning (>90 days)
                                    │
                                    ▼
                        PostgreSQL click_events (MIGRATION 0005)
                                    │
                                    ▼
                        GET /api/v1/analytics/{overview,links/{short_code},export}
                          (authenticated owner_id scope, 3000ms query timeout, no-store)
                                    │
                                    ▼
                        React Analytics UI (/analytics & /analytics/:shortCode)
                          (geometric SVG trend chart & native <progress> bars, zero inline CSS)
```

### Key Implemented Components

- **Migration `0005` ([`backend/migrations/0005_click_analytics_events.sql`](backend/migrations/0005_click_analytics_events.sql)) & Migration Runner ([`backend/app/db/migrate.py`](backend/app/db/migrate.py)):**
  - Creates `click_events` (`id`, unique `event_id` UUID, `url_id` FK with `ON DELETE RESTRICT`, `occurred_at`, `received_at`, `visitor_hash` `CHAR(64)`, `referrer_host`, `browser`, `os`, `device`, `is_bot`) plus indexes `idx_click_events_url_occurred` and `idx_click_events_occurred_at`.
  - Grants `shortener_app` read-only `SELECT` on `click_events` (`INSERT`, `UPDATE`, `DELETE` revoked).
  - Provisions `shortener_worker` with `SELECT, INSERT, DELETE` on `click_events` and `USAGE, SELECT` on `click_events_id_seq` only (zero permissions on `users`, `user_sessions`, `urls`, or `schema_migrations`).
- **Privacy Sanitization & Parsing ([`backend/app/core/analytics_parser.py`](backend/app/core/analytics_parser.py)):**
  - **Daily UTC-Rotated Visitor Pseudonymization (`compute_visitor_hash`):** HMAC-SHA256 over `v1:{YYYY-MM-DD}:{ip}` keyed by `ANALYTICS_HMAC_SECRET` (validated distinct from `CSRF_SECRET_KEY` and minimum 32 chars in `production` in [`backend/app/core/config.py`](backend/app/core/config.py)). Raw IP addresses are never stored.
  - **Referrer Normalization (`normalize_referrer_host`):** Discards schemes, userinfo, ports, paths, query strings, fragments, IP literals, self-referrals (`localhost` / configured short base host), and invalid control chars; converts internationalized domains cleanly to ASCII punycode and falls back to `"Direct / Unknown"`.
  - **Coarse UA Classification (`classify_user_agent`):** Uses pinned `ua-parser==1.0.2` on truncated headers (`512` chars max) and maps results onto fixed allowlisted categories (`Browser`, `OS`, `Device`, `is_bot`).
- **Redirect Capture & Cache Backfill ([`backend/app/services/shortener.py`](backend/app/services/shortener.py), [`backend/app/services/cache.py`](backend/app/services/cache.py), [`backend/app/services/analytics_ingest.py`](backend/app/services/analytics_ingest.py)):**
  - `resolve_short_url_with_meta` enriches positive cache payloads with `"id"` (`url_id`) and backfills legacy string-only cached entries once on read so existing cached anonymous links record telemetry without cache wipes.
  - Only HTTP `GET /{short_code}` responses resolving to HTTP `302` emit events; `HEAD` (`405`), `404` misses, expired links, deactivated links, deleted links, and malformed codes emit zero events.
  - Redis stream outages or slow writes hit the `0.35s` ingest socket timeout cleanly without impacting redirect `302` responses while surfacing `services.analytics: "degraded"` on `/health` (still HTTP `200`).
- **Worker & Retention ([`backend/app/workers/analytics_worker.py`](backend/app/workers/analytics_worker.py), [`backend/app/db/analytics_repository.py`](backend/app/db/analytics_repository.py)):**
  - Runs as non-root `10001:10001` in a read-only filesystem (`tmpfs: [/tmp]` for `/tmp/analytics_worker.heartbeat`).
  - Handles batch insertion (`ANALYTICS_BATCH_SIZE=100`), duplicate idempotency (`ON CONFLICT (event_id) DO NOTHING`), consumer-group recovery (`XAUTOCLAIM`), per-row `IntegrityError` poison-pill isolation into `analytics:clicks:dlq` (`MAXLEN ~1000`), bounded transient retries (`ANALYTICS_MAX_RETRIES=5`), and periodic retention cleanup (`ANALYTICS_RETENTION_DAYS=90`, `--prune-only` CLI).
- **Analytics API & Formula-Safe Exports ([`backend/app/api/v1/analytics.py`](backend/app/api/v1/analytics.py), [`backend/app/services/analytics_query.py`](backend/app/services/analytics_query.py)):**
  - Authenticated (`401`), CSRF/origin-safe read APIs (`GET /api/v1/analytics/overview`, `GET /api/v1/analytics/links/{short_code}`, `GET /api/v1/analytics/export?format=csv|json`), rate-limited (`60 / 60s`), `Cache-Control: no-store`, bounded `90`-day range cap, `SET LOCAL statement_timeout = '3000ms'`.
  - Cross-account, anonymous, and nonexistent link lookups return HTTP `404` identically (`200` with zero clicks for empty owned links). Deactivated and expired links remain inspectable by their owner; soft-deleted links count in historical account overviews (`deleted_links_included: true`) while direct link lookups return `404`.
  - Exports cap at `5,000` aggregated rows and prefix `' ` before leading formula characters (`=`, `+`, `-`, `@`, `\t`, `\r`).
- **Frontend Reporting UI ([`frontend/src/components/AnalyticsView.jsx`](frontend/src/components/AnalyticsView.jsx), [`frontend/src/App.css`](frontend/src/App.css)):**
  - Account overview (`/analytics`) and per-link drilldown (`/analytics/:shortCode`), date presets (`24h`, `7d`, `30d`, `90d`, `Custom`), bot filter toggle, KPI cards, daily/hourly SVG bar trend chart, horizontal `<progress>` breakdown lists (Referrers, Browsers, Devices, Operating Systems), Top Links table, CSV/JSON download buttons, and mobile responsiveness (`375px` viewport).
  - Zero inline `style={{}}` attributes (`style-src 'self'` CSP remains untouched and enforced). Reserved `"analytics"` alias across backend validator, frontend validator, and Nginx gateway route rules.

## 3. Pre-Phase-6 Backup & Migration Rehearsal Verification

- **Pre-Phase-6 Backup:** `urlshortener_pre_phase6_backup_20261207.sql` (`14,960` bytes, UTF-8 clean without BOM, stored outside the repository under the scratch artifacts directory).
- **Restored-Copy Migration Rehearsal:** Restored the pre-Phase-6 dump into an isolated PostgreSQL database (`restore_copy_p6`), ran `python -m app.db.migrate up`, and verified:
  - Migration `0005_click_analytics_events` applied in `13ms` (`0001..0005` recorded cleanly).
  - All `8` original rows in `urls` remained intact with `owner_id IS NULL`.
  - `test_worker` held `INSERT` on `click_events` (`true`) and zero access on `urls` (`false`), while `test_app` held `SELECT` on `click_events` (`true`) and zero `INSERT` permission (`false`).

## 4. Isolated Verification & Security Audits

| Check / Suite | Scope & Conditions | Verified Result |
| :--- | :--- | :--- |
| **Frontend Vitest (`npm test`)** | Mocked API module (`App.test.jsx`, `AuthDashboard.test.jsx`, `Analytics.test.jsx`) | **15 / 15 passed** across 3 files (`oxlint`: `0` warnings / `0` errors; `vite build`: `310.63 kB` bundle) |
| **Backend Pytest (`pytest -v --cov=app`)** | Isolated `url-shortener-test` Postgres (`test_db`), Redis (`redis`, `redis-ratelimit`, `redis-analytics`), and worker logic | **144 / 144 passed**, **88%** overall `app/` coverage (`100%` `analytics.py`/`analytics` schemas/`redirect.py`, `96%` `analytics_repository.py`, `94%` `analytics_ingest.py`, `92%` `analytics_query.py`, `98%` `config.py`, `95%` `health.py`) |
| **Isolated API & Security Verification ([`tests/verify_isolated_api.py`](tests/verify_isolated_api.py))** | Real gateway `http://localhost:18080` across Nginx -> FastAPI -> Postgres -> Redis -> Worker | **All checks passed (`exit 0`)** including reserved `analytics` route/alias, redirect metadata capture, referrer query-token sanitization, `HEAD`/`404` exclusion, bot filtering, cross-account & anonymous `404` denials, CSV/JSON exports (`Cache-Control: no-store`), forged header rate-limit rejection (`10x 201`, `11th 429`) |
| **Playwright E2E Verification ([`tests/verify_browser.py`](tests/verify_browser.py))** | Real Chromium (`1280x800` & `375x812`) against `:18080` and read-only primary `:8081` | **PASS** — SVG trend chart render, `[style] == 0` under CSP, date & bot filters, CSV/JSON file downloads, mobile `sw <= vw` (`375px`), temporary `redis-analytics` stop preserving HTTP `302` while reporting `analytics: "degraded"` on `/health`, worker recovery, cross-account `/analytics/{code}` denial, password revocation, logout |
| **Python Supply-Chain Audit (`pip-audit`)** | Inside `url-shortener-test-backend-1` (`requirements.txt` with `ua-parser==1.0.2` & `requirements-dev.txt`) | **No known vulnerabilities found** in both requirement files |
| **Frontend Supply-Chain Audit (`npm audit --json`)** | `frontend/` (`210` total dependencies: `36` prod, `175` dev) | **`0` vulnerabilities** (`info/low/moderate/high/critical: 0`) |

## 5. Performance & Scale Benchmarks (`tests/benchmark_phase6.py` on Isolated `:18080`)

### 5.1 Redirect Latency (`ANALYTICS_ENABLED=true` vs `false`, `n=50` per run under `nginx burst=60`, `0` errors)

| Scenario | Concurrency | p50 (ms) | p95 (ms) | Mean (ms) |
| :--- | :---: | :---: | :---: | :---: |
| Cached anonymous link (`ANALYTICS_ENABLED=true`) | 1 | `16.84` | `24.93` | `15.04` |
| Cached anonymous link (`ANALYTICS_ENABLED=false`) | 1 | `14.86` | `29.61` | `15.27` |
| Cached anonymous link (`ANALYTICS_ENABLED=true`) | 4 | `36.57` | `58.62` | `38.48` |
| Cached anonymous link (`ANALYTICS_ENABLED=false`) | 4 | `45.75` | `65.81` | `44.76` |
| Owned uncached link (`ANALYTICS_ENABLED=true`) | 1 | `16.96` | `31.40` | `17.15` |

Adding asynchronous `XADD` analytics ingestion adds ~`2 ms` at the `c=1` median while keeping `p95` well below `32 ms` through the full Nginx + FastAPI + Redis gateway.

### 5.2 PostgreSQL Query Plans (`10,000` and `100,000` Synthetic `click_events` as `test_app`, `statement_timeout = 3000ms`)

| Query | 10,000 Events Exec Time | 100,000 Events Exec Time | Plan Notes |
| :--- | :---: | :---: | :--- |
| Overview KPI Aggregation | `14.475 ms` | `213.591 ms` | `Index Scan using idx_click_events_url_occurred on click_events ce` |
| Link Daily Timeseries (30d) | `23.962 ms` | `209.612 ms` | Single-link synthetic seed covered 100% of table rows (planner selected sequential scan vs index at 100% selectivity); well under `3000ms` limit |
| Bounded CSV/JSON Export (`LIMIT 5000`) | `7.091 ms` | `48.448 ms` | `Index Scan using idx_click_events_url_occurred on click_events ce` |
| Live HTTP `GET /api/v1/analytics/overview` (all 7 queries combined across 100k rows) | — | `1507.34 ms` | Full HTTP round-trip across Nginx + FastAPI + all breakdown/top-links aggregations (`200 OK`) |

### 5.3 Analytics Worker Throughput

- Queued `500` synthetic click events into `analytics:clicks` on isolated `redis-analytics` and measured end-to-end PostgreSQL drain: **1.117 seconds** (**447.6 events/sec**).

## 6. Primary Production Verification (`http://localhost:8081`)

- **Containers Healthy:** All `8` runtime containers (`url-shortener-backend`, `url-shortener-frontend`, `url-shortener-gateway`, `url-shortener-worker`, `url-shortener-postgres`, `url-shortener-redis`, `url-shortener-redis-ratelimit`, `url-shortener-redis-analytics`) verified `Up (healthy)`, with `url-shortener-migrator` `Exited (0)` and gateway bound strictly to `127.0.0.1:8081->8080/tcp`.
- **Nginx & Health:** `nginx -t` passed; `GET http://127.0.0.1:8081/health` returned HTTP `200` with `services.analytics == "healthy"` alongside `api`, `database`, `migrations`, `redis`, and `rate_limiter`.
- **Migrations & Privileges:** `docker compose run --rm --no-deps migrator python -m app.db.migrate status` confirmed `applied: ['0001', '0002', '0003', '0004', '0005']`, `pending: []`, `checksum_mismatches: []`, `is_up_to_date: true`. Verified `urladmin` credentials absent from both `url-shortener-backend` and `url-shortener-worker`, and verified PostgreSQL permissions (`shortener_worker` has `INSERT` on `click_events` and zero `SELECT` on `urls`/`users`; `shortener_app` has `SELECT` on `click_events` and zero `INSERT`).
- **Original Data Preservation:** Live `urls` contains exact original rows `1..8` with `owner_id IS NULL`; `click_events` row count on primary is `0`.
- **Restart Recovery & Read-Only UI:** Controlled restart of `backend`, `analytics-worker`, and `nginx` recovered all services to `healthy` cleanly; read-only Playwright checks passed against `http://localhost:8081` (`375px` mobile check, `/login`, `/register`, `/analytics` SPA routing).

## 7. Known Limitations & Deferred Work

- **Daily-Partitioned Unique Visitor Upper Bound:** `visitor_hash` rotates daily in UTC (`v1:{YYYY-MM-DD}:{ip}`); returning visitors across multiple UTC days contribute at most one distinct hash per day, intentionally trading multi-day uniqueness precision for privacy (non-trackability).
- **Overview Latency on Large Single-Owner Volume:** At `100,000` clicks concentrated on one owner in 30 days, executing 7 un-cached real-time breakdown/timeseries SQL queries took `1.51s`. Adding pre-aggregated daily rollups cleanly extends scalability for multi-million click accounts later without API contract changes.
- **Unauthenticated Internal Redis & No Automated URL Expiration Purge:** Redis instances stay internal on `shortener_network` without host exposure; external multi-host deployment should add `--requirepass` + TLS. Scheduled purging of expired `urls` rows and geo/ASN enrichment remain out of scope for Phase 6.
