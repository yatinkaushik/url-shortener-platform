# ADR-0010: Owned-Link Positive Cache Bypass for Strict Consistency

**Status:** Accepted (Phase 5)

## Context
Anonymous links are immutable (`SELECT, INSERT` only), whereas account-owned links support mutable destination URLs, expiration changes, deactivation, and soft deletion.

## Decision
Bypass Redis positive caching (`set_cached_url`) whenever `owner_id IS NOT NULL` so authenticated links always read live PostgreSQL state, while deleting any stale cache sentinel best-effort on link updates/deletes (`delete_cache_entry`).

## Alternatives Considered
- **Distributed invalidation / short positive TTL on owned links:** Rejected to avoid serving deactivated or overwritten URLs during replication/network races or Redis outages.

## Consequences & Limitations
- Guaranteed immediate consistency on edits, deactivations, and deletes (`~5.52 ms` p50 measured locally via `db_pool`).
- Owned redirects hit PostgreSQL rather than Redis cache (`db_pool` handles `~105+ rps` single-stream locally).
