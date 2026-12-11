# ADR-0005: Custom Advisory-Locked SQL Migration Runner over Alembic

**Status:** Accepted (Phase 2)

## Context
The backend uses direct `psycopg` SQL without SQLAlchemy ORM models, and needed safe adoption of a pre-existing production-like schema (`urlshortener` with live records) plus migration drift detection.

## Decision
Implement a lightweight, transactional SQL migration runner (`backend/app/db/migrate.py`) backed by `schema_migrations`, SHA-256 checksum verification, PostgreSQL `pg_advisory_lock`, schema validation before baseline `0001` adoption, and least-privilege role reconciliation via a one-shot `migrator` service.

## Alternatives Considered
- **Alembic + SQLAlchemy:** Rejected to avoid introducing an unused ORM layer solely for DDL versioning.

## Consequences & Limitations
- Minimal runtime dependencies, deterministic checksum enforcement, and explicit privilege provisioning in one container before app startup.
- Trade-off: forward-only handwritten SQL migrations (`rollback` scripts are manual).
