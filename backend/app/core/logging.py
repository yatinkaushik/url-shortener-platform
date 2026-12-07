import hashlib
import re
from urllib.parse import urlparse

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")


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
