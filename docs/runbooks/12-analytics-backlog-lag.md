# Runbook 12: Analytics Stream Backlog & Lag (`AnalyticsStreamBacklogGrowing`)

**Severity:** Warning | **SLOs Impacted:** SLO-5

## 1. Symptoms
- `url_shortener_analytics_stream_consumer_lag > 2000` or `url_shortener_analytics_stream_pending_oldest_age_seconds > 60`.

## 2. Triage
1. Check Grafana **D (Analytics Pipeline)** (`Worker Processed Events Rate`, `DB Batch p95`).
2. Check if PostgreSQL is slow or rejecting writes:
   ```powershell
   docker logs --since 10m url-shortener-worker
   ```

## 3. Remediation
- Worker automatically burst-drains up to 10 consecutive batches (`ANALYTICS_BATCH_SIZE=500`) per loop when backlog accumulates.
- If PostgreSQL insert latency is high, inspect locks on `click_events`.
- If stream backlog approaches `ANALYTICS_STREAM_MAXLEN` (`100,000`), oldest events will be trimmed (`~` approximate MAXLEN).
