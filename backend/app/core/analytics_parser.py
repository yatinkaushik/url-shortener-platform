from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache
import hashlib
import hmac
import ipaddress
import re
from typing import Optional
from urllib.parse import urlparse

from ua_parser import parse as ua_parse

MAX_USER_AGENT_INPUT_LEN = 512
MAX_REFERRER_HOST_LEN = 128

DIRECT_REFERRER = "Direct / Unknown"
_HOST_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*$")

_BOT_UA_TOKENS = (
    "bot",
    "crawler",
    "spider",
    "slurp",
    "curl/",
    "wget/",
    "python-requests",
    "python-urllib",
    "httpx",
    "aiohttp",
    "go-http-client",
    "java/",
    "okhttp",
    "headless",
    "playwright",
    "puppeteer",
    "selenium",
    "lighthouse",
    "pingdom",
    "uptime",
    "facebookexternalhit",
    "twitterbot",
    "slackbot",
    "discordbot",
    "linkedinbot",
    "whatsapp",
    "telegrambot",
    "googlebot",
    "bingbot",
    "yandex",
    "baiduspider",
    "duckduckbot",
    "semrush",
    "ahrefs",
)

_BROWSER_MAP = {
    "chrome": "Chrome",
    "chrome mobile": "Chrome",
    "chrome mobile webview": "Chrome",
    "chromium": "Chrome",
    "firefox": "Firefox",
    "firefox mobile": "Firefox",
    "safari": "Safari",
    "mobile safari": "Safari",
    "edge": "Edge",
    "edge mobile": "Edge",
    "opera": "Opera",
    "opera mini": "Opera",
    "opera mobile": "Opera",
    "samsung internet": "Samsung Internet",
}

_OS_MAP = {
    "windows": "Windows",
    "mac os x": "macOS",
    "macos": "macOS",
    "linux": "Linux",
    "ubuntu": "Linux",
    "fedora": "Linux",
    "debian": "Linux",
    "chrome os": "Linux",
    "android": "Android",
    "ios": "iOS",
}

_MOBILE_DEVICE_FAMILIES = {"iphone", "android", "smartphone", "windows phone"}
_TABLET_DEVICE_FAMILIES = {"ipad", "tablet", "kindle"}


@dataclass(frozen=True)
class ParsedClientMetrics:
    browser: str
    os: str
    device: str
    is_bot: bool


def compute_visitor_hash(client_ip: str, secret_key: str, occurred_at: datetime) -> str:
    """
    Generate a daily-rotated HMAC-SHA256 pseudonymous visitor identifier.
    Rotation happens daily in UTC (YYYY-MM-DD); raw IP addresses are never stored.
    Note: Pseudonymization reduces re-identification risk but is not full anonymization.
    """
    utc_day = occurred_at.astimezone(timezone.utc).strftime("%Y-%m-%d")
    payload = f"v1:{utc_day}:{client_ip or 'unknown'}".encode("utf-8")
    return hmac.new(secret_key.encode("utf-8"), payload, hashlib.sha256).hexdigest()


def normalize_referrer_host(raw_referer: Optional[str], self_host: Optional[str] = None) -> str:
    """
    Extract and normalize only the referrer hostname (stripping scheme, path, query,
    fragment, credentials, and control chars). Returns 'Direct / Unknown' on absent,
    invalid, self-referential, or unsafe inputs.
    """
    if not raw_referer or not isinstance(raw_referer, str):
        return DIRECT_REFERRER

    cleaned = raw_referer.strip()
    if not cleaned or len(cleaned) > 2048:
        return DIRECT_REFERRER
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        return DIRECT_REFERRER

    try:
        parsed = urlparse(cleaned)
    except ValueError:
        return DIRECT_REFERRER

    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        return DIRECT_REFERRER

    host_raw = parsed.hostname.strip().rstrip(".")
    if not host_raw:
        return DIRECT_REFERRER

    # Convert IP/private literals -> omit raw IP referrers for privacy
    try:
        ipaddress.ip_address(host_raw)
        return DIRECT_REFERRER
    except ValueError:
        pass

    try:
        ascii_host = host_raw.encode("idna").decode("ascii").lower()
    except UnicodeError:
        return DIRECT_REFERRER

    if ascii_host.startswith("www.") and len(ascii_host) > 4:
        ascii_host = ascii_host[4:]

    if len(ascii_host) > MAX_REFERRER_HOST_LEN or not _HOST_RE.fullmatch(ascii_host):
        return DIRECT_REFERRER

    if self_host:
        norm_self = self_host.strip().lower()
        if norm_self.startswith("www."):
            norm_self = norm_self[4:]
        if ascii_host == norm_self:
            return DIRECT_REFERRER

    return ascii_host


@lru_cache(maxsize=2048)
def _classify_ua_cached(bounded_ua: str, is_prefetch: bool) -> ParsedClientMetrics:
    lowered = bounded_ua.lower()
    is_bot_hint = is_prefetch or any(tok in lowered for tok in _BOT_UA_TOKENS)

    parsed = ua_parse(bounded_ua)
    ua_family = (parsed.user_agent.family if parsed.user_agent else "") or ""
    os_family = (parsed.os.family if parsed.os else "") or ""
    dev_family = (parsed.device.family if parsed.device else "") or ""

    if dev_family.lower() == "spider" or is_bot_hint:
        return ParsedClientMetrics(
            browser="Bot / Automated",
            os="Bot / Automated",
            device="Bot",
            is_bot=True,
        )

    browser = _BROWSER_MAP.get(ua_family.lower(), "Other" if ua_family and ua_family != "Other" else "Unknown")
    os_name = _OS_MAP.get(os_family.lower(), "Other" if os_family and os_family != "Other" else "Unknown")

    dev_lower = dev_family.lower()
    if dev_lower in _TABLET_DEVICE_FAMILIES or "tablet" in lowered or "ipad" in lowered:
        device = "Tablet"
    elif (
        dev_lower in _MOBILE_DEVICE_FAMILIES
        or os_name in {"Android", "iOS"}
        or "mobile" in lowered
    ):
        device = "Mobile"
    elif os_name in {"Windows", "macOS", "Linux"}:
        device = "Desktop"
    else:
        device = "Other"

    return ParsedClientMetrics(browser=browser, os=os_name, device=device, is_bot=False)


def classify_user_agent(
    raw_user_agent: Optional[str],
    *,
    is_prefetch: bool = False,
) -> ParsedClientMetrics:
    """
    Classify User-Agent and prefetch hints into coarse allowlisted browser, OS,
    device, and suspected-bot categories without storing raw user-agent strings.
    Note: User-Agent headers are client-supplied and can be spoofed.
    """
    if not raw_user_agent or not isinstance(raw_user_agent, str):
        if is_prefetch:
            return ParsedClientMetrics(browser="Bot / Automated", os="Bot / Automated", device="Bot", is_bot=True)
        return ParsedClientMetrics(browser="Unknown", os="Unknown", device="Other", is_bot=False)

    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_user_agent):
        return ParsedClientMetrics(browser="Unknown", os="Unknown", device="Other", is_bot=False)

    bounded_ua = raw_user_agent.strip()[:MAX_USER_AGENT_INPUT_LEN]
    if not bounded_ua:
        return ParsedClientMetrics(browser="Unknown", os="Unknown", device="Other", is_bot=False)

    return _classify_ua_cached(bounded_ua, is_prefetch)
