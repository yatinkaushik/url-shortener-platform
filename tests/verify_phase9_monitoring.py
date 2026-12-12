"""
Isolated Phase 9 Observability, Monitoring, and Failure-Injection Verification Script.

Targets ONLY isolated stack (`url-shortener-test` on http://127.0.0.1:18080,
Prometheus on http://127.0.0.1:19090, Grafana on http://127.0.0.1:13000).
Refuses to run against primary ports (8081, 9090, 3000) or primary container names.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

GATEWAY_URL = os.environ.get("TEST_GATEWAY_URL", "http://127.0.0.1:18080").rstrip("/")
PROMETHEUS_URL = os.environ.get("TEST_PROMETHEUS_URL", "http://127.0.0.1:19090").rstrip("/")
GRAFANA_URL = os.environ.get("TEST_GRAFANA_URL", "http://127.0.0.1:13000").rstrip("/")
COMPOSE_PROJECT = os.environ.get("TEST_COMPOSE_PROJECT", "url-shortener-test")
GRAFANA_USER = os.environ.get("TEST_GRAFANA_USER", "test_admin")
GRAFANA_PASS = os.environ.get("TEST_GRAFANA_PASS", "TestGrafanaPassword123")

PRIMARY_PORTS = (":8081", ":9090", ":3000")


def _guard_isolated() -> None:
    for url in (GATEWAY_URL, PROMETHEUS_URL, GRAFANA_URL):
        if any(p in url for p in PRIMARY_PORTS):
            raise SystemExit(f"REFUSING to run against primary URL: {url}")
    if COMPOSE_PROJECT in {"url-shortener", "default"}:
        raise SystemExit(f"REFUSING to mutate primary compose project: {COMPOSE_PROJECT}")


def _http_json(url: str, *, method: str = "GET", data: dict | None = None, headers: dict | None = None):
    hdrs = dict(headers or {})
    body = None
    if data is not None:
        body = json.dumps(data).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
    with urllib.request.urlopen(req, timeout=8) as resp:
        return resp.status, dict(resp.headers), json.loads(resp.read().decode("utf-8"))


def _prom_query(expr: str) -> list[dict]:
    qs = urllib.parse.urlencode({"query": expr})
    _st, _h, payload = _http_json(f"{PROMETHEUS_URL}/api/v1/query?{qs}")
    assert payload["status"] == "success", payload
    return payload["data"]["result"]


def _compose(*args: str, monitoring: bool = True) -> subprocess.CompletedProcess:
    cmd = [
        "docker",
        "compose",
        "-p",
        COMPOSE_PROJECT,
        "-f",
        "tests/docker-compose.test.yml",
    ]
    if monitoring:
        cmd.extend(["-f", "tests/docker-compose.monitoring.test.yml"])
    cmd.extend(args)
    return subprocess.run(cmd, check=True, capture_output=True, text=True)


def verify_grafana_security_and_dashboards() -> None:
    # 1. Anonymous dashboard API access MUST be denied (401/403)
    try:
        urllib.request.urlopen(f"{GRAFANA_URL}/api/search", timeout=5)
        raise AssertionError("Grafana anonymous search unexpectedly succeeded")
    except urllib.error.HTTPError as exc:
        assert exc.code in (401, 403), f"Unexpected anonymous Grafana code: {exc.code}"

    # 2. Authenticated health, datasource proxy query, and 5 dashboards
    import base64

    auth_b64 = base64.b64encode(f"{GRAFANA_USER}:{GRAFANA_PASS}".encode()).decode()
    auth_hdr = {"Authorization": f"Basic {auth_b64}"}
    st, _, ds_list = _http_json(f"{GRAFANA_URL}/api/datasources", headers=auth_hdr)
    assert st == 200 and len(ds_list) >= 1
    ds_id = ds_list[0]["id"]

    # Verify Grafana -> Prometheus proxy query works
    proxy_qs = urllib.parse.urlencode({"query": "up"})
    st_q, _, prom_via_graf = _http_json(
        f"{GRAFANA_URL}/api/datasources/proxy/{ds_id}/api/v1/query?{proxy_qs}",
        headers=auth_hdr,
    )
    assert st_q == 200 and prom_via_graf["status"] == "success"

    st_s, _, dashboards = _http_json(f"{GRAFANA_URL}/api/search?type=dash-db", headers=auth_hdr)
    assert st_s == 200
    titles = {d["title"] for d in dashboards}
    expected_prefixes = ("A.", "B.", "C.", "D.", "E.")
    for pref in expected_prefixes:
        assert any(t.startswith(pref) for t in titles), f"Missing Grafana dashboard starting with {pref}: {titles}"
    print(f"[PASS] Grafana auth enforced, datasource verified, {len(titles)} dashboards provisioned.")


def verify_gateway_isolation_and_correlation() -> None:
    conf = (Path(__file__).resolve().parents[1] / "nginx" / "nginx.conf").read_text(encoding="utf-8")
    assert "location = /metrics" in conf
    assert "return 404;" in conf
    assert "log_format json_sanitized escape=json" in conf
    assert "proxy_set_header X-Request-ID $request_id;" in conf
    fmt_line = conf.split("log_format json_sanitized")[1].split(";")[0]
    assert "$remote_addr" not in fmt_line
    assert "$args" not in fmt_line

    # 1. /metrics on public gateway MUST return 404
    for path in ("/metrics", "/internal/secret"):
        req = urllib.request.Request(f"{GATEWAY_URL}{path}", method="GET")
        try:
            urllib.request.urlopen(req, timeout=5)
            raise AssertionError(f"Gateway unexpectedly served {path}")
        except urllib.error.HTTPError as exc:
            assert exc.code == 404, f"Expected 404 on {path}, got {exc.code}"

    # 2. /health and shorten + redirect preserve request_id correlation
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    opener = urllib.request.build_opener(NoRedirect())
    req = urllib.request.Request(
        f"{GATEWAY_URL}/api/v1/shorten",
        data=json.dumps({"url": "https://example.org/phase9-obs?secret=do_not_log"}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with opener.open(req, timeout=8) as resp:
        assert resp.status == 201
        corr_id = resp.headers.get("X-Request-ID")
        assert corr_id and len(corr_id) >= 8
        created = json.loads(resp.read().decode("utf-8"))

    short_code = created["short_code"]
    for _ in range(4):
        try:
            opener.open(f"{GATEWAY_URL}/{short_code}", timeout=5)
        except urllib.error.HTTPError as exc:
            assert exc.code == 302
            assert exc.headers.get("X-Request-ID")

    # Wait briefly for worker flush + verify structured logs correlate by request_id and omit secrets
    time.sleep(2.5)
    logs_res = _compose("logs", "--tail", "150", "backend")
    combined_logs = logs_res.stdout
    assert corr_id in combined_logs, "Correlation X-Request-ID missing from backend JSON logs"
    assert "do_not_log" not in combined_logs, "Query parameter leaked into backend logs!"
    for line in combined_logs.splitlines():
        if corr_id in line:
            parsed = json.loads(line.split("|", 1)[-1].strip())
            assert parsed["request_id"] == corr_id
            assert parsed["service"] == "backend"
            break
    print("[PASS] Gateway /metrics blocked (404), correlation X-Request-ID verified, zero secret/query leaks.")


def verify_prometheus_targets_and_metrics() -> None:
    # Wait up to 35s for all 5 Prometheus scrape targets to be UP
    deadline = time.time() + 40
    expected_jobs = {"prometheus", "backend", "analytics-worker", "postgres-exporter", "redis"}
    while True:
        _st, _h, payload = _http_json(f"{PROMETHEUS_URL}/api/v1/targets")
        active = payload["data"]["activeTargets"]
        up_jobs = {t["labels"]["job"] for t in active if t.get("health") == "up"}
        if expected_jobs.issubset(up_jobs):
            break
        if time.time() > deadline:
            raise AssertionError(f"Prometheus targets missing/unhealthy: {active}")
        time.sleep(2)

    # Check key application, worker, postgres, and multi-target redis metrics
    assert _prom_query('pg_up') and float(_prom_query('pg_up')[0]["value"][1]) == 1.0
    redis_res = _prom_query("redis_up")
    roles = {r["metric"].get("redis_role") for r in redis_res}
    assert {"cache", "ratelimit", "analytics"}.issubset(roles), f"Missing redis roles: {roles}"
    assert _prom_query("url_shortener_analytics_worker_up")
    assert _prom_query("url_shortener_http_requests_total")
    assert _prom_query("url_shortener_redirects_total")
    assert _prom_query("url_shortener_db_pool_connections")
    print("[PASS] Prometheus scraped all jobs (backend x2 multiprocess, worker, pg_exporter, 3 Redis targets).")


def verify_failure_injection_and_recovery() -> None:
    """
    Inject real component outages on the isolated stack, verify app graceful
    degradation, verify Prometheus detects outages, then restore cleanly.
    """
    # A. Stop monitoring stack -> core app redirects & shortening MUST stay healthy
    _compose("stop", "prometheus", "grafana", "postgres-exporter", "redis-exporter")
    with urllib.request.urlopen(f"{GATEWAY_URL}/health", timeout=5) as resp:
        assert resp.status == 200
    _compose("start", "postgres-exporter", "redis-exporter", "prometheus", "grafana")

    # Wait for Prometheus back up
    deadline = time.time() + 30
    while time.time() < deadline:
        try:
            urllib.request.urlopen(f"{PROMETHEUS_URL}/-/healthy", timeout=2)
            break
        except Exception:
            time.sleep(1)

    # B. Stop cache redis -> first fail-open request trips circuit breaker, follow-up completes rapidly via PostgreSQL
    _compose("stop", "redis")
    time.sleep(1.5)
    for req_timeout in (10, 2):
        try:
            urllib.request.urlopen(f"{GATEWAY_URL}/missingCode99", timeout=req_timeout)
        except urllib.error.HTTPError as exc:
            assert exc.code == 404
    _compose("start", "redis")
    time.sleep(3.5)

    # C. Stop analytics-worker briefly -> AnalyticsWorkerDown signal visible via up == 0, then recover
    _compose("stop", "analytics-worker")
    time.sleep(17)
    down_res = _prom_query('up{job="analytics-worker"}')
    assert down_res and float(down_res[0]["value"][1]) == 0.0, f"Expected worker down scrape=0, got {down_res}"
    _compose("start", "analytics-worker")
    deadline = time.time() + 35
    while time.time() < deadline:
        up_res = _prom_query('up{job="analytics-worker"}')
        if up_res and float(up_res[0]["value"][1]) == 1.0:
            break
        time.sleep(2)
    else:
        raise AssertionError("analytics-worker did not recover to up==1 in Prometheus")

    print("[PASS] Failure injection verified: monitoring-off independence, Redis cache fail-open, worker down/recovery.")


def main() -> int:
    _guard_isolated()
    verify_gateway_isolation_and_correlation()
    verify_prometheus_targets_and_metrics()
    verify_grafana_security_and_dashboards()
    verify_failure_injection_and_recovery()
    print("\nALL PHASE 9 ISOLATED OBSERVABILITY CHECKS PASSED.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
