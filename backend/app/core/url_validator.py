import ipaddress
import socket
from typing import Optional, Union
from urllib.parse import urlsplit

from app.core.config import Settings, settings as default_settings

IPAddress = Union[ipaddress.IPv4Address, ipaddress.IPv6Address]

_DISALLOWED_HOSTNAMES = {
    "localhost",
    "localhost.localdomain",
    "ip6-localhost",
    "ip6-loopback",
}


def _default_port(scheme: str) -> Optional[int]:
    if scheme == "http":
        return 80
    if scheme == "https":
        return 443
    return None


def _parse_literal_ip(host: str) -> Optional[IPAddress]:
    """
    Parse standard IPv4/IPv6 literals as well as non-canonical IPv4 forms
    (decimal integer, hex, octal) purely syntactically without DNS resolution.
    """
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        pass

    try:
        packed = socket.inet_aton(host)
        return ipaddress.IPv4Address(packed)
    except OSError:
        return None


def _is_disallowed_ip(ip: IPAddress) -> bool:
    """Check whether an IP (or embedded IPv4 inside IPv6) is non-public/disallowed."""
    candidates: list[IPAddress] = [ip]
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            candidates.append(ip.ipv4_mapped)
        if ip.sixtofour is not None:
            candidates.append(ip.sixtofour)
        if ip.teredo is not None:
            candidates.extend(ip.teredo)

    for candidate in candidates:
        if (
            candidate.is_loopback
            or candidate.is_private
            or candidate.is_link_local
            or candidate.is_unspecified
            or candidate.is_multicast
            or candidate.is_reserved
            or not candidate.is_global
        ):
            return True
    return False


def validate_destination_url(raw_url: str, cfg: Optional[Settings] = None) -> str:
    """
    Syntactically validate a destination URL without performing DNS lookups or outbound fetches.
    Raises ValueError with a safe user-facing reason on policy violations.
    """
    active = cfg or default_settings

    if not isinstance(raw_url, str) or not raw_url.strip():
        raise ValueError("URL must be a non-empty string.")

    if len(raw_url) > active.MAX_DESTINATION_URL_LENGTH:
        raise ValueError(
            f"Destination URL exceeds maximum length of {active.MAX_DESTINATION_URL_LENGTH} characters."
        )

    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_url):
        raise ValueError("Destination URL contains disallowed control characters.")

    parsed = urlsplit(raw_url.strip())
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"}:
        raise ValueError("Only HTTP and HTTPS URLs are supported.")

    if parsed.username is not None or parsed.password is not None:
        raise ValueError("URLs containing embedded credentials are not allowed.")

    hostname = parsed.hostname
    if not hostname:
        raise ValueError("Destination URL must include a valid host.")

    normalized_host = hostname.rstrip(".").lower()
    if not normalized_host:
        raise ValueError("Destination URL must include a valid host.")

    try:
        dest_port = parsed.port or _default_port(scheme)
    except ValueError as exc:
        raise ValueError("Destination URL contains an invalid port.") from exc

    # Always block self-referential shortener loops (even if local destinations are enabled in dev)
    base_parsed = urlsplit(active.SHORT_BASE_URL)
    base_host = (base_parsed.hostname or "").rstrip(".").lower()
    base_port = base_parsed.port or _default_port(base_parsed.scheme.lower())
    if base_host and normalized_host == base_host and dest_port == base_port:
        raise ValueError("Self-referential shortener URLs are not allowed.")

    if not active.ALLOW_LOCAL_DESTINATION_URLS:
        if normalized_host in _DISALLOWED_HOSTNAMES or normalized_host.endswith(".localhost"):
            raise ValueError("Localhost and loopback destination URLs are not allowed.")

        ip = _parse_literal_ip(normalized_host)
        if ip is not None and _is_disallowed_ip(ip):
            raise ValueError("Private, loopback, or non-public IP destinations are not allowed.")

    return raw_url.strip()
