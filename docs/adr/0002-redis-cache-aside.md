# ADR-0002: Redis Cache-Aside with Single-Flight & Circuit Breaker

**Status:** Accepted (Phases 1, 3, 6, 8)

## Context
Redirect workloads are overwhelmingly read-heavy. Repeated cold cache misses or Redis outages must not cascade into PostgreSQL connection exhaustion or repeated 2-second socket timeouts.

## Decision
Use cache-aside lookup in Redis (`url:{short_code}`) embedding `{u, e, id}` JSON, bounded `30s` `SET NX EX` negative caching for missing valid-format codes, 256-stripe local single-flight locking on misses, and a per-process 2-second fail-open circuit breaker (`cache.py`).

## Alternatives Considered
- **No negative caching / direct DB pass-through:** Vulnerable to nonexistent-slug cache penetration floods.
- **Write-through only without circuit breaker:** Redis downtime stalls every redirect up to socket timeout latency.

## Consequences & Limitations
- Cached redirects serve in `~5.48 ms` p50 locally and degrade gracefully to PostgreSQL during Redis restarts.
- Negative cache `SET NX EX` prevents hiding concurrently created links, though short-lived `30s` memory churn remains bounded by Redis `allkeys-lru`.
