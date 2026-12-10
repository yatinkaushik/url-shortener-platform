# Runbook 04: Analytics Query Slowdown & Shedding

**Severity:** Warning | **SLOs Impacted:** SLO-4

## 1. Symptoms
- `AnalyticsLatencyHigh`: p95 > 750 ms on `/api/v1/analytics/*`.
- `AnalyticsAdmissionShedding`: `url_shortener_analytics_admission_total{outcome="busy_rejected"}` > 0.1/s (`HTTP 503` with `Retry-After: 2`).

## 2. Triage
1. Confirm `primary` redirect SLOs (`SLO-1`, `SLO-2`) remain unaffected (thanks to isolated `analytics_db_pool` + admission semaphore).
2. Inspect active analytics queries:
   ```powershell
   docker exec url-shortener-postgres psql -U urladmin -d urlshortener -c "SELECT pid, state, wait_event, now()-query_start AS dur FROM pg_stat_activity WHERE usename='shortener_app' AND state <> 'idle';"
   ```

## 3. Remediation
- Shedding (`HTTP 503`) protects PostgreSQL from statement-timeout thrashing when concurrent requests exceed `ANALYTICS_MAX_CONCURRENT_QUERIES` (default `2`).
- Verify `click_events` retention pruning (`analytics-worker`) is keeping table size bounded (`ANALYTICS_RETENTION_DAYS`).
- Only tune `ANALYTICS_MAX_CONCURRENT_QUERIES` or `ANALYTICS_DB_POOL_MAX_SIZE` upward if PostgreSQL CPU/RAM headroom is confirmed.
