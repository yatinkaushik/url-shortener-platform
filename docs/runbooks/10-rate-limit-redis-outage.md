# Runbook 10: Rate-Limit Redis Fail-Closed Outage (`RedisRateLimitFailClosed`)

**Severity:** Critical | **SLOs Impacted:** SLO-3

## 1. Symptoms
- `url_shortener_rate_limit_decisions_total{outcome="fail_closed"} > 0`.
- `POST /api/v1/shorten`, `/api/v1/auth/*`, and authenticated link/analytics mutations return HTTP `503`.
- Public redirects remain available (fail-open, protected by Nginx `redirect_limit`).

## 2. Remediation
```powershell
docker compose ps redis-ratelimit
docker logs --tail 60 url-shortener-redis-ratelimit
docker compose restart redis-ratelimit
docker exec url-shortener-redis-ratelimit redis-cli ping
```
Verify `/api/v1/shorten` resumes returning `201` (or `429` if throttled) rather than `503`.
