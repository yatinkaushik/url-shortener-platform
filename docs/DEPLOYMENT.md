# Deployment, Operations & Developer Workflow Guide

## 1. Local Quick Start & Safe Operations

### Prerequisites
- Docker Engine / Docker Desktop with Compose v2 (`docker compose`)
- Python 3.11+ (optional locally for helper scripts & Playwright verification; containers use Python 3.14)
- Node.js 20+ (optional locally for frontend tests/lint outside Docker)

### Bootstrap Secrets (Cross-Platform)
Generate a fresh `.env` with cryptographically random passwords and distinct `CSRF_SECRET_KEY` / `ANALYTICS_HMAC_SECRET` (>= 48 alphanumeric characters, URL-safe for DSNs):

```powershell
# Windows PowerShell
python scripts/init_env.py
python scripts/init_env.py --validate-only
```

```bash
# Linux / macOS
python3 scripts/init_env.py
python3 scripts/init_env.py --validate-only
```

> `scripts/init_env.py` refuses to overwrite an existing `.env` file unless `--force` is passed explicitly, and never prints secret values.

### Start, Stop & Monitoring Profiles

| Action | Windows PowerShell / Linux / macOS | Notes |
|---|---|---|
| Build & start core stack (`8` runtime services) | `docker compose up -d --build --wait` | Runs `migrator` before `backend` & `analytics-worker`; binds `127.0.0.1:8081` |
| Enable optional observability stack (`12` runtime services) | `docker compose --profile monitoring up -d --wait` | Starts Prometheus (`127.0.0.1:9090`), Grafana (`127.0.0.1:3000`), and exporters |
| Disable monitoring while keeping app running | `docker compose --profile monitoring stop prometheus grafana postgres-exporter redis-exporter` | App continues serving with zero dependency on monitoring |
| Inspect running status | `docker compose --profile monitoring ps` | Shows container health and loopback port bindings |
| Safe stop (preserves all DB & Redis volumes) | `docker compose stop` | **NEVER run `docker compose down -v` on the primary stack** |

---

## 2. Testing, Audits & Benchmarks

> All mutating integration tests strictly refuse to target the primary database (`urlshortener`) or primary gateway port (`:8081`).

```powershell
# 1. Start isolated test + monitoring stack (:18080 / :19090 / :13000)
docker compose -p url-shortener-test -f tests/docker-compose.test.yml -f tests/docker-compose.monitoring.test.yml up -d --build --wait

# 2. Backend pytest + coverage
docker exec url-shortener-test-backend-1 pytest -v --cov=app --cov-report=term-missing --cov-fail-under=90

# 3. Backend dependency audit
docker exec url-shortener-test-backend-1 pip-audit -r /app/requirements.txt

# 4. Isolated API, security headers, Playwright E2E, & observability failure injection
python tests/verify_isolated_api.py
$env:SKIP_PRIMARY_READONLY='1'; python tests/verify_browser.py; Remove-Item Env:SKIP_PRIMARY_READONLY
python tests/verify_phase9_monitoring.py

# 5. Prometheus rules & alert unit tests
docker run --rm --entrypoint /bin/promtool -v "${PWD}/infrastructure/monitoring/prometheus:/etc/prometheus:ro" -v "${PWD}/tests/prometheus:/tests:ro" prom/prometheus:v3.2.1 check config /etc/prometheus/prometheus.yml
docker run --rm --entrypoint /bin/promtool -v "${PWD}/infrastructure/monitoring/prometheus:/etc/prometheus:ro" -v "${PWD}/tests/prometheus:/tests:ro" prom/prometheus:v3.2.1 test rules /tests/alerts.test.yml

# 6. Tear down isolated test containers & volumes
docker compose -p url-shortener-test -f tests/docker-compose.test.yml -f tests/docker-compose.monitoring.test.yml down -v --remove-orphans
```

Frontend checks (Windows & Linux):
```bash
cd frontend
npm ci
npm run lint
npx vitest run --coverage --coverage.thresholds.statements=70
npm run build
npm audit --omit=dev
```

---

## 3. Database Backup & Disaster Recovery

### Creating a Consistent Logical Backup (Outside Git)

```powershell
# PowerShell
docker exec url-shortener-postgres pg_dump -U urladmin -d urlshortener --clean --if-exists > "$env:TEMP\urlshortener_backup.sql"
```

```bash
# Linux / macOS
docker exec url-shortener-postgres pg_dump -U urladmin -d urlshortener --clean --if-exists > /tmp/urlshortener_backup.sql
```

### Restoring into an Isolated Verification Database
Never restore over the live `urlshortener` database during drills. Verify backups against an isolated database:

```bash
# Create isolated Postgres container or database `restore_verify`
docker exec -i <isolated_pg_container> psql -U <admin_user> -d <restore_db> < /tmp/urlshortener_backup.sql
```

Then run `python -m app.db.migrate up` against `<restore_db>` to verify migration checksum parity, least-privilege role reconciliation (`shortener_app`, `shortener_worker`, `shortener_monitor`), row counts (`urls`, `users`, `click_events`), and sequence alignment.

- **Suggested Backup Cadence:** Daily automated `pg_dump` (plus off-host encrypted retention) for small deployments; continuous WAL archiving + point-in-time recovery (PITR) before scaling to multi-tenant public workloads.
- **Measured Local Restore Baseline:** Small datasets restore in `< 2s`; recovery time scales linearly with `click_events` row volume and index rebuild time. RPO equals backup interval when WAL archiving is absent.

---

## 4. Production-Style Deployment Override (`docker-compose.prod.yml`)

A layered production override is provided at [docker-compose.prod.yml](../docker-compose.prod.yml) paired with [nginx/nginx.prod.conf](../nginx/nginx.prod.conf):

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml config --quiet
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build --wait
```

### Controls Enforced by `docker-compose.prod.yml`
- `APP_ENV=production`, `ENABLE_API_DOCS=false` (`/docs`, `/redoc`, `/openapi.json` disabled)
- `COOKIE_SECURE=true` (enforces HTTPS session and pre-CSRF cookies)
- `ALLOW_LOCAL_DESTINATION_URLS=false`
- Explicit mandatory `SHORT_BASE_URL` and `CORS_ORIGINS` (HTTPS)
- `nginx.prod.conf` adds `Strict-Transport-Security: max-age=31536000; includeSubDomains` and CSP `upgrade-insecure-requests`
- Bounded per-service `mem_limit` budgets and `json-file` log rotation (`10m` × `3`)
- PostgreSQL, Redis instances, and exporters publish zero host ports; Prometheus/Grafana remain loopback/management-only

### Remaining Public-Deployment Prerequisites
This repository is **portfolio and local/staging ready**, **not** ready for unrestricted public Internet hosting until operators configure:
1. **Real Domain & TLS 1.2+ Termination:** Public DNS + reverse proxy/CDN (e.g., Caddy, Nginx TLS, Cloudflare, AWS ALB) terminating HTTPS in front of port `8080`, plus `ngx_http_realip_module` (`set_real_ip_from <PROXY_CIDR>` — never `0.0.0.0/0`).
2. **Redis Authentication & Network Segmentation:** Enable `--requirepass` / ACLs and TLS for internal Redis instances in multi-host topologies.
3. **Email Verification & Account Recovery:** Integrate transactional SMTP/API delivery for verifying ownership on registration and issuing signed single-use password-reset tokens (disabled locally to keep cost strictly zero).
4. **Abuse Moderation & URL Reputation:** Add malware/phishing safe-browsing checks, takedown/report workflows, and edge WAF/DDoS protection.
5. **Managed Off-Host Backups & External Alerting:** Automate encrypted off-site `pg_dump`/WAL backups and wire Prometheus Alertmanager receivers.
6. **Legal & Privacy Notices:** Publish Terms of Service and Privacy Policy covering IP-hashed rate limiting and daily-rotated HMAC visitor estimation (`click_events`).
