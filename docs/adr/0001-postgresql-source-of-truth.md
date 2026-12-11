# ADR-0001: PostgreSQL as Authoritative Source of Truth

**Status:** Accepted (Phases 1–2)

## Context
A URL shortener requires strict global uniqueness on short codes/aliases, transactional persistence for accounts, sessions, and ownership, and bounded analytical querying.

## Decision
Use PostgreSQL 17 with `psycopg` 3 synchronous pooled connections as the sole authoritative store for URLs, accounts, sessions, and click events, while treating Redis strictly as a disposable/ephemeral performance and buffering tier.

## Alternatives Considered
- **Redis as primary database:** Rejected due to durability trade-offs, limited relational querying for pagination/ownership/analytics, and memory cost.
- **NoSQL document store:** Rejected to keep strong unique constraints, foreign keys, and transactional migrations without adding ORM or schema complexity.

## Consequences & Limitations
- Guaranteed ACID uniqueness on `short_code`, normalized `email`, `token_hash`, and `click_events.event_id`.
- Single primary DB node bounds write throughput; horizontal write scaling beyond one node would require partitioning or read replicas.
