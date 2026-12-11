# Portfolio & Technical Interview Reference (`docs/PORTFOLIO.md`)

> **Transparency Note:** Built iteratively over Phases 1–10 with AI coding assistant collaboration (`Antigravity`), with every feature, database migration, security control, benchmark, and observability rule verified locally via automated test suites and containerized runs. Zero commercial deployment, live user traffic, or fabricated business KPIs are claimed.

---

## 1. Concise Project Summaries

- **One-Line Summary:** Containerized full-stack URL shortener built with FastAPI, PostgreSQL 17, triple-isolated Redis 7, React 19 + Vite, Nginx, Prometheus, and Grafana.
- **GitHub Repository Description:** *Containerized URL shortener featuring PostgreSQL migrations, triple-isolated Redis caching/rate-limiting/streams, Argon2id sessions, privacy-conscious click analytics, Prometheus + Grafana observability, and CI workflows.*
- **Suggested GitHub Topics:** `fastapi`, `react`, `postgresql`, `redis`, `redis-streams`, `nginx`, `docker-compose`, `prometheus`, `grafana`, `url-shortener`, `application-security`, `observability`, `sre`
- **Extended / LinkedIn Summary:**
  Designed and hardened a full-stack URL shortener across 10 engineering phases—progressing from recovering broken Docker networking and database credentials to implementing least-privilege PostgreSQL roles, atomic Lua rate limiting, Argon2id + opaque server-side session authentication, custom aliases, client-side PNG/SVG QR generation, Redis Streams click analytics with daily UTC-rotated HMAC visitor estimation, isolated query admission control, Prometheus multiprocess metrics + Grafana dashboards + 16 runbooks, and GitHub Actions CI.

---

## 2. Resume Bullet Options (Grounded in Measured Outcomes)

- Engineered a containerized URL shortener (`FastAPI`, `PostgreSQL 17`, `Redis 7`, `React 19`, `Nginx`) with `6` versioned transactional SQL migrations, role separation (`urladmin`, `shortener_app`, `shortener_worker`, `shortener_monitor`), and `160` backend tests (`92.05%` coverage) + `20` frontend tests (`72.23%` statement coverage).
- Cut 30-day analytics overview p50 latency by **74.2%** (`1,581.9 ms -> 407.6 ms` at 100k synthetic events) via single-CTE SQL aggregation, covering indexes, isolated `analytics_db_pool`, and per-worker concurrency admission control, while raising Redis Streams worker throughput to **1,285.3 events/sec** with idempotent `ON CONFLICT` persistence and DLQ recovery.
- Reduced cached redirect p50 latency to **5.48 ms** (`9.49 ms` p95, **272.52 rps** peak on local WSL2 benchmark) via 2 Uvicorn workers, Nginx HTTP/1.1 upstream keepalive, striped single-flight miss coalescing, and a fail-open Redis cache circuit breaker.
- Hardened platform security against spoofed proxy headers, Lua rate-limit races, CSRF, IDOR, open local-IP redirects, and formula injection under a strict CSP (`script-src 'self'`, `style-src 'self'`) with non-root read-only containers and zero external tracking scripts.
- Built optional loopback-only observability (`Prometheus`, `Grafana` 5 dashboards, `postgres-exporter`, multi-target `redis-exporter`) with multiprocess FastAPI metrics aggregation, worker lag/PEL telemetry, structured JSON correlation (`X-Request-ID`), 22 alert/recording rules (`promtool`), SLOs, and 16 incident runbooks.

---

## 3. Two-Minute Interview Explanation

> "This is a containerized URL shortener I took from a crash-looping prototype through ten engineering phases to a hardened, observable deployment.
>
> The core stack is Nginx in front of two FastAPI/Uvicorn workers, PostgreSQL 17 as the source of truth, and React + Vite for the UI—plus three intentionally separated Redis instances: an LRU cache for immutable anonymous redirects, a non-evicting Redis for atomic Lua IP/account rate limiting, and an AOF-backed Redis Streams broker for asynchronous click analytics.
>
> One tricky engineering trade-off was keeping redirects fast while supporting mutable authenticated links and analytics. Immutable anonymous links stay cached in Redis (`5.48 ms` p50 locally) with a fail-open circuit breaker, whereas account-owned links bypass the positive cache so edits, deactivations, and soft deletes take effect immediately without stale redirects. Meanwhile, click telemetry happens in FastAPI `BackgroundTasks` with a daily-rotated HMAC visitor hash and short socket timeouts, drained by a separate least-privilege worker container (`1,285 events/sec`) so neither Redis nor slow analytical queries ever block `302` redirects.
>
> To verify everything without touching live data, all migrations, Playwright browser checks, 100k-event benchmarks, failure-injection tests, and CI workflows run strictly against isolated ephemeral stacks."

---

## 4. Five-Minute Architecture Walkthrough Outline

1. **Edge & Trust Boundary (`nginx/nginx.conf`):** Overwrites incoming `X-Real-IP` / `X-Forwarded-For` with `$remote_addr`, sets `$request_id`, enforces CSP + security headers, rate-limits `/api/v1/shorten`, `/api/v1/auth/*`, and `/{short_code}`, blocks `/metrics` (`404`), and routes reserved slugs (`api`, `login`, `dashboard`, `analytics`, etc.) to the SPA cleanly before matching the 3–32 char custom-alias regex.
2. **Backend Layers (`backend/app/`):** Strict separation between API routers (`api/`), domain logic (`services/`), repositories (`db/`), schemas (`schemas/`), and security/observability cross-cutting concerns (`core/`).
3. **Database Least Privilege (`migrate.py` & `migrations/`):** One-shot `migrator` (`urladmin`) runs advisory-locked SHA-256-verified SQL migrations `0001..0006` and reconciles 3 narrower roles (`shortener_app`, `shortener_worker`, `shortener_monitor`).
4. **Triple Redis Isolation:** Cache churn (`allkeys-lru`) never evicts rate-limit counters (`noeviction`) or trims AOF-backed click streams (`click_events`).
5. **Observability & SRE (`infrastructure/monitoring/` & `docs/runbooks/`):** Multiprocess Prometheus shards across Uvicorn workers, `postgres-exporter` via `pg_monitor` role only, multi-target `redis-exporter`, SLO burn recording rules, `promtool` unit tests, and 16 actionable runbooks.

---

## 5. Grounded Technical Interview Q&A

- **Q: Why run three separate Redis containers instead of one shared Redis with different key prefixes?**  
  *A:* Eviction and persistence policies conflict. Cache needs `allkeys-lru` so stale keys drop automatically under memory pressure, whereas rate limiting and click streams need `noeviction` so attackers cannot flush counters or lose buffered telemetry via cache churn. Running separate lightweight `redis:7-alpine` containers (`~5–11 MiB` each) isolates failure domains too: stopping cache Redis triggers our fail-open circuit breaker while fail-closed rate limiting continues protecting auth and shortening.
- **Q: Why bypass Redis positive cache for account-owned links instead of writing cache invalidation everywhere?**  
  *A:* Owned links can be edited, deactivated, soft-deleted, or have expirations altered concurrently across workers. Cache invalidation races (e.g., stale read-before-write repopulating an old URL right after a `DELETE`) are notoriously subtle. Bypassing positive cache only for `owner_id IS NOT NULL` guarantees strict read-after-write correctness while keeping anonymous hot links cached. (Best-effort cache deletion still clears any prior negative-cache sentinel.)
- **Q: How did you prevent Prometheus multiprocess metrics from over-counting or going stale across 2 Uvicorn workers?**  
  *A:* Enabled `PROMETHEUS_MULTIPROC_DIR=/tmp/prom_multiproc`, cleared the directory on container startup in `Dockerfile` before Uvicorn forks, used `multiprocess_mode="livesum"` for in-flight/DB pool gauges and `"livemax"` for the cache circuit breaker, called `mark_process_dead()` in FastAPI's `lifespan` `finally` block, and aggregated via `MultiProcessCollector` on `/metrics`. Accepted limitation: abrupt `SIGKILL` skips `mark_process_dead()`, requiring container restart to clean `/tmp/prom_multiproc`.
- **Q: Why did 4 mixed-load analytics requests fail with HTTP 503 in Phase 8, and how did Phase 9 improve it?**  
  *A:* Four concurrent `100k`-row CTE scans hit PostgreSQL simultaneously and exceeded the `3000ms` `SET LOCAL statement_timeout`. Phase 9 added a bounded per-worker `BoundedSemaphore(ANALYTICS_MAX_CONCURRENT_QUERIES=2)` with a 2s wait timeout: excess requests shed cleanly with HTTP `503` + `Retry-After: 2` (`url_shortener_analytics_admission_total{outcome="busy_rejected"}`) without wasting PG CPU or tripping statement timeouts.
