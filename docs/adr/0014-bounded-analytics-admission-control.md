# ADR-0014: Bounded Per-Worker Concurrency Admission Control on Analytics

**Status:** Accepted (Phase 9)

## Context
Phase 8 mixed-load testing showed 4 concurrent `100k`-row overview queries racing inside PostgreSQL simultaneously and hitting `3000ms` statement timeouts (`4` HTTP `503`s out of `1,100` requests).

## Decision
Gate analytical PostgreSQL executions in `analytics_query.py` with a per-worker `BoundedSemaphore(ANALYTICS_MAX_CONCURRENT_QUERIES=2)` and `2.0s` acquisition timeout (`ANALYTICS_ADMISSION_TIMEOUT_SECONDS`), shedding excess bursts gracefully with HTTP `503` + `Retry-After: 2` while recording `url_shortener_analytics_admission_total`.

## Alternatives Considered
- **Raising PostgreSQL `statement_timeout` blindly:** Rejected because queuing more heavy scans worsens I/O contention for redirects.

## Consequences & Limitations
- Eliminated `statement_timeout` thrashing under `mixed_workload_c10` (`0.0%` errors observed under Monitoring ON; clean `503 Retry-After: 2` shedding under contention).
- Semaphore is per Uvicorn worker process (`2 * 2 = 4` max concurrent scans total across 2 workers) rather than globally coordinated across processes.
