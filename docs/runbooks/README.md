# URL Shortener Operational Runbooks

Index of incident response runbooks aligned with `infrastructure/monitoring/prometheus/alerts.yml`.
All commands target the Windows PowerShell project root (`d:\VS code\url-shortener`) and **never delete persistent volumes or run destructive resets**.

| # | Runbook | Triggered By |
|---|---|---|
| 01 | [Backend Down](01-backend-down.md) | `BackendDown` |
| 02 | [Redirect 5xx & High Latency](02-redirect-5xx-and-latency.md) | `RedirectHigh5xxRate`, `RedirectLatencyHigh` |
| 03 | [API 5xx Spike](03-api-5xx-spike.md) | `ApiHigh5xxRate` |
| 04 | [Analytics Query Slowdown & Shedding](04-analytics-query-slowdown.md) | `AnalyticsLatencyHigh`, `AnalyticsAdmissionShedding` |
| 05 | [PostgreSQL Down](05-postgres-down.md) | `PostgresDown` |
| 06 | [Database Pool Exhaustion](06-db-pool-exhaustion.md) | `PostgresPoolExhaustionWaiting`, `PostgresHighActiveConnections` |
| 07 | [URL Cache Redis Outage / Circuit Breaker Open](07-cache-redis-outage.md) | `CacheCircuitBreakerOpen` |
| 08 | [Redis Instance Down](08-redis-instance-down.md) | `RedisInstanceDown` |
| 09 | [Redis Memory Pressure](09-redis-memory-pressure.md) | `RedisHighMemoryUsage` |
| 10 | [Rate-Limit Redis Fail-Closed Outage](10-rate-limit-redis-outage.md) | `RedisRateLimitFailClosed` |
| 11 | [Analytics Worker Down](11-analytics-worker-down.md) | `AnalyticsWorkerDown` |
| 12 | [Analytics Stream Backlog & Lag](12-analytics-backlog-lag.md) | `AnalyticsStreamBacklogGrowing` |
| 13 | [Analytics Dead-Letter Queue Growth](13-analytics-dlq-growth.md) | `AnalyticsDlqMessagesPresent` |
| 14 | [Security & Rate-Limit Abuse Spike](14-security-abuse-spike.md) | `SecurityAbuseSpike` |
| 15 | [Gateway Stale DNS / 502 Errors](15-gateway-502-recovery.md) | Nginx `502`/`504` gateway logs |
| 16 | [Monitoring Stack Recovery](16-monitoring-stack-recovery.md) | Prometheus / Grafana / Exporter outage |
