"""
Reproducible Phase 8 benchmark harness for the isolated URL Shortener stack.

STRICT ISOLATION: Refuses to run against primary gateway (:8081), primary project
(`url-shortener`), or primary database (`urlshortener`).
"""

from __future__ import annotations

import argparse
from collections import Counter
import concurrent.futures
import csv
import json
import os
from pathlib import Path
import statistics
import subprocess
import tempfile
import time
from urllib.parse import urlparse
import uuid

import httpx

DEFAULT_BASE_URL = "http://127.0.0.1:18080"
DEFAULT_PROJECT = "url-shortener-bench"
DEFAULT_DB = "test_db"
DEFAULT_MANIFEST = str(Path(tempfile.gettempdir()) / "urlshortener_phase8_manifest.json")
DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 Chrome/128.0.0.0 Safari/537.36"
)


def assert_isolated(base_url: str, project: str, db_name: str) -> None:
    parsed = urlparse(base_url)
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    if port == 8081:
        raise SystemExit("REFUSING to target primary gateway port 8081.")
    if parsed.hostname not in {"127.0.0.1", "localhost"}:
        raise SystemExit(f"REFUSING non-local benchmark target host '{parsed.hostname}'.")
    if project.strip() in {"url-shortener", "primary", ""}:
        raise SystemExit(f"REFUSING primary compose project '{project}'.")
    if db_name.strip() == "urlshortener":
        raise SystemExit("REFUSING primary database 'urlshortener'.")


def percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = min(len(sorted_vals) - 1, max(0, int(round((pct / 100.0) * (len(sorted_vals) - 1)))))
    return round(sorted_vals[idx], 2)


def summarize_latencies(latencies_ms: list[float], elapsed_s: float, statuses: Counter, xcache: Counter) -> dict:
    s = sorted(latencies_ms)
    total = sum(statuses.values())
    errors = sum(cnt for code, cnt in statuses.items() if code >= 500 or code == 0)
    return {
        "requests": total,
        "duration_s": round(elapsed_s, 3),
        "rps": round(total / max(elapsed_s, 0.001), 2),
        "p50_ms": percentile(s, 50),
        "p90_ms": percentile(s, 90),
        "p95_ms": percentile(s, 95),
        "p99_ms": percentile(s, 99),
        "mean_ms": round(statistics.mean(s), 2) if s else 0.0,
        "status_counts": dict(sorted(statuses.items())),
        "xcache_counts": dict(sorted(xcache.items())),
        "error_rate_pct": round((errors / max(total, 1)) * 100.0, 2),
    }


def docker_exec(container: str, *cmd: str) -> str:
    return subprocess.check_output(["docker", "exec", container, *cmd], text=True).strip()


def run_psql(project: str, db_name: str, sql: str) -> str:
    return docker_exec(f"{project}-postgres-1", "psql", "-U", "test_admin", "-d", db_name, "-X", "-tAc", sql)


def collect_resource_snapshot(project: str, db_name: str) -> dict:
    names = [
        f"{project}-backend-1",
        f"{project}-postgres-1",
        f"{project}-redis-1",
        f"{project}-redis-ratelimit-1",
        f"{project}-redis-analytics-1",
        f"{project}-analytics-worker-1",
        f"{project}-nginx-1",
        f"{project}-frontend-1",
    ]
    stats_out = subprocess.check_output(
        ["docker", "stats", "--no-stream", "--format", "{{.Name}}|{{.CPUPerc}}|{{.MemUsage}}|{{.MemPerc}}", *names],
        text=True,
        stderr=subprocess.DEVNULL,
    )
    containers = {}
    for line in stats_out.splitlines():
        parts = line.split("|")
        if len(parts) == 4:
            containers[parts[0]] = {"cpu": parts[1], "mem": parts[2], "mem_pct": parts[3]}

    pg_conns = run_psql(
        project,
        db_name,
        "SELECT COALESCE(state, 'other') || ':' || count(*) FROM pg_stat_activity WHERE datname = current_database() GROUP BY state;",
    )
    redis_cache_info = docker_exec(f"{project}-redis-1", "redis-cli", "INFO", "memory", "stats")
    redis_rl_mem = docker_exec(f"{project}-redis-ratelimit-1", "redis-cli", "INFO", "memory")
    redis_an_info = docker_exec(f"{project}-redis-analytics-1", "redis-cli", "INFO", "memory")
    stream_len = docker_exec(f"{project}-redis-analytics-1", "redis-cli", "XLEN", "analytics:clicks")
    dlq_len = docker_exec(f"{project}-redis-analytics-1", "redis-cli", "XLEN", "analytics:clicks:dlq")

    def parse_kv(raw: str, keys: set[str]) -> dict[str, str]:
        out = {}
        for line in raw.splitlines():
            if ":" in line and not line.startswith("#"):
                k, v = line.split(":", 1)
                if k in keys:
                    out[k] = v.strip()
        return out

    cache_kv = parse_kv(redis_cache_info, {"used_memory_human", "evicted_keys", "keyspace_hits", "keyspace_misses"})
    hits = int(cache_kv.get("keyspace_hits", "0"))
    misses = int(cache_kv.get("keyspace_misses", "0"))
    hit_ratio = round(hits / max(hits + misses, 1), 4)

    ingest_json = docker_exec(
        f"{project}-backend-1",
        "python",
        "-c",
        "import json; from app.services.analytics_ingest import get_ingest_counters; print(json.dumps(get_ingest_counters()))",
    )

    return {
        "containers": containers,
        "pg_connections": pg_conns.splitlines(),
        "redis_cache": {**cache_kv, "hit_ratio": hit_ratio},
        "redis_ratelimit": parse_kv(redis_rl_mem, {"used_memory_human"}),
        "redis_analytics": {
            **parse_kv(redis_an_info, {"used_memory_human"}),
            "stream_len": int(stream_len or 0),
            "dlq_len": int(dlq_len or 0),
        },
        "backend_ingest_counters": json.loads(ingest_json),
    }


def make_client(base_url: str, *, keepalive: bool = True, cookies: dict | None = None) -> httpx.Client:
    limits = (
        httpx.Limits(max_keepalive_connections=32, max_connections=64)
        if keepalive
        else httpx.Limits(max_keepalive_connections=0, max_connections=64)
    )
    return httpx.Client(
        base_url=base_url,
        follow_redirects=False,
        timeout=15.0,
        limits=limits,
        cookies=cookies,
        headers={"User-Agent": DEFAULT_UA},
    )


def login_and_get_session(base_url: str, email: str, password: str) -> tuple[dict[str, str], str]:
    with make_client(base_url) as client:
        r_csrf = client.get("/api/v1/auth/csrf")
        r_csrf.raise_for_status()
        pre_csrf = r_csrf.json()["csrf_token"]
        r_login = client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": password},
            headers={"X-CSRF-Token": pre_csrf},
        )
        r_login.raise_for_status()
        csrf_token = r_login.json()["csrf_token"]
        return dict(client.cookies), csrf_token


def run_concurrent_requests(
    *,
    base_url: str,
    n_requests: int,
    concurrency: int,
    fn_factory,
    keepalive: bool = True,
    cookies: dict | None = None,
) -> dict:
    statuses: Counter = Counter()
    xcache: Counter = Counter()
    latencies: list[float] = []

    def worker(indices: list[int]) -> tuple[list[float], Counter, Counter]:
        local_lat: list[float] = []
        local_st: Counter = Counter()
        local_xc: Counter = Counter()
        with make_client(base_url, keepalive=keepalive, cookies=cookies) as client:
            for idx in indices:
                method, path, kwargs = fn_factory(idx)
                t0 = time.perf_counter()
                try:
                    resp = client.request(method, path, **kwargs)
                    dt = (time.perf_counter() - t0) * 1000.0
                    local_lat.append(dt)
                    local_st[resp.status_code] += 1
                    xc = resp.headers.get("X-Cache")
                    if xc:
                        local_xc[xc] += 1
                except Exception:
                    local_lat.append((time.perf_counter() - t0) * 1000.0)
                    local_st[0] += 1
        return local_lat, local_st, local_xc

    buckets = [list(range(i, n_requests, concurrency)) for i in range(concurrency)]
    t_start = time.perf_counter()
    with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as pool:
        for res_lat, res_st, res_xc in pool.map(worker, buckets):
            latencies.extend(res_lat)
            statuses.update(res_st)
            xcache.update(res_xc)
    elapsed = time.perf_counter() - t_start
    res = summarize_latencies(latencies, elapsed, statuses, xcache)
    res["concurrency"] = concurrency
    return res


def run_duration_load(
    *,
    base_url: str,
    duration_s: float,
    concurrency: int,
    request_builder,
    keepalive: bool = True,
    cookies: dict | None = None,
) -> dict:
    statuses: Counter = Counter()
    xcache: Counter = Counter()
    latencies: list[float] = []
    deadline = time.monotonic() + duration_s

    def worker(wid: int) -> tuple[list[float], Counter, Counter]:
        local_lat: list[float] = []
        local_st: Counter = Counter()
        local_xc: Counter = Counter()
        idx = 0
        with make_client(base_url, keepalive=keepalive, cookies=cookies) as client:
            while time.monotonic() < deadline:
                method, path, kwargs = request_builder(wid, idx)
                idx += 1
                t0 = time.perf_counter()
                try:
                    resp = client.request(method, path, **kwargs)
                    local_lat.append((time.perf_counter() - t0) * 1000.0)
                    local_st[resp.status_code] += 1
                    xc = resp.headers.get("X-Cache")
                    if xc:
                        local_xc[xc] += 1
                except Exception:
                    local_lat.append((time.perf_counter() - t0) * 1000.0)
                    local_st[0] += 1
        return local_lat, local_st, local_xc

    t_start = time.perf_counter()
    with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as pool:
        for res_lat, res_st, res_xc in pool.map(worker, range(concurrency)):
            latencies.extend(res_lat)
            statuses.update(res_st)
            xcache.update(res_xc)
    elapsed = time.perf_counter() - t_start
    res = summarize_latencies(latencies, elapsed, statuses, xcache)
    res["concurrency"] = concurrency
    return res


def benchmark_worker_backlog(project: str, db_name: str, hot_url_id: int, batch_events: int = 2000) -> dict:
    be_c = f"{project}-backend-1"
    an_c = f"{project}-redis-analytics-1"
    wk_c = f"{project}-analytics-worker-1"

    # Wait for stream to settle first
    for _ in range(20):
        xl = int(docker_exec(an_c, "redis-cli", "XLEN", "analytics:clicks") or "0")
        if xl == 0:
            break
        time.sleep(0.2)

    pre_db = int(run_psql(project, db_name, f"SELECT count(*) FROM click_events WHERE url_id = {hot_url_id};"))
    # Pause worker container briefly so a true backlog builds up, then enqueue batch_events deterministically
    subprocess.check_call(["docker", "compose", "-p", project, "-f", "tests/docker-compose.test.yml", "stop", "analytics-worker"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    seed_tag = uuid.uuid4().hex[:8]
    py_push = f"""
import uuid, datetime
from app.db.connection import analytics_redis_client
pipe = analytics_redis_client.pipeline(transaction=False)
ts = datetime.datetime.now(datetime.timezone.utc).isoformat()
for i in range({batch_events}):
    pipe.xadd('analytics:clicks', {{
        'event_id': str(uuid.uuid5(uuid.NAMESPACE_DNS, f'bench-{seed_tag}-{{i}}')),
        'url_id': '{hot_url_id}',
        'occurred_at': ts,
        'visitor_hash': f'{{i:064x}}',
        'referrer_host': 'bench.example.invalid',
        'browser': 'Chrome',
        'os': 'Windows',
        'device': 'Desktop',
        'is_bot': '0',
    }}, maxlen=50000, approximate=True)
pipe.execute()
"""
    t_enq0 = time.perf_counter()
    subprocess.check_call(["docker", "exec", be_c, "python", "-c", py_push])
    enqueue_s = round(time.perf_counter() - t_enq0, 3)

    t0 = time.perf_counter()
    subprocess.check_call(["docker", "compose", "-p", project, "-f", "tests/docker-compose.test.yml", "start", "analytics-worker"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    # Wait until all batch_events appear in DB AND pending count drops to 0
    target = pre_db + batch_events
    deadline = time.monotonic() + 60.0
    while True:
        cur = int(run_psql(project, db_name, f"SELECT count(*) FROM click_events WHERE url_id = {hot_url_id};"))
        if cur >= target:
            break
        if time.monotonic() > deadline:
            raise TimeoutError(f"Worker drained only {cur - pre_db}/{batch_events} events within 60s")
        time.sleep(0.1)
    drain_s = time.perf_counter() - t0

    # Subtract startup overhead? Also run sustained in-flight enqueue while worker is running
    inserted = cur - pre_db
    # Clean up benchmark-injected events from click_events to preserve deterministic 100k dataset
    run_psql(project, db_name, f"DELETE FROM click_events WHERE url_id = {hot_url_id} AND referrer_host = 'bench.example.invalid';")

    # Now measure sustained warm-worker throughput (enqueue while worker is already up and healthy)
    for _ in range(30):
        try:
            st = subprocess.check_output(["docker", "inspect", wk_c, "--format", "{{.State.Health.Status}}"], text=True).strip()
            if st == "healthy":
                break
        except Exception:
            pass
        time.sleep(0.25)

    pre_db2 = int(run_psql(project, db_name, f"SELECT count(*) FROM click_events WHERE url_id = {hot_url_id};"))
    seed_tag2 = uuid.uuid4().hex[:8]
    py_push2 = py_push.replace(seed_tag, seed_tag2)
    t1 = time.perf_counter()
    subprocess.check_call(["docker", "exec", be_c, "python", "-c", py_push2])
    while True:
        cur2 = int(run_psql(project, db_name, f"SELECT count(*) FROM click_events WHERE url_id = {hot_url_id};"))
        if cur2 >= pre_db2 + batch_events:
            break
        if time.monotonic() - t1 > 60.0:
            raise TimeoutError("Sustained worker drain timed out")
        time.sleep(0.05)
    sustained_s = time.perf_counter() - t1
    run_psql(project, db_name, f"DELETE FROM click_events WHERE url_id = {hot_url_id} AND referrer_host = 'bench.example.invalid';")

    return {
        "batch_events": batch_events,
        "enqueue_s": enqueue_s,
        "backlog_recovery_with_start_s": round(drain_s, 3),
        "backlog_recovery_eps": round(inserted / max(drain_s, 0.001), 1),
        "sustained_drain_s": round(sustained_s, 3),
        "sustained_eps": round(batch_events / max(sustained_s, 0.001), 1),
        "duplicates_detected": max(0, inserted - batch_events),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Isolated Phase 8 benchmark suite")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--project", default=DEFAULT_PROJECT)
    parser.add_argument("--db-name", default=DEFAULT_DB)
    parser.add_argument("--manifest", default=DEFAULT_MANIFEST)
    parser.add_argument("--tag", default="baseline")
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--include-c50", action="store_true")
    parser.add_argument("--skip-worker", action="store_true")
    parser.add_argument("--skip-load", action="store_true")
    args = parser.parse_args()

    assert_isolated(args.base_url, args.project, args.db_name)
    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    anon_codes = manifest["sample_codes"]["anon_active"]
    owned_codes = manifest["sample_codes"]["primary_active"]
    hot_owned_code = manifest["sample_codes"]["hot_primary_code"]
    hot_url_id = int(run_psql(args.project, args.db_name, f"SELECT id FROM urls WHERE short_code = '{hot_owned_code}';"))
    max_event_id_before = int(run_psql(args.project, args.db_name, "SELECT COALESCE(MAX(id), 0) FROM click_events;"))

    # Flush isolated Redis cache before clean cold-vs-warm measurement
    docker_exec(f"{args.project}-redis-1", "redis-cli", "FLUSHDB")
    rl_keys = docker_exec(f"{args.project}-redis-ratelimit-1", "redis-cli", "KEYS", "ratelimit:*").splitlines()
    rl_keys = [k.strip() for k in rl_keys if k.strip()]
    if rl_keys:
        docker_exec(f"{args.project}-redis-ratelimit-1", "redis-cli", "DEL", *rl_keys)

    user_info = manifest["primary_user"]
    cookies, csrf_token = login_and_get_session(args.base_url, user_info["email"], user_info["password"])

    results: dict = {
        "tag": args.tag,
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "dataset": {
            "total_urls": manifest["total_urls_in_db"],
            "total_events": manifest["total_events_in_db"],
            "storage": manifest["storage"],
        },
        "scenarios": {},
        "load_progression": {},
    }

    # Pre-warm cache for cached anonymous redirect test (5 requests across 5 codes)
    hot_anon_codes = anon_codes[:10]
    with make_client(args.base_url) as client:
        for c in hot_anon_codes:
            r = client.get(f"/{c}")
            assert r.status_code == 302

    # 1a. Cached anonymous redirect (persistent HTTP keep-alive, c=1 and c=10)
    results["scenarios"]["cached_anon_redirect_c1_keepalive"] = run_concurrent_requests(
        base_url=args.base_url,
        n_requests=200,
        concurrency=1,
        keepalive=True,
        fn_factory=lambda idx: ("GET", f"/{hot_anon_codes[idx % len(hot_anon_codes)]}", {}),
    )
    results["scenarios"]["cached_anon_redirect_c1_no_keepalive"] = run_concurrent_requests(
        base_url=args.base_url,
        n_requests=100,
        concurrency=1,
        keepalive=False,
        fn_factory=lambda idx: ("GET", f"/{hot_anon_codes[idx % len(hot_anon_codes)]}", {}),
    )
    results["scenarios"]["cached_anon_redirect_c10_keepalive"] = run_concurrent_requests(
        base_url=args.base_url,
        n_requests=400,
        concurrency=10,
        keepalive=True,
        fn_factory=lambda idx: ("GET", f"/{hot_anon_codes[idx % len(hot_anon_codes)]}", {}),
    )

    # 1b. Uncached anonymous redirect (distinct codes not yet in Redis)
    uncached_pool = anon_codes[50:250]
    results["scenarios"]["uncached_anon_redirect_c1"] = run_concurrent_requests(
        base_url=args.base_url,
        n_requests=len(uncached_pool),
        concurrency=1,
        keepalive=True,
        fn_factory=lambda idx: ("GET", f"/{uncached_pool[idx]}", {}),
    )

    # 1c. Account-owned redirect (bypasses positive cache for mutable link consistency)
    results["scenarios"]["owned_redirect_c1"] = run_concurrent_requests(
        base_url=args.base_url,
        n_requests=100,
        concurrency=1,
        keepalive=True,
        fn_factory=lambda idx: ("GET", f"/{owned_codes[idx % min(20, len(owned_codes))]}", {}),
    )

    # 1d. Missing-code lookups (cold unique misses vs warm negative-cached misses)
    missing_cold = [f"zzM{idx:04d}" for idx in range(50)]
    results["scenarios"]["missing_lookup_cold_404"] = run_concurrent_requests(
        base_url=args.base_url,
        n_requests=len(missing_cold),
        concurrency=1,
        keepalive=True,
        fn_factory=lambda idx: ("GET", f"/{missing_cold[idx]}", {}),
    )
    results["scenarios"]["missing_lookup_neg_cached_404"] = run_concurrent_requests(
        base_url=args.base_url,
        n_requests=100,
        concurrency=1,
        keepalive=True,
        fn_factory=lambda idx: ("GET", f"/{missing_cold[idx % 5]}", {}),
    )

    # 2. URL creation & Concurrent custom alias race
    create_tag = uuid.uuid4().hex[:6]
    results["scenarios"]["shorten_create_c1"] = run_concurrent_requests(
        base_url=args.base_url,
        n_requests=50,
        concurrency=1,
        keepalive=True,
        fn_factory=lambda idx: ("POST", "/api/v1/shorten", {"json": {"url": f"https://bench.example.invalid/created/{create_tag}/{idx}"}}),
    )
    race_alias = f"race-{uuid.uuid4().hex[:8]}"
    results["scenarios"]["concurrent_custom_alias_c10"] = run_concurrent_requests(
        base_url=args.base_url,
        n_requests=10,
        concurrency=10,
        keepalive=True,
        fn_factory=lambda _idx: ("POST", "/api/v1/shorten", {"json": {"url": "https://bench.example.invalid/race", "custom_alias": race_alias}}),
    )

    # 3. Authenticated link listing & Link editing
    results["scenarios"]["auth_links_list_c1"] = run_concurrent_requests(
        base_url=args.base_url,
        n_requests=30,
        concurrency=1,
        keepalive=True,
        cookies=cookies,
        fn_factory=lambda idx: (
            "GET",
            "/api/v1/links?page=1&page_size=10&status=active&sort_by=created_at&sort_order=desc"
            if idx % 2 == 0
            else "/api/v1/links?page=1&page_size=10&search=Campaign&status=all&sort_by=updated_at&sort_order=desc",
            {},
        ),
    )
    results["scenarios"]["auth_link_patch_c1"] = run_concurrent_requests(
        base_url=args.base_url,
        n_requests=20,
        concurrency=1,
        keepalive=True,
        cookies=cookies,
        fn_factory=lambda idx: (
            "PATCH",
            f"/api/v1/links/{hot_owned_code}",
            {"json": {"title": f"Bench Edited {idx}"}, "headers": {"X-CSRF-Token": csrf_token}},
        ),
    )

    # 4. Analytics Overview (30-day window across ~85k+ owner events), Individual Link, and Exports
    with make_client(args.base_url, cookies=cookies) as warm_c:
        warm_c.get("/api/v1/analytics/overview?start_date=2026-11-11&end_date=2026-12-10&granularity=day")
    results["scenarios"]["analytics_overview_30d_c1"] = run_concurrent_requests(
        base_url=args.base_url,
        n_requests=15,
        concurrency=1,
        keepalive=True,
        cookies=cookies,
        fn_factory=lambda _idx: ("GET", "/api/v1/analytics/overview?start_date=2026-11-11&end_date=2026-12-10&granularity=day&include_bots=true", {}),
    )
    results["scenarios"]["analytics_link_30d_c1"] = run_concurrent_requests(
        base_url=args.base_url,
        n_requests=15,
        concurrency=1,
        keepalive=True,
        cookies=cookies,
        fn_factory=lambda _idx: ("GET", f"/api/v1/analytics/links/{hot_owned_code}?start_date=2026-11-11&end_date=2026-12-10&granularity=day&include_bots=true", {}),
    )
    results["scenarios"]["analytics_export_csv_c1"] = run_concurrent_requests(
        base_url=args.base_url,
        n_requests=5,
        concurrency=1,
        keepalive=True,
        cookies=cookies,
        fn_factory=lambda _idx: ("GET", "/api/v1/analytics/export?format=csv&start_date=2026-11-11&end_date=2026-12-10&include_bots=true", {}),
    )
    results["scenarios"]["analytics_export_json_c1"] = run_concurrent_requests(
        base_url=args.base_url,
        n_requests=5,
        concurrency=1,
        keepalive=True,
        cookies=cookies,
        fn_factory=lambda _idx: ("GET", "/api/v1/analytics/export?format=json&start_date=2026-11-11&end_date=2026-12-10&include_bots=true", {}),
    )

    # 5. Progressive load tests (Task 17)
    if not args.skip_load:
        conc_levels = [1, 5, 10, 25] + ([50] if args.include_c50 else [])
        for c_lvl in conc_levels:
            results["load_progression"][f"redirect_c{c_lvl}"] = run_duration_load(
                base_url=args.base_url,
                duration_s=15.0,
                concurrency=c_lvl,
                keepalive=True,
                request_builder=lambda wid, idx: ("GET", f"/{hot_anon_codes[(wid + idx) % len(hot_anon_codes)]}", {}),
            )
            time.sleep(1.5)

        # Mixed realistic workload (c=10, 15s): ~75% redirects, ~10% shorten, ~10% list links, ~5% analytics overview
        def mixed_builder(wid: int, idx: int):
            slot = (wid + idx) % 20
            if slot < 15:
                return ("GET", f"/{hot_anon_codes[(wid + idx) % len(hot_anon_codes)]}", {})
            if slot < 17:
                return (
                    "POST",
                    "/api/v1/shorten",
                    {
                        "json": {"url": f"https://bench.example.invalid/mix/{wid}/{idx}"},
                        "headers": {"X-CSRF-Token": csrf_token},
                    },
                )
            if slot < 19:
                return ("GET", "/api/v1/links?page=1&page_size=10&status=all", {})
            return ("GET", "/api/v1/analytics/overview?start_date=2026-11-11&end_date=2026-12-10&granularity=day", {})

        results["load_progression"]["mixed_workload_c10"] = run_duration_load(
            base_url=args.base_url,
            duration_s=15.0,
            concurrency=10,
            keepalive=True,
            cookies=cookies,
            request_builder=mixed_builder,
        )

    # 6. Worker throughput & backlog recovery
    if not args.skip_worker:
        results["scenarios"]["worker_throughput_2000"] = benchmark_worker_backlog(
            args.project, args.db_name, hot_url_id, batch_events=2000
        )

    # Clean up live click_events accumulated during HTTP redirect benchmarks so DB stays at exact synthetic size
    run_psql(args.project, args.db_name, f"DELETE FROM click_events WHERE id > {max_event_id_before};")

    results["resources"] = collect_resource_snapshot(args.project, args.db_name)

    json_path = out_dir / f"phase8_{args.tag}.json"
    json_path.write_text(json.dumps(results, indent=2), encoding="utf-8")

    csv_path = out_dir / f"phase8_{args.tag}_summary.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["section", "scenario", "requests", "concurrency", "rps", "p50_ms", "p90_ms", "p95_ms", "p99_ms", "error_rate_pct"])
        for sec in ("scenarios", "load_progression"):
            for name, m in results[sec].items():
                if "p50_ms" in m:
                    w.writerow([sec, name, m["requests"], m["concurrency"], m["rps"], m["p50_ms"], m["p90_ms"], m["p95_ms"], m["p99_ms"], m["error_rate_pct"]])

    print(f"Wrote {json_path} and {csv_path}")
    print(json.dumps(
        {
            "tag": args.tag,
            "key_metrics": {
                k: results["scenarios"][k]
                for k in (
                    "cached_anon_redirect_c1_keepalive",
                    "cached_anon_redirect_c1_no_keepalive",
                    "cached_anon_redirect_c10_keepalive",
                    "uncached_anon_redirect_c1",
                    "owned_redirect_c1",
                    "analytics_overview_30d_c1",
                    "analytics_link_30d_c1",
                    "analytics_export_csv_c1",
                )
                if k in results["scenarios"]
            },
            "worker": results["scenarios"].get("worker_throughput_2000"),
            "load_summary": {k: {"rps": v["rps"], "p50_ms": v["p50_ms"], "p95_ms": v["p95_ms"], "err": v["error_rate_pct"]} for k, v in results["load_progression"].items()},
        },
        indent=2,
    ))


if __name__ == "__main__":
    main()
