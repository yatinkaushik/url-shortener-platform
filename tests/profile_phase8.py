"""
Isolated hot-path, Redis, worker, and PostgreSQL EXPLAIN (ANALYZE, BUFFERS) profiler.
Strictly refuses primary infrastructure (`url-shortener`, `urlshortener`, `:8081`).
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import statistics
import subprocess
import tempfile
import time

DEFAULT_PROJECT = "url-shortener-bench"
DEFAULT_DB = "test_db"
DEFAULT_MANIFEST = str(Path(tempfile.gettempdir()) / "urlshortener_phase8_manifest.json")


def assert_isolated(project: str, db_name: str) -> None:
    if project.strip() in {"url-shortener", "primary", ""}:
        raise SystemExit(f"REFUSING primary project '{project}'.")
    if db_name.strip() == "urlshortener":
        raise SystemExit("REFUSING primary database 'urlshortener'.")


def run_psql(project: str, db_name: str, sql: str, user: str = "test_admin") -> str:
    return subprocess.check_output(
        ["docker", "exec", f"{project}-postgres-1", "psql", "-U", user, "-d", db_name, "-X", "-tAc", sql],
        text=True,
    ).strip()


def run_explain(project: str, db_name: str, sql: str, user: str = "test_app") -> list[str]:
    wrapped = f"BEGIN; SET LOCAL statement_timeout = '5000ms'; EXPLAIN (ANALYZE, BUFFERS) {sql}; ROLLBACK;"
    out = subprocess.check_output(
        ["docker", "exec", "-i", f"{project}-postgres-1", "psql", "-U", user, "-d", db_name, "-X"],
        input=wrapped,
        text=True,
    )
    return [line.rstrip() for line in out.splitlines() if line.strip() and line.strip() not in ("BEGIN", "SET", "ROLLBACK")]


def profile_hotpath_in_backend(project: str, anon_code: str, owned_code: str) -> dict:
    be_c = f"{project}-backend-1"
    script = f"""
import json, statistics, time, uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from fastapi import Request
from app.core.config import settings
from app.core.rate_limiter import extract_client_ip, _RATE_LIMIT_LUA
from app.core.analytics_parser import classify_user_agent, compute_visitor_hash, normalize_referrer_host
from app.db.connection import rate_limit_redis_client, analytics_redis_client, redis_client, open_db_pool, close_resources
from app.services import cache as cache_service, shortener as shortener_service
from app.db import url_repository

open_db_pool()
scope = {{
    "type": "http",
    "method": "GET",
    "path": "/{anon_code}",
    "headers": [
        (b"host", b"localhost:18080"),
        (b"x-real-ip", b"198.51.100.42"),
        (b"referer", b"https://github.com/trending?since=daily"),
        (b"user-agent", b"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/128.0.0.0 Safari/537.36"),
    ],
    "client": ("172.18.0.10", 54321),
}}
req = Request(scope)

def bench(fn, iters=200):
    fn()
    vals = []
    for _ in range(iters):
        t0 = time.perf_counter_ns()
        fn()
        vals.append((time.perf_counter_ns() - t0) / 1000.0)
    vals.sort()
    return {{
        "p50_us": round(statistics.median(vals), 1),
        "p95_us": round(vals[int(len(vals) * 0.95) - 1], 1),
        "mean_us": round(statistics.mean(vals), 1),
    }}

# Ensure positive cache entry exists
resolved = shortener_service.resolve_short_url_with_meta({anon_code!r})

steps = {{
    "extract_client_ip": bench(lambda: extract_client_ip(req)),
    "redis_rate_limit_lua": bench(lambda: rate_limit_redis_client.eval(_RATE_LIMIT_LUA, 1, "ratelimit:prof:198.51.100.42", 60)),
    "redis_cache_get_hit": bench(lambda: cache_service.get_cache_entry({anon_code!r})),
    "pg_lookup_short_code": bench(lambda: url_repository.get_url_by_short_code({owned_code!r}), iters=100),
    "ua_classify": bench(lambda: classify_user_agent(req.headers.get("User-Agent"))),
    "referrer_normalize": bench(lambda: normalize_referrer_host(req.headers.get("Referer"), self_host="localhost")),
    "visitor_hmac": bench(lambda: compute_visitor_hash("198.51.100.42", settings.ANALYTICS_HMAC_SECRET, datetime.now(timezone.utc))),
    "analytics_xadd": bench(lambda: analytics_redis_client.xadd("analytics:clicks:prof", {{"event_id": str(uuid.uuid4()), "url_id": str(resolved.url_id)}}, maxlen=1000, approximate=True)),
}}
analytics_redis_client.delete("analytics:clicks:prof")
rate_limit_redis_client.delete("ratelimit:prof:198.51.100.42")
cache_info = redis_client.info("commandstats")
print(json.dumps({{"hotpath_us": steps, "cache_entry_bytes": len(redis_client.get("url:{anon_code}") or "")}}))
close_resources()
"""
    raw = subprocess.check_output(["docker", "exec", be_c, "python", "-c", script], text=True)
    return json.loads(raw)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", default=DEFAULT_PROJECT)
    parser.add_argument("--db-name", default=DEFAULT_DB)
    parser.add_argument("--manifest", default=DEFAULT_MANIFEST)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    assert_isolated(args.project, args.db_name)
    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    anon_code = manifest["sample_codes"]["anon_active"][0]
    owned_code = manifest["sample_codes"]["hot_primary_code"]
    owner_id = int(manifest["primary_user"]["id"])
    hot_url_id = int(run_psql(args.project, args.db_name, f"SELECT id FROM urls WHERE short_code = '{owned_code}';"))

    queries = {
        "short_code_lookup": f"SELECT id, original_url, expires_at, (owner_id IS NOT NULL), (deactivated_at IS NOT NULL OR deleted_at IS NOT NULL) FROM urls WHERE short_code = '{owned_code}'",
        "owner_links_counts": f"SELECT COUNT(*), COUNT(*) FILTER (WHERE deactivated_at IS NULL AND (expires_at IS NULL OR expires_at > NOW())), COUNT(*) FILTER (WHERE deactivated_at IS NULL AND expires_at IS NOT NULL AND expires_at <= NOW()), COUNT(*) FILTER (WHERE deactivated_at IS NOT NULL) FROM urls WHERE owner_id = {owner_id} AND deleted_at IS NULL",
        "owner_links_page": f"SELECT short_code, original_url, title, created_at, updated_at, expires_at, deactivated_at FROM urls WHERE owner_id = {owner_id} AND deleted_at IS NULL ORDER BY created_at DESC, id DESC LIMIT 10 OFFSET 0",
        "owner_links_search_ilike": f"SELECT short_code, original_url, title FROM urls WHERE owner_id = {owner_id} AND deleted_at IS NULL AND (COALESCE(title, '') ILIKE '%Campaign%' ESCAPE '\\' OR short_code ILIKE '%Campaign%' ESCAPE '\\' OR original_url ILIKE '%Campaign%' ESCAPE '\\') ORDER BY created_at DESC, id DESC LIMIT 10 OFFSET 0",
        "analytics_overview_summary": f"SELECT COUNT(*)::INT, COUNT(*) FILTER (WHERE NOT c.is_bot)::INT, COUNT(*) FILTER (WHERE c.is_bot)::INT, COUNT(DISTINCT c.visitor_hash)::INT FROM click_events c JOIN urls u ON u.id = c.url_id WHERE u.owner_id = {owner_id} AND c.occurred_at >= NOW() - INTERVAL '30 days' AND c.occurred_at <= NOW()",
        "analytics_overview_timeseries": f"SELECT (date_trunc('day', c.occurred_at AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'), COUNT(*)::INT, COUNT(DISTINCT c.visitor_hash)::INT FROM click_events c JOIN urls u ON u.id = c.url_id WHERE u.owner_id = {owner_id} AND c.occurred_at >= NOW() - INTERVAL '30 days' AND c.occurred_at <= NOW() GROUP BY 1 ORDER BY 1 ASC",
        "analytics_overview_referrers": f"SELECT c.referrer_host, COUNT(*)::INT, COUNT(DISTINCT c.visitor_hash)::INT FROM click_events c JOIN urls u ON u.id = c.url_id WHERE u.owner_id = {owner_id} AND c.occurred_at >= NOW() - INTERVAL '30 days' AND c.occurred_at <= NOW() GROUP BY 1 ORDER BY 2 DESC, 1 ASC LIMIT 10",
        "analytics_overview_top_links": f"SELECT u.short_code, u.title, COUNT(*)::INT, COUNT(DISTINCT c.visitor_hash)::INT FROM click_events c JOIN urls u ON u.id = c.url_id WHERE u.owner_id = {owner_id} AND u.deleted_at IS NULL AND c.occurred_at >= NOW() - INTERVAL '30 days' AND c.occurred_at <= NOW() GROUP BY u.id, u.short_code, u.title ORDER BY 3 DESC, u.id DESC LIMIT 10",
        "analytics_single_link_timeseries": f"SELECT (date_trunc('day', c.occurred_at AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'), COUNT(*)::INT, COUNT(DISTINCT c.visitor_hash)::INT FROM click_events c JOIN urls u ON u.id = c.url_id WHERE u.owner_id = {owner_id} AND c.url_id = {hot_url_id} AND c.occurred_at >= NOW() - INTERVAL '30 days' AND c.occurred_at <= NOW() GROUP BY 1 ORDER BY 1 ASC",
        "analytics_export_daily": f"SELECT to_char(date_trunc('day', c.occurred_at AT TIME ZONE 'UTC'), 'YYYY-MM-DD'), u.short_code, c.referrer_host, c.device, c.browser, c.os, COUNT(*)::INT, COUNT(*) FILTER (WHERE c.is_bot)::INT, COUNT(DISTINCT c.visitor_hash)::INT FROM click_events c JOIN urls u ON u.id = c.url_id WHERE u.owner_id = {owner_id} AND c.occurred_at >= NOW() - INTERVAL '30 days' AND c.occurred_at <= NOW() GROUP BY 1, 2, 3, 4, 5, 6 ORDER BY 1 DESC, 7 DESC, 2 ASC LIMIT 5000",
        "retention_prune_preview": "SELECT id FROM click_events WHERE occurred_at < NOW() - INTERVAL '90 days' ORDER BY occurred_at ASC LIMIT 1000",
    }

    explains = {name: run_explain(args.project, args.db_name, q) for name, q in queries.items()}
    indexes_info = run_psql(
        args.project,
        args.db_name,
        "SELECT tablename || '|' || indexname || '|' || pg_size_pretty(pg_relation_size(indexname::regclass)) FROM pg_indexes WHERE schemaname = 'public' ORDER BY tablename, indexname;",
    ).splitlines()

    hotpath = profile_hotpath_in_backend(args.project, anon_code, owned_code)

    report = {
        "hotpath_profile": hotpath,
        "pg_indexes": indexes_info,
        "explain_plans": explains,
    }
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("Hotpath profile:", json.dumps(hotpath, indent=2))
    print("\nEXPLAIN summary (Execution Time):")
    for k, lines in explains.items():
        et = [l.strip() for l in lines if "Execution Time" in l or "Scan" in l or "Sort" in l]
        print(f"  {k}: {' | '.join(et[:4])}")


if __name__ == "__main__":
    main()
