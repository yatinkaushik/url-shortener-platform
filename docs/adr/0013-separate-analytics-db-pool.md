# ADR-0013: Dedicated Bounded PostgreSQL Pool for Analytics Queries

**Status:** Accepted (Phase 8)

## Context
Multi-day analytical aggregations over `100k+` `click_events` rows are slower (`~400 ms`) than point lookups (`~5 ms`) and must never exhaust connections needed for redirects and authentication.

## Decision
Separate `analytics_db_pool` (`min_size=1`, `max_size=4`, `5s` wait timeout, `SET LOCAL statement_timeout = '3000ms'`, `work_mem = '32MB'`) from `db_pool` (`min_size=2`, `max_size=12`).

## Alternatives Considered
- **Shared single PostgreSQL pool:** Vulnerable to pool starvation during reporting traffic bursts.

## Consequences & Limitations
- Isolates redirect/auth SLA completely from analytics reporting bursts.
- Configured pool limits apply per Uvicorn worker process.
