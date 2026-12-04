from urllib.parse import urlparse


def sanitize_url_for_log(url: str) -> str:
    """
    Strip embedded credentials, query parameters, and fragments from URLs before logging
    so sensitive tokens or PII in destination URLs are never written to logs.
    """
    try:
        parsed = urlparse(url)
        host = parsed.hostname or ""
        if parsed.port:
            host = f"{host}:{parsed.port}"
        path = parsed.path or "/"
        suffix = "?[redacted]" if parsed.query else ""
        return f"{parsed.scheme}://{host}{path}{suffix}"
    except Exception:
        return "<unparseable-url>"
