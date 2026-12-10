# Runbook 16: Monitoring Stack Recovery

**Severity:** Warning (App stays operational) | **SLOs Impacted:** Observability only

## 1. Policy & Blast Radius
The core URL shortener (`nginx`, `backend`, `frontend`, `analytics-worker`, `postgres`, 3 `redis` instances) has **zero runtime dependency** on Prometheus, Grafana, or exporters.

## 2. Immediate Triage
```powershell
docker compose --profile monitoring ps
docker logs --tail 60 url-shortener-prometheus
docker logs --tail 60 url-shortener-grafana
```

## 3. Safe Remediation
1. Validate Prometheus config before reloading:
   ```powershell
   docker run --rm -v "${PWD}/infrastructure/monitoring/prometheus:/etc/prometheus:ro" prom/prometheus:v3.2.1 check config /etc/prometheus/prometheus.yml
   ```
2. Restart only monitoring containers cleanly (never delete `postgres_data`):
   ```powershell
   docker compose --profile monitoring up -d prometheus grafana postgres-exporter redis-exporter
   ```
3. To operate without monitoring on resource-constrained hosts:
   ```powershell
   docker compose --profile monitoring stop prometheus grafana postgres-exporter redis-exporter
   ```
