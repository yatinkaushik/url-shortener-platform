# URL Shortener

[![CI](https://github.com/yatinkaushik/url-shortener-platform/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/yatinkaushik/url-shortener-platform/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Live Demo](https://img.shields.io/badge/Live%20Demo-Vercel-black?logo=vercel)](https://url-shortener-platform-bice.vercel.app)

A security-hardened, observable, containerized URL shortening platform built with **FastAPI**, **React 19 + Vite**, **PostgreSQL**, **Redis**, **Nginx**, **Prometheus**, and **Grafana** — deployed at **₹0** across Vercel Hobby, Render Free, Neon Free, and Upstash Free, and fully runnable locally via Docker Compose.

> **Live Portfolio Demo:** [https://url-shortener-platform-bice.vercel.app](https://url-shortener-platform-bice.vercel.app)
> *(First request after 15 minutes of inactivity may take `~30–60s` while the Render Free backend wakes from hibernation.)*

---

## Screenshots

| Public Shortener & QR Result (Light) | Public Shortener (Soft Dark Theme) |
|---|---|
| ![Public Landing Light](docs/screenshots/landing-light.png) | ![Public Landing Dark](docs/screenshots/landing-dark.png) |

| My Links Dashboard | Click Analytics |
|---|---|
| ![Authenticated Dashboard](docs/screenshots/dashboard-light.png) | ![Analytics Overview](docs/screenshots/analytics.png) |

| Links Management | Mobile Dashboard (`390px`) |
|---|---|
| ![Links Management](docs/screenshots/links.png) | ![Mobile Dashboard](docs/screenshots/dashboard-mobile.png) |

---

## Features

- **Guest & Account Link Shortening:** Cryptographically random 7-character Base62 codes or validated custom aliases (`3–32` chars, case-sensitive, reserved-namespace protection, `409` on collision, optional `1–525600` min expiration).
- **Client-Side QR Codes & Local Guest History:** Offline PNG & sanitized SVG QR generation (`qrcode`, zero external APIs) plus opt-out `localStorage` guest history (`100`-entry cap, formula-safe CSV/JSON exports).
- **First-Party Accounts & Link Lifecycle:** Argon2id password hashing (`12–128` chars, constant-work dummy verification), opaque SHA-256 `HttpOnly` sessions, session-bound CSRF tokens, searchable/filterable link management, deactivation, and permanent soft deletion (aliases never reused).
- **Privacy-Conscious Asynchronous Click Analytics:** Bounded `BackgroundTasks` -> `redis-analytics` Streams -> dedicated consumer worker (`XAUTOCLAIM` recovery, DLQ isolation, `ON CONFLICT DO NOTHING`, retention pruning) using daily UTC-rotated HMAC visitor digests (zero raw IPs stored).
- **Graphite & Indigo SaaS UI:** Refined Light (`#F8F9FC` / `#4338CA`) and Soft Dark (`#111318` / `#191C23` / `#4F46E5`) themes with a compact 3-option theme control (`System` / `Light` / `Dark`), collapsible `Link options`, profile avatar dropdown, balanced KPI strips, date-only UTC chart buckets, responsive desktop tables & mobile/tablet card layouts (`<1024px`), zero inline `<script>` or `style={}` tags under strict CSP (`script-src 'self'`, `style-src 'self'`), and verified `0` serious/critical `axe-core` violations across all 16 route×theme pairs.
- **Production-Style Observability (`--profile monitoring`):** Multiprocess Prometheus metrics across 2 Uvicorn workers, worker stream/lag exporter (`:9101`), `postgres-exporter` (`pg_monitor` role only), multi-target `redis-exporter`, 5 Grafana dashboards, 22 alert/recording rules, SLOs, and 16 operational runbooks.

---

## Technology Stack

| Layer | Technology |
|---|---|
| **Edge Gateway** | `nginx:1.31.11-alpine-slim` (non-root `101:101`, `worker_processes 2`, dynamic Docker DNS `resolve`, `keepalive`, `gzip`, `limit_req`, strict CSP, JSON logs) |
| **Backend API & Worker** | Python `3.14-alpine` (`pip`/`ensurepip` stripped from runtime), FastAPI, Uvicorn (`2` workers), `psycopg` 3 + `psycopg_pool`, `argon2-cffi`, `pydantic-settings`, `ua-parser`, `prometheus-client` |
| **Database** | `postgres:17.12-alpine3.25` with advisory-locked SHA-256 SQL migrations (`0001`–`0006`) and 4 least-privilege DB roles (`urladmin`, `shortener_app`, `shortener_worker`, `shortener_monitor`) |
| **Caching & Streaming** | Triple `redis:7.4.12-alpine`: `redis` (`allkeys-lru`), `redis-ratelimit` (`noeviction`, Lua fixed-window), `redis-analytics` (AOF, `noeviction`, Streams) |
| **Frontend** | React `19`, Vite `8` (served via `nginx:1.31.11-alpine-slim`), `lucide-react`, `qrcode`, native accessible SVG charts & UI primitives |
| **Observability** | Prometheus `v3.17.0`, Grafana `11.6.16`, `postgres-exporter` `v0.21.1`, `redis_exporter` `v1.99.0` |

---

## Architecture Overview

### Local Docker Compose Topology (Full Observability)

```mermaid
flowchart LR
    Client["Client"] -->|"127.0.0.1:8081"| Nginx["Nginx Gateway"]
    Nginx -->|"/assets & SPA"| Frontend["React + Vite Container"]
    Nginx -->|"/api/* & /{code}"| Backend["FastAPI x2 Workers (shortener_app)"]
    Backend --> PG["PostgreSQL 17"]
    Backend --> RCache["Redis Cache (LRU)"]
    Backend --> RRate["Redis Rate Limit (Lua)"]
    Backend -.->|"BackgroundTasks XADD"| RStream["Redis Analytics Stream"]
    RStream --> Worker["analytics-worker (shortener_worker)"]
    Worker --> PG
    Prom["Prometheus (--profile monitoring)"] --> Backend
    Prom --> Worker
    Prom --> Exporters["postgres-exporter & redis-exporter"]
    Grafana["Grafana (--profile monitoring)"] --> Prom
```

### Free Cloud Portfolio Topology (`deploy/free-cloud`, ₹0)

```mermaid
flowchart LR
    User["Browser"] -->|"HTTPS"| VercelCDN["Vercel Hobby CDN (React + Vite)"]
    User -->|"HTTPS /api/* & /{code}"| Proxy["Vercel Serverless Proxy (frontend/api/proxy.js)"]
    Proxy -->|"X-Edge-Proxy-Secret + X-Vercel-Forwarded-For"| Render["Render Free Web Service (FastAPI x1 + Embedded Consumer)"]
    Render -->|"TLS (shortener_app / shortener_worker)"| Neon["Neon Free PostgreSQL 18"]
    Render -->|"TLS (rediss:// namespaced prefixes)"| Upstash["Upstash Free Redis"]
```

- **Authenticated Edge Proxy:** Static routes stay on Vercel's CDN (`0` function invocations). Dynamic `/api/*`, `/health`, `/ready`, `/live`, and short-code routes pass through [frontend/api/proxy.js](frontend/api/proxy.js), which strips spoofable forwarding headers, injects `X-Vercel-Forwarded-For` + `X-Edge-Proxy-Secret`, preserves `HttpOnly` cookies & `302` redirects (`redirect: "manual"`), and enforces a `128 KB` body cap.
- **Direct Origin Lock:** Render runs with `REQUIRE_EDGE_PROXY_SECRET=true`, rejecting unauthenticated direct `onrender.com` calls with `HTTP 403` while allowing `/live`, `/ready`, and `/health` for internal health checks.
- **Live Registration Mode:** Open registration (`REGISTRATION_MODE=open`) is currently enabled on the live demo (`invite_only` and `disabled` modes are also supported via environment configuration).

For detailed local container topology, PostgreSQL schema, triple-Redis isolation rationale, and all 9 sequence diagrams, see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), [docs/CLOUD_DEPLOYMENT.md](docs/CLOUD_DEPLOYMENT.md), and [Architecture Decision Records](docs/adr/README.md).

---

## Deployment Instructions

### 1. Local Docker Compose (Recommended for Full Observability)

```bash
# 1. Generate cryptographically random local secrets in .env (never overwrites existing .env)
python scripts/init_env.py

# 2. Build, run migrations + role provisioning, and start core services (8 containers)
docker compose up -d --build --wait

# 3. Optional: enable lightweight Prometheus + Grafana monitoring (~115 MiB total RSS)
docker compose --profile monitoring up -d --wait

# Safe stop (preserves PostgreSQL and Redis volumes — NEVER use `down -v` on primary data)
docker compose stop
```

### 2. Free-Tier Cloud Deployment (Vercel + Render + Neon + Upstash)

See the complete step-by-step guide in [docs/CLOUD_DEPLOYMENT.md](docs/CLOUD_DEPLOYMENT.md) and template [cloud.env.example](cloud.env.example):

1. Provision **Neon Free PostgreSQL** (`?sslmode=require`) and **Upstash Free Redis** (`rediss://`).
2. Generate distinct secrets locally with `python scripts/init_cloud_env.py --generate-secrets` (never commit them).
3. Deploy the backend to **Render Free** using [render.yaml](render.yaml) (tracks branch `deploy/free-cloud`; runs pre-start idempotent migrations `0001`–`0006` and non-superuser-safe role reconciliation for `shortener_app` & `shortener_worker`).
4. Deploy `frontend/` to **Vercel Hobby** (uses [frontend/vercel.json](frontend/vercel.json) + [frontend/api/proxy.js](frontend/api/proxy.js)), set `BACKEND_ORIGIN`, `EDGE_PROXY_SECRET`, and `PROXY_REQUIRE_SECRET=true`, leave `VITE_API_BASE_URL` empty, then set `REQUIRE_EDGE_PROXY_SECRET=true` on Render.

### Local Service URLs

| Service | Loopback URL | Notes |
|---|---|---|
| **Web UI & API Gateway** | `http://127.0.0.1:8081` (or `http://localhost:8081`) | Public `/metrics` blocked (`404`); docs enabled only when `APP_ENV=development` |
| **Grafana** *(monitoring profile)* | `http://127.0.0.1:3000` | Auth enabled (`GRAFANA_ADMIN_USER` / `GRAFANA_ADMIN_PASSWORD` in `.env`) |
| **Prometheus** *(monitoring profile)* | `http://127.0.0.1:9090` | Bound strictly to loopback; 15d / 512MB TSDB retention |

---

## Security & Analytics Architecture

- **Defense in Depth:** Nginx overwrites incoming forwarding headers (`TRUSTED_PROXY_CIDRS`), enforces `limit_req` + `16k` body limits + strict CSP (`script-src 'self'`, `style-src 'self'`, `frame-ancestors 'none'`). Runtime containers run as non-root users (`10001:10001` / `101:101`) with `read_only: true` and `cap_drop: ["ALL"]`.
- **Database Role Separation:** `urladmin` runs DDL only inside one-shot `migrator`; `backend` (`shortener_app`) lacks `DELETE` on `urls`/`users`/`click_events` and cannot update `short_code` or `owner_id`; `analytics-worker` (`shortener_worker`) accesses only `click_events`; `postgres-exporter` (`shortener_monitor`) holds `pg_monitor` only with zero table access. See [SECURITY.md](SECURITY.md).
- **Analytics Isolation:** Click ingestion fails open (`0.35s` timeout) so Redis outages never block `302` redirects. Reporting queries run on dedicated bounded `analytics_db_pool` (`max_size=4` per worker, `8` global across `2` Uvicorn workers; `statement_timeout=3000ms`) gated by per-worker concurrency admission (`ANALYTICS_MAX_CONCURRENT_QUERIES=2` per worker / `4` global -> `503 Retry-After: 2`).
- **Supply-Chain & Container Posture:** Trivy `0.59.1` reports `0` HIGH/`0` CRITICAL vulnerabilities in `backend`, `analytics-worker`, `frontend`, and `postgres-exporter` runtime images, while `128` HIGH and `3` CRITICAL upstream findings remain across infrastructure/monitoring images (`postgres`, `redis`, `nginx`, `redis-exporter`, `prometheus`, `grafana`) — all documented with actual runtime exposure and mitigations in [SECURITY.md](SECURITY.md).

---

## Performance & Monitoring

Historical isolated measurements captured against a **10k-URL / 100k-click-event** benchmark stack (`url-shortener-bench`, Windows WSL2 host — never `:8081`; `ec4f6e9` load suite and Phase 10 post-SEO Lighthouse runs). These represent observed baseline behavior under isolated test hardware rather than performance guarantees across every host environment or subsequent patched container images:
- **Cached Anonymous Redirect (`c=1` keepalive):** **`5.48 ms` p50 / `9.49 ms` p95 (`157.97 rps`)**; peak **`272.52 rps`** at `c=5`.
- **Analytics Overview 30d (`100k` events):** Reduced **`74.2%`** from `1,581.89 ms` to **`407.57 ms` p50** (`19.08 ms` single-link p50).
- **Analytics Worker Sustained Drain:** **`1,285.3 events/sec`** (`0` duplicates).
- **Lighthouse (`12.6.0`):** Desktop **`100 / 100 / 100 / 100`**, Mobile **`99 / 100 / 100 / 100`** (`Perf / A11y / Best Practices / SEO`).

| Grafana System Overview (`A`) | Grafana Analytics Pipeline (`D`) | Prometheus Scrape Targets (`7/7 UP`) |
|---|---|---|
| ![Grafana System Overview](docs/screenshots/grafana-overview.png) | ![Grafana Analytics Pipeline](docs/screenshots/grafana-analytics.png) | ![Prometheus Scrape Targets](docs/screenshots/prometheus-targets.png) |

---

## Testing & Verification

Latest verified results on the latest production commits (`main` [`f1ed3bc`](https://github.com/yatinkaushik/url-shortener-platform/actions/runs/52106005362) and `deploy/free-cloud` [`6059933`](https://github.com/yatinkaushik/url-shortener-platform/actions/runs/52106508859) — **6/6 jobs passed** on both branches):

| Suite / Gate | Result |
|---|---|
| **Backend unit & integration tests** | Passed with `90%+` coverage gate in hosted CI (`f1ed3bc` / `6059933`) |
| **Frontend lint (`oxlint`)** | `0 warnings, 0 errors` (37 files) |
| **Frontend unit tests (`vitest`)** | `6 files / 29 passed` (`73.12%` local statement coverage; `axe-core` clean) |
| **Frontend production build (`vite 8.4.4`)** | `dist/assets/index-PWyQUeVY.js` (`289.91 kB` / `89.13 kB` gzip) · `index-B-3w_swz.css` (`45.45 kB` / `7.79 kB` gzip) |
| **Real-Chromium `axe-core` & responsive sweep** | `0` serious/critical violations across `16` route×theme pairs; `0` overflows across `320–1920px` guest routes and `375–1440px` dashboard/analytics views |
| **Dependency & secret scans** | `pip-audit`: `0` vulnerabilities · `npm audit --omit=dev`: `0` vulnerabilities · Dependabot: `0` open alerts · GitHub secret scanning: `0` alerts · Gitleaks full-history scan passed |
| **Observability & fresh install** | `22` Prometheus rules valid, clean export fresh install (`:18082`) & failure-injection suites passed in CI |
| **Live production UI & guest checks** | Vercel (`index-PWyQUeVY.js`): `200`, strict CSP, `0` inline styles, `0` console/page errors, dark theme persisted, `320–1280px` zero overflow, `201` shorten, `jsQR`-decoded QR match, `302` redirect, `/ready` `6/6` healthy |
| **Live security & auth checks** | Direct Render `/api/v1/auth/me` & `/api/v1/links` → `403` (`/live`, `/health`, `/ready` → `200`); Vercel `registration_mode: "open"`, register/login/logout/authenticated `/api/v1/links` → `201`/`200`; forged-header `/api/v1/shorten` → `[201, 409×9, 429]` (`Retry-After: 46`) |
| **Real-backend authenticated UI check** | Verified on isolated Docker Compose (`:18080`, zero mock APIs): `9` real clicks processed via Redis Streams → `analytics-worker` → PostgreSQL, `My Links` dashboard, avatar menu, and `Analytics` breakdowns |

See [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) for local isolated test, benchmark, backup/restore, and CI workflows ([.github/workflows/ci.yml](.github/workflows/ci.yml)).

---

## Repository Structure

```text
.
├── .github/                  # GitHub Actions CI workflow, PR & issue templates
├── backend/                  # FastAPI API, workers, SQL migrations (0001..0006), pytest suite
├── docs/
│   ├── ARCHITECTURE.md       # System diagrams, component boundaries & 9 sequence flows
│   ├── API.md                # Versioned endpoints, cookies, CSRF, headers & CLI examples
│   ├── DEPLOYMENT.md         # Local ops, backup/restore drills, prod Compose prerequisites
│   ├── CLOUD_DEPLOYMENT.md   # Zero-cost cloud guide (Vercel, Render, Neon, Upstash) & rotation
│   ├── PERFORMANCE.md        # Phase 6, 8 & 9 verified benchmarks & saturation limits
│   ├── PORTFOLIO.md          # Technical summary & architectural walkthrough reference
│   ├── SLO.md                # Provisional 30-day SLIs/SLOs & error budget policy
│   ├── adr/                  # Architecture Decision Records (0001–0015)
│   ├── runbooks/             # 16 operational incident runbooks + index
│   └── screenshots/          # Sanitized desktop, mobile, Grafana & Prometheus captures
├── frontend/                 # React 19 + Vite SPA, Vercel serverless proxy (api/proxy.js), Vitest + axe
├── infrastructure/monitoring/# Prometheus config, 22 alert/SLI rules, Grafana provisioning & 5 dashboards
├── nginx/                    # Local dev gateway (nginx.conf) & TLS-upstream prod config (nginx.prod.conf)
├── render.yaml               # Render Free Blueprint (tracks deploy/free-cloud)
├── cloud.env.example         # Cloud environment template (placeholders only)
├── scripts/                  # Secret generator & validator CLIs (init_env.py, init_cloud_env.py)
└── tests/                    # Isolated test/bench/monitoring Compose, API/E2E, Lighthouse & resilience suites
```

---

## Documentation Links

- [Architecture & Sequence Diagrams](docs/ARCHITECTURE.md) · [ADRs](docs/adr/README.md) · [HTTP API Reference](docs/API.md)
- [Performance Benchmarks](docs/PERFORMANCE.md) · [Deployment & DR](docs/DEPLOYMENT.md) · [Free Cloud Guide](docs/CLOUD_DEPLOYMENT.md) · [Security Threat Model](SECURITY.md)
- [SLOs](docs/SLO.md) · [Operational Runbooks](docs/runbooks/README.md) · [Portfolio Summary](docs/PORTFOLIO.md)
- [Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md) · [Final Project Report](PROJECT_FINAL_REPORT.md)

---

## Free-Tier Limitations, Outstanding Security Tasks & License

- **Render Free (Backend, Oregon):** `512 MB` RAM, `0.1` vCPU, `750` instance hrs/mo, `5 GB/mo` egress, spins down after `15m` idle (**`~30–60s` cold start**; `45.1s` observed live wake). `UVICORN_WORKERS=1` runs a single embedded event-driven analytics consumer.
- **Neon Free (PostgreSQL 18, Singapore):** `1 GB` storage, `100 CU-hr/mo` (~`400` active hrs/mo at `0.25 CU`), auto-suspends after `5m` idle (`0.5–2s` wake). Do **not** attach 24/7 external uptime pingers, as frequent health checks keep compute awake and deplete `CU-hr`.
- **Upstash Free (Redis TLS, Mumbai):** `1` database, `250 MB` RAM, **`500,000` commands/mo**. A `60s` readiness check cache and event-driven worker polling keep idle usage low; heavy crawler traffic can consume command quota.
- **Vercel Hobby (Frontend + Proxy):** `100 GB/mo` transfer, `1M` CDN & Function invocations/mo, `1` free WAF rate-limit rule.
- **Functional & Security Trade-offs:** Open registration is enabled for the portfolio demo without email ownership verification or password recovery (free subdomains lack custom DNS for DKIM/SPF). Standard IP-based rate limiting shares buckets across users behind the same NAT/CGNAT IP, and the fixed-window Lua limiter permits up to `2×` bursts across window boundaries. Prometheus & Grafana remain local-only (`--profile monitoring`).
- **Outstanding Security Task (Deferred):** Credential rotation for cloud environment secrets has been deferred by the project owner and remains an open operational action item. Follow [docs/CLOUD_DEPLOYMENT.md](docs/CLOUD_DEPLOYMENT.md#5-manual-credential-rotation--rollback-instructions) directly in provider dashboards when rotating.
- **License:** Licensed under the [MIT License](LICENSE) (`Copyright (c) 2026 Yatin Kaushik`).
- **Author & Attribution:** Created by **Yatin Kaushik** (`@yatinkaushik`).
