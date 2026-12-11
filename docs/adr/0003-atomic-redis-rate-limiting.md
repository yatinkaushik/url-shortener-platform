# ADR-0003: Atomic Redis Lua Rate Limiting & Fail-Closed/Open Split

**Status:** Accepted (Phase 3)

## Context
The initial prototype used separate Redis `INCR` followed by `EXPIRE` calls and trusted raw client `X-Forwarded-For` headers with per-short-code keys—creating race conditions (`TTL=-1`), IP spoofing bypasses, and enumeration bypasses.

## Decision
Enforce fixed-window counters inside a single atomic Redis Lua script (self-healing `ttl < 0`), normalize client IP strictly inside `TRUSTED_PROXY_CIDRS` after Nginx overwrites forwarding headers, drop `short_code` from redirect limit keys, and split failure modes: **fail closed (`503`)** on writes/auth/APIs vs. **fail open** on redirects (protected by Nginx `limit_req`).

## Alternatives Considered
- **In-process Python memory limiters:** Cannot coordinate across 2+ Uvicorn workers.
- **Failing closed on redirects:** Would break public link resolution during transient rate-limit Redis restarts.

## Consequences & Limitations
- Eliminates race conditions and spoofing bypasses across multi-worker Uvicorn processes.
- Known fixed-window limitation: up to `2x` threshold burst is mathematically possible across exact window boundaries.
