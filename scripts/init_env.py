#!/usr/bin/env python3
"""
Cross-platform environment bootstrap and validation script for URL Shortener.

Generates cryptographically random URL-safe secrets for fresh setups without
ever overwriting existing credentials silently or printing secret values.
"""

from __future__ import annotations

import argparse
from pathlib import Path
import secrets
import string
import sys
from urllib.parse import urlparse

_ALPHANUM = string.ascii_letters + string.digits
_PLACEHOLDER_PREFIXES = ("change_me", "replace_me", "your_", "example_")

_REQUIRED_KEYS = (
    "POSTGRES_DB",
    "POSTGRES_USER",
    "POSTGRES_PASSWORD",
    "MIGRATION_DATABASE_URL",
    "APP_DB_USER",
    "APP_DB_PASSWORD",
    "DATABASE_URL",
    "WORKER_DB_USER",
    "WORKER_DB_PASSWORD",
    "WORKER_DATABASE_URL",
    "MONITOR_DB_USER",
    "MONITOR_DB_PASSWORD",
    "CSRF_SECRET_KEY",
    "ANALYTICS_HMAC_SECRET",
    "GRAFANA_ADMIN_USER",
    "GRAFANA_ADMIN_PASSWORD",
)


def _gen_secret(length: int) -> str:
    return "".join(secrets.choice(_ALPHANUM) for _ in range(length))


def _parse_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        k, v = stripped.split("=", 1)
        values[k.strip()] = v.strip()
    return values


def _is_placeholder(val: str) -> bool:
    low = val.strip().lower()
    if not low:
        return True
    return any(low.startswith(p) or f":{p}" in low for p in _PLACEHOLDER_PREFIXES)


def validate_env_map(env_map: dict[str, str]) -> list[str]:
    errors: list[str] = []
    for key in _REQUIRED_KEYS:
        val = env_map.get(key, "")
        if _is_placeholder(val):
            errors.append(f"{key} is missing or still uses a placeholder value.")

    csrf = env_map.get("CSRF_SECRET_KEY", "")
    hmac_key = env_map.get("ANALYTICS_HMAC_SECRET", "")
    if len(csrf) < 32:
        errors.append("CSRF_SECRET_KEY must be at least 32 characters.")
    if len(hmac_key) < 32:
        errors.append("ANALYTICS_HMAC_SECRET must be at least 32 characters.")
    if csrf and hmac_key and csrf == hmac_key:
        errors.append("ANALYTICS_HMAC_SECRET must be distinct from CSRF_SECRET_KEY.")

    base_url = env_map.get("SHORT_BASE_URL", "")
    parsed = urlparse(base_url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        errors.append("SHORT_BASE_URL must be a valid HTTP(S) URL.")

    return errors


def build_fresh_env_text(
    template_path: Path,
    *,
    gateway_port: int = 8081,
    short_base_url: str = "http://localhost:8081",
) -> str:
    pg_pass = _gen_secret(28)
    app_pass = _gen_secret(28)
    worker_pass = _gen_secret(28)
    monitor_pass = _gen_secret(28)
    csrf_secret = _gen_secret(48)
    analytics_hmac = _gen_secret(48)
    grafana_pass = _gen_secret(24)

    parsed_base = urlparse(short_base_url.rstrip("/"))
    base_origin = (
        f"{parsed_base.scheme}://{parsed_base.netloc}"
        if parsed_base.scheme in {"http", "https"} and parsed_base.netloc
        else short_base_url.rstrip("/")
    )
    cors_candidates = [
        base_origin,
        f"http://localhost:{gateway_port}",
        f"http://127.0.0.1:{gateway_port}",
    ]
    if gateway_port in {8081, 18082} or parsed_base.hostname in {"localhost", "127.0.0.1"}:
        cors_candidates.extend(["http://localhost:5173", "http://127.0.0.1:5173"])
    cors_origins = ",".join(dict.fromkeys(cors_candidates))

    overrides = {
        "POSTGRES_DB": "urlshortener",
        "POSTGRES_USER": "urladmin",
        "POSTGRES_PASSWORD": pg_pass,
        "MIGRATION_DATABASE_URL": f"postgresql://urladmin:{pg_pass}@postgres:5432/urlshortener",
        "APP_DB_USER": "shortener_app",
        "APP_DB_PASSWORD": app_pass,
        "DATABASE_URL": f"postgresql://shortener_app:{app_pass}@postgres:5432/urlshortener",
        "WORKER_DB_USER": "shortener_worker",
        "WORKER_DB_PASSWORD": worker_pass,
        "WORKER_DATABASE_URL": f"postgresql://shortener_worker:{worker_pass}@postgres:5432/urlshortener",
        "MONITOR_DB_USER": "shortener_monitor",
        "MONITOR_DB_PASSWORD": monitor_pass,
        "ANALYTICS_HMAC_SECRET": analytics_hmac,
        "CSRF_SECRET_KEY": csrf_secret,
        "GATEWAY_PORT": str(gateway_port),
        "SHORT_BASE_URL": short_base_url.rstrip("/"),
        "CORS_ORIGINS": cors_origins,
        "GRAFANA_ADMIN_PASSWORD": grafana_pass,
    }

    lines_out: list[str] = []
    seen_keys: set[str] = set()
    if template_path.exists():
        for raw_line in template_path.read_text(encoding="utf-8").splitlines():
            stripped = raw_line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                lines_out.append(raw_line)
                continue
            key, _val = stripped.split("=", 1)
            key = key.strip()
            seen_keys.add(key)
            if key in overrides:
                lines_out.append(f"{key}={overrides[key]}")
            else:
                lines_out.append(raw_line)
    for k, v in overrides.items():
        if k not in seen_keys:
            lines_out.append(f"{k}={v}")

    return "\n".join(lines_out) + "\n"


def main(argv: list[str] | None = None) -> int:
    repo_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description="Initialize or validate local URL Shortener .env configuration.")
    parser.add_argument("--env-file", default=str(repo_root / ".env"), help="Target .env path")
    parser.add_argument("--template", default=str(repo_root / ".env.example"), help="Source .env.example template")
    parser.add_argument("--gateway-port", type=int, default=8081, help="Host gateway port for fresh env")
    parser.add_argument("--short-base-url", default=None, help="Public SHORT_BASE_URL for fresh env")
    parser.add_argument("--validate-only", action="store_true", help="Validate existing env file without writing")
    parser.add_argument(
        "--force",
        action="store_true",
        help="Allow overwriting an existing env file (refused unless explicitly requested)",
    )
    args = parser.parse_args(argv)

    env_path = Path(args.env_file)
    template_path = Path(args.template)
    base_url = args.short_base_url or f"http://localhost:{args.gateway_port}"

    if args.validate_only:
        if not env_path.exists():
            print(f"[ERROR] Env file does not exist: {env_path}", file=sys.stderr)
            return 1
        errs = validate_env_map(_parse_env_file(env_path))
        if errs:
            print("[INVALID] Environment validation failed:", file=sys.stderr)
            for err in errs:
                print(f"  - {err}", file=sys.stderr)
            return 1
        print(f"[OK] {env_path} passed required secret and URL validation (values redacted).")
        return 0

    if env_path.exists() and not args.force:
        print(
            f"[REFUSED] {env_path} already exists. Existing credentials will NOT be overwritten. "
            "Pass --validate-only to check it.",
            file=sys.stderr,
        )
        return 2

    if not template_path.exists():
        print(f"[ERROR] Missing template file: {template_path}", file=sys.stderr)
        return 1

    rendered = build_fresh_env_text(
        template_path,
        gateway_port=args.gateway_port,
        short_base_url=base_url,
    )
    env_path.parent.mkdir(parents=True, exist_ok=True)
    env_path.write_text(rendered, encoding="utf-8", newline="\n")
    try:
        env_path.chmod(0o600)
    except OSError:
        pass

    errs = validate_env_map(_parse_env_file(env_path))
    if errs:
        print("[ERROR] Generated configuration failed self-check:", file=sys.stderr)
        return 1

    print(f"[CREATED] Generated secure local configuration at {env_path} (secrets omitted from output).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
