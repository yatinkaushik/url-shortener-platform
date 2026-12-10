from contextvars import ContextVar
from datetime import datetime, timezone
import hashlib
import json
import logging
import re
from typing import Optional
from urllib.parse import urlparse

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
REQUEST_ID_RE = re.compile(r"^[0-9a-zA-Z_-]{8,64}$")

request_id_ctx: ContextVar[str] = ContextVar("request_id", default="-")
route_ctx: ContextVar[str] = ContextVar("route", default="-")
method_ctx: ContextVar[str] = ContextVar("method", default="-")


def sanitize_log_value(value: str, max_len: int = 120) -> str:
    """Strip CR/LF and control characters from user-controlled text to prevent log injection."""
    cleaned = _CONTROL_CHARS_RE.sub("", str(value))
    if len(cleaned) > max_len:
        return cleaned[:max_len] + "..."
    return cleaned


def sanitize_url_for_log(url: str) -> str:
    """
    Strip embedded credentials, query parameters, fragments, and control characters
    from URLs before logging so private tokens or PII are never recorded.
    """
    try:
        parsed = urlparse(url)
        scheme = sanitize_log_value(parsed.scheme or "unknown", max_len=16)
        host = sanitize_log_value(parsed.hostname or "", max_len=128)
        if parsed.port:
            host = f"{host}:{parsed.port}"
        path = sanitize_log_value(parsed.path or "/", max_len=128)
        suffix = "?[redacted]" if parsed.query else ""
        return f"{scheme}://{host}{path}{suffix}"
    except Exception:
        return "<unparseable-url>"


def hash_ip_for_log(client_ip: str) -> str:
    """Return a short non-reversible digest of a client IP for security event correlation."""
    return hashlib.sha256(client_ip.encode("utf-8")).hexdigest()[:12]


class StructuredJsonFormatter(logging.Formatter):
    """Emit sanitized single-line JSON logs with correlation metadata and zero raw secrets."""

    def __init__(self, service_name: str = "backend") -> None:
        super().__init__()
        self.service_name = service_name

    def format(self, record: logging.LogRecord) -> str:
        ts = datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat()
        payload: dict[str, object] = {
            "timestamp": ts,
            "severity": record.levelname,
            "service": getattr(record, "service_name", self.service_name),
            "logger": record.name,
            "event": sanitize_log_value(getattr(record, "event_name", record.name), max_len=64),
            "request_id": getattr(record, "request_id", None) or request_id_ctx.get(),
            "method": getattr(record, "http_method", None) or method_ctx.get(),
            "route": getattr(record, "http_route", None) or route_ctx.get(),
            "message": sanitize_log_value(record.getMessage(), max_len=500),
        }
        status_code = getattr(record, "status_code", None)
        if status_code is not None:
            payload["status"] = int(status_code)
        duration_ms = getattr(record, "duration_ms", None)
        if duration_ms is not None:
            payload["duration_ms"] = round(float(duration_ms), 2)
        error_type = getattr(record, "error_type", None)
        if error_type:
            payload["error_type"] = sanitize_log_value(str(error_type), max_len=64)
        return json.dumps(payload, separators=(",", ":"))


def configure_logging(
    *,
    service_name: str = "backend",
    log_format: str = "json",
    log_level: str = "INFO",
) -> None:
    """Configure root and service loggers cleanly without exposing raw secrets."""
    root = logging.getLogger()
    level = getattr(logging, log_level.upper(), logging.INFO)
    root.setLevel(level)

    formatter: logging.Formatter
    if log_format == "json":
        formatter = StructuredJsonFormatter(service_name=service_name)
    else:
        formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")

    if not root.handlers:
        handler = logging.StreamHandler()
        root.addHandler(handler)
    for h in root.handlers:
        h.setFormatter(formatter)

    # Keep third-party HTTP/access noise at WARNING unless explicitly DEBUG
    for noisy in ("uvicorn.access",):
        logging.getLogger(noisy).setLevel(logging.WARNING if log_format == "json" else level)


def log_structured_event(
    logger_obj: logging.Logger,
    level: int,
    event_name: str,
    message: str,
    *,
    service_name: Optional[str] = None,
    status_code: Optional[int] = None,
    duration_ms: Optional[float] = None,
    error_type: Optional[str] = None,
) -> None:
    extra: dict[str, object] = {"event_name": event_name}
    if service_name:
        extra["service_name"] = service_name
    if status_code is not None:
        extra["status_code"] = status_code
    if duration_ms is not None:
        extra["duration_ms"] = duration_ms
    if error_type:
        extra["error_type"] = error_type
    logger_obj.log(level, message, extra=extra)
