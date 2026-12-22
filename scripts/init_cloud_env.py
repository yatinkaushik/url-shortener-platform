#!/usr/bin/env python3
"""Helper utilities to configure Render backend proxy destination in frontend/vercel.json
and generate cryptographically strong secrets locally without writing credentials to Git."""

from __future__ import annotations

import argparse
from pathlib import Path
import re
import secrets
from urllib.parse import urlparse


DEFAULT_VERCEL_JSON = Path(__file__).resolve().parents[1] / "frontend" / "vercel.json"
_RENDER_ORIGIN_RE = re.compile(r"https://[A-Za-z0-9_.-]+\.onrender\.com")


def _validate_https_origin(raw_url: str) -> str:
    parsed = urlparse(raw_url.strip())
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError("Render backend URL must be a valid https:// origin (without path).")
    if parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
        raise ValueError("Provide the base https:// origin only (no path or query string).")
    return f"https://{parsed.netloc}"


def update_vercel_backend_origin(vercel_json_path: Path, backend_origin: str) -> int:
    normalized = _validate_https_origin(backend_origin)
    raw = vercel_json_path.read_text(encoding="utf-8")
    updated, replacements = _RENDER_ORIGIN_RE.subn(normalized, raw)
    if replacements == 0:
        raise ValueError(
            f"No Render origin placeholder or *.onrender.com destination found in {vercel_json_path}."
        )
    vercel_json_path.write_text(updated, encoding="utf-8")
    return replacements


def generate_cloud_secrets() -> dict[str, str]:
    """Generate distinct non-tracked credentials for operator copy-paste into Neon/Render dashboards."""
    return {
        "APP_DB_PASSWORD": secrets.token_urlsafe(24),
        "WORKER_DB_PASSWORD": secrets.token_urlsafe(24),
        "CSRF_SECRET_KEY": secrets.token_urlsafe(36),
        "ANALYTICS_HMAC_SECRET": secrets.token_urlsafe(36),
        "EDGE_PROXY_SECRET": secrets.token_urlsafe(36),
        "REGISTRATION_INVITE_CODE": f"demo-{secrets.token_urlsafe(12)}",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Free cloud deployment configuration helper")
    parser.add_argument(
        "--set-render-url",
        help="Update frontend/vercel.json rewrites from placeholder to your https://<service>.onrender.com origin",
    )
    parser.add_argument(
        "--vercel-json",
        type=Path,
        default=DEFAULT_VERCEL_JSON,
        help="Path to frontend/vercel.json",
    )
    parser.add_argument(
        "--generate-secrets",
        action="store_true",
        help="Print freshly generated random secrets for manual Render Dashboard entry (never writes to repo)",
    )
    args = parser.parse_args(argv)

    if not args.set_render_url and not args.generate_secrets:
        parser.print_help()
        return 1

    if args.set_render_url:
        count = update_vercel_backend_origin(args.vercel_json, args.set_render_url)
        print(f"Updated {count} rewrite destination(s) in {args.vercel_json}.")

    if args.generate_secrets:
        generated = generate_cloud_secrets()
        print("# Paste these fresh secrets directly into Render Dashboard (do NOT commit them):")
        for key, value in generated.items():
            print(f"{key}={value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
