# Service Level Objectives (SLOs) & Error Budget Policy

> **Status:** Provisional 30-day engineering SLO targets calibrated against Phase 8 and Phase 9 isolated hardware baselines (Windows host, 2 Uvicorn workers, single PostgreSQL 17 node, dedicated Redis services).

## 1. Core Service Level Indicators (SLIs) & Objectives

| SLO ID | User Journey | SLI Definition (Prometheus Recording / Query) | Target (30d) | Error Budget (30d) |
|---|---|---|---|---|
| **SLO-1** | Public Short-Link Redirection Availability | Proportion of `GET /{short_code}` responses that are non-5xx (`1 - url_shortener:redirect_5xx_ratio:rate5m`) | **99.9%** | 0.1% (~43.2 min equivalent outage at steady traffic) |
| **SLO-2** | Cached Redirection Latency | Proportion of valid redirect hits/misses completing under threshold: cache HIT `< 20 ms` (local baseline p95: `9.49 ms`), uncached/overall redirect `< 50 ms` (`url_shortener:redirect_p95_seconds:rate5m <= 0.05`) | **99.0% < 50 ms** (p95 target `< 20 ms`) | 1.0% slow responses |
| **SLO-3** | URL Shortening & Authenticated API Availability | Proportion of `/api/v1/*` requests returning non-5xx (`1 - url_shortener:api_5xx_ratio:rate5m`) | **99.5%** | 0.5% (~3.6 h equivalent outage) |
| **SLO-4** | Analytics Query Latency & Admission Stability | Proportion of analytics endpoints completing within PG query timeout (`3000 ms`) without admission/timeout failure; interactive p95 `< 750 ms` | **99.0% non-5xx, p95 < 750 ms** | 1.0% degraded/shed queries |
| **SLO-5** | Click Analytics Delivery Freshness | Time from valid redirect enqueue (`queued`) to PostgreSQL commit (`persisted`), tracked via stream lag & `url_shortener_analytics_stream_pending_oldest_age_seconds` | **95% persisted < 30 s** | 5% delayed batches; drops counted explicitly |

## 2. Explicit Inclusion & Exclusion Rules

- **Excluded from 5xx availability errors:**
  - Expected client errors (`400`, `401`, `403`, `404` unknown short codes, `409` custom-alias conflicts, `422` destination/input validation failures).
  - Intentional security rate-limiting rejections (`429 Too Many Requests` at Nginx or Redis Lua limiter).
  - Internal health/metrics scrapes (`route=~"/_internal/.*"`).
- **Counted against error budget:**
  - All `500` unexpected server errors and `503` service unavailable responses (PostgreSQL down, connection pool timeout, Redis rate-limit fail-closed outage, or analytics query timeout/admission rejection).

## 3. Error Budget Policy & Action Triggers

- **Budget Burn > 25% in 1h (Page/Immediate Investigation):** Freeze non-critical schema/feature changes, execute corresponding Critical runbook (`BackendDown`, `PostgresDown`, `RedirectHigh5xxRate`, `PostgresPoolExhaustionWaiting`, `RedisRateLimitFailClosed`).
- **Budget Burn 5%–25% (Warning):** Prioritize capacity tuning, slow-query diagnosis, or cache hit restoration before next release.
- **Monitoring Blind Spots (Documented Honestly):**
  - Metrics capture backend FastAPI and worker behavior cleanly; edge errors terminating in Nginx before reaching FastAPI (e.g., `413` oversized body, `429` gateway rate limit, `502` before upstream connect) appear in Nginx sanitized JSON logs (`nginx` stdout) rather than FastAPI `/metrics`, because Nginx exporter is intentionally omitted to stay within the host memory budget.
  - Because `urlshortener` uses FastAPI `BackgroundTasks` for post-redirect analytics enqueueing, sudden `SIGKILL` of a Uvicorn worker before background task drain drops in-flight tasks before `XADD` occurs (`url_shortener_analytics_ingest_pending_tasks`).
