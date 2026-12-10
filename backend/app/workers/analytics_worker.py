import argparse
from datetime import datetime, timedelta, timezone
import logging
import os
from pathlib import Path
import signal
import time
from typing import Iterable, Optional
from uuid import UUID

import psycopg
import redis

from app.core.config import settings
from app.core.logging import sanitize_log_value
from app.db.analytics_repository import (
    insert_click_events_batch,
    prune_expired_click_events_before,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("url_shortener.worker")

HEARTBEAT_FILE = Path("/tmp/analytics_worker.heartbeat")
VALID_DEVICES = frozenset({"Desktop", "Mobile", "Tablet", "Bot", "Other"})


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
    ) -> None:
        self.db_conninfo = db_conninfo or settings.database_conninfo
        self.redis_url = analytics_redis_url or settings.effective_analytics_redis_url
        self.consumer_name = consumer_name or f"worker-{os.getpid()}"
        self.stream_name = settings.ANALYTICS_STREAM_NAME
        self.dlq_name = settings.ANALYTICS_DLQ_STREAM_NAME
        self.group_name = settings.ANALYTICS_CONSUMER_GROUP
        self.batch_size = settings.ANALYTICS_BATCH_SIZE
        self.claim_idle_ms = settings.ANALYTICS_CLAIM_IDLE_MS
        self.max_retries = settings.ANALYTICS_MAX_RETRIES
        self._retry_counts: dict[str, int] = {}
        self._last_prune_ts = 0.0
        self._last_reclaim_ts = 0.0
        self.stop_requested = False

        self.redis_conn = redis.Redis.from_url(
            self.redis_url,
            decode_responses=True,
            socket_connect_timeout=settings.REDIS_SOCKET_TIMEOUT_SECONDS,
            socket_timeout=max(settings.REDIS_SOCKET_TIMEOUT_SECONDS, 5.0),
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
                self._send_to_dlq(msg_id, fields, f"malformed:{type(exc).__name__}")

        if not valid_items:
            return 0

        conn = self._ensure_db()
        try:
            insert_click_events_batch(conn, [item[2] for item in valid_items])
            conn.commit()
            acked_ids = [item[0] for item in valid_items]
            self.redis_conn.xack(self.stream_name, self.group_name, *acked_ids)
            for mid in acked_ids:
                self._retry_counts.pop(mid, None)
            return len(acked_ids)
        except psycopg.IntegrityError as exc:
            conn.rollback()
            logger.warning("Batch integrity error (%s); isolating row-by-row", type(exc).__name__)
            committed = 0
            for msg_id, fields, parsed in valid_items:
                try:
                    insert_click_events_batch(conn, [parsed])
                    conn.commit()
                    self.redis_conn.xack(self.stream_name, self.group_name, msg_id)
                    self._retry_counts.pop(msg_id, None)
                    committed += 1
                except psycopg.IntegrityError as row_exc:
                    conn.rollback()
                    self._send_to_dlq(msg_id, fields, f"integrity:{type(row_exc).__name__}")
            return committed
        except psycopg.Error as exc:
            try:
                conn.rollback()
            except Exception:
                pass
            logger.error("Transient PostgreSQL worker failure: %s", type(exc).__name__)
            for msg_id, fields, _parsed in valid_items:
                attempts = self._retry_counts.get(msg_id, 0) + 1
                self._retry_counts[msg_id] = attempts
                if attempts >= self.max_retries:
                    logger.error("Exceeded max retries (%d) for %s; moving to DLQ", self.max_retries, msg_id)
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
                block=block_ms,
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
        try:
            conn = self._ensure_db()
            deleted = prune_expired_click_events_before(
                conn,
                cutoff_utc=cutoff,
                batch_size=settings.ANALYTICS_RETENTION_BATCH_SIZE,
            )
            if deleted:
                logger.info(
                    "Pruned %d click_events older than %d days.",
                    deleted,
                    settings.ANALYTICS_RETENTION_DAYS,
                )
            return deleted
        except Exception as exc:
            logger.warning("Retention pruning error: %s", type(exc).__name__)
            return 0

    def close(self) -> None:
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
        while not self.stop_requested:
            try:
                self.ensure_group()
                break
            except Exception as exc:
                logger.warning("Waiting for analytics Redis/group init: %s", type(exc).__name__)
                _touch_heartbeat()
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
            _touch_heartbeat()

        logger.info("Analytics worker %s shutting down cleanly.", self.consumer_name)
        self.close()


def main(argv: Optional[Iterable[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="URL Shortener analytics stream worker")
    parser.add_argument("--once", action="store_true", help="Process one pending+new cycle and exit")
    parser.add_argument("--prune-only", action="store_true", help="Run one bounded retention cleanup batch and exit")
    args = parser.parse_args(list(argv) if argv is not None else None)

    worker = AnalyticsWorker()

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
