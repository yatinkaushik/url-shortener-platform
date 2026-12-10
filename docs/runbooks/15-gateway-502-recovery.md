# Runbook 15: Gateway Stale DNS / 502 Errors

**Severity:** Critical | **SLOs Impacted:** SLO-1, SLO-2, SLO-3

## 1. Symptoms
- Nginx returns `502 Bad Gateway` or `504 Gateway Time-out` after recreating `backend` or `frontend`.

## 2. Immediate Triage
```powershell
docker compose ps nginx backend frontend
docker logs --tail 80 url-shortener-gateway
docker exec url-shortener-gateway nginx -t
```

## 3. Remediation
- `nginx.conf` uses Docker DNS `resolver 127.0.0.11 valid=5s ipv6=off;` + `resolve` inside upstream zones. Wait 5s or reload/restart gateway if a container IP changed abruptly:
  ```powershell
  docker compose restart nginx
  ```
- Confirm `/metrics` and `/internal/` continue returning `404` on the gateway (`http://127.0.0.1:8081/metrics`).
