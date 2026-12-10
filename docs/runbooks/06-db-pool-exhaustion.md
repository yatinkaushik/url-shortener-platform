# Runbook 06: Database Pool Exhaustion (`PostgresPoolExhaustionWaiting`)

**Severity:** Critical / Warning | **SLOs Impacted:** SLO-1, SLO-2, SLO-3

## 1. Symptoms
- `url_shortener_db_pool_connections{state="waiting"} > 0` or `url_shortener_db_pool_timeouts_total` rising.
- `PostgresHighActiveConnections`: active connections > 80% of `max_connections`.

## 2. Immediate Triage
Check Grafana **C (Database & Caching)** (`DB Pool Connections` + `Query Latency p95`).
```powershell
docker exec url-shortener-postgres psql -U urladmin -d urlshortener -c "SELECT usename, state, COUNT(*) FROM pg_stat_activity WHERE datname='urlshortener' GROUP BY 1,2;"
```

## 3. Remediation
- Identify whether waiting happens on `primary` (redirects/auth) or `analytics` (reports).
- If caused by a stuck/idle-in-transaction session or rogue query, terminate the offending query PID after confirming it is not `migrator`.
- Ensure `(UVICORN_WORKERS * (DB_POOL_MAX_SIZE + ANALYTICS_DB_POOL_MAX_SIZE)) + worker + exporter < max_connections` (`2 * (12 + 4) + 5 = 37 < 100`).
