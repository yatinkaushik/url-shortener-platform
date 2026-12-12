# URL Shortener — Final Engineering Report (Phases 0–10)

**Repository Branch:** `main` (no Git remote configured)  
**Primary Gateway:** `http://127.0.0.1:8081` (optional monitoring: Prometheus `127.0.0.1:9090`, Grafana `127.0.0.1:3000`)  
**Scope:** End-to-end transformation of a broken prototype (`PROJECT_AUDIT.md`) across 10 engineering phases into a secure, tested, observable, reproducible containerized platform.

---

## 1. Executive Architecture Summary

The application separates HTTP termination, application business logic, authentication/link APIs, asynchronous analytics processing, PostgreSQL persistence, caching, rate limiting, and optional observability into isolated least-privilege components:

- **Gateway (`nginx:1.31.11-alpine-slim`):** Loopback-bound HTTP gateway overwriting forwarding headers, enforcing request-size (`16k`) and `limit_req` thresholds, setting strict CSP (`script-src 'self'`, `style-src 'self'`, `frame-ancestors 'none'`), hiding `/metrics` (`404` externally), maintaining upstream HTTP/1.1 `keepalive 64`, and serving static frontend bundles cleanly (`gzip` + `immutable` `/assets/` caching).
- **Backend API (`FastAPI` on `python:3.14-alpine` + `2` Uvicorn workers, non-root `10001:10001`, `read_only`):** Serves `/health`, `/live`, `/ready`, `/api/v1/auth/*`, `/api/v1/shorten`, `/api/v1/links/*`, `/api/v1/analytics/*`, and `GET /{short_code}` redirects (`302`). Per-worker bounded primary (`2`–`12` -> `24` global) and analytics (`1`–`4` -> `8` global, `statement_timeout=3000ms`) PostgreSQL pools pair with per-worker admission control (`ANALYTICS_MAX_CONCURRENT_QUERIES=2` -> `4` global -> `503 Retry-After: 2`) and per-worker ingestion caps (`2,000` pending tasks -> `4,000` global).
- **Frontend (`React 19` + `Vite 8`, runtime `nginx:1.31.11-alpine-slim` + `apk upgrade`):** Multi-page SaaS UI with semantic light/dark/system themes, WCAG AA accessible primitives, client-side PNG/SVG QR generation (`qrcode`), local link history, personal dashboard, and interactive analytics charts (`recharts`), bundled at **`255.80 kB`** (`79.15 kB` gzip) initial JS with zero external runtime network requests.
- **Database (`PostgreSQL 17.12-alpine3.25` + Advisory-Locked SQL Migrator):** `6` checksum-verified migrations (`0001`–`0006`) and `4` separated PostgreSQL roles (`urladmin` migrator-only, `shortener_app` runtime API without `DELETE`/`DDL`, `shortener_worker` click-event persistence/retention only, `shortener_monitor` `pg_monitor` telemetry only with zero table grants).
- **Isolated Redis Services (`Redis 7.4.12-alpine` x 3):** Dedicated `redis` cache (`128m allkeys-lru` + 2s circuit breaker), `redis-ratelimit` (`64m noeviction`, atomic Lua `INCR`/`EXPIRE` global across workers), and `redis-analytics` (`64m noeviction`, appendonly Redis Streams `ANALYTICS_STREAM_MAXLEN=50,000` + `XAUTOCLAIM` + DLQ consumed by `analytics-worker` at up to **`1,285.3 events/sec`**).
- **Optional Observability (`--profile monitoring`):** Multiprocess Prometheus `v3.17.0` metrics (`7/7` healthy scrape targets), Grafana `11.6.16` (`5` provisioned dashboards `A`–`E`), `postgres-exporter` (`v0.21.1`), multi-target `redis-exporter` (`v1.99.0`), `22` recording/alerting rules validated with `promtool`, [docs/SLO.md](docs/SLO.md), and `16` incident runbooks ([docs/runbooks/](docs/runbooks/)).

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and ADRs `0001`–`0015` under [docs/adr/](docs/adr/README.md) for system diagrams and design rationale.

---

## 2. Phase-by-Phase Progression

| Phase | Milestone Summary | Commit (`main`) | Applied Migrations | Backend Tests & Cov | Frontend Tests | Key Verified Outcome |
|---|---|---|---|---|---|---|
| **0 (Audit)** | Read-only project & runtime diagnosis ([PROJECT_AUDIT.md](PROJECT_AUDIT.md)) | *(pre-baseline)* | None (inline DDL) | Collection error on host | 0 | Diagnosed Nginx `{7}` crash-loop, DB role mismatch, broken rate limiting, Vite starter CSS conflicts |
| **1 / 1.1** | Recovery, DB preservation, `:8081` loopback port fix ([PHASE_1_REPORT.md](PHASE_1_REPORT.md)) | `7da97cb` | None (inline DDL) | `6` passed | — | Restored 5 healthy containers; preserved initial DB rows; resolved `:8080` host port conflict |
| **2** | Versioned SQL migrations, layered backend architecture ([PHASE_2_REPORT.md](PHASE_2_REPORT.md)) | `30c50fc` | `0001`–`0002` | `29` passed (`92%`) | — | Eliminated startup DDL races & redundant index; pinned `requirements.txt` / `requirements-dev.txt` |
| **3** | Security hardening & non-root trust boundaries ([PHASE_3_REPORT.md](PHASE_3_REPORT.md)) | `841aa74` | `0001`–`0002` | `70` passed (`92%`) | — | Closed `X-Forwarded-For` spoofing, atomic Lua limiter, SSRF-like local IP destination guard, strict CSP, `shortener_app` |
| **4** | Custom aliases, QR codes, browser history & export ([PHASE_4_REPORT.md](PHASE_4_REPORT.md)) | `2d28f55` | `0001`–`0003` | `122` passed (`92%`) | `8` passed | Added 3–32 char reserved-safe aliases, `409` race safety, offline PNG/SVG QR (`jsQR`-verified), formula-safe CSV |
| **5** | Argon2id auth, opaque sessions, CSRF & link management ([PHASE_5_REPORT.md](PHASE_5_REPORT.md)) | `d1b1905` | `0001`–`0004` | `137` passed (`92%`) | `12` passed | Added server-side sessions, CSRF protection, `redis-ratelimit`, owned-link cache bypass, edit/deactivate/delete UI |
| **6** | Async Redis Streams analytics & reporting dashboard ([PHASE_6_REPORT.md](PHASE_6_REPORT.md)) | `83b105c` | `0001`–`0005` | `144` passed (`88%`) | `15` passed | Added `shortener_worker`, daily-rotated HMAC visitors, coarse UA parsing, analytics overview/link APIs & CSV/JSON export |
| **7** | SaaS UI/UX redesign, Light/Dark themes & WCAG AA ([PHASE_7_REPORT.md](PHASE_7_REPORT.md)) | `f4167cc` | `0001`–`0005` | `148` passed (`92%`) | `18` passed (`72.45%`) | Closed Phase 6 worker/DLQ gaps; built accessible UI system; `0` critical/serious `axe-core` violations |
| **8** | Performance engineering & 100k-event load suite ([PHASE_8_REPORT.md](PHASE_8_REPORT.md)) | `ec4f6e9` | `0001`–`0006` | `150` passed (`91.45%`) | `18` passed (`72.38%`) | Cut 100k-event overview p50 `-74.2%` (`407.57 ms`); cached redirect `5.48 ms` p50 / `9.49 ms` p95 (`272.52 rps` peak) |
| **9** | Prometheus, Grafana (`A`–`E`), SLOs & runbooks ([PHASE_9_REPORT.md](PHASE_9_REPORT.md)) | `acc8c1f` | `0001`–`0006` | `159` passed (`92%`) | `20` passed (`72.23%`) | Added multiprocess metrics, worker lag/PEL/DLQ telemetry, JSON correlation logs, `22` rules, `16` runbooks |
| **10** | CI/CD, deployment readiness, DR & docs ([PHASE_10_REPORT.md](PHASE_10_REPORT.md)) | `280ed0f` | `0001`–`0006` | `160` passed (`92.05%`) + host `init_env` | `20` passed (`72.23%`) | Added CI workflow, `init_env.py`, `docker-compose.prod.yml`, Gitleaks/Trivy/SBOM/DR checks; Lighthouse `100/100/100/100` Desktop, `99/100/100/100` Mobile |
| **Security Review** | Supply-chain hardening & container remediation ([SECURITY.md](SECURITY.md)) | *(this release)* | `0001`–`0006` | **`160` passed (`92%`)** + host `init_env` | **`20` passed (`72.23%`)** | Pinned Actions to commit SHAs, tightened `.gitleaks.toml` (`condition="AND"`), migrated backend to `python:3.14-alpine` sans `pip`/`ensurepip`, patched/pinned all runtime images (`543H/18C` -> `128H/3C`; `0H/0C` on app images) |

---

## 3. Verified Quality, Security & Performance Posture

- **Test & Code Coverage:**
  - Backend full suite (`pytest -v --cov=app --cov-fail-under=90` inside hardened isolated stack): **`160 passed, 0 failed`** (`92%` coverage across `3,033` statements; `2` third-party library warnings).
  - Standalone host execution of [backend/tests/test_init_env.py](backend/tests/test_init_env.py): **`1 passed`** (`0.06s`); isolated API, Playwright E2E, and monitoring failure-injection verification suites all passed cleanly against hardened images.
  - Frontend (`oxlint` + Vitest + Vite): **`0` lint errors/warnings**, **`20 / 20` tests passed (`72.23%` statements)**, bundle **`255.80 kB`** (`79.15 kB` gzip).
- **Supply-Chain & Security Posture ([SECURITY.md](SECURITY.md)):**
  - `0` real secrets found across full Git history via Gitleaks `v8.24.2` using strict `[[rules.allowlists]]` (`condition = "AND"`), verified with negative scope tests.
  - `0` Python vulnerabilities (`pip-audit -r requirements.txt` and `pip-audit -r requirements-dev.txt`), and `0` frontend vulnerabilities (`npm audit --omit=dev` and `npm audit`).
  - Trivy `0.59.1` container vulnerability total across all 10 runtime images reduced by **`76.4%` HIGH and `83.3%` CRITICAL** (`543H / 18C` -> `128H / 3C`), achieving **`0` HIGH / `0` CRITICAL** across `backend`, `analytics-worker`, `frontend`, and `postgres-exporter` with regenerated CycloneDX SBOMs stored outside Git. Unresolved upstream CVEs (`postgres` `gosu` `25H/1C`, optional loopback-only `grafana:11.6.16` `94H/2C`, `prometheus:v3.17.0` `2H`, `redis-exporter:v1.99.0` `1H`, `nginx`/`redis` unused BusyBox `httpd` `3H`) are documented with runtime exposure and mitigations in [SECURITY.md](SECURITY.md).
- **Database Integrity & DR:**
  - Original primary PostgreSQL records (`8` URLs `id 1..8`, `0` accidental `click_events`) and migration checksums (`0001`–`0006`) preserved unchanged throughout all 10 phases.
  - Isolated backup restoration (`41,062` bytes in `848 ms`) + idempotent `migrate up` role recovery verified end-to-end.
- **User Experience & Latency:**
  - Lighthouse `12.6.0` (post-Phase-10 SEO updates): Desktop **`100 / 100 / 100 / 100`**, Mobile **`99 / 100 / 100 / 100`** (`Perf / A11y / Best Practices / SEO`, `0` CLS).
  - Isolated `10k`-URL / `100k`-event benchmark peak: cached redirect **`5.48 ms` p50 / `9.49 ms` p95 (`272.52 rps` peak at `c=5`)**, analytics worker **`1,285.3 events/sec`**, overview query **`407.57 ms` p50**.

---

## 4. Documented Limitations & Next Steps Before Public Production

1. **Email Verification & Account Recovery:** Authentication operates cleanly in documented local mode (`AUTH_LOCAL_DEV_MODE`); public multi-tenant launch requires wiring transactional email delivery (`SMTP`) for address verification and password reset before disabling local mode.
2. **Remote GitHub Actions Execution:** `.github/workflows/ci.yml` and all individual checks passed locally, but GitHub-hosted workflow execution will only be verified after pushing to an approved remote repository.
3. **Edge TLS & External Reverse Proxy:** [docker-compose.prod.yml](docker-compose.prod.yml) and [nginx/nginx.prod.conf](nginx/nginx.prod.conf) provide verified configuration templates for HTTPS termination, which remain un-deployed publicly pending domain certificates, DNS, and `TRUSTED_PROXY_CIDRS` alignment.
4. **Hardware-Bounded Scale & Ingestion Semantics:** Benchmarks stopped at `100k` synthetic events (`~4.4 GB` starting host free RAM deferred `1M`-event benchmarks). Redirect analytics ingestion executes asynchronously inside FastAPI `BackgroundTasks` with a fail-open `0.35s` Redis timeout, meaning abrupt process kills before background tasks flush can drop small numbers of in-flight events by design to protect redirect availability.
5. **Upstream Base-Image Patch Cadence:** Rebuilding images from fresh `python:3.14-alpine` / `nginx:1.31-alpine-slim` / `postgres:17-alpine` digests and monitoring `prom/prometheus` / `grafana/grafana` point releases (`v11.6.x` / `v12` migration evaluation) is required ongoing operational hygiene.

---

## 5. Pending User Decisions

Before publishing or deploying externally, explicit user confirmation is required for:
- **Open-Source License:** Selecting and adding `LICENSE` (e.g., `MIT` or `Apache-2.0`; repository currently carries no license file).
- **GitHub Publication:** Creating/configuring the remote origin and pushing `main`.
- **Public Hosting:** Provisioning infrastructure and TLS certificates if deploying beyond `127.0.0.1`.
