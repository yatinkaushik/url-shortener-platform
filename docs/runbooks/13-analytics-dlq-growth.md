# Runbook 13: Analytics Dead-Letter Queue Growth (`AnalyticsDlqMessagesPresent`)

**Severity:** Warning | **SLOs Impacted:** SLO-5

## 1. Symptoms
- `url_shortener_analytics_dlq_length > 0` or `result=~"malformed|integrity_dlq|max_retries_dlq"` increasing.

## 2. Immediate Triage
Inspect DLQ entries (sanitized metadata only — no IPs or raw UAs):
```powershell
docker exec url-shortener-redis-analytics redis-cli xrange click_events:dlq - + COUNT 10
```

## 3. Common Causes
- **`malformed:*`:** Schema mismatch between ingest producer and worker parser.
- **`integrity:*`:** Referenced `url_id` no longer violates FK only if deleted hard outside soft-delete lifecycle, or corrupt field.
- **`max_retries:*`:** Prolonged PostgreSQL write outage exceeding `ANALYTICS_MAX_RETRIES`.

After resolving root cause, monitor DLQ growth returns to `0`.
