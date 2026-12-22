import ipaddress
import logging
import os
import threading
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware

from app.api.health import router as health_router
from app.api.redirect import router as redirect_router
from app.api.v1.analytics import router as analytics_v1_router
from app.api.v1.auth import router as auth_v1_router
from app.api.v1.links import router as links_v1_router
from app.api.v1.urls import router as urls_v1_router
from app.core.config import settings
from app.core.exceptions import register_exception_handlers
from app.core.logging import (
    REQUEST_ID_RE,
    configure_logging,
    method_ctx,
    request_id_ctx,
    route_ctx,
)
from app.core.metrics import (
    HTTP_REQUESTS_IN_PROGRESS,
    HTTP_REQUESTS_TOTAL,
    HTTP_REQUEST_DURATION_SECONDS,
    mark_worker_dead,
    normalize_http_route,
    render_metrics,
)
from app.core.rate_limiter import _normalize_ip, edge_proxy_verified
from app.db.connection import close_resources, open_db_pool
from app.db.migrate import run_migrations
from app.workers.analytics_worker import AnalyticsWorker

configure_logging(
    service_name="backend",
    log_format=settings.LOG_FORMAT,
    log_level=settings.LOG_LEVEL,
)
logger = logging.getLogger("url_shortener")


def _extract_correlation_id(request: Request) -> str:
    """Honor proxy-supplied X-Request-ID only when the direct peer is a trusted proxy."""
    peer_raw = request.client.host if request.client and request.client.host else ""
    peer_ip = _normalize_ip(peer_raw)
    if peer_ip is not None:
        peer_addr = ipaddress.ip_address(peer_ip)
        if any(peer_addr in net for net in settings.trusted_proxy_networks):
            incoming = (request.headers.get("X-Request-ID") or "").strip()
            if REQUEST_ID_RE.fullmatch(incoming):
                return incoming
    return uuid.uuid4().hex


def _pre_route_bucket(raw_path: str) -> str:
    if raw_path in {"/health", "/live", "/ready", "/metrics"}:
        return f"/_internal{raw_path}"
    for prefix in ("/api/v1/analytics", "/api/v1/auth", "/api/v1/links", "/api/v1/shorten"):
        if raw_path.startswith(prefix):
            return prefix
    if raw_path == "/":
        return "/"
    return "/_unmatched"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    logger.info("Starting %s (env=%s)...", settings.APP_NAME, settings.APP_ENV)
    embedded_worker = None
    embedded_thread = None
    try:
        if settings.RUN_MIGRATIONS_ON_STARTUP:
            run_migrations()
        open_db_pool()
        if settings.ANALYTICS_ENABLED and settings.EMBEDDED_ANALYTICS_WORKER_ENABLED:
            worker_count_raw = (os.environ.get("UVICORN_WORKERS") or "1").strip()
            if worker_count_raw != "1":
                logger.warning(
                    "Skipping embedded analytics consumer because UVICORN_WORKERS=%s (requires 1 worker).",
                    worker_count_raw,
                )
            else:
                embedded_worker = AnalyticsWorker(
                    db_conninfo=settings.worker_database_conninfo,
                    consumer_name="embedded-consumer-1",
                    metrics_port=0,
                    idle_poll_seconds=settings.ANALYTICS_WORKER_POLL_INTERVAL_SECONDS,
                    backlog_metrics_enabled=settings.ANALYTICS_BACKLOG_METRICS_ENABLED,
                )
                embedded_thread = threading.Thread(
                    target=embedded_worker.run_embedded_loop,
                    name="analytics-embedded-consumer",
                    daemon=True,
                )
                embedded_thread.start()
        yield
    except Exception as exc:
        logger.error("Application startup failed: %s", type(exc).__name__)
        raise
    finally:
        if embedded_worker is not None:
            embedded_worker.request_stop()
        if embedded_thread is not None and embedded_thread.is_alive():
            embedded_thread.join(timeout=5.0)
        logger.info("Shutting down database and Redis resources...")
        close_resources()
        mark_worker_dead()


def create_app() -> FastAPI:
    """Create and configure the FastAPI application instance."""
    application = FastAPI(
        title=settings.APP_NAME,
        description="A scalable, production-grade URL shortening service.",
        version=settings.APP_VERSION,
        lifespan=lifespan,
        docs_url="/docs" if settings.docs_enabled else None,
        redoc_url="/redoc" if settings.docs_enabled else None,
        openapi_url="/openapi.json" if settings.docs_enabled else None,
    )

    register_exception_handlers(application)

    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_credentials=settings.CORS_ALLOW_CREDENTIALS,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-CSRF-Token"],
    )

    @application.middleware("http")
    async def observability_middleware(request: Request, call_next):
        req_id = _extract_correlation_id(request)
        raw_path = request.url.path
        in_progress_bucket = _pre_route_bucket(raw_path)

        tok_req = request_id_ctx.set(req_id)
        tok_method = method_ctx.set(request.method)
        tok_route = route_ctx.set(in_progress_bucket)

        start = time.perf_counter()
        status_code = 500
        HTTP_REQUESTS_IN_PROGRESS.labels(route=in_progress_bucket).inc()
        try:
            if (
                settings.REQUIRE_EDGE_PROXY_SECRET
                and raw_path not in {"/live", "/ready", "/health"}
                and not edge_proxy_verified(request)
            ):
                response = JSONResponse(
                    status_code=403,
                    content={"detail": "Direct origin access is disabled."},
                )
            else:
                response = await call_next(request)
            status_code = response.status_code
        finally:
            HTTP_REQUESTS_IN_PROGRESS.labels(route=in_progress_bucket).dec()
            elapsed = max(0.0, time.perf_counter() - start)
            route_obj = request.scope.get("route")
            route_template = getattr(route_obj, "path", None)
            route_label = normalize_http_route(route_template, raw_path)
            route_ctx.set(route_label)
            status_class = f"{status_code // 100}xx"
            HTTP_REQUESTS_TOTAL.labels(
                method=request.method,
                route=route_label,
                status_class=status_class,
                status_code=str(status_code),
            ).inc()
            HTTP_REQUEST_DURATION_SECONDS.labels(
                method=request.method,
                route=route_label,
                status_class=status_class,
            ).observe(elapsed)
            log_level = logging.DEBUG if route_label.startswith("/_internal") else logging.INFO
            logger.log(
                log_level,
                "%s %s -> %d",
                request.method,
                route_label,
                status_code,
                extra={
                    "event_name": "http_request",
                    "status_code": status_code,
                    "duration_ms": elapsed * 1000.0,
                    "http_method": request.method,
                    "http_route": route_label,
                    "request_id": req_id,
                },
            )
            request_id_ctx.reset(tok_req)
            method_ctx.reset(tok_method)
            route_ctx.reset(tok_route)

        response.headers["X-Request-ID"] = req_id
        return response

    @application.get("/metrics", include_in_schema=False)
    def prometheus_metrics():
        if not settings.METRICS_ENABLED:
            return Response(status_code=404)
        payload, media_type = render_metrics()
        return Response(content=payload, media_type=media_type)

    application.include_router(health_router)
    application.include_router(auth_v1_router)
    application.include_router(links_v1_router)
    application.include_router(analytics_v1_router)
    application.include_router(urls_v1_router)
    application.include_router(redirect_router)
    return application


app = create_app()
