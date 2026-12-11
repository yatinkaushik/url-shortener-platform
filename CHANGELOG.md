# Changelog

All notable engineering milestones across Phases 1–10 of the URL Shortener repository.

## [Unreleased / Phase 10] — CI/CD, Deployment Readiness & Documentation
- Added GitHub Actions workflow ([.github/workflows/ci.yml](.github/workflows/ci.yml)) covering Python/Node quality, Prometheus/Grafana validation, Gitleaks secret scanning, Compose checks, isolated E2E, and clean-export fresh installation smoke tests.
- Added cross-platform secret bootstrap CLI ([scripts/init_env.py](scripts/init_env.py)), production-style Compose override ([docker-compose.prod.yml](docker-compose.prod.yml)), and TLS-ready Nginx config ([nginx/nginx.prod.conf](nginx/nginx.prod.conf)).
- Fixed `os.environ.get("TEMP")` Linux portability across benchmark/resilience scripts using `tempfile.gettempdir()`.
- Added `<meta name="description">` and private-route `robots.txt` (`frontend/public/robots.txt`) for Lighthouse SEO compliance without exposing protected routes.
- Hardened `frontend/.dockerignore`, removed unused Vite starter boilerplate assets, and added governance (`CONTRIBUTING.md`, PR/issue templates) + complete documentation (`docs/ARCHITECTURE.md`, `docs/adr/0001..0015`, `docs/API.md`, `docs/PERFORMANCE.md`, `docs/DEPLOYMENT.md`, `docs/PORTFOLIO.md`, `PROJECT_FINAL_REPORT.md`).

## [Phase 9] — Observability, Prometheus, Grafana & Reliability Engineering (`acc8c1f`)
- Added optional `--profile monitoring` stack (`Prometheus` v3.2.1, `Grafana` 11.5.2 with 5 provisioned dashboards `A`–`E`, `postgres-exporter` with `pg_monitor` role `shortener_monitor`, multi-target `redis-exporter`).
- Added multiprocess backend HTTP/cache/DB/security/analytics metrics, worker `:9101` metrics server, trusted-proxy `X-Request-ID` JSON logs, gateway `/metrics` `404` isolation, bounded analytics concurrency admission control, `docs/SLO.md`, and 16 operational runbooks.

## [Phase 8] — Performance Engineering, Load Testing & Scalability (`ec4f6e9`)
- Consolidated 6 sequential analytics SQL scans into one `MATERIALIZED` CTE (`0006_performance_indexes.sql`), cutting 100k-event overview latency by 74.2% (`407.57 ms` p50).
- Added 2 Uvicorn workers, Nginx HTTP/1.1 keepalive + gzip + immutable `/assets/` caching, striped miss coalescing, isolated `analytics_db_pool`, and 2s fail-open cache circuit breaker (`5.48 ms` cached redirect p50, `1285.3 events/s` worker throughput).

## [Phase 7] — SaaS UI/UX, Design System & Accessibility (`f4167cc`)
- Built semantic Light/Dark/System token themes, accessible primitive component library (`Dialog`, `ConfirmationDialog`, `DataTable`, collapsible sidebar), lazy bundle splitting (`255.80 kB`), and WCAG AA `axe-core` verification (`0` critical/serious violations).

## [Phase 6] — Privacy-Conscious Click Analytics & Reporting (`83b105c`)
- Added migration `0005_click_analytics_events.sql`, dedicated `shortener_worker` role, `redis-analytics` stream consumer with `XAUTOCLAIM` & DLQ, daily UTC-rotated HMAC visitor estimation, and formula-safe CSV/JSON exports.

## [Phase 5] — Authentication, Sessions & Link Ownership (`d1b1905`)
- Added migration `0004_auth_sessions_and_link_ownership.sql`, Argon2id password hashing, opaque server-side sessions (`HttpOnly`), session-bound CSRF protection, `redis-ratelimit` isolation, owned-link cache bypass, and personal link dashboard.

## [Phase 4] — Custom Aliases, QR Codes & Local History (`2d28f55`)
- Added migration `0003_support_custom_aliases.sql`, reserved-namespace & collision (`409`) handling, client-side PNG/sanitized-SVG QR generation (`qrcode`), and `localStorage` history with formula-safe CSV export.

## [Phase 3] — Security Hardening & Abuse Prevention (`841aa74`)
- Replaced `INCR`+`EXPIRE` with atomic Redis Lua rate limiting, closed proxy header spoofing, added syntactic local/private destination URL validation, negative caching, least-privilege `shortener_app` role, strict CSP headers, and hardened non-root `read_only` containers.

## [Phase 2] — Migrations & Engineering Foundation (`30c50fc`)
- Introduced advisory-locked versioned SQL migration runner (`0001`–`0002`), separated backend layers, validated configuration, pinned Docker targets, and `pytest` baseline.

## [Phase 1 / 1.1] — Restoration & Port Conflict Resolution (`7da97cb`)
- Resolved credential, pool lifecycle, frontend API relative routing, Nginx regex, and host `:8080` port conflicts cleanly on `127.0.0.1:8081` while preserving all original database records.
