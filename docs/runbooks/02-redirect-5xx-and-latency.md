# Runbook 02: Redirect 5xx & High Latency (`RedirectHigh5xxRate`, `RedirectLatencyHigh`)

**Severity:** Critical (5xx) / Warning (Latency) | **SLOs Impacted:** SLO-1, SLO-2

## 1. Symptoms
- `RedirectHigh5xxRate`: `/{short_code}` 5xx ratio > 1% for 2m.
- `RedirectLatencyHigh`: `/{short_code}` p95 > 50 ms for 5m.

## 2. Immediate Triage
1. Check Grafana Dashboards **A (Overview)** and **C (Database & Caching)**.
2. Inspect structured logs filtered for errors:
   ```powershell
   docker logs --since 10m url-shortener-backend | Select-String '"route":"/\{short_code\}"' | Select-String '"status":5'
   ```
3. Check cache hit ratio and circuit breaker state (`url_shortener_cache_circuit_breaker_open`).

## 3. Remediation
- **If `redis` cache is down / circuit breaker OPEN:** Follow [Runbook 07](07-cache-redis-outage.md); redirects fall back to PostgreSQL `primary` pool.
- **If DB pool saturation is causing `PoolTimeout` (HTTP 503):** Follow [Runbook 06](06-db-pool-exhaustion.md).
- **If heavy analytics queries compete with DB I/O:** Lower `ANALYTICS_MAX_CONCURRENT_QUERIES` or inspect `pg_stat_activity`.

## 4. Verification
- `url_shortener:redirect_5xx_ratio:rate5m < 0.001` and `p95 < 0.02s`.
