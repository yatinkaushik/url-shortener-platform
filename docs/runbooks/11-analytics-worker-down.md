# Runbook 11: Analytics Worker Down (`AnalyticsWorkerDown`)

**Severity:** Critical | **SLOs Impacted:** SLO-5

## 1. Symptoms
- `up{job="analytics-worker"} == 0` or `url_shortener_analytics_worker_up == 0`.
- Worker container shows `unhealthy` or exited.

## 2. Immediate Triage
```powershell
docker compose ps analytics-worker
docker logs --tail 100 url-shortener-worker
```

## 3. Remediation
1. Confirm `redis-analytics` and `postgres` are healthy.
2. Restart worker cleanly (`SIGINT`/`SIGTERM` preserves un-acked PEL entries for automatic `XAUTOCLAIM` recovery):
   ```powershell
   docker compose restart analytics-worker
   ```
3. Verify `/tmp/analytics_worker.heartbeat` updates and `url_shortener_analytics_stream_consumer_lag` drains.
