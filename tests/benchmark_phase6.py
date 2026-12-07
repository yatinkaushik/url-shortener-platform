"""Isolated Phase 6 benchmarks: redirect latency, 10k/100k PostgreSQL query plans, and worker throughput."""

from __future__ import annotations

import concurrent.futures
import http.cookiejar
import json
import os
import statistics
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
import uuid

BASE = os.environ.get("TEST_GATEWAY_URL", "http://127.0.0.1:18080")
TEST_PROJECT = os.environ.get("TEST_COMPOSE_PROJECT", "url-shortener-test")
COMPOSE_FILE = "tests/docker-compose.test.yml"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def make_opener(with_cookies: bool = False):
    if with_cookies:
        jar = http.cookiejar.CookieJar()
        return urllib.request.build_opener(NoRedirect, urllib.request.HTTPCookieProcessor(jar))
    return urllib.request.build_opener(NoRedirect)


def req_json(method: str, path: str, body=None, headers=None, opener=None):
    hdrs = dict(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(BASE + path, data=data, headers=hdrs, method=method)
    op = opener or make_opener()
    try:
        with op.open(req, timeout=10) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


def measure_redirects(short_code: str, n: int = 100, concurrency: int = 1) -> dict:
    url = f"{BASE}/{short_code}"
    opener = make_opener(False)

    # Warm up cache & connection path
    for _ in range(5):
        try:
            with opener.open(urllib.request.Request(url, method="GET"), timeout=5) as r:
                assert r.status == 302
        except urllib.error.HTTPError as e:
            assert e.code == 302, f"Warmup failed: {e.code}"
            _ = e.read()

    def one_call(_idx: int) -> float:
        local_op = make_opener(False)
        req = urllib.request.Request(
            url,
            headers={
                "Referer": "https://bench.example.org/path?q=1",
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/128.0.0.0 Safari/537.36",
            },
            method="GET",
        )
        t0 = time.perf_counter()
        try:
            with local_op.open(req, timeout=5) as r:
                assert r.status == 302
                _ = r.read()
        except urllib.error.HTTPError as e:
            assert e.code == 302, f"Unexpected status {e.code}"
            _ = e.read()
        return (time.perf_counter() - t0) * 1000.0

    latencies: list[float] = []
    errors = 0
    if concurrency <= 1:
        for i in range(n):
            try:
                latencies.append(one_call(i))
            except Exception:
                errors += 1
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as pool:
            for fut in concurrent.futures.as_completed([pool.submit(one_call, i) for i in range(n)]):
                try:
                    latencies.append(fut.result())
                except Exception:
                    errors += 1

    latencies.sort()
    assert errors == 0, f"Latency benchmark had {errors} non-302 errors!"
    p50 = statistics.median(latencies)
    p95 = latencies[max(0, int(len(latencies) * 0.95) - 1)]
    return {
        "n": n,
        "concurrency": concurrency,
        "errors": errors,
        "p50_ms": round(p50, 2),
        "p95_ms": round(p95, 2),
        "mean_ms": round(statistics.mean(latencies), 2),
    }


def wait_for_health():
    deadline = time.monotonic() + 30.0
    op = make_opener(False)
    while time.monotonic() < deadline:
        try:
            with op.open(BASE + "/health", timeout=2) as r:
                if r.status == 200:
                    return
        except Exception:
            pass
        time.sleep(0.5)
    raise RuntimeError("Isolated gateway did not become healthy in 30s")


def run_psql(sql: str, user: str = "test_admin") -> str:
    pg_c = f"{TEST_PROJECT}-postgres-1"
    return subprocess.check_output(
        ["docker", "exec", pg_c, "psql", "-U", user, "-d", "test_db", "-X", "-tAc", sql],
        text=True,
    ).strip()


def run_psql_explain(sql: str, user: str = "test_app") -> list[str]:
    pg_c = f"{TEST_PROJECT}-postgres-1"
    wrapped = f"BEGIN; SET LOCAL statement_timeout = '3000ms'; EXPLAIN (ANALYZE, BUFFERS) {sql}; ROLLBACK;"
    out = subprocess.check_output(
        ["docker", "exec", "-i", pg_c, "psql", "-U", user, "-d", "test_db", "-X"],
        input=wrapped,
        text=True,
    )
    return [line.rstrip() for line in out.splitlines() if line.strip() and line.strip() not in ("BEGIN", "SET", "ROLLBACK")]


def main():
    rl_c = f"{TEST_PROJECT}-redis-ratelimit-1"
    be_c = f"{TEST_PROJECT}-backend-1"
    an_redis_c = f"{TEST_PROJECT}-redis-analytics-1"

    keys = subprocess.check_output(["docker", "exec", rl_c, "redis-cli", "KEYS", "ratelimit:*"], text=True).splitlines()
    keys = [k.strip() for k in keys if k.strip()]
    if keys:
        subprocess.check_call(["docker", "exec", rl_c, "redis-cli", "DEL", *keys], stdout=subprocess.DEVNULL)

    # Create 1 anonymous link + 1 owned link for redirect benchmarks & analytics query plans
    st, anon_res = req_json("POST", "/api/v1/shorten", {"url": "https://example.com/bench-anon"})
    assert st == 201, (st, anon_res)
    anon_code = anon_res["short_code"]

    op = make_opener(True)
    _, csrf_res = req_json("GET", "/api/v1/auth/csrf", opener=op)
    email = f"bench.{uuid.uuid4().hex[:8]}@example.com"
    st_reg, reg_res = req_json(
        "POST",
        "/api/v1/auth/register",
        {"email": email, "password": "BenchPassword-2026!"},
        headers={"X-CSRF-Token": csrf_res["csrf_token"]},
        opener=op,
    )
    assert st_reg == 201, (st_reg, reg_res)
    user_id = int(run_psql(f"SELECT id FROM users WHERE email = '{email}';"))

    owned_alias = f"bench-{uuid.uuid4().hex[:6]}"
    st_own, _ = req_json(
        "POST",
        "/api/v1/shorten",
        {"url": "https://example.com/bench-owned", "custom_alias": owned_alias, "title": "Bench Link"},
        headers={"X-CSRF-Token": reg_res["csrf_token"]},
        opener=op,
    )
    assert st_own == 201

    # 1. Redirect latency benchmark: ANALYTICS_ENABLED=true (n=50 per run fits cleanly under nginx burst=60)
    def clear_rl():
        k_list = subprocess.check_output(["docker", "exec", rl_c, "redis-cli", "KEYS", "ratelimit:*"], text=True).splitlines()
        k_list = [k.strip() for k in k_list if k.strip()]
        if k_list:
            subprocess.check_call(["docker", "exec", rl_c, "redis-cli", "DEL", *k_list], stdout=subprocess.DEVNULL)
        subprocess.check_call(
            ["docker", "compose", "-p", TEST_PROJECT, "-f", COMPOSE_FILE, "restart", "nginx"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        wait_for_health()

    clear_rl()
    lat_enabled_anon_c1 = measure_redirects(anon_code, n=50, concurrency=1)
    clear_rl()
    lat_enabled_anon_c4 = measure_redirects(anon_code, n=50, concurrency=4)
    clear_rl()
    lat_enabled_own_c1 = measure_redirects(owned_alias, n=50, concurrency=1)

    # 2. A/B latency benchmark with ANALYTICS_ENABLED=false on isolated backend override
    override_yaml = "services:\n  backend:\n    environment:\n      ANALYTICS_ENABLED: \"false\"\n"
    with tempfile.NamedTemporaryFile("w", suffix=".yml", delete=False, encoding="utf-8") as tf:
        tf.write(override_yaml)
        override_path = tf.name
    try:
        subprocess.check_call(
            ["docker", "compose", "-p", TEST_PROJECT, "-f", COMPOSE_FILE, "-f", override_path, "up", "-d", "--no-deps", "backend"],
            stdout=subprocess.DEVNULL,
        )
        wait_for_health()
        clear_rl()
        lat_disabled_anon_c1 = measure_redirects(anon_code, n=50, concurrency=1)
        clear_rl()
        lat_disabled_anon_c4 = measure_redirects(anon_code, n=50, concurrency=4)
    finally:
        os.unlink(override_path)
        subprocess.check_call(
            ["docker", "compose", "-p", TEST_PROJECT, "-f", COMPOSE_FILE, "up", "-d", "--no-deps", "backend"],
            stdout=subprocess.DEVNULL,
        )
        wait_for_health()

    # Wait briefly for worker to flush redirect test clicks before DB scale test
    time.sleep(1.5)
    url_id = int(run_psql(f"SELECT id FROM urls WHERE short_code = '{owned_alias}';"))

    # 3. Seed 10,000 synthetic click_events and measure PostgreSQL query plans
    seed_10k = f"""
    INSERT INTO click_events (event_id, url_id, occurred_at, visitor_hash, referrer_host, browser, os, device, is_bot)
    SELECT
        gen_random_uuid(),
        {url_id},
        NOW() - ((g % (86400 * 30)) || ' seconds')::interval,
        md5(g::text) || md5((g + 1)::text),
        CASE g % 4 WHEN 0 THEN 'Direct / Unknown' WHEN 1 THEN 'github.com' WHEN 2 THEN 'news.ycombinator.com' ELSE 'docs.example.org' END,
        CASE g % 4 WHEN 0 THEN 'Chrome' WHEN 1 THEN 'Firefox' WHEN 2 THEN 'Safari' ELSE 'Curl/CLI' END,
        CASE g % 3 WHEN 0 THEN 'Windows' WHEN 1 THEN 'macOS' ELSE 'Linux' END,
        CASE g % 3 WHEN 0 THEN 'Desktop' WHEN 1 THEN 'Mobile' ELSE 'Bot' END,
        (g % 4 = 3)
    FROM generate_series(1, 10000) AS g;
    ANALYZE click_events;
    """
    run_psql(seed_10k)

    overview_sql = f"""
    SELECT count(*), count(*) FILTER (WHERE NOT ce.is_bot), count(DISTINCT ce.visitor_hash)
    FROM click_events ce
    JOIN urls u ON u.id = ce.url_id
    WHERE u.owner_id = {user_id} AND ce.occurred_at >= NOW() - INTERVAL '30 days'
    """
    timeseries_sql = f"""
    SELECT date_trunc('day', ce.occurred_at), count(*), count(DISTINCT ce.visitor_hash)
    FROM click_events ce
    JOIN urls u ON u.id = ce.url_id
    WHERE u.owner_id = {user_id} AND ce.url_id = {url_id} AND ce.occurred_at >= NOW() - INTERVAL '30 days'
    GROUP BY 1 ORDER BY 1
    """
    export_sql = f"""
    SELECT ce.occurred_at, u.short_code, ce.referrer_host, ce.browser, ce.os, ce.device, ce.is_bot
    FROM click_events ce
    JOIN urls u ON u.id = ce.url_id
    WHERE u.owner_id = {user_id} AND ce.occurred_at >= NOW() - INTERVAL '30 days'
    ORDER BY ce.occurred_at DESC LIMIT 5000
    """

    plans_10k = {
        "overview": [l for l in run_psql_explain(overview_sql) if "Execution Time" in l or "Planning Time" in l or "Scan" in l],
        "timeseries": [l for l in run_psql_explain(timeseries_sql) if "Execution Time" in l or "Planning Time" in l or "Scan" in l],
        "export_5000": [l for l in run_psql_explain(export_sql) if "Execution Time" in l or "Planning Time" in l or "Scan" in l],
    }

    # 4. Seed +90,000 more synthetic click_events -> 100,000 total rows
    seed_90k = f"""
    INSERT INTO click_events (event_id, url_id, occurred_at, visitor_hash, referrer_host, browser, os, device, is_bot)
    SELECT
        gen_random_uuid(),
        {url_id},
        NOW() - ((g % (86400 * 30)) || ' seconds')::interval,
        md5(g::text) || md5((g + 7)::text),
        CASE g % 4 WHEN 0 THEN 'Direct / Unknown' WHEN 1 THEN 'github.com' WHEN 2 THEN 'reddit.com' ELSE 'search.example.com' END,
        CASE g % 4 WHEN 0 THEN 'Chrome' WHEN 1 THEN 'Edge' WHEN 2 THEN 'Mobile Safari' ELSE 'Bot' END,
        CASE g % 3 WHEN 0 THEN 'Windows' WHEN 1 THEN 'iOS' ELSE 'Android' END,
        CASE g % 3 WHEN 0 THEN 'Desktop' WHEN 1 THEN 'Mobile' ELSE 'Bot' END,
        (g % 4 = 3)
    FROM generate_series(10001, 100000) AS g;
    ANALYZE click_events;
    """
    run_psql(seed_90k)

    plans_100k = {
        "overview": [l for l in run_psql_explain(overview_sql) if "Execution Time" in l or "Planning Time" in l or "Scan" in l],
        "timeseries": [l for l in run_psql_explain(timeseries_sql) if "Execution Time" in l or "Planning Time" in l or "Scan" in l],
        "export_5000": [l for l in run_psql_explain(export_sql) if "Execution Time" in l or "Planning Time" in l or "Scan" in l],
    }

    # Verify live HTTP analytics endpoint latency on 100k events
    t0_api = time.perf_counter()
    st_ov, ov_data = req_json("GET", "/api/v1/analytics/overview", opener=op)
    ov_api_ms = round((time.perf_counter() - t0_api) * 1000.0, 2)
    assert st_ov == 200 and ov_data["total_clicks"] >= 100000, (st_ov, ov_data)

    # 5. Worker drain benchmark: enqueue 500 stream events directly and measure worker drain throughput
    pre_count = int(run_psql(f"SELECT count(*) FROM click_events WHERE url_id = {url_id};"))
    py_enqueue = f"""
import uuid, datetime
from app.db.connection import analytics_redis_client
pipe = analytics_redis_client.pipeline(transaction=False)
ts = datetime.datetime.now(datetime.timezone.utc).isoformat()
for i in range(500):
    pipe.xadd('analytics:clicks', {{
        'event_id': str(uuid.uuid4()),
        'url_id': '{url_id}',
        'occurred_at': ts,
        'visitor_hash': f'{{i:064x}}',
        'referrer_host': 'bench.example.org',
        'browser': 'Chrome',
        'os': 'Windows',
        'device': 'Desktop',
        'is_bot': '0',
    }}, maxlen=50000, approximate=True)
pipe.execute()
"""
    t0_w = time.perf_counter()
    subprocess.check_call(["docker", "exec", be_c, "python", "-c", py_enqueue])
    target_count = pre_count + 500
    deadline_w = time.monotonic() + 20.0
    while True:
        cur_count = int(run_psql(f"SELECT count(*) FROM click_events WHERE url_id = {url_id};"))
        if cur_count >= target_count:
            break
        if time.monotonic() > deadline_w:
            raise TimeoutError(f"Worker only drained {cur_count - pre_count}/500 events in 20s")
        time.sleep(0.1)
    worker_drain_s = round(time.perf_counter() - t0_w, 3)
    stream_len = int(subprocess.check_output(["docker", "exec", an_redis_c, "redis-cli", "XLEN", "analytics:clicks"], text=True).strip())

    # Clean up synthetic click_events so isolated stack stays tidy
    run_psql(f"DELETE FROM click_events WHERE url_id = {url_id};")

    report = {
        "redirect_latency_enabled_anon_c1": lat_enabled_anon_c1,
        "redirect_latency_enabled_anon_c4": lat_enabled_anon_c4,
        "redirect_latency_enabled_owned_c1": lat_enabled_own_c1,
        "redirect_latency_disabled_anon_c1": lat_disabled_anon_c1,
        "redirect_latency_disabled_anon_c4": lat_disabled_anon_c4,
        "pg_plans_10k": plans_10k,
        "pg_plans_100k": plans_100k,
        "http_overview_100k_ms": ov_api_ms,
        "worker_drain_500_events_sec": worker_drain_s,
        "worker_throughput_eps": round(500.0 / max(worker_drain_s, 0.001), 1),
        "stream_len_after_drain": stream_len,
    }
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
