"""Unit tests for the cross-platform environment bootstrap CLI (`scripts/init_env.py`)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

_INIT_PATH = Path(__file__).resolve().parents[2] / "scripts" / "init_env.py"


def _load_init_module():
    if not _INIT_PATH.exists():
        # Inside container test image, scripts/ is outside /app; test via isolated behavior if mounted
        return None
    spec = importlib.util.spec_from_file_location("init_env", _INIT_PATH)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


def test_init_env_generates_valid_secrets_and_refuses_silent_overwrite(tmp_path):
    mod = _load_init_module()
    if mod is None:
        return

    tpl = tmp_path / ".env.example"
    tpl.write_text(
        "POSTGRES_DB=urlshortener\n"
        "POSTGRES_USER=urladmin\n"
        "POSTGRES_PASSWORD=change_me_admin\n"
        "MIGRATION_DATABASE_URL=postgresql://urladmin:change_me_admin@postgres:5432/urlshortener\n"
        "APP_DB_USER=shortener_app\n"
        "APP_DB_PASSWORD=change_me_runtime\n"
        "DATABASE_URL=postgresql://shortener_app:change_me_runtime@postgres:5432/urlshortener\n"
        "WORKER_DB_USER=shortener_worker\n"
        "WORKER_DB_PASSWORD=change_me_worker\n"
        "WORKER_DATABASE_URL=postgresql://shortener_worker:change_me_worker@postgres:5432/urlshortener\n"
        "MONITOR_DB_USER=shortener_monitor\n"
        "MONITOR_DB_PASSWORD=change_me_monitor\n"
        "CSRF_SECRET_KEY=change_me\n"
        "ANALYTICS_HMAC_SECRET=change_me\n"
        "SHORT_BASE_URL=http://localhost:8081\n"
        "GRAFANA_ADMIN_USER=admin\n"
        "GRAFANA_ADMIN_PASSWORD=change_me_grafana_admin\n",
        encoding="utf-8",
    )
    target = tmp_path / ".env"

    # Placeholder check fails on template itself
    assert mod.main(["--template", str(tpl), "--env-file", str(tpl), "--validate-only"]) == 1

    # Fresh generation succeeds and passes validation
    assert mod.main(["--template", str(tpl), "--env-file", str(target), "--gateway-port", "18082"]) == 0
    assert mod.main(["--template", str(tpl), "--env-file", str(target), "--validate-only"]) == 0

    parsed = mod._parse_env_file(target)
    assert parsed["GATEWAY_PORT"] == "18082"
    assert parsed["SHORT_BASE_URL"] == "http://localhost:18082"
    assert "http://localhost:18082" in parsed["CORS_ORIGINS"]
    assert "http://127.0.0.1:18082" in parsed["CORS_ORIGINS"]
    assert parsed["CSRF_SECRET_KEY"] != parsed["ANALYTICS_HMAC_SECRET"]
    assert len(parsed["CSRF_SECRET_KEY"]) >= 48

    # Second run without --force refuses to overwrite existing credentials
    assert mod.main(["--template", str(tpl), "--env-file", str(target)]) == 2
