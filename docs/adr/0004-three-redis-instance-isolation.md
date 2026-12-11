# ADR-0004: Three Separate Redis Instances for Cache, Rate Limit, and Streams

**Status:** Accepted (Phases 5–6)

## Context
URL caching requires `allkeys-lru` eviction when filled, whereas rate-limit counters and analytics click streams must never lose active enforcement keys or buffered click events because of cache pressure.

## Decision
Run three isolated lightweight `redis:7-alpine` services: `redis` (`128MB`, `allkeys-lru`), `redis-ratelimit` (`64MB`, `noeviction`, no persistence), and `redis-analytics` (`64MB`, `noeviction`, AOF enabled), sharing one multi-target `redis-exporter`.

## Alternatives Considered
- **Single Redis DB with logical DB indexes (`db0`, `db1`, `db2`):** Rejected because `maxmemory` and `maxmemory-policy` are global per Redis server process, not per logical DB.

## Consequences & Limitations
- Prevents cache floods from evicting security counters and decouples failure blasts across features.
- Adds two tiny Redis containers (`~4–11 MiB` idle RSS each).
