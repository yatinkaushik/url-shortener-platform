# Runbook 03: API 5xx Spike (`ApiHigh5xxRate`)

**Severity:** Critical | **SLOs Impacted:** SLO-3

## 1. Symptoms
- Alert `ApiHigh5xxRate` (> 2% 5xx across `/api/*` endpoints).

## 2. Immediate Triage
```powershell
docker logs --since 10m url-shortener-backend | Select-String '"status":5'
docker exec url-shortener-backend python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8000/metrics').read().decode()[:2000])"
```
Check Grafana **E (Security & Reliability)** `url_shortener_http_exceptions_total` by `route` and `error_type`.

## 3. Remediation
- **If `RateLimitUnavailableError` (HTTP 503 on `/api/v1/shorten` or `/api/v1/auth/*`):** Follow [Runbook 10](10-rate-limit-redis-outage.md).
- **If `psycopg.Error` / `PoolTimeout`:** Follow [Runbook 05](05-postgres-down.md) or [Runbook 06](06-db-pool-exhaustion.md).
- **If unhandled `500`:** Inspect traceback metadata (`error_type`, `request_id`) in `url-shortener-backend` logs.
