# Runbook 07: URL Cache Redis Outage / Circuit Breaker Open (`CacheCircuitBreakerOpen`)

**Severity:** Warning | **SLOs Impacted:** SLO-2

## 1. Symptoms
- `max(url_shortener_cache_circuit_breaker_open) == 1`; `redis_up{redis_role="cache"} == 0`.
- Redirects continue succeeding (fail-open to PostgreSQL) with higher DB load (`X-Cache: MISS`).

## 2. Immediate Triage
```powershell
docker compose ps redis
docker logs --tail 60 url-shortener-redis
docker exec url-shortener-redis redis-cli ping
```

## 3. Remediation
```powershell
docker compose restart redis
```
The per-worker 2-second circuit breaker automatically enters half-open/closed recovery (`event="recovered"`) on the next successful lookup once `redis` responds.

## 4. Verification
- `url_shortener_cache_circuit_breaker_open == 0`.
- `url_shortener:redirect_cache_hit_ratio:rate5m` rebounds.
