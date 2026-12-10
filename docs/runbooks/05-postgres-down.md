# Runbook 05: PostgreSQL Down (`PostgresDown`)

**Severity:** Critical | **SLOs Impacted:** SLO-1, SLO-3, SLO-4, SLO-5

## 1. Symptoms
- `pg_up == 0` for >= 1m; `/health` reports `database: unhealthy`; `/ready` returns HTTP `503`.
- Cached anonymous redirects still serve from Redis (`X-Cache: HIT`); uncached lookups, auth, and link creation fail with `503`.

## 2. Immediate Triage
```powershell
docker compose ps postgres postgres-exporter
docker logs --tail 100 url-shortener-postgres
```
**NEVER run `docker compose down -v` or `docker volume prune`!** Persistent volume `postgres_data` holds all URLs, users, and click history.

## 3. Remediation
```powershell
docker compose start postgres
docker compose restart backend analytics-worker postgres-exporter
```
If `postgres` starts but `postgres-exporter` fails authentication, re-run migrator idempotently:
```powershell
docker compose up -d migrator
```

## 4. Verification
- Verify `pg_up == 1` and record count intact (`psql ... SELECT COUNT(*) FROM urls;`).
