# Phase 9 Report — Observability, Prometheus, Grafana & Reliability Engineering

**Date:** 2026-12-10  
**Scope:** Production-style monitoring (`--profile monitoring`), multi-worker Prometheus instrumentation, worker metrics, structured JSON logging with sanitized correlation IDs, provisional 30-day SLOs, 17 alert rules + 5 recording rules, 16 operational runbooks, analytics admission control, failure-injection testing, and monitoring overhead verification.  
**Starting Baseline Commit:** `ec4f6e9` (`main`, zero remote configured)

---

## 1. Architecture & Resource Budget Summary

Observability runs under an optional Docker Compose profile (`--profile monitoring`) with zero runtime dependency from the core application (`docker compose up -d` works identically with monitoring disabled) and zero privileged containers or `/var/run/docker.sock` mounts.

| Service | Image | Loopback Port | Role / Credentials | Observed Idle Memory | Memory Limit |
|---|---|---|---|---:|---:|
| `prometheus` | `prom/prometheus:v3.2.1` | `127.0.0.1:9090` | Scrapes `backend`, `analytics-worker`, `postgres-exporter`, and 3-role `redis-exporter` (`15s` interval; `15d` / `512MB` retention) | `29.19 MiB` | `256 MiB` |
| `grafana` | `grafana/grafana:11.5.2` | `127.0.0.1:3000` | Auth mandatory (anonymous disabled); auto-provisions Prometheus datasource + 5 dashboards (`A`–`E`) | `68.03 MiB` | `224 MiB` |
| `postgres-exporter` | `prometheuscommunity/postgres-exporter:v0.17.1` | Internal (`:9187`) | Connects via least-privilege `shortener_monitor` (`pg_monitor` role; zero access to `urls`/`users`/`user_sessions`/`click_events`) | `7.13 MiB` | `48 MiB` |
| `redis-exporter` | `oliver006/redis_exporter:v1.69.0-alpine` | Internal (`:9121`) | Single multi-target `/scrape` exporter polling `redis` (cache), `redis-ratelimit`, and `redis-analytics` | `10.41 MiB` | `32 MiB` |

Total monitoring container footprint on primary at rest: **`~114.8 MiB`** across 4 lightweight containers, plus Docker JSON log rotation (`max-size: 10m`, `max-file: 3`).

---

## 2. Implemented Changes

### A. Multi-Worker Prometheus Application Metrics & Gateway Isolation
- Added pinned `prometheus-client==0.26.0` in [backend/requirements.txt](backend/requirements.txt) and implemented [backend/app/core/metrics.py](backend/app/core/metrics.py) using `PROMETHEUS_MULTIPROC_DIR=/tmp/prom_multiproc` (cleaned at container startup in [backend/Dockerfile](backend/Dockerfile) before Uvicorn forks 2 workers, and calling `mark_worker_dead()` on shutdown).
- Strictly bounded low-cardinality labels (`normalize_http_route`, `bound_scope_label`) map internal probes (`/health`, `/live`, `/ready`, `/metrics`) to `/_internal/*` and collapse unknown paths to `/_unmatched` (zero short codes, emails, session IDs, raw IPs, or query strings in label sets).
- Instrumented:
  - **HTTP Layer ([backend/app/main.py](backend/app/main.py) & [backend/app/core/exceptions.py](backend/app/core/exceptions.py)):** `url_shortener_http_requests_total`, `url_shortener_http_request_duration_seconds`, `url_shortener_http_requests_in_progress` (`livesum`), `url_shortener_http_exceptions_total`.
  - **Redirect, Shorten & Cache ([backend/app/api/redirect.py](backend/app/api/redirect.py), [backend/app/services/shortener.py](backend/app/services/shortener.py), [backend/app/services/cache.py](backend/app/services/cache.py)):** `url_shortener_redirects_total`, `url_shortener_redirect_duration_seconds`, `url_shortener_cache_operations_total`, `url_shortener_cache_circuit_breaker_events_total`, `url_shortener_cache_circuit_breaker_open` (`livemax`), `url_shortener_shorten_requests_total`.
  - **PostgreSQL Pools ([backend/app/db/connection.py](backend/app/db/connection.py) & repositories):** `url_shortener_db_pool_connections` (`livesum`), `url_shortener_db_pool_wait_seconds`, `url_shortener_db_pool_timeouts_total`, `url_shortener_db_query_duration_seconds`, `url_shortener_db_errors_total`.
  - **Analytics Ingestion, Worker & Admission Control ([backend/app/services/analytics_ingest.py](backend/app/services/analytics_ingest.py), [backend/app/services/analytics_query.py](backend/app/services/analytics_query.py), [backend/app/workers/analytics_worker.py](backend/app/workers/analytics_worker.py)):** Bounded in-process `MAX_PENDING_INGEST_TASKS = 2000`, `ANALYTICS_MAX_CONCURRENT_QUERIES = 2` (`ANALYTICS_ADMISSION_TIMEOUT_SECONDS = 2.0`), and dedicated worker HTTP `/metrics` server on `:9101` exposing `url_shortener_analytics_worker_*` and stream `lag` / `pending` / `oldest_age_seconds` / `dlq_length`.
  - **Security & Auth ([backend/app/core/rate_limiter.py](backend/app/core/rate_limiter.py), [backend/app/services/auth.py](backend/app/services/auth.py), [backend/app/api/v1/auth.py](backend/app/api/v1/auth.py)):** `url_shortener_rate_limit_decisions_total`, `url_shortener_auth_events_total`, `url_shortener_security_rejections_total`.
- Hardened [nginx/nginx.conf](nginx/nginx.conf) & [tests/nginx.bench.conf](tests/nginx.bench.conf) to return `404` on `/metrics` and `/internal/` publicly while passing `$request_id` (`X-Request-ID`) cleanly to backend workers.

### B. Structured JSON Logging & Correlation
- Updated [backend/app/core/logging.py](backend/app/core/logging.py) (`StructuredJsonFormatter`, `request_id_ctx`, `method_ctx`, `route_ctx`) across both `backend` and `analytics-worker`.
- Enforced trusted-proxy validation on incoming `X-Request-ID` headers (`REQUEST_ID_RE` accepted only when direct peer matches `TRUSTED_PROXY_CIDRS`; freshly generated UUID otherwise), CR/LF stripping, and query/credential redaction.
- Updated Nginx gateway access logs to `json_sanitized` (`$uri` without `$args` and omitting `$remote_addr`).

### C. Least-Privilege PostgreSQL Monitoring Role
- Extended [backend/app/db/migrate.py](backend/app/db/migrate.py) with `ensure_monitor_role_privileges` (`shortener_monitor`: `LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE INHERIT NOREPLICATION NOBYPASSRLS`, granted `CONNECT` + `pg_monitor` only, with all `SCHEMA public` and table privileges revoked).
- Verified directly via integration tests in [backend/tests/test_observability.py](backend/tests/test_observability.py) that `test_monitor` can read `pg_stat_database` while `SELECT` on `urls`, `users`, `user_sessions`, `click_events`, and `schema_migrations` fails with `InsufficientPrivilege`.

### D. Dashboards, SLOs, Alerts & Runbooks
- **Prometheus Config & Alerting:** [infrastructure/monitoring/prometheus/prometheus.yml](infrastructure/monitoring/prometheus/prometheus.yml), [alerts.yml](infrastructure/monitoring/prometheus/alerts.yml) (5 SLI recording rules + 17 alert rules), and unit tests in [tests/prometheus/alerts.test.yml](tests/prometheus/alerts.test.yml).
- **Grafana Provisioning & Dashboards:** Auto-provisioned datasource + 5 dashboards (`A_system_overview.json`, `B_http_backend.json`, `C_database_caching.json`, `D_analytics_pipeline.json`, `E_security_reliability.json`) under [infrastructure/monitoring/grafana/](infrastructure/monitoring/grafana/).
- **SLOs & Runbooks:** [docs/SLO.md](docs/SLO.md) and 16 incident runbooks + index under [docs/runbooks/README.md](docs/runbooks/README.md).

### E. Frontend Test Stabilization
- Resolved the Phase 8 5000ms V8-coverage timeout issue without artificially inflating global timeouts by switching monolithic `userEvent` setups in [frontend/src/test/App.test.jsx](frontend/src/test/App.test.jsx) and [frontend/src/test/AuthDashboard.test.jsx](frontend/src/test/AuthDashboard.test.jsx) to `{ delay: null }` and splitting each 6-workflow mega-test into two focused tests while preserving 100% of assertions. All 20 frontend tests now pass under `--coverage` with the default 5000ms timeout (longest individual test: `2146ms`).

---

## 3. Verification Results

| Check / Suite | Command / Scope | Observed Outcome |
|---|---|---|
| **Prometheus Config, Rules & Unit Tests** | `promtool check config`, `promtool check rules` (`22` rules), `promtool test rules /tests/alerts.test.yml` | **PASS (`SUCCESS`)** |
| **Backend Pytest + Coverage** | `docker exec url-shortener-test-backend-1 pytest -v --cov=app --cov-report=term-missing` | **159 passed, 0 failed, 0 skipped; 92% coverage** (`3033` stmts, `241` missed) |
| **Backend Dependency Audit** | `pip-audit -r /app/requirements.txt` inside test container | **PASS** (`No known vulnerabilities found`) |
| **Frontend Lint, Vitest Coverage, Build & Audit** | `npm run lint` (`oxlint`), `npx vitest run --coverage`, `npm run build`, `npm audit --omit=dev` | **PASS**: `0` lint warnings/errors; **20/20 tests passed** (`72.23%` stmt coverage); initial JS `255.80 kB` (`79.15 kB` gzip); `0` prod vulnerabilities |
| **Isolated Full-Stack API & E2E** | `python tests/verify_isolated_api.py` & `SKIP_PRIMARY_READONLY=1 python tests/verify_browser.py` (`:18080`) | **PASS** (all security headers, alias/QR/auth/CSRF/analytics/rate-limit checks intact) |
| **Isolated Monitoring & Failure Injection** | `python tests/verify_phase9_monitoring.py` (`url-shortener-test`) | **PASS**: `/metrics` `404` on gateway, `X-Request-ID` correlated in backend JSON logs with zero query leaks, all 7 Prometheus targets UP, Grafana anonymous access denied & 5 dashboards provisioned, monitoring-stop non-impact, cache Redis fail-open, worker down/recovery verified |
| **Primary Stack Health & Security (`:8081`, `:9090`, `:3000`)** | `docker compose --profile monitoring ps`, `Get-NetTCPConnection`, `nginx -t`, read-only Playwright on `:8081` | **PASS**: all 12 runtime services UP/healthy + `migrator` Exited 0; `:8081`, `:9090`, `:3000` bound strictly to `127.0.0.1`; `/metrics` returns `404` on `:8081`; primary DB intact (**8 URL records**, `id 1..8`, **0 `click_events`**, **6 migrations**) |

### Benchmark Comparison: Monitoring OFF vs Monitoring ON (`url-shortener-bench`, `1k` URLs / `100k` Events)

| Scenario | Monitoring OFF (`rps` / `p50` / `p95` / `err`) | Monitoring ON (`rps` / `p50` / `p95` / `err`) | Notes |
|---|---:|---:|---|
| Cached redirect `c=1` keepalive | `110.75 rps` / `6.09 ms` / `10.36 ms` / `0.0%` | `138.62 rps` / `4.79 ms` / `6.79 ms` / `0.0%` | Zero measurable latency penalty (within normal localhost jitter) |
| Peak cached redirect (`c=10`, 15s) | `184.18 rps` / `44.42 ms` / `77.97 ms` / `0.0%` | `265.79 rps` / `33.35 ms` / `53.36 ms` / `0.0%` | Consistent headroom with 2 Uvicorn workers |
| Uncached redirect `c=1` | `88.36 rps` / `9.32 ms` / `15.51 ms` / `0.0%` | `91.02 rps` / `7.71 ms` / `12.69 ms` / `0.0%` | Normal DB fallback behavior |
| Analytics overview 30d (`c=1`, 100k events) | `2.36 rps` / `400.83 ms` / `475.66 ms` / `0.0%` | `2.44 rps` / `372.27 ms` / `438.44 ms` / `0.0%` | Within 500 ms target |
| Mixed workload `c=10` (`16.4s`, `1208` reqs OFF) | `73.56 rps` / `15.67 ms` / `581.03 ms` / `0.5%` | `71.58 rps` / `23.15 ms` / `846.50 ms` / `0.0%` | `OFF` had 6 clean bounded-admission `503`s instead of PG timeout thrashing; `ON` had `0.0%` errors |
| Worker burst drain (`2000` events) | `1273.0 events/sec`, `0` duplicates | — | Sustained drain verified above `1000 events/sec` target |

---

## 4. Known Limitations

- **Edge Nginx Metrics Not Scraped:** Nginx exporter was omitted to stay within host memory budgets; gateway-terminated responses (`413`, gateway `429`, upstream `502` before reaching FastAPI) appear in Nginx JSON stdout logs (`docker logs url-shortener-gateway`) rather than Prometheus counters.
- **No External Alertmanager Delivery:** Alert rules evaluate cleanly inside Prometheus (visible via `/alerts` and Grafana Overview `Active Alerts Firing`), while external email/Slack/PagerDuty Alertmanager receivers remain deferred (`zero cost` constraint).
- **Analytics Worker Shutdown Drain:** FastAPI `BackgroundTasks` enqueues redirects asynchronously after returning `302`; abrupt `SIGKILL` before task execution still drops in-flight tasks (`url_shortener_analytics_ingest_pending_tasks`).
- **Pre-Zero Series Display Note:** On a brand-new stack with zero HTTP `5xx` events since boot, Grafana's `Redirect 5xx Ratio (5m)` uses `or vector(0)` over the numerator (`alerts.yml`), resolving to `0%` once redirect traffic begins.
