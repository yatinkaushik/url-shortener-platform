# Architecture Decision Records (ADRs)

| ID | Title | Status |
|---|---|---|
| [0001](0001-postgresql-source-of-truth.md) | PostgreSQL as Authoritative Source of Truth | Accepted |
| [0002](0002-redis-cache-aside.md) | Redis Cache-Aside with Single-Flight & Circuit Breaker | Accepted |
| [0003](0003-atomic-redis-rate-limiting.md) | Atomic Redis Lua Rate Limiting & Fail-Closed/Open Split | Accepted |
| [0004](0004-three-redis-instance-isolation.md) | Three Separate Redis Instances for Cache, Rate Limit, and Streams | Accepted |
| [0005](0005-versioned-sql-migrations.md) | Custom Advisory-Locked SQL Migration Runner over Alembic | Accepted |
| [0006](0006-opaque-server-side-sessions.md) | Opaque Server-Side PostgreSQL Sessions over JWTs | Accepted |
| [0007](0007-argon2id-password-hashing.md) | Argon2id Password Hashing with Constant-Work Dummy Verify | Accepted |
| [0008](0008-ownership-based-authorization.md) | App-Enforced Ownership & Least-Privilege Column Grants | Accepted |
| [0009](0009-immutable-aliases-soft-deletion.md) | Permanent Alias Non-Reuse & Soft Deletion | Accepted |
| [0010](0010-owned-link-cache-bypass.md) | Owned-Link Positive Cache Bypass for Strict Consistency | Accepted |
| [0011](0011-redis-streams-analytics-pipeline.md) | Redis Streams + Dedicated Consumer Worker for Click Analytics | Accepted |
| [0012](0012-privacy-conscious-visitor-estimation.md) | Daily UTC-Rotated HMAC Visitor Pseudonymization | Accepted |
| [0013](0013-separate-analytics-db-pool.md) | Dedicated Bounded PostgreSQL Pool for Analytics Queries | Accepted |
| [0014](0014-bounded-analytics-admission-control.md) | Bounded Per-Worker Concurrency Admission Control on Analytics | Accepted |
| [0015](0015-optional-monitoring-profile.md) | Optional Loopback Compose Monitoring Profile (No cAdvisor Socket) | Accepted |
