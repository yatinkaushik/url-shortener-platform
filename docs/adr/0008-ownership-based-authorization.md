# ADR-0008: App-Enforced Ownership & Least-Privilege Column Grants

**Status:** Accepted (Phase 5)

## Context
Runtime API connections should never hold PostgreSQL superuser rights or accidental bulk-delete capabilities over user accounts, URLs, or click telemetry.

## Decision
Run `backend` strictly as `shortener_app` with `SELECT`/`INSERT` and column-level `UPDATE` exclusions (`short_code`, `owner_id`, `id`, `created_at` immutable) and zero `DELETE` on `urls`/`users`/`click_events`, while enforcing per-user authorization (`WHERE owner_id = %s`) in parameterized repository queries.

## Alternatives Considered
- **PostgreSQL Row-Level Security (RLS) per user:** Deferred to avoid `SET LOCAL app.current_user_id` session state management across connection pool reuse and keep queries straightforward.

## Consequences & Limitations
- Prevents runtime SQL escalation (DDL, user/link hard deletion, or ownership hijacking); uniform `404` conceals existence across accounts.
- Row isolation relies on application query predicates until/unless RLS is enabled later.
