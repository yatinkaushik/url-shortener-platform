# URL Shortener

[![CI](https://github.com/yatinkaushik/url-shortener-platform/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/yatinkaushik/url-shortener-platform/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

A security-hardened, observable, containerized URL shortening platform built with **FastAPI**, **React 19 + Vite**, **PostgreSQL 17**, **triple-isolated Redis 7**, **Nginx**, **Prometheus**, and **Grafana**.

---

## Screenshots

| Public Shortener & QR Result (Light) | Public Shortener (Dark Theme) |
|---|---|
| ![Public Landing Light](docs/screenshots/landing-light.png) | ![Public Landing Dark](docs/screenshots/landing-dark.png) |

| Personal Links Dashboard | Click Analytics Overview |
|---|---|
| ![Authenticated Dashboard](docs/screenshots/dashboard-light.png) | ![Analytics Overview](docs/screenshots/analytics.png) |

---

## Features

- **Guest & Account Link Shortening:** Cryptographically random 7-character Base62 codes or validated custom aliases (`3–32` chars, case-sensitive, reserved-namespace protection, `409` on collision, optional `1–525600` min expiration).
- **Client-Side QR Codes & Local Guest History:** Offline PNG & sanitized SVG QR generation (`qrcode`, zero external APIs) plus opt-out `localStorage` guest history (`100`-entry cap, formula-safe CSV/JSON exports).
- **First-Party Accounts & Link Lifecycle:** Argon2id password hashing (`12–128` chars, constant-work dummy verification), opaque SHA-256 `HttpOnly` sessions, session-bound CSRF tokens, searchable/filterable link management, deactivation, and permanent soft deletion (aliases never reused).
- **Privacy-Conscious Asynchronous Click Analytics:** Bounded `BackgroundTasks` -> `redis-analytics` Streams -> dedicated consumer worker (`XAUTOCLAIM` recovery, DLQ isolation, `ON CONFLICT DO NOTHING`, retention pruning) using daily UTC-rotated HMAC visitor digests (zero raw IPs stored).
- **Modern Accessible SaaS UI:** Light / Dark / System theme support without inline `<script>` or `style={}` tags under strict CSP (`script-src 'self'`, `style-src 'self'`), responsive desktop `DataTable` & mobile card views, `axe-core` WCAG AA verified.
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

For detailed container topology, PostgreSQL schema, triple-Redis isolation rationale, and all 9 sequence diagrams, see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and [Architecture Decision Records](docs/adr/README.md).

---

## Quick Start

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

See [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) for isolated test, synthetic benchmark, backup/restore, and GitHub Actions CI workflows ([.github/workflows/ci.yml](.github/workflows/ci.yml)).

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
│   ├── PERFORMANCE.md        # Phase 6, 8 & 9 verified benchmarks & saturation limits
│   ├── PORTFOLIO.md          # Technical summary & architectural walkthrough reference
│   ├── SLO.md                # Provisional 30-day SLIs/SLOs & error budget policy
│   ├── adr/                  # Architecture Decision Records (0001–0015)
│   ├── runbooks/             # 16 operational incident runbooks + index
│   └── screenshots/          # Sanitized desktop, mobile, Grafana & Prometheus captures
├── frontend/                 # React 19 + Vite SPA, Vitest + axe tests, oxlint config
├── infrastructure/monitoring/# Prometheus config, 22 alert/SLI rules, Grafana provisioning & 5 dashboards
├── nginx/                    # Local dev gateway (nginx.conf) & TLS-upstream prod config (nginx.prod.conf)
├── scripts/init_env.py       # Cross-platform secret generator & validator CLI
└── tests/                    # Isolated test/bench/monitoring Compose, API/E2E, Lighthouse & resilience suites
```

---

## Documentation Links

- [Architecture & Sequence Diagrams](docs/ARCHITECTURE.md) · [ADRs](docs/adr/README.md) · [HTTP API Reference](docs/API.md)
- [Performance Benchmarks](docs/PERFORMANCE.md) · [Deployment & Disaster Recovery](docs/DEPLOYMENT.md) · [Security Threat Model](SECURITY.md)
- [SLOs](docs/SLO.md) · [Operational Runbooks](docs/runbooks/README.md) · [Portfolio Summary](docs/PORTFOLIO.md)
- [Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md) · [Final Project Report](PROJECT_FINAL_REPORT.md)

---

## Deployment Limitations & License

- **Local Portfolio Baseline Only:** Designed for local containerized evaluation (`127.0.0.1:8081`). Unrestricted public Internet deployment requires external HTTPS termination + HSTS (`docker-compose.prod.yml`), Redis `--requirepass`/TLS, email ownership verification/password recovery, URL phishing reputation checks, and off-host backups (see [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md#remaining-public-deployment-prerequisites)).
- **License:** Licensed under the [MIT License](LICENSE) (`Copyright (c) 2026 Yatin Kaushik`).
- **Author & Attribution:** Created by **Yatin Kaushik** (`@yatinkaushik`).
