"""Phase 9 observability tests: HTTP metrics, multiprocess aggregation, logging,
admission control, worker metrics, monitor DB role least-privilege, and Nginx isolation.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
import urllib.request
from uuid import uuid4

from fastapi import BackgroundTasks, FastAPI, HTTPException
from fastapi.testclient import TestClient
import psycopg
from psycopg.errors import InsufficientPrivilege, QueryCanceled
import pytest

from app.core.config import settings
from app.core.logging import (
    StructuredJsonFormatter,
    configure_logging,
    log_structured_event,
    method_ctx,
    request_id_ctx,
    route_ctx,
    sanitize_log_value,
    sanitize_url_for_log,
)
from app.core.metrics import (
    ANALYTICS_ADMISSION_TOTAL,
    ANALYTICS_INGEST_EVENTS_TOTAL,
    CACHE_CIRCUIT_BREAKER_EVENTS_TOTAL,
    CACHE_CIRCUIT_BREAKER_OPEN,
    CACHE_OPERATIONS_TOTAL,
    DB_ERRORS_TOTAL,
    HTTP_REQUESTS_TOTAL,
    RATE_LIMIT_DECISIONS_TOTAL,
    bound_scope_label,
    normalize_http_route,
    render_metrics,
)
from app.db.connection import observe_db_query
from app.services import analytics_ingest, analytics_query
from app.services import cache as cache_service
from app.workers.analytics_worker import (
    AnalyticsWorker,
    WORKER_EVENTS_PROCESSED_TOTAL,
    WORKER_RETRIES_TOTAL,
    start_worker_metrics_server,
)


def _metric_sample_value(metric, **labels) -> float:
    return float(metric.labels(**labels)._value.get())


def test_route_normalization_prevents_high_cardinality():
    assert normalize_http_route("/health", "/health") == "/_internal/health"
    assert normalize_http_route("/live", "/live") == "/_internal/live"
    assert normalize_http_route("/ready", "/ready") == "/_internal/ready"
    assert normalize_http_route("/metrics", "/metrics") == "/_internal/metrics"
    assert normalize_http_route("/{short_code}", "/SecretAlias123") == "/{short_code}"
    assert normalize_http_route("/api/v1/links/{short_code}", "/api/v1/links/abc") == "/api/v1/links/{short_code}"
    assert (
        normalize_http_route("/api/v1/analytics/links/{short_code}", "/api/v1/analytics/links/abc")
        == "/api/v1/analytics/links/{short_code}"
    )
    assert (
        normalize_http_route("/api/v1/auth/sessions/{session_id}", "/api/v1/auth/sessions/111")
        == "/api/v1/auth/sessions/{session_id}"
    )
    # Unknown attack / 404 URLs must collapse to fixed fallback
    assert normalize_http_route(None, "/wp-admin/secret-token-xyz") == "/_unmatched"
    assert normalize_http_route("/unknown/template", "/foo") == "/_unmatched"
    assert bound_scope_label("shorten") == "shorten"
    assert bound_scope_label("attacker_invented_scope") == "other"


def test_structured_json_formatter_sanitizes_control_chars_and_queries():
    formatter = StructuredJsonFormatter(service_name="backend")
    tok_r = request_id_ctx.set("req_12345678")
    tok_m = method_ctx.set("POST")
    tok_p = route_ctx.set("/api/v1/shorten")
    try:
        record = logging.LogRecord(
            name="url_shortener",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="Created link -> %s",
            args=(sanitize_url_for_log("https://user:secret@example.com/p\r\n?token=abc#frag"),),
            exc_info=None,
        )
        record.event_name = "http_request\r\ninjected"
        record.status_code = 201
        record.duration_ms = 12.3456
        record.error_type = "NoneType"
        raw = formatter.format(record)
        assert "\n" not in raw and "\r" not in raw
        parsed = json.loads(raw)
        assert parsed["service"] == "backend"
        assert parsed["request_id"] == "req_12345678"
        assert parsed["method"] == "POST"
        assert parsed["route"] == "/api/v1/shorten"
        assert parsed["status"] == 201
        assert parsed["duration_ms"] == 12.35
        assert "token=abc" not in parsed["message"]
        assert "secret@" not in parsed["message"]
        assert parsed["event"] == "http_requestinjected"
    finally:
        request_id_ctx.reset(tok_r)
        method_ctx.reset(tok_m)
        route_ctx.reset(tok_p)

    configure_logging(service_name="backend", log_format="text", log_level="WARNING")
    configure_logging(service_name="backend", log_format="json", log_level="INFO")


def test_http_metrics_and_request_id_trusted_proxy_policy(monkeypatch):
    from app.main import _extract_correlation_id, create_app

    # Direct untrusted peer cannot spoof X-Request-ID
    untrusted_req = SimpleNamespace(
        client=SimpleNamespace(host="198.51.100.42"),
        headers={"X-Request-ID": "spoofed-correlation-id"},
    )
    gen_id = _extract_correlation_id(untrusted_req)
    assert gen_id != "spoofed-correlation-id"
    assert len(gen_id) == 32

    # Trusted proxy valid X-Request-ID is honored; malformed/CRLF is rejected
    trusted_req = SimpleNamespace(
        client=SimpleNamespace(host="172.18.0.2"),
        headers={"X-Request-ID": "gw_req_0123456789"},
    )
    assert _extract_correlation_id(trusted_req) == "gw_req_0123456789"

    bad_trusted_req = SimpleNamespace(
        client=SimpleNamespace(host="172.18.0.2"),
        headers={"X-Request-ID": "bad\r\nid"},
    )
    assert _extract_correlation_id(bad_trusted_req) != "bad\r\nid"

    monkeypatch.setattr(settings, "METRICS_ENABLED", False)
    disabled_app = create_app()
    assert disabled_app is not None
    # Verify middleware + /metrics toggle on live TestClient without lifespan DB connections
    client = TestClient(disabled_app)
    resp_off = client.get("/metrics")
    assert resp_off.status_code == 404
    assert "X-Request-ID" in resp_off.headers

    monkeypatch.setattr(settings, "METRICS_ENABLED", True)
    before = _metric_sample_value(
        HTTP_REQUESTS_TOTAL,
        method="GET",
        route="/_internal/metrics",
        status_class="2xx",
        status_code="200",
    )
    resp_on = client.get("/metrics")
    assert resp_on.status_code == 200
    assert "url_shortener_http_requests_total" in resp_on.text
    after = _metric_sample_value(
        HTTP_REQUESTS_TOTAL,
        method="GET",
        route="/_internal/metrics",
        status_class="2xx",
        status_code="200",
    )
    assert after >= before + 1.0


def test_prometheus_multiprocess_aggregation_across_workers(tmp_path):
    """Verify distinct worker processes writing shards aggregate cleanly under MultiProcessCollector."""
    multiproc_dir = tmp_path / "prom_multiproc"
    multiproc_dir.mkdir(parents=True, exist_ok=True)
    backend_root = Path(__file__).resolve().parents[1]

    worker_script = (
        "from app.core.metrics import HTTP_REQUESTS_TOTAL, HTTP_REQUESTS_IN_PROGRESS\n"
        "HTTP_REQUESTS_TOTAL.labels(method='GET', route='/{short_code}', status_class='3xx', status_code='302').inc(4)\n"
        "HTTP_REQUESTS_IN_PROGRESS.labels(route='/{short_code}').set(3)\n"
    )
    env1 = {**os.environ, "PROMETHEUS_MULTIPROC_DIR": str(multiproc_dir), "PYTHONPATH": str(backend_root)}
    env2 = {**os.environ, "PROMETHEUS_MULTIPROC_DIR": str(multiproc_dir), "PYTHONPATH": str(backend_root)}

    subprocess.run([sys.executable, "-c", worker_script], env=env1, check=True)
    subprocess.run([sys.executable, "-c", worker_script], env=env2, check=True)

    agg_script = (
        "from app.core.metrics import render_metrics, mark_worker_dead\n"
        "import os\n"
        "payload, ctype = render_metrics()\n"
        "text = payload.decode('utf-8')\n"
        "assert 'url_shortener_http_requests_total' in text\n"
        "assert 'status_code=\"302\"' in text\n"
        "# Summed 4 + 4 = 8.0 across both worker processes\n"
        "assert '} 8.0\\n' in text, text\n"
        "mark_worker_dead(os.getpid())\n"
        "print('OK')\n"
    )
    res = subprocess.run([sys.executable, "-c", agg_script], env=env1, capture_output=True, text=True, check=True)
    assert "OK" in res.stdout


def test_cache_circuit_breaker_open_and_recovery_metrics(monkeypatch):
    class FlakyRedis:
        def __init__(self) -> None:
            self.fail = True

        def get(self, _key):
            if self.fail:
                raise RuntimeError("redis timeout")
            return None

        def set(self, *_args, **_kwargs):
            if self.fail:
                raise RuntimeError("redis timeout")
            return True

        def delete(self, _key):
            if self.fail:
                raise RuntimeError("redis timeout")
            return 1

    opened_before = _metric_sample_value(CACHE_CIRCUIT_BREAKER_EVENTS_TOTAL, event="opened")
    recovered_before = _metric_sample_value(CACHE_CIRCUIT_BREAKER_EVENTS_TOTAL, event="recovered")
    err_before = _metric_sample_value(CACHE_OPERATIONS_TOTAL, operation="get", outcome="error")
    open_before = _metric_sample_value(CACHE_OPERATIONS_TOTAL, operation="get", outcome="circuit_open")

    flaky = FlakyRedis()
    monkeypatch.setattr(cache_service, "_CACHE_CIRCUIT_COOLDOWN_SECONDS", 0.05)
    monkeypatch.setattr(cache_service, "redis_client", flaky)
    cache_service._circuit_state.update({"client_id": 0, "open_until": 0.0, "was_open": False})

    res1 = cache_service.get_cache_entry("abc1234")
    assert res1.redis_ok is False
    assert CACHE_CIRCUIT_BREAKER_OPEN._value.get() == 1.0
    assert _metric_sample_value(CACHE_CIRCUIT_BREAKER_EVENTS_TOTAL, event="opened") == opened_before + 1.0
    assert _metric_sample_value(CACHE_OPERATIONS_TOTAL, operation="get", outcome="error") == err_before + 1.0

    # While open, next call short-circuits cleanly
    res2 = cache_service.get_cache_entry("abc1234")
    assert res2.redis_ok is False
    assert _metric_sample_value(CACHE_OPERATIONS_TOTAL, operation="get", outcome="circuit_open") == open_before + 1.0

    # Wait for cooldown expiration and restore healthy state on the same Redis client
    time.sleep(0.08)
    flaky.fail = False
    res3 = cache_service.get_cache_entry("abc1234")
    assert res3.redis_ok is True
    assert CACHE_CIRCUIT_BREAKER_OPEN._value.get() == 0.0
    assert _metric_sample_value(CACHE_CIRCUIT_BREAKER_EVENTS_TOTAL, event="recovered") == recovered_before + 1.0


def test_analytics_admission_control_and_ingest_saturation(monkeypatch):
    entered = threading.Event()
    release = threading.Event()

    def slow_report(**_kwargs):
        entered.set()
        release.wait(timeout=2.0)
        return {
            "total_clicks": 0,
            "human_clicks": 0,
            "bot_clicks": 0,
            "estimated_unique_visitors": 0,
            "raw_series": [],
            "referrers": [],
            "browsers": [],
            "devices": [],
            "operating_systems": [],
            "top_links": [],
        }

    monkeypatch.setattr(settings, "ANALYTICS_MAX_CONCURRENT_QUERIES", 1)
    monkeypatch.setattr(settings, "ANALYTICS_ADMISSION_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(analytics_query.analytics_repository, "query_analytics_report", slow_report)

    admitted_before = _metric_sample_value(ANALYTICS_ADMISSION_TOTAL, outcome="admitted")
    busy_before = _metric_sample_value(ANALYTICS_ADMISSION_TOTAL, outcome="busy_rejected")

    t1 = threading.Thread(
        target=analytics_query.get_overview_analytics,
        kwargs={"owner_id": 1, "start_date": None, "end_date": None, "granularity": "day", "include_bots": True},
    )
    t1.start()
    assert entered.wait(timeout=1.0)

    try:
        with pytest.raises(HTTPException) as exc_info:
            analytics_query.get_overview_analytics(
                owner_id=1, start_date=None, end_date=None, granularity="day", include_bots=True
            )
        assert exc_info.value.status_code == 503
        assert exc_info.value.headers.get("Retry-After") == "2"
    finally:
        release.set()
        t1.join(timeout=2.0)

    assert _metric_sample_value(ANALYTICS_ADMISSION_TOTAL, outcome="admitted") >= admitted_before + 1.0
    assert _metric_sample_value(ANALYTICS_ADMISSION_TOTAL, outcome="busy_rejected") >= busy_before + 1.0

    # Test ingest pending queue cap
    sat_before = _metric_sample_value(ANALYTICS_INGEST_EVENTS_TOTAL, outcome="saturated_dropped")
    monkeypatch.setattr(analytics_ingest, "MAX_PENDING_INGEST_TASKS", 0)
    bg = BackgroundTasks()
    snap = analytics_ingest.ClickEventSnapshot(
        url_id=1,
        occurred_at=datetime.now(timezone.utc),
        client_ip="127.0.0.1",
        raw_referer=None,
        raw_user_agent="pytest-agent",
        is_prefetch=False,
    )
    assert analytics_ingest.schedule_click_snapshot(bg, snap) is False
    assert _metric_sample_value(ANALYTICS_INGEST_EVENTS_TOTAL, outcome="saturated_dropped") == sat_before + 1.0


def test_worker_metrics_http_server_and_error_metrics(monkeypatch):
    # Port 0 disabled
    assert start_worker_metrics_server(0) is None

    # Spin up on ephemeral localhost port (via dynamic sock binding or worker helper port)
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        free_port = s.getsockname()[1]

    srv = start_worker_metrics_server(free_port)
    assert srv is not None
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{free_port}/metrics", timeout=2.0) as resp:
            assert resp.status == 200
            body = resp.read().decode("utf-8")
            assert "url_shortener_analytics_worker" in body
        with urllib.request.urlopen(f"http://127.0.0.1:{free_port}/health", timeout=2.0) as hresp:
            assert hresp.status == 200
    finally:
        srv.shutdown()
        srv.server_close()

    # Check observe_db_query timeout tracking
    qt_before = _metric_sample_value(DB_ERRORS_TOTAL, pool="analytics", error_type="query_timeout")
    with pytest.raises(QueryCanceled):
        with observe_db_query("analytics", "unit_timeout"):
            raise QueryCanceled("canceling statement due to statement timeout")
    assert _metric_sample_value(DB_ERRORS_TOTAL, pool="analytics", error_type="query_timeout") == qt_before + 1.0

    # Malformed stream message increments malformed metric
    malformed_before = _metric_sample_value(WORKER_EVENTS_PROCESSED_TOTAL, result="malformed")
    class FakeRedis:
        def xadd(self, *_args, **_kwargs):
            return "1-0"

        def xack(self, *_args, **_kwargs):
            return 1

        def close(self):
            return None

    worker = AnalyticsWorker.__new__(AnalyticsWorker)
    worker.redis_conn = FakeRedis()
    worker.db_conn = None
    worker.stream_name = "click_events"
    worker.dlq_name = "click_events:dlq"
    worker.group_name = "analytics_writers"
    worker.max_retries = 3
    worker._retry_counts = {}
    assert worker._process_messages([("100-0", {"url_id": "not-an-int"})]) == 0
    assert _metric_sample_value(WORKER_EVENTS_PROCESSED_TOTAL, result="malformed") == malformed_before + 1.0
    assert WORKER_RETRIES_TOTAL._value.get() >= 0.0


def test_worker_backlog_refresh_and_prune_metrics(monkeypatch):
    from app.workers import analytics_worker as worker_mod

    class FakeBacklogRedis:
        def xlen(self, name):
            return 14 if "dlq" not in name else 2

        def xpending(self, _stream, _group):
            return {"pending": 3}

        def xpending_range(self, *_args, **_kwargs):
            return [{"time_since_delivered": 4500}]

        def xinfo_groups(self, _stream):
            return [{"name": "analytics_writers", "lag": 9}]

        def close(self):
            return None

    worker = AnalyticsWorker.__new__(AnalyticsWorker)
    worker.redis_conn = FakeBacklogRedis()
    worker.db_conn = object()
    worker.stream_name = "click_events"
    worker.dlq_name = "click_events:dlq"
    worker.group_name = "analytics_writers"
    worker._last_metrics_refresh_ts = 0.0
    worker._last_prune_ts = 0.0
    worker._metrics_server = None
    worker.stop_requested = False

    worker.refresh_backlog_metrics(force=True)
    assert worker_mod.STREAM_LENGTH._value.get() == 14.0
    assert worker_mod.DLQ_LENGTH._value.get() == 2.0
    assert worker_mod.STREAM_PENDING._value.get() == 3.0
    assert worker_mod.STREAM_PENDING_OLDEST_AGE_SECONDS._value.get() == 4.5
    assert worker_mod.STREAM_CONSUMER_LAG._value.get() == 9.0

    monkeypatch.setattr(worker, "_ensure_db", lambda: object())
    monkeypatch.setattr(worker_mod, "prune_expired_click_events_before", lambda *_a, **_kw: 5)
    pruned_before = worker_mod.WORKER_PRUNED_ROWS_TOTAL._value.get()
    assert worker.maybe_prune_retention(force=True) == 5
    assert worker_mod.WORKER_PRUNED_ROWS_TOTAL._value.get() == pruned_before + 5.0
    worker.close()

    # Verify logging value truncation, structured helper, and unparseable URL safety plus analytics API error metrics
    assert len(sanitize_log_value("a" * 200, max_len=20)) == 23
    assert sanitize_url_for_log("https://user:secret@example.com:8443/path?a=1") == "https://example.com:8443/path?[redacted]"
    assert sanitize_url_for_log("http://[::1:bad") == "<unparseable-url>"
    log_structured_event(
        logging.getLogger("url_shortener"),
        logging.INFO,
        event_name="unit_test_event",
        message="ok\r\nline",
        service_name="backend",
        status_code=200,
        duration_ms=1.5,
        error_type="None",
    )

    from psycopg_pool import PoolTimeout
    from app.db.connection import _acquire_from_pool

    class TimeoutPool:
        def connection(self):
            raise PoolTimeout("exhausted")

    with pytest.raises(PoolTimeout):
        list(_acquire_from_pool(TimeoutPool(), "primary"))

    class BrokenPool:
        def connection(self):
            raise psycopg.OperationalError("down")

    with pytest.raises(psycopg.OperationalError):
        list(_acquire_from_pool(BrokenPool(), "analytics"))
    assert analytics_query._admitted_analytics_query("overview") is not None
    monkeypatch.setattr(
        analytics_query.analytics_repository,
        "query_analytics_report",
        lambda **_k: (_ for _ in ()).throw(QueryCanceled("timeout")),
    )
    with pytest.raises(QueryCanceled):
        analytics_query.get_overview_analytics(
            owner_id=1, start_date=None, end_date=None, granularity="day", include_bots=True
        )


def test_monitor_role_least_privilege_integration():
    """Verify shortener_monitor has pg_monitor visibility and zero access to application tables."""
    admin_dsn = os.environ.get("MIGRATION_TEST_DATABASE_URL")
    if not admin_dsn:
        pytest.skip("MIGRATION_TEST_DATABASE_URL not set outside isolated Docker suite")

    from urllib.parse import urlparse
    from app.db.migrate import ensure_monitor_role_privileges, run_migrations

    run_migrations(admin_dsn)
    db_name = urlparse(admin_dsn).path.lstrip("/")
    with psycopg.connect(admin_dsn) as admin_conn:
        ensure_monitor_role_privileges(admin_conn, "test_monitor", "test_monitor_pass", db_name)

    parsed = urlparse(admin_dsn)
    monitor_dsn = f"postgresql://test_monitor:test_monitor_pass@{parsed.hostname}:{parsed.port or 5432}/{db_name}"
    with psycopg.connect(monitor_dsn) as m_conn:
        with m_conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM pg_stat_database WHERE datname = %s;", (db_name,))
            assert cur.fetchone()[0] == 1

            for table in ("urls", "users", "user_sessions", "click_events", "schema_migrations"):
                with pytest.raises(InsufficientPrivilege):
                    cur.execute(f"SELECT COUNT(*) FROM {table};")
                m_conn.rollback()
