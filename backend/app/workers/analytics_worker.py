import argparse
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import logging
import os
from pathlib import Path
import signal
import threading
import time
from typing import Iterable, Optional
from uuid import UUID

from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Gauge, Histogram, generate_latest
import psycopg
import redis

from app.core.config import settings
from app.core.logging import configure_logging, sanitize_log_value
from app.db.analytics_repository import (
    insert_click_events_batch,
    prune_expired_click_events_before,
)
from app.services.analytics_ingest import (
    clear_analytics_wakeup,
    notify_analytics_consumer,
    wait_for_analytics_event,
)

configure_logging(
    service_name="analytics_worker",
    log_format=settings.LOG_FORMAT,
    log_level=settings.LOG_LEVEL,
)
logger = logging.getLogger("url_shortener.worker")

HEARTBEAT_FILE = Path("/tmp/analytics_worker.heartbeat")
VALID_DEVICES = frozenset({"Desktop", "Mobile", "Tablet", "Bot", "Other"})

worker_registry = CollectorRegistry()

WORKER_EVENTS_PROCESSED_TOTAL = Counter(
    "url_shortener_analytics_worker_events_processed_total",
    "Click events handled by the analytics stream consumer by result.",
    ["result"],
    registry=worker_registry,
)
WORKER_BATCHES_TOTAL = Counter(
    "url_shortener_analytics_worker_batches_total",
    "Analytics worker PostgreSQL batch persistence attempts by outcome.",
    ["outcome"],
    registry=worker_registry,
)
WORKER_BATCH_DURATION_SECONDS = Histogram(
    "url_shortener_analytics_worker_batch_duration_seconds",
    "Duration of analytics worker DB batch writes in seconds.",
    buckets=(0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0),
    registry=worker_registry,
)
WORKER_RETRIES_TOTAL = Counter(
    "url_shortener_analytics_worker_retries_total",
    "Retries recorded by the analytics stream worker after transient DB errors.",
    registry=worker_registry,
)
WORKER_PRUNED_ROWS_TOTAL = Counter(
    "url_shortener_analytics_worker_pruned_rows_total",
    "Expired click_events rows deleted by bounded retention pruning.",
    registry=worker_registry,
)
WORKER_PRUNE_DURATION_SECONDS = Histogram(
    "url_shortener_analytics_worker_prune_duration_seconds",
    "Duration of retention pruning batches in seconds.",
    buckets=(0.005, 0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0),
    registry=worker_registry,
)
WORKER_UP = Gauge(
    "url_shortener_analytics_worker_up",
    "1 when the analytics stream consumer loop is active.",
    registry=worker_registry,
)
WORKER_LAST_HEARTBEAT_TS = Gauge(
    "url_shortener_analytics_worker_last_heartbeat_timestamp_seconds",
    "Unix timestamp of the latest analytics worker main-loop heartbeat.",
    registry=worker_registry,
)
STREAM_LENGTH = Gauge(
    "url_shortener_analytics_stream_length",
    "Current entries retained in the primary analytics Redis Stream.",
    registry=worker_registry,
)
STREAM_PENDING = Gauge(
    "url_shortener_analytics_stream_pending_messages",
    "Unacknowledged PEL entries in the analytics consumer group.",
    registry=worker_registry,
)
STREAM_PENDING_OLDEST_AGE_SECONDS = Gauge(
    "url_shortener_analytics_stream_pending_oldest_age_seconds",
    "Idle age in seconds of the oldest unacknowledged message in the analytics PEL.",
    registry=worker_registry,
)
STREAM_CONSUMER_LAG = Gauge(
    "url_shortener_analytics_stream_consumer_lag",
    "Consumer group lag reported by Redis XINFO GROUPS when available.",
    registry=worker_registry,
)
DLQ_LENGTH = Gauge(
    "url_shortener_analytics_dlq_length",
    "Current entries in the analytics dead-letter stream.",
    registry=worker_registry,
)


def start_worker_metrics_server(port: int) -> Optional[ThreadingHTTPServer]:
    """Start an internal-only HTTP metrics endpoint for Prometheus scraping."""
    if port <= 0:
        return None

    class _MetricsHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/metrics":
                payload = generate_latest(worker_registry)
                self.send_response(200)
                self.send_header("Content-Type", CONTENT_TYPE_LATEST)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
            elif self.path in {"/health", "/live"}:
                body = b'{"status":"healthy"}\n'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_response(404)
                self.end_headers()

        def log_message(self, format: str, *args) -> None:  # noqa: A002
            return

    class _ReusableHTTPServer(ThreadingHTTPServer):
        allow_reuse_address = True

    server = _ReusableHTTPServer(("0.0.0.0", port), _MetricsHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, name="worker-metrics-http", daemon=True)
    thread.start()
    logger.info("Analytics worker metrics HTTP server listening on 0.0.0.0:%d/metrics", port)
    return server


def parse_stream_event(fields: dict[str, str]) -> dict:
    """Validate and normalize a Redis Stream click event payload before DB insert."""
    event_id = UUID(str(fields["event_id"]))
    url_id = int(fields["url_id"])
    if url_id <= 0:
        raise ValueError("url_id must be positive")

    raw_ts = str(fields["occurred_at"])
    occurred_at = datetime.fromisoformat(raw_ts)
    if occurred_at.tzinfo is None:
        occurred_at = occurred_at.replace(tzinfo=timezone.utc)
    else:
        occurred_at = occurred_at.astimezone(timezone.utc)

    visitor_hash = str(fields["visitor_hash"]).strip().lower()
    if len(visitor_hash) != 64 or any(c not in "0123456789abcdef" for c in visitor_hash):
        raise ValueError("visitor_hash must be 64-char hex")

    referrer_host = sanitize_log_value(str(fields.get("referrer_host") or "Direct / Unknown"), max_len=128)
    if not referrer_host:
        referrer_host = "Direct / Unknown"

    browser = sanitize_log_value(str(fields.get("browser") or "Unknown"), max_len=32) or "Unknown"
    os_name = sanitize_log_value(str(fields.get("os") or "Unknown"), max_len=32) or "Unknown"
    device = str(fields.get("device") or "Other").strip()
    if device not in VALID_DEVICES:
        device = "Other"
    is_bot = str(fields.get("is_bot", "0")).strip().lower() in {"1", "true", "yes"}

    return {
        "event_id": event_id,
        "url_id": url_id,
        "occurred_at": occurred_at,
        "visitor_hash": visitor_hash,
        "referrer_host": referrer_host,
        "browser": browser,
        "os": os_name,
        "device": device,
        "is_bot": is_bot,
    }


def _touch_heartbeat(path: Path = HEARTBEAT_FILE) -> None:
    try:
        path.write_text(str(time.time()), encoding="utf-8")
    except Exception:
        pass


class AnalyticsWorker:
    """Dedicated non-root Redis Streams consumer persisting idempotent click events."""

    def __init__(
        self,
        *,
        db_conninfo: Optional[str] = None,
        analytics_redis_url: Optional[str] = None,
        consumer_name: Optional[str] = None,
        metrics_port: int = 0,
        idle_poll_seconds: Optional[float] = None,
        backlog_metrics_enabled: Optional[bool] = None,
    ) -> None:
        self.db_conninfo = db_conninfo or settings.worker_database_conninfo
        self.redis_url = analytics_redis_url or settings.effective_analytics_redis_url
        self.consumer_name = consumer_name or f"worker-{os.getpid()}"
        self.metrics_port = metrics_port
        self.idle_poll_seconds = (
            float(idle_poll_seconds)
            if idle_poll_seconds is not None
            else float(settings.ANALYTICS_WORKER_POLL_INTERVAL_SECONDS)
        )
        self.backlog_metrics_enabled = (
            bool(backlog_metrics_enabled)
            if backlog_metrics_enabled is not None
            else bool(settings.ANALYTICS_BACKLOG_METRICS_ENABLED)
        )
        self.stream_name = settings.ANALYTICS_STREAM_NAME
        self.dlq_name = settings.ANALYTICS_DLQ_STREAM_NAME
        self.group_name = settings.ANALYTICS_CONSUMER_GROUP
        self.batch_size = settings.ANALYTICS_BATCH_SIZE
        self.claim_idle_ms = settings.ANALYTICS_CLAIM_IDLE_MS
        self.max_retries = settings.ANALYTICS_MAX_RETRIES
        self._retry_counts: dict[str, int] = {}
        self._last_prune_ts = 0.0
        self._last_reclaim_ts = 0.0
        self._last_metrics_refresh_ts = 0.0
        self._metrics_server: Optional[ThreadingHTTPServer] = None
        self.stop_requested = False

        self.redis_conn = redis.Redis.from_url(
            self.redis_url,
            decode_responses=True,
            socket_connect_timeout=settings.effective_redis_socket_timeout_seconds,
            socket_timeout=max(settings.effective_redis_socket_timeout_seconds, 5.0),
        )
        self.db_conn: Optional[psycopg.Connection] = None

    def _ensure_db(self) -> psycopg.Connection:
        if self.db_conn is None or self.db_conn.closed:
            self.db_conn = psycopg.connect(
                self.db_conninfo,
                connect_timeout=settings.DB_CONNECT_TIMEOUT_SECONDS,
            )
        return self.db_conn

    def ensure_group(self) -> None:
        try:
            self.redis_conn.xgroup_create(
                name=self.stream_name,
                groupname=self.group_name,
                id="0",
                mkstream=True,
            )
            logger.info("Initialized Redis consumer group %s on %s", self.group_name, self.stream_name)
        except redis.ResponseError as exc:
            if "BUSYGROUP" not in str(exc):
                raise

    def _send_to_dlq(self, msg_id: str, fields: dict[str, str], reason: str) -> None:
        payload = {
            "original_id": msg_id,
            "reason": sanitize_log_value(reason, max_len=120),
            "event_id": sanitize_log_value(str(fields.get("event_id", "")), max_len=64),
            "url_id": sanitize_log_value(str(fields.get("url_id", "")), max_len=32),
        }
        try:
            self.redis_conn.xadd(
                self.dlq_name,
                payload,
                maxlen=settings.ANALYTICS_DLQ_MAXLEN,
                approximate=True,
            )
        except Exception as exc:
            logger.warning("Failed to record DLQ entry %s: %s", msg_id, type(exc).__name__)
        self.redis_conn.xack(self.stream_name, self.group_name, msg_id)
        self._retry_counts.pop(msg_id, None)

    def _process_messages(self, entries: list[tuple[str, dict[str, str]]]) -> int:
        if not entries:
            return 0

        valid_items: list[tuple[str, dict[str, str], dict]] = []
        for msg_id, fields in entries:
            try:
                parsed = parse_stream_event(fields)
                valid_items.append((msg_id, fields, parsed))
            except Exception as exc:
                logger.warning("Dropping malformed stream entry %s to DLQ: %s", msg_id, type(exc).__name__)
                WORKER_EVENTS_PROCESSED_TOTAL.labels(result="malformed").inc()
                self._send_to_dlq(msg_id, fields, f"malformed:{type(exc).__name__}")

        if not valid_items:
            return 0

        conn = self._ensure_db()
        batch_start = time.perf_counter()
        try:
            insert_click_events_batch(conn, [item[2] for item in valid_items])
            conn.commit()
            acked_ids = [item[0] for item in valid_items]
            self.redis_conn.xack(self.stream_name, self.group_name, *acked_ids)
            for mid in acked_ids:
                self._retry_counts.pop(mid, None)
            WORKER_BATCHES_TOTAL.labels(outcome="committed").inc()
            WORKER_EVENTS_PROCESSED_TOTAL.labels(result="persisted").inc(len(acked_ids))
            WORKER_BATCH_DURATION_SECONDS.observe(max(0.0, time.perf_counter() - batch_start))
            return len(acked_ids)
        except psycopg.IntegrityError as exc:
            conn.rollback()
            WORKER_BATCHES_TOTAL.labels(outcome="row_isolated").inc()
            logger.warning("Batch integrity error (%s); isolating row-by-row", type(exc).__name__)
            committed = 0
            for msg_id, fields, parsed in valid_items:
                try:
                    insert_click_events_batch(conn, [parsed])
                    conn.commit()
                    self.redis_conn.xack(self.stream_name, self.group_name, msg_id)
                    self._retry_counts.pop(msg_id, None)
                    committed += 1
                    WORKER_EVENTS_PROCESSED_TOTAL.labels(result="persisted").inc()
                except psycopg.IntegrityError as row_exc:
                    conn.rollback()
                    WORKER_EVENTS_PROCESSED_TOTAL.labels(result="integrity_dlq").inc()
                    self._send_to_dlq(msg_id, fields, f"integrity:{type(row_exc).__name__}")
            WORKER_BATCH_DURATION_SECONDS.observe(max(0.0, time.perf_counter() - batch_start))
            return committed
        except psycopg.Error as exc:
            WORKER_BATCHES_TOTAL.labels(outcome="pg_error").inc()
            WORKER_BATCH_DURATION_SECONDS.observe(max(0.0, time.perf_counter() - batch_start))
            try:
                conn.rollback()
            except Exception:
                pass
            if isinstance(exc, (psycopg.OperationalError, psycopg.InterfaceError)) or conn.closed:
                try:
                    conn.close()
                except Exception:
                    pass
                self.db_conn = None
            logger.error("Transient PostgreSQL worker failure: %s", type(exc).__name__)
            for msg_id, fields, _parsed in valid_items:
                attempts = self._retry_counts.get(msg_id, 0) + 1
                self._retry_counts[msg_id] = attempts
                WORKER_RETRIES_TOTAL.inc()
                if attempts >= self.max_retries:
                    logger.error("Exceeded max retries (%d) for %s; moving to DLQ", self.max_retries, msg_id)
                    WORKER_EVENTS_PROCESSED_TOTAL.labels(result="max_retries_dlq").inc()
                    self._send_to_dlq(msg_id, fields, f"max_retries:{type(exc).__name__}")
            return 0

    def process_once(self, *, block_ms: int = 1000, reclaim_pending: bool = True) -> int:
        """Recover stale pending messages (when due) then consume one batch of new messages."""
        total_processed = 0

        # 1. Recover pending events idle beyond threshold (e.g. after worker restart/crash)
        if reclaim_pending:
            try:
                reclaimed = self.redis_conn.xautoclaim(
                    name=self.stream_name,
                    groupname=self.group_name,
                    consumername=self.consumer_name,
                    min_idle_time=self.claim_idle_ms,
                    start_id="0-0",
                    count=self.batch_size,
                )
                reclaimed_entries = reclaimed[1] if isinstance(reclaimed, (list, tuple)) and len(reclaimed) >= 2 else []
                if reclaimed_entries:
                    total_processed += self._process_messages(reclaimed_entries)
            except Exception as exc:
                logger.warning("Pending claim sweep failed: %s", type(exc).__name__)

        # 2. Read new stream entries
        try:
            resp = self.redis_conn.xreadgroup(
                groupname=self.group_name,
                consumername=self.consumer_name,
                streams={self.stream_name: ">"},
                count=self.batch_size,
                block=block_ms if block_ms and block_ms > 0 else None,
            )
            for _stream_key, stream_entries in resp or []:
                total_processed += self._process_messages(stream_entries)
        except Exception as exc:
            logger.warning("Stream read failed: %s", type(exc).__name__)
            time.sleep(min(1.0, block_ms / 1000.0 if block_ms > 0 else 0.25))

        return total_processed

    def maybe_prune_retention(self, *, force: bool = False) -> int:
        now = time.monotonic()
        if not force and (now - self._last_prune_ts) < settings.ANALYTICS_PRUNE_INTERVAL_SECONDS:
            return 0
        self._last_prune_ts = now
        cutoff = datetime.now(timezone.utc) - timedelta(days=settings.ANALYTICS_RETENTION_DAYS)
        prune_start = time.monotonic()
        try:
            conn = self._ensure_db()
            deleted = prune_expired_click_events_before(
                conn,
                cutoff_utc=cutoff,
                batch_size=settings.ANALYTICS_RETENTION_BATCH_SIZE,
            )
            WORKER_PRUNE_DURATION_SECONDS.observe(max(0.0, time.monotonic() - prune_start))
            if deleted:
                WORKER_PRUNED_ROWS_TOTAL.inc(deleted)
                logger.info(
                    "Pruned %d click_events older than %d days.",
                    deleted,
                    settings.ANALYTICS_RETENTION_DAYS,
                )
            return deleted
        except Exception as exc:
            if isinstance(exc, (psycopg.OperationalError, psycopg.InterfaceError)):
                try:
                    if self.db_conn is not None:
                        self.db_conn.close()
                except Exception:
                    pass
                self.db_conn = None
            logger.warning("Retention pruning error: %s", type(exc).__name__)
            return 0

    def refresh_backlog_metrics(self, *, force: bool = False) -> None:
        """Sample Redis Stream length, PEL pending count, oldest idle age, lag, and DLQ size."""
        now_mono = time.monotonic()
        if not force and (now_mono - self._last_metrics_refresh_ts) < 2.0:
            return
        self._last_metrics_refresh_ts = now_mono
        try:
            STREAM_LENGTH.set(int(self.redis_conn.xlen(self.stream_name)))
        except Exception:
            pass
        try:
            DLQ_LENGTH.set(int(self.redis_conn.xlen(self.dlq_name)))
        except Exception:
            pass
        pending_count = 0
        try:
            summary = self.redis_conn.xpending(self.stream_name, self.group_name)
            if isinstance(summary, dict):
                pending_count = int(summary.get("pending") or 0)
            elif isinstance(summary, (list, tuple)) and summary:
                pending_count = int(summary[0] or 0)
            STREAM_PENDING.set(pending_count)
            if pending_count > 0:
                oldest = self.redis_conn.xpending_range(
                    self.stream_name, self.group_name, min="-", max="+", count=1
                )
                if oldest:
                    first = oldest[0]
                    idle_ms = (
                        first.get("time_since_delivered", 0)
                        if isinstance(first, dict)
                        else (first[2] if len(first) > 2 else 0)
                    )
                    STREAM_PENDING_OLDEST_AGE_SECONDS.set(max(0.0, float(idle_ms) / 1000.0))
                else:
                    STREAM_PENDING_OLDEST_AGE_SECONDS.set(0.0)
            else:
                STREAM_PENDING_OLDEST_AGE_SECONDS.set(0.0)
        except Exception:
            pass
        try:
            groups = self.redis_conn.xinfo_groups(self.stream_name)
            lag_val = 0
            for grp in groups or []:
                if isinstance(grp, dict) and grp.get("name") == self.group_name:
                    raw_lag = grp.get("lag")
                    lag_val = int(raw_lag) if raw_lag is not None else pending_count
                    break
            STREAM_CONSUMER_LAG.set(max(0, lag_val))
        except Exception:
            STREAM_CONSUMER_LAG.set(max(0, pending_count))

    def close(self) -> None:
        WORKER_UP.set(0)
        if self._metrics_server is not None:
            try:
                self._metrics_server.shutdown()
                self._metrics_server.server_close()
            except Exception:
                pass
            self._metrics_server = None
        try:
            if self.db_conn is not None and not self.db_conn.closed:
                self.db_conn.close()
        except Exception:
            pass
        try:
            self.redis_conn.close()
        except Exception:
            pass

    def run_forever(self) -> None:
        logger.info("Analytics worker %s starting...", self.consumer_name)
        if settings.METRICS_ENABLED and self.metrics_port > 0 and self._metrics_server is None:
            self._metrics_server = start_worker_metrics_server(self.metrics_port)
        WORKER_UP.set(1)
        WORKER_LAST_HEARTBEAT_TS.set(time.time())
        while not self.stop_requested:
            try:
                self.ensure_group()
                break
            except Exception as exc:
                logger.warning("Waiting for analytics Redis/group init: %s", type(exc).__name__)
                _touch_heartbeat()
                WORKER_LAST_HEARTBEAT_TS.set(time.time())
                time.sleep(2.0)

        reclaim_interval_s = max(2.0, self.claim_idle_ms / 2000.0)
        while not self.stop_requested:
            now_mono = time.monotonic()
            should_reclaim = (now_mono - self._last_reclaim_ts) >= reclaim_interval_s
            if should_reclaim:
                self._last_reclaim_ts = now_mono
            processed = self.process_once(block_ms=1000, reclaim_pending=should_reclaim)

            # Drain backlogged batches immediately without sleeping or reclaiming every cycle.
            burst_rounds = 0
            while processed >= self.batch_size and burst_rounds < 10 and not self.stop_requested:
                processed = self.process_once(block_ms=0, reclaim_pending=False)
                burst_rounds += 1

            self.maybe_prune_retention()
            if self.backlog_metrics_enabled:
                self.refresh_backlog_metrics()
            _touch_heartbeat()
            WORKER_LAST_HEARTBEAT_TS.set(time.time())

        logger.info("Analytics worker %s shutting down cleanly.", self.consumer_name)
        self.close()

    def request_stop(self) -> None:
        """Signal loop exit and wake any waiting embedded consumer immediately."""
        self.stop_requested = True
        notify_analytics_consumer()

    def run_embedded_loop(self) -> None:
        """
        Event-driven analytics consumer designed for quota-limited cloud hosting:
        drains pending PEL entries once at boot, wakes immediately on click ingestion,
        and sleeps up to idle_poll_seconds without issuing idle Redis polls.
        """
        logger.info(
            "Embedded analytics consumer %s starting (idle_poll=%.1fs)...",
            self.consumer_name,
            self.idle_poll_seconds,
        )
        WORKER_UP.set(1)
        while not self.stop_requested:
            try:
                self.ensure_group()
                break
            except Exception as exc:
                logger.warning("Waiting for embedded analytics Redis init: %s", type(exc).__name__)
                wait_for_analytics_event(2.0)

        reclaim_interval_s = max(self.idle_poll_seconds, self.claim_idle_ms / 1000.0)
        first_cycle = True
        while not self.stop_requested:
            clear_analytics_wakeup()
            now_mono = time.monotonic()
            should_reclaim = first_cycle or (now_mono - self._last_reclaim_ts) >= reclaim_interval_s
            first_cycle = False
            if should_reclaim:
                self._last_reclaim_ts = now_mono

            processed = self.process_once(block_ms=0, reclaim_pending=should_reclaim)
            burst_rounds = 0
            while processed >= self.batch_size and burst_rounds < 10 and not self.stop_requested:
                processed = self.process_once(block_ms=0, reclaim_pending=False)
                burst_rounds += 1

            self.maybe_prune_retention()
            if self.backlog_metrics_enabled:
                self.refresh_backlog_metrics()
            WORKER_LAST_HEARTBEAT_TS.set(time.time())

            if not self.stop_requested:
                wait_for_analytics_event(self.idle_poll_seconds)

        logger.info("Embedded analytics consumer %s shutting down cleanly.", self.consumer_name)
        self.close()


def main(argv: Optional[Iterable[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="URL Shortener analytics stream worker")
    parser.add_argument("--once", action="store_true", help="Process one pending+new cycle and exit")
    parser.add_argument("--prune-only", action="store_true", help="Run one bounded retention cleanup batch and exit")
    args = parser.parse_args(list(argv) if argv is not None else None)

    worker = AnalyticsWorker()
    worker.metrics_port = settings.ANALYTICS_WORKER_METRICS_PORT

    def _handle_sig(_signum, _frame):
        worker.stop_requested = True

    signal.signal(signal.SIGTERM, _handle_sig)
    signal.signal(signal.SIGINT, _handle_sig)

    try:
        if args.prune_only:
            deleted = worker.maybe_prune_retention(force=True)
            print(f"Retention cleanup deleted {deleted} rows.")
            return 0

        if args.once:
            worker.ensure_group()
            processed = worker.process_once(block_ms=10)
            _touch_heartbeat()
            print(f"Processed {processed} events.")
            return 0

        worker.run_forever()
        return 0
    finally:
        worker.close()


if __name__ == "__main__":
    raise SystemExit(main())
