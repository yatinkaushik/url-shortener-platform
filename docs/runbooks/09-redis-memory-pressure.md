# Runbook 09: Redis Memory Pressure (`RedisHighMemoryUsage`)

**Severity:** Warning | **SLOs Impacted:** SLO-2, SLO-5

## 1. Symptoms
- `redis_memory_used_bytes / redis_memory_max_bytes > 0.85` for >= 3m.

## 2. Immediate Triage
```powershell
docker exec url-shortener-redis redis-cli info memory
docker exec url-shortener-redis-analytics redis-cli xlen click_events
docker exec url-shortener-redis-analytics redis-cli xlen click_events:dlq
```

## 3. Remediation
- **If `redis_role="cache"`:** Expected `allkeys-lru` evictions absorb growth cleanly; watch for excessive negative-cache churn.
- **If `redis_role="analytics"` (`noeviction`):** Stream consumption may be stalled — follow [Runbook 11](11-analytics-worker-down.md) or [Runbook 12](12-analytics-backlog-lag.md).
- **If `redis_role="ratelimit"` (`noeviction`):** Rate-limit keys should expire cleanly; confirm no Lua TTL leakage.
