# Runbook 08: Redis Instance Down (`RedisInstanceDown`)

**Severity:** Critical | **SLOs Impacted:** SLO-2, SLO-3, SLO-5

## 1. Symptoms
- `redis_up == 0` for any `redis_role` (`cache`, `ratelimit`, or `analytics`).

## 2. Immediate Impact by Role
- `cache` (`redis`): Fail-open to PostgreSQL ([Runbook 07](07-cache-redis-outage.md)).
- `ratelimit` (`redis-ratelimit`): Fail-closed `HTTP 503` on URL shortening & auth mutations; fail-open on redirects ([Runbook 10](10-rate-limit-redis-outage.md)).
- `analytics` (`redis-analytics`): Redirects stay HTTP 302; click events are dropped and counted in `url_shortener_analytics_ingest_events_total{outcome="dropped"}`.

## 3. Remediation
```powershell
docker compose ps redis redis-ratelimit redis-analytics
docker compose restart redis redis-ratelimit redis-analytics
```
Verify `redis-exporter` reports `redis_up == 1` across all 3 `redis_role` labels.
