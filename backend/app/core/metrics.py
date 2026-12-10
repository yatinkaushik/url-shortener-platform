"""
Prometheus application instrumentation supporting both single-process tests and
multi-worker Uvicorn multiprocess aggregation with strictly bounded label sets.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from app.core.config import settings

# Ensure multiprocess backing directory exists before importing prometheus_client.
_MULTIPROC_DIR = settings.PROMETHEUS_MULTIPROC_DIR or os.environ.get("PROMETHEUS_MULTIPROC_DIR")
if _MULTIPROC_DIR:
    Path(_MULTIPROC_DIR).mkdir(parents=True, exist_ok=True)
    os.environ["PROMETHEUS_MULTIPROC_DIR"] = _MULTIPROC_DIR

from prometheus_client import (  # noqa: E402
    CONTENT_TYPE_LATEST,
    REGISTRY,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
    multiprocess,
)

_HTTP_DURATION_BUCKETS = (0.001, 0.0025, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0)
_REDIRECT_DURATION_BUCKETS = (0.001, 0.0025, 0.005, 0.01, 0.02, 0.05, 0.1, 0.25, 0.5, 1.0)
_DB_WAIT_BUCKETS = (0.0005, 0.001, 0.005, 0.01, 0.05, 0.1, 0.5, 1.0, 5.0, 10.0)
_DB_QUERY_BUCKETS = (0.0005, 0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0)

HTTP_REQUESTS_TOTAL = Counter(
    "url_shortener_http_requests_total",
    "Total HTTP requests processed by FastAPI partitioned by normalized route and status.",
    ["method", "route", "status_class", "status_code"],
)

HTTP_REQUEST_DURATION_SECONDS = Histogram(
    "url_shortener_http_request_duration_seconds",
    "HTTP request latency distribution in seconds by normalized route.",
    ["method", "route", "status_class"],
    buckets=_HTTP_DURATION_BUCKETS,
)

HTTP_REQUESTS_IN_PROGRESS = Gauge(
    "url_shortener_http_requests_in_progress",
    "Active in-flight HTTP requests per normalized route.",
    ["route"],
    multiprocess_mode="livesum",
)

HTTP_EXCEPTIONS_TOTAL = Counter(
    "url_shortener_http_exceptions_total",
    "Unhandled or error-handler mapped exceptions by normalized route and exception type.",
    ["route", "error_type"],
)

REDIRECTS_TOTAL = Counter(
    "url_shortener_redirects_total",
    "Redirect resolution outcomes by link ownership class, cache path, and outcome.",
    ["link_type", "cache_outcome", "outcome"],
)

REDIRECT_DURATION_SECONDS = Histogram(
    "url_shortener_redirect_duration_seconds",
    "Redirect handler latency in seconds by cache outcome.",
    ["cache_outcome"],
    buckets=_REDIRECT_DURATION_BUCKETS,
)

CACHE_OPERATIONS_TOTAL = Counter(
    "url_shortener_cache_operations_total",
    "URL Redis cache operations by operation type and outcome.",
    ["operation", "outcome"],
)

CACHE_CIRCUIT_BREAKER_EVENTS_TOTAL = Counter(
    "url_shortener_cache_circuit_breaker_events_total",
    "Cache circuit-breaker transitions (opened/recovered).",
    ["event"],
)

CACHE_CIRCUIT_BREAKER_OPEN = Gauge(
    "url_shortener_cache_circuit_breaker_open",
    "1 when any live worker process currently has the cache circuit breaker open.",
    multiprocess_mode="livemax",
)

SHORTEN_REQUESTS_TOTAL = Counter(
    "url_shortener_shorten_requests_total",
    "URL shortening outcomes by ownership mode and alias type.",
    ["mode", "alias_type", "outcome"],
)

DB_POOL_CONNECTIONS = Gauge(
    "url_shortener_db_pool_connections",
    "PostgreSQL connection pool gauges summed across live backend workers.",
    ["pool", "state"],
    multiprocess_mode="livesum",
)

DB_POOL_WAIT_SECONDS = Histogram(
    "url_shortener_db_pool_wait_seconds",
    "Time spent acquiring a pooled PostgreSQL connection.",
    ["pool"],
    buckets=_DB_WAIT_BUCKETS,
)

DB_POOL_TIMEOUTS_TOTAL = Counter(
    "url_shortener_db_pool_timeouts_total",
    "Count of PostgreSQL connection pool acquisition timeouts.",
    ["pool"],
)

DB_QUERY_DURATION_SECONDS = Histogram(
    "url_shortener_db_query_duration_seconds",
    "PostgreSQL operation duration in seconds by pool and bounded operation name.",
    ["pool", "operation"],
    buckets=_DB_QUERY_BUCKETS,
)

DB_ERRORS_TOTAL = Counter(
    "url_shortener_db_errors_total",
    "PostgreSQL operation errors by pool and error category.",
    ["pool", "error_type"],
)

ANALYTICS_ADMISSION_TOTAL = Counter(
    "url_shortener_analytics_admission_total",
    "Bounded analytics query admission-control decisions.",
    ["outcome"],
)

ANALYTICS_INGEST_EVENTS_TOTAL = Counter(
    "url_shortener_analytics_ingest_events_total",
    "Redirect click telemetry ingestion outcomes in backend workers.",
    ["outcome"],
)

ANALYTICS_INGEST_PENDING_TASKS = Gauge(
    "url_shortener_analytics_ingest_pending_tasks",
    "In-flight BackgroundTasks click ingestion jobs in live backend workers.",
    multiprocess_mode="livesum",
)

ANALYTICS_API_REQUESTS_TOTAL = Counter(
    "url_shortener_analytics_api_requests_total",
    "Analytics API request outcomes by endpoint and result.",
    ["endpoint", "outcome"],
)

RATE_LIMIT_DECISIONS_TOTAL = Counter(
    "url_shortener_rate_limit_decisions_total",
    "Rate-limit checks partitioned by scope and enforcement outcome.",
    ["scope", "outcome"],
)

AUTH_EVENTS_TOTAL = Counter(
    "url_shortener_auth_events_total",
    "Authentication and session lifecycle outcomes without account identifiers.",
    ["action", "outcome"],
)

SECURITY_REJECTIONS_TOTAL = Counter(
    "url_shortener_security_rejections_total",
    "Bounded security validation/authorization rejections by category.",
    ["category"],
)

KNOWN_STATIC_ROUTES = frozenset(
    {
        "/",
        "/health",
        "/live",
        "/ready",
        "/metrics",
        "/docs",
        "/redoc",
        "/openapi.json",
        "/api/v1/shorten",
        "/api/v1/links",
        "/api/v1/auth/csrf",
        "/api/v1/auth/me",
        "/api/v1/auth/register",
        "/api/v1/auth/login",
        "/api/v1/auth/logout",
        "/api/v1/auth/change-password",
        "/api/v1/auth/sessions",
        "/api/v1/analytics/overview",
        "/api/v1/analytics/export",
    }
)

_ALLOWED_SCOPES = frozenset(
    {
        "shorten",
        "redirect",
        "auth_register",
        "auth_login_ip",
        "auth_login_acct",
        "auth_password",
        "auth_sessions",
        "links_manage",
        "analytics",
    }
)


def normalize_http_route(route_template: Optional[str], raw_path: str) -> str:
    """
    Map request paths to a bounded, low-cardinality route label.
    Never returns concrete short codes, emails, session IDs, or unknown slugs.
    """
    if route_template in KNOWN_STATIC_ROUTES:
        if route_template in {"/health", "/live", "/ready"}:
            return f"/_internal{route_template}"
        if route_template == "/metrics":
            return "/_internal/metrics"
        return route_template

    if route_template == "/{short_code}":
        return "/{short_code}"
    if route_template == "/api/v1/links/{short_code}":
        return "/api/v1/links/{short_code}"
    if route_template == "/api/v1/analytics/links/{short_code}":
        return "/api/v1/analytics/links/{short_code}"
    if route_template == "/api/v1/auth/sessions/{session_id}":
        return "/api/v1/auth/sessions/{session_id}"

    # Fallback normalization for 404/unmatched paths so cardinality stays fixed
    if raw_path in {"/health", "/live", "/ready"}:
        return f"/_internal{raw_path}"
    if raw_path == "/metrics":
        return "/_internal/metrics"
    return "/_unmatched"


def bound_scope_label(scope: str) -> str:
    return scope if scope in _ALLOWED_SCOPES else "other"


def is_multiprocess_enabled() -> bool:
    return bool(os.environ.get("PROMETHEUS_MULTIPROC_DIR"))


def mark_worker_dead(pid: Optional[int] = None) -> None:
    if is_multiprocess_enabled():
        multiprocess.mark_process_dead(pid or os.getpid())


def refresh_pool_gauges() -> None:
    """Update pool size/utilization gauges on demand before rendering /metrics."""
    from app.db.connection import analytics_db_pool, db_pool

    for name, pool in (("primary", db_pool), ("analytics", analytics_db_pool)):
        try:
            stats = pool.get_stats()
            size = int(stats.get("pool_size", 0))
            available = int(stats.get("pool_available", 0))
            waiting = int(stats.get("requests_waiting", 0))
            in_use = max(0, size - available)
            DB_POOL_CONNECTIONS.labels(pool=name, state="size").set(size)
            DB_POOL_CONNECTIONS.labels(pool=name, state="available").set(available)
            DB_POOL_CONNECTIONS.labels(pool=name, state="in_use").set(in_use)
            DB_POOL_CONNECTIONS.labels(pool=name, state="waiting").set(waiting)
            DB_POOL_CONNECTIONS.labels(pool=name, state="max_size").set(pool.max_size)
        except Exception:
            pass


def render_metrics() -> tuple[bytes, str]:
    """Generate Prometheus exposition payload across all live workers or single process."""
    refresh_pool_gauges()
    if is_multiprocess_enabled():
        registry = CollectorRegistry()
        multiprocess.MultiProcessCollector(registry)
        return generate_latest(registry), CONTENT_TYPE_LATEST
    return generate_latest(REGISTRY), CONTENT_TYPE_LATEST
