# Runbook 14: Security & Rate-Limit Abuse Spike (`SecurityAbuseSpike`)

**Severity:** Warning | **SLOs Impacted:** Security / Availability

## 1. Symptoms
- High `url_shortener_rate_limit_decisions_total{outcome="rejected"}` or `url_shortener_security_rejections_total{category=~"csrf|invalid_short_code|alias_conflict"}`.

## 2. Triage
Inspect Grafana **E (Security & Reliability)** and sanitized structured logs (`client` is hashed; raw IP is never logged in backend/Nginx stdout):
```powershell
docker logs --since 15m url-shortener-backend | Select-String "Rate limit exceeded|csrf|Cross-origin"
```

## 3. Actions
- Confirm legitimate users are not hitting overly strict rate limits (`RATE_LIMIT_*` env thresholds).
- Verify Nginx gateway throttling (`429`) and fast 4-byte regex rejections protect PostgreSQL from brute-force short-code scanning.
- If brute-force credential stuffing against `auth_login_acct` rises, review per-IP & per-account limits.
