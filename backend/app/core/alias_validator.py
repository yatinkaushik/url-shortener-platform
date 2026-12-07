import re

ALIAS_MIN_LENGTH = 3
ALIAS_MAX_LENGTH = 32
ALIAS_PATTERN = re.compile(r"^[0-9a-zA-Z][0-9a-zA-Z_-]{1,30}[0-9a-zA-Z]$")

# Reserved namespaces derived from Nginx gateway routes, FastAPI endpoints, static assets,
# and foreseeable application/auth routes. Checked case-insensitively.
RESERVED_ALIASES: frozenset[str] = frozenset(
    {
        "api",
        "v1",
        "shorten",
        "health",
        "ready",
        "live",
        "docs",
        "redoc",
        "openapi",
        "assets",
        "static",
        "admin",
        "login",
        "logout",
        "register",
        "auth",
        "account",
        "profile",
        "users",
        "dashboard",
        "settings",
        "metrics",
        "status",
        "favicon",
        "robots",
        "sitemap",
        "manifest",
        "well-known",
        "urls",
        "links",
        "qr",
        "history",
        "export",
        "analytics",
    }
)


def validate_custom_alias(raw_alias: str) -> str:
    """
    Validate a user-supplied custom alias against length, character, boundary,
    and case-insensitive reserved-namespace policies.
    """
    if not isinstance(raw_alias, str) or not raw_alias:
        raise ValueError("Custom alias cannot be empty.")

    if any(ord(ch) < 32 or ord(ch) == 127 or ch.isspace() for ch in raw_alias):
        raise ValueError("Custom alias cannot contain whitespace or control characters.")

    if "/" in raw_alias or "." in raw_alias or "%" in raw_alias:
        raise ValueError("Custom alias cannot contain slashes, dots, or percent escapes.")

    if len(raw_alias) < ALIAS_MIN_LENGTH or len(raw_alias) > ALIAS_MAX_LENGTH:
        raise ValueError(
            f"Custom alias must be between {ALIAS_MIN_LENGTH} and {ALIAS_MAX_LENGTH} characters."
        )

    if not ALIAS_PATTERN.fullmatch(raw_alias):
        raise ValueError(
            "Custom alias may only contain ASCII letters, numbers, '-' and '_', "
            "and must start and end with a letter or number."
        )

    if raw_alias.lower() in RESERVED_ALIASES:
        raise ValueError("This alias is reserved by the application and cannot be used.")

    return raw_alias


def is_valid_lookup_code(short_code: str) -> bool:
    """Fast syntactic + reserved-word check before hitting Redis or PostgreSQL."""
    return bool(ALIAS_PATTERN.fullmatch(short_code)) and short_code.lower() not in RESERVED_ALIASES
