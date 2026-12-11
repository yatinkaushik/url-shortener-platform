# ADR-0011: Redis Streams + Dedicated Consumer Worker for Click Analytics

**Status:** Accepted (Phase 6)

## Context
Synchronous PostgreSQL `INSERT` per redirect would degrade hot-path redirect p95 latency and couple public link availability to analytical write locks.

## Decision
Buffer click telemetry via bounded `BackgroundTasks` (`MAX_PENDING_INGEST_TASKS = 2000`) -> `redis-analytics` Stream (`XADD` with `0.35s` timeout, `MAXLEN ~ 50000`) -> dedicated `analytics-worker` consumer group (`XREADGROUP` + `XAUTOCLAIM` + idempotent `ON CONFLICT (event_id) DO NOTHING` batch inserts + DLQ).

## Alternatives Considered
- **Kafka / RabbitMQ / Celery:** Rejected as excessive operational/memory overhead for this container footprint.
- **Synchronous DB write on redirect:** Rejected to protect `302` latency and availability.

## Consequences & Limitations
- Redirect latency remains unaffected by analytics DB load (`~5.48 ms` p50) and fails open cleanly if `redis-analytics` stops.
- Abrupt `SIGKILL` of Uvicorn drops in-memory `BackgroundTasks` before `XADD`; `~50k` stream cap drops oldest buffered entries if the worker stays stopped through prolonged spikes.
