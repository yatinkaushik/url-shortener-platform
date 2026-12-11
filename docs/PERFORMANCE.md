# Performance Engineering & Scalability Benchmarks (`docs/PERFORMANCE.md`)

All measurements below were executed exclusively against **isolated benchmark containers** (`url-shortener-bench`, `http://127.0.0.1:18080`, `tests/nginx.bench.conf`), never against primary deployment `:8081`. Primary rate limits remain strictly enforced on `:8081`.

---

## 1. Test Hardware & Environment

- **Host Machine:** Windows 11/Docker Desktop `29.5.3` (WSL2 Linux engine), `12` logical processors, `16,108 MiB` physical RAM (WSL2 container cap `7.622 GiB`).
- **Topology:** `nginx:alpine` (2 workers, HTTP/1.1 upstream keepalive) -> `backend` FastAPI + Uvicorn (2 workers, `DB_POOL_MAX_SIZE=12`, `ANALYTICS_DB_POOL_MAX_SIZE=4`) -> `postgres:17-alpine` + triple `redis:7-alpine` (`cache`, `ratelimit`, `analytics`) + `analytics-worker`.
- **Benchmark Harness:** [tests/benchmark_phase8.py](../tests/benchmark_phase8.py), [tests/generate_synthetic_data.py](../tests/generate_synthetic_data.py) (seed `20261210`), [tests/profile_phase8.py](../tests/profile_phase8.py), and [tests/run_lighthouse_phase8.py](../tests/run_lighthouse_phase8.py).

---

## 2. Historical vs. Optimized Measurements (`10k` URLs / `100k` Events, Phase 6 -> Phase 8)

All Phase 8 benchmarks used an isolated **10,000-URL / 100,000-click-event** synthetic PostgreSQL dataset (`30 MB` `click_events`, `38 MB` DB total) at commit `ec4f6e9`.

| Metric | Phase 6/Pre-Opt Baseline | Phase 8 Optimized (`ec4f6e9`) | Delta | Engineering Change |
|---|---:|---:|---:|---|
| Cached anon redirect `c=1` keepalive (`15s`) | `7.37 ms` p50 / `11.70 ms` p95 (`120.27 rps`) | **`5.48 ms` p50 / `9.49 ms` p95 (`157.97 rps`)** | **`-25.6%` p50 / `+31.3%` rps** | Single-worker `1` -> **2 Uvicorn workers**, Nginx upstream `keepalive 64` + `gzip`, `lru_cache` IP/UA parsing, pre-parsed `Settings` CIDRs |
| Peak cached redirect throughput (`15s` steady) | `212.06 rps` (`c=10`) | **`272.52 rps` (`c=5`)** | **`+28.5%`** | Eliminated GIL single-worker ceiling and hot-path `ipaddress` / regex allocations |
| Analytics Overview 30d HTTP (`c=1`, 100k events) | `1,581.89 ms` p50 (`1,771 ms` p95) | **`407.57 ms` p50 (`478.23 ms` p95)** | **`-74.2%`** | Consolidated `6` sequential SQL scans into a single `WITH filtered AS MATERIALIZED` CTE + covering index [0006_performance_indexes.sql](../backend/migrations/0006_performance_indexes.sql) |
| Individual Link Analytics 30d (`c=1`) | `57.01 ms` p50 | **`19.08 ms` p50 (`33.36 ms` p95)** | **`-66.5%`** | Index `idx_click_events_url_occurred_incl` covering filter & grouping columns |
| Analytics Worker sustained burst (`2,000` events) | `995.5 events/sec` | **`1,285.3 events/sec` (`0` duplicates)** | **`+29.1%`** | Raised `ANALYTICS_BATCH_SIZE=500`, throttled `XAUTOCLAIM` interval, multi-batch drain loop |
| Mixed realistic workload (`c=10`, 75% redirect / 10% shorten / 10% links / 5% analytics) | `p95: 3,965.2 ms`, `0.0%` | `p95: 190.47 ms`, `0.36%` (`4` PG `statement_timeout` `503`s out of `1,100`) | **`-95.2%` p95** | Resolved in Phase 9 via bounded `ANALYTICS_MAX_CONCURRENT_QUERIES=2` admission semaphore |
| Lighthouse (`12.6.0`, 3-run median) | Phase 8: Desktop `100 / 100 / 100 / 82`, Mobile `97 / 100 / 100 / 82` | Phase 10: Desktop **`100 / 100 / 100 / 100`**, Mobile **`99 / 100 / 100 / 100`** (`Perf/A11y/BP/SEO`, CLS `0`) | **SEO `+18`, Mobile Perf `+2`** | Added `<meta name="description">`, `robots.txt`, static `/assets/` `immutable` cache + Nginx `gzip` + lazy-loaded charts & QR modules |

---

## 3. Phase 9 Monitoring Overhead Benchmark (`1k` URLs / `100k` Events, Monitoring OFF vs ON)

Executed on isolated `url-shortener-bench` comparing core stack alone (`--profile` disabled) vs full Prometheus (`15s` scrape), Grafana, `postgres-exporter`, and `redis-exporter` active (`acc8c1f`):

| Scenario | Monitoring OFF | Monitoring ON | Observation |
|---|---|---|---|
| Cached redirect `c=1` keepalive (`200` reqs) | `110.75 rps` / `6.09 ms` p50 / `10.36 ms` p95 | `138.62 rps` / `4.79 ms` p50 / `6.79 ms` p95 | Zero measurable latency regression (within localhost jitter) |
| Steady load `redirect_c1` (`15s`) | `126.21 rps` / `7.16 ms` p50 / `12.24 ms` p95 | `164.64 rps` / `5.48 ms` p50 / `8.61 ms` p95 | `0.0%` errors |
| Steady load `redirect_c10` (`15s`) | `184.18 rps` / `44.42 ms` p50 / `77.97 ms` p95 | `265.79 rps` / `33.35 ms` p50 / `53.36 ms` p95 | `0.0%` errors |
| Analytics Overview 30d (`c=1`, 100k events) | `2.36 rps` / `400.83 ms` p50 / `475.66 ms` p95 | `2.44 rps` / `372.27 ms` p50 / `438.44 ms` p95 | Within `< 500 ms` goal |
| Mixed workload `c=10` (`~16s`) | `73.56 rps` / `15.67 ms` p50 / `581.03 ms` p95 / `0.5%` (`6` clean admission `503`s) | `71.58 rps` / `23.15 ms` p50 / `846.50 ms` p95 / `0.0%` errors | Admission control prevented PostgreSQL statement-timeout failures (`0` timeouts) |
| Monitoring memory footprint (primary idle) | `0 MiB` (`4` services stopped) | **`114.76 MiB`** total (`Prom 29.2 + Graf 68.0 + PG Exp 7.1 + Redis Exp 10.4 MiB`) | Fits comfortably under host RAM budget |

---

## 4. Saturation Limits, Skipped Scenarios & Honest Caveats

- **1,000,000-Event Benchmark Skipped:** Deliberately omitted on this `16 GiB` Windows host (`~2.1–5.6 GiB` free physical RAM depending on WSL2/Docker allocation) to avoid host memory exhaustion.
- **CPU / Concurrency Knee:** Redirect throughput on localhost WSL2 Docker peaks around `c=5..10` (`~254–273 rps`) and saturates CPU/event-loop switching at `c=25..50` (`~187–194 rps`, p50 `89–94 ms`). External clients will additionally incur network WAN RTT.
- **Per-Worker Pools & Semaphores:** With `UVICORN_WORKERS=2`, `DB_POOL_MAX_SIZE=12`, `ANALYTICS_DB_POOL_MAX_SIZE=4`, and `ANALYTICS_MAX_CONCURRENT_QUERIES=2` are enforced per worker process (`<= 32` backend connections + worker + exporter, safely under default PG `100` `max_connections`).
- **Benchmark Data Policy:** Synthetic measurements quantify isolated container pipeline limits on local hardware; they are **not** extrapolated into unsupported daily active user or enterprise SLA guarantees.
