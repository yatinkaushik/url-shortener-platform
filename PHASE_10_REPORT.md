# Phase 10 Report — CI/CD, Deployment Readiness, GitHub & Portfolio Engineering

**Date:** 2026-12-11  
**Starting Commit:** `acc8c1f` (`main`, no remote repository configured)  
**Primary Runtime Verification:** `http://127.0.0.1:8081` (`http://127.0.0.1:9090` Prometheus, `http://127.0.0.1:3000` Grafana)  
**Pre-Phase-10 External Backup:** Verified outside Git (`41,062` bytes)  

---

## 1. Executive Summary

Phase 10 finalized the URL Shortener repository for reproducible fresh installation, automated continuous integration, container/secret auditing, disaster-recovery verification, and engineering portfolio presentation without altering core architectural boundaries, resetting primary data, or configuring any remote Git repository or open-source license without approval.

### Key Highlights
- **Bootstrap & Deployment Readiness:** Added cross-platform [scripts/init_env.py](scripts/init_env.py), TLS-ready override [docker-compose.prod.yml](docker-compose.prod.yml) + [nginx/nginx.prod.conf](nginx/nginx.prod.conf), and verified fresh clean-export installation end-to-end on `127.0.0.1:18082`.
- **Automated CI Workflow:** Created [.github/workflows/ci.yml](.github/workflows/ci.yml) (`backend-quality`, `frontend-quality`, `monitoring-validation`, `repository-security`, `integration-verification`, `fresh-install-check`) and exercised every runnable CI command locally (fixing offline `Settings` env injection in `backend-quality` and `CORS_ORIGINS` sync in `scripts/init_env.py` caught during verification).
- **SEO & Bundle Hygiene:** Removed unused Vite boilerplate assets (`hero.png`, `react.svg`, `vite.svg`, `icons.svg`, `frontend/README.md`), tightened `frontend/.dockerignore`, and added `<meta name="description">` + [frontend/public/robots.txt](frontend/public/robots.txt), lifting Lighthouse SEO from **`82` -> `100`** on both Desktop and Mobile (`Desktop 100/100/100/100`, `Mobile 99/100/100/100`).
- **Disaster Recovery & Security Audits:** Verified `41,062`-byte PostgreSQL dump restore in **`848 ms`** followed by `migrate up` role provisioning (`shortener_app`, `shortener_worker`, `shortener_monitor`). Scanned all `9` local commits (`1.45 MB`) with Gitleaks `v8.24.2` (`0` real secrets), `pip-audit` (`0` Python app CVEs), `npm audit --omit=dev` (`0` JS CVEs), and Trivy `0.59.1` (OS/base-layer CVEs documented honestly alongside 8 CycloneDX SBOMs).
- **Complete Technical Documentation:** Added [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), `15` Architecture Decision Records ([docs/adr/README.md](docs/adr/README.md)), [docs/API.md](docs/API.md), [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md), [docs/PERFORMANCE.md](docs/PERFORMANCE.md), [docs/PORTFOLIO.md](docs/PORTFOLIO.md), [CONTRIBUTING.md](CONTRIBUTING.md), [CHANGELOG.md](CHANGELOG.md), PR/issue templates, and refreshed [README.md](README.md) & [SECURITY.md](SECURITY.md).

---

## 2. Repository Hygiene, Cross-Platform Portability & SEO Changes

### 2.1 Cleanup & Ignore Rules
- **Removed obsolete Vite starter artifacts:** `frontend/src/assets/hero.png`, `frontend/src/assets/react.svg`, `frontend/src/assets/vite.svg`, `frontend/public/icons.svg`, `frontend/README.md`.
- **Hardened ignore boundaries:**
  - [.gitignore](.gitignore): excludes `.env*` (except `.env.example`), `.sql`/`.dump`/backups, `node_modules/`, build outputs, scanner outputs, and ad-hoc `screenshots/` while tracking curated [!docs/screenshots/*.png](docs/screenshots/).
  - [frontend/.dockerignore](frontend/.dockerignore): excludes `node_modules`, `dist`, `coverage`, `.env`, `.env.*`, and `*.log`.

### 2.2 Cross-Platform & Bootstrap Fixes Caught During Testing
1. **Windows `TEMP` environment assumption:** Replaced `os.environ.get("TEMP", ".")` with `tempfile.gettempdir()` in [tests/benchmark_phase8.py](tests/benchmark_phase8.py), [tests/generate_synthetic_data.py](tests/generate_synthetic_data.py), [tests/profile_phase8.py](tests/profile_phase8.py), and [tests/verify_phase8_resilience.py](tests/verify_phase8_resilience.py) so Linux CI runners resolve temp scratch directories cleanly.
2. **Custom port `CORS_ORIGINS` desync (`scripts/init_env.py`):** Running fresh-install E2E on `--gateway-port 18082` exposed HTTP `403` on CSRF/CORS-protected endpoints when `CORS_ORIGINS` stayed hardcoded to `:8081`. Updated [scripts/init_env.py](scripts/init_env.py) to populate `CORS_ORIGINS` from the parsed `SHORT_BASE_URL` origin plus `localhost`/`127.0.0.1` for the configured `GATEWAY_PORT`, and added assertion coverage in [backend/tests/test_init_env.py](backend/tests/test_init_env.py).
3. **Offline CI pytest collection (`.github/workflows/ci.yml`):** Running `pytest -q tests -m "not integration"` in an isolated zero-service container exposed `pydantic_core.ValidationError` (`REDIS_URL` required at `app.core.config` import time). Updated `backend-quality` in [.github/workflows/ci.yml](.github/workflows/ci.yml) to pass isolated dummy CI variables for `DATABASE_URL`, `REDIS_URL`, `RATE_LIMIT_REDIS_URL`, `ANALYTICS_REDIS_URL`, `CSRF_SECRET_KEY`, and `ANALYTICS_HMAC_SECRET`.

### 2.3 Frontend SEO Additions
- Added descriptive `<meta name="description">` in [frontend/index.html](frontend/index.html).
- Added [frontend/public/robots.txt](frontend/public/robots.txt) allowing `/` while disallowing API and authenticated UI paths (`/api/`, `/login`, `/register`, `/dashboard`, `/links`, `/analytics`, `/account`, `/settings`).

---

## 3. Security Audits, Dependency Vulnerability Scans & Licensing

### 3.1 Full Git History Secret Scan (`zricethezav/gitleaks:v8.24.2`)
- **Command:** `docker run --rm -v "${PWD}:/repo:ro" zricethezav/gitleaks:v8.24.2 detect --source /repo --log-opts="--all" --config /repo/.gitleaks.toml --no-banner`
- **Coverage:** Scanned all `9` commits (`1.45 MB`) on `main`.
- **Finding:** `0` real secrets found anywhere in working tree or history. One intentional synthetic test placeholder (`CSRF_SECRET_KEY: isolated-test-csrf-secret-key-at-least-32-bytes` at `tests/docker-compose.test.yml:75` from commit `d1b1905`) matched Gitleaks' generic rule and was allowlisted specifically by path+value in [.gitleaks.toml](.gitleaks.toml).

### 3.2 Package & Container Image Scans (`pip-audit`, `npm audit`, `trivy 0.59.1`)
- **Python Application Dependencies (`pip-audit -r /app/requirements.txt`):** `No known vulnerabilities found`.
- **Frontend Production Dependencies (`npm audit --omit=dev`):** `found 0 vulnerabilities`.
- **Container Image Vulnerability Summary (`ghcr.io/aquasecurity/trivy:0.59.1`, `HIGH,CRITICAL`):**
  - `url-shortener-backend` & `url-shortener-analytics-worker`: `47` HIGH, `0` CRITICAL Debian `13.8` OS packages + `1` HIGH base-image Python package (`setuptools 70.3.0`, `CVE-2025-47273`, fixed in `78.1.1`; runtime app dependencies `0` CVEs).
  - `url-shortener-frontend` & `nginx:alpine`: `17` HIGH, `0` CRITICAL (`Alpine 3.24.4`).
  - `postgres:17-alpine`: `58` HIGH (`33` OS + `25` Postgres), `1` CRITICAL (upstream image binaries).
  - `redis:7-alpine`: `3` HIGH, `0` CRITICAL (`Alpine 3.21.9`).
  - `prom/prometheus:v3.2.1`: `110` HIGH, `4` CRITICAL across Go runtime/dependencies in upstream binary.
  - `grafana/grafana:11.5.2`: `141` HIGH, `9` CRITICAL across `Alpine 3.20.5` and upstream Go packages.
- **CycloneDX SBOMs:** Generated `8` CycloneDX JSON SBOM artifacts outside the tracked repository during audit verification.

### 3.3 Runtime License Inventory (Compatibility Check)
- **Backend (`requirements.txt` runtime packages):** `MIT`, `BSD-3-Clause`, `BSD-2-Clause`, `Apache-2.0`, `MPL-2.0` (`certifi`), `LGPL-3.0-only` (dynamically linked `psycopg` / `psycopg-binary` / `psycopg-pool`), `PSFL`/`PSF-2.0`.
- **Frontend (`node_modules` production packages):** `27 MIT`, `8 ISC`.
- **Repository License Status:** Deliberately left unlicensed (`NOASSERTION` / no `LICENSE` file created) pending explicit user license choice.

---

## 4. Verification Matrix

### 4.1 Automated Suites & Static Validation
| Check | Target / Environment | Result | Notes / Details |
|---|---|---|---|
| **Backend Full Suite + Coverage** | Isolated `url-shortener-test` (`pytest -v --cov=app --cov-fail-under=90`) | **160 passed, 0 failed** (`12.76s`) | **`92.05%`** coverage (`3033` stmts, `241` missed); `2` third-party `opentelemetry`/`httpx` warnings |
| **Backend Offline CI Unit Suite** | Ephemeral `url-shortener-ci-unit` (`pytest -q tests -m "not integration"`) | **115 passed, 1 skipped, 44 deselected** (`13.76s`) | `1` skipped (`test_init_env.py` skips inside backend-only image where `scripts/` is outside `/app`); host run of `test_init_env.py` **1 passed** (`1.02s`) after final edit |
| **Frontend Lint, Tests & Build** | `frontend/` (`oxlint`, `vitest --coverage`, `vite build`) | **20 / 20 passed** (`21.86s`), `0` lint warnings | **`72.23%`** stmt coverage; `255.80 kB` / `79.15 kB` gzip bundle (`731 ms`) |
| **Prometheus CLI Validation** | `prom/prometheus:v3.2.1` (`promtool`) | **PASS** | `check config`, `check rules` (`22` rules), `test rules` (`SUCCESS`) |
| **Prod Compose Override Check** | Synthetic HTTPS vars (`docker compose -f docker-compose.yml -f docker-compose.prod.yml config --quiet`) | **PASS** | Validated syntax cleanly; not publicly deployed |
| **API & Observability E2E** | Isolated `:18080` (`verify_isolated_api.py`, `verify_browser.py`, `verify_phase9_monitoring.py`) | **ALL PASS** | `qr_decoded: True`, mobile `375px` clean, strict CSP + security headers |
| **Lighthouse `12.6.0` (Post-SEO)** | Isolated `:18080` (`3`-run median) | **Desktop `100/100/100/100`**, **Mobile `99/100/100/100`** | `Perf/A11y/BP/SEO`, CLS `0` on both; Desktop FCP `431ms` / LCP `502ms`, Mobile FCP `1703.9ms` / LCP `1736.4ms` |

### 4.2 Fresh Installation & Backup/Restore Drills
- **Clean-Export Fresh Install (`url-shortener-fresh` on `127.0.0.1:18082` / `:19092` / `:13002`):**
  - Exported tracked repository files (`git ls-files` excluding `.env` & `node_modules`) to temp directory, bootstrapped `.env` via `scripts/init_env.py --gateway-port 18082 --short-base-url http://localhost:18082`, and booted with `--profile monitoring --wait`.
  - Note: Because `docker-compose.yml` defines explicit `container_name` labels, a local override (`!reset ""`) was used strictly inside the temporary copy to avoid colliding with the live primary deployment on the same Docker daemon.
  - Verified `/health` `200`, `POST /api/v1/auth/register` (`201`, CSRF token rotated), custom-alias link creation (`fresh-go`), `GET /fresh-go` HTTP `302 -> https://example.com/fresh-install`, `GET /missing1` HTTP `404`, `AnalyticsOverviewResponse` (`total_clicks = 8`), `GET /metrics` -> `404` on gateway, Prometheus `7/7` targets `up`, Grafana `11.5.2` + `5` dashboards provisioned, and captured populated [docs/screenshots/grafana-analytics.png](docs/screenshots/grafana-analytics.png) (`149,858` bytes). Removed all temporary resources afterward (`down -v`).
- **Isolated Disaster Recovery Drill (`url-shortener-dr`):**
  - Restored `41,062`-byte `urlshortener_pre_phase10_backup.sql` into clean `postgres:17-alpine` (`url-shortener-dr-pg`) in **`848 ms`**.
  - Noted `pg_dump` single-DB dump excludes cluster-wide roles (reporting `ERROR: role "shortener_app" does not exist` during initial `GRANT` statements), then ran `python -m app.db.migrate up` via one-shot backend image to idempotently provision `shortener_app`, `shortener_worker`, and `shortener_monitor` (`rolsuper = f`) and re-apply least-privilege grants.
  - Confirmed `urls` (`8` rows, `min_id = 1`, `max_id = 8`), `click_events` (`0`), `0001`–`0006` checksums exact match, `shortener_app` `SELECT` access, and `shortener_monitor` zero application table access (`ERROR: permission denied for table schema_migrations`, while reading `pg_stat_database` cleanly). Cleaned up temporary DR container, volume, and network.

### 4.3 Primary Stack Deployment & Preservation (`127.0.0.1:8081`)
- Verified **monitoring-disabled core operation**: removed monitoring profile containers without touching volumes, ran `docker compose up -d --build --wait`, verified `8` healthy core containers + `migrator Exited (0)`, `GET http://127.0.0.1:8081/health` HTTP `200`, `<meta name="description">` present in HTML, and `GET /robots.txt` HTTP `200`.
- Re-enabled `--profile monitoring`, verified **`docker compose restart backend analytics-worker nginx`** recovered to `healthy`, confirmed `12` running + `1` `Exited (0)` containers, `7/7` Prometheus targets `up`, Grafana `11.5.2` `database: ok`, `/metrics` HTTP `404` on `:8081`, loopback-only listening sockets (`127.0.0.1:8081`, `127.0.0.1:9090`, `127.0.0.1:3000`), and `SKIP_ISOLATED_E2E=1 python tests/verify_browser.py` read-only PASS (`mobile: 375`).
- Verified exact primary PostgreSQL preservation: `urls` count = `8` (`min_id = 1`, `max_id = 8`), `click_events` = `0`, `schema_migrations` versions `0001`–`0006` exact checksums match baseline.

---

## 5. Honest Limitations, Skipped Checks & Approval Gates

1. **GitHub Actions CI Not Executed Remotely:** `.github/workflows/ci.yml` syntax and underlying CLI commands passed locally; actual GitHub-hosted runner execution remains unverified until a remote repository is approved and pushed.
2. **Container Base-Image CVEs:** Application dependencies show `0` CVEs in `pip-audit` and `npm audit --omit=dev`, while Trivy reports upstream OS/binary CVEs across Debian/Alpine/Postgres/Prometheus/Grafana layers and `setuptools 70.3.0`.
3. **Deferred 1M-Event Scale & Public Deployment Prerequisites:** `1M`-event benchmarking stays deferred due to ~4.4 GB host RAM starting headroom; public production deployment still requires external TLS termination, verified transactional email + password recovery (`AUTH_LOCAL_DEV_MODE=false`), and `TRUSTED_PROXY_CIDRS` proxy alignment.
4. **Action Tags vs Commit SHAs:** `.github/workflows/ci.yml` uses versioned official action majors (`@v4`, `@v5`); strict commit-SHA pinning is recommended before public/organizational adoption.
5. **User Approvals Required Before External Actions:**
   - Choose and commit an open-source license (`LICENSE`).
   - Create/configure a GitHub remote and approve `git push`.
   - Approve any public cloud deployment.
