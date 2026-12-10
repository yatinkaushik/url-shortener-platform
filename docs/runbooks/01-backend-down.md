# Runbook 01: Backend Down (`BackendDown`)

**Severity:** Critical | **SLOs Impacted:** SLO-1, SLO-2, SLO-3

## 1. Symptoms
- Alert `BackendDown` (`up{job="backend"} == 0` for >= 1m).
- Gateway returns `502 Bad Gateway` / `503 Service Unavailable`.

## 2. Immediate Triage
```powershell
docker compose ps backend migrator
docker logs --tail 100 url-shortener-backend
Invoke-RestMethod http://127.0.0.1:8081/health
```

## 3. Common Causes & Remediation
1. **Unfinished or failed migration:** Check `docker logs url-shortener-migrator`. Fix schema/env issue and re-run `docker compose up -d migrator`.
2. **Database or Redis unreachable on startup:** Verify `postgres`, `redis`, `redis-ratelimit`, and `redis-analytics` health via `docker compose ps`.
3. **OOM kill / Uvicorn worker crash:** Inspect `docker inspect url-shortener-backend --format "{{.State.OOMKilled}} {{.State.ExitCode}}"`.
4. **Controlled restart:**
   ```powershell
   docker compose restart backend
   ```

## 4. Verification & Recovery Check
- `docker compose ps backend` reports `(healthy)`.
- `Invoke-RestMethod http://127.0.0.1:8081/health` returns `status = healthy`.
- Prometheus `up{job="backend"}` returns `1` and `BackendDown` resolves.
