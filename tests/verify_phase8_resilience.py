"""
Isolated Phase 8 Task 13 (2-replica horizontal scaling) & Task 18 (failure & recovery) suite.
Refuses to run against primary infrastructure (`:8081`, `url-shortener`, `urlshortener`).
"""

from __future__ import annotations

import argparse
from collections import Counter
import concurrent.futures
import json
import os
from pathlib import Path
import statistics
import subprocess
import tempfile
import time
import uuid

import httpx

BASE_URL = "http://127.0.0.1:18080"
PROJECT = "url-shortener-bench"
COMPOSE_ARGS = [
    "docker",
    "compose",
    "-p",
    PROJECT,
    "-f",
    "tests/docker-compose.test.yml",
    "-f",
    "tests/docker-compose.bench.yml",
]
DEFAULT_MANIFEST = str(Path(tempfile.gettempdir()) / "urlshortener_phase8_manifest.json")


def wait_for_gateway(expect_status: int = 200, timeout_s: float = 30.0) -> float:
    t0 = time.perf_counter()
    with httpx.Client(base_url=BASE_URL, timeout=3.0) as client:
        while time.perf_counter() - t0 < timeout_s:
            try:
                r = client.get("/health")
                if r.status_code == expect_status:
                    return round(time.perf_counter() - t0, 2)
            except Exception:
                pass
            time.sleep(0.3)
    raise TimeoutError(f"Gateway did not return HTTP {expect_status} within {timeout_s}s")


def wait_until_service_ready(container: str, timeout_s: float = 30.0) -> float:
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < timeout_s:
        try:
            st = subprocess.check_output(
                ["docker", "inspect", container, "--format", "{{.State.Health.Status}}"],
                text=True,
                stderr=subprocess.DEVNULL,
            ).strip()
            if st == "healthy":
                return round(time.perf_counter() - t0, 2)
        except Exception:
            pass
        time.sleep(0.3)
    raise TimeoutError(f"Container {container} did not become healthy within {timeout_s}s")


def login_session(email: str, password: str) -> tuple[dict[str, str], str]:
    with httpx.Client(base_url=BASE_URL, timeout=10.0) as client:
        r0 = client.get("/api/v1/auth/csrf")
        r0.raise_for_status()
        r1 = client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": password},
            headers={"X-CSRF-Token": r0.json()["csrf_token"]},
        )
        r1.raise_for_status()
        return dict(client.cookies), r1.json()["csrf_token"]


def bench_redirects(code: str, n: int = 600, concurrency: int = 10) -> dict:
    lats = []
    statuses = Counter()

    def worker(count: int):
        ll = []
        ls = Counter()
        with httpx.Client(base_url=BASE_URL, follow_redirects=False, timeout=10.0) as c:
            for _ in range(count):
                t0 = time.perf_counter()
                r = c.get(f"/{code}")
                ll.append((time.perf_counter() - t0) * 1000.0)
                ls[r.status_code] += 1
        return ll, ls

    per_w = n // concurrency
    t_start = time.perf_counter()
    with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as pool:
        for ll, ls in pool.map(worker, [per_w] * concurrency):
            lats.extend(ll)
            statuses.update(ls)
    dur = time.perf_counter() - t_start
    lats.sort()
    return {
        "requests": sum(statuses.values()),
        "rps": round(sum(statuses.values()) / max(dur, 0.001), 2),
        "p50_ms": round(statistics.median(lats), 2),
        "p95_ms": round(lats[int(len(lats) * 0.95) - 1], 2),
        "status_counts": dict(statuses),
    }


def run_scaling_test(manifest: dict) -> dict:
    hot_anon = manifest["sample_codes"]["anon_active"][0]
    user = manifest["primary_user"]

    # Scale backend to 2 replicas behind isolated nginx resolve upstream
    subprocess.check_call([*COMPOSE_ARGS, "up", "-d", "--scale", "backend=2", "--wait"], stdout=subprocess.DEVNULL)
    try:
        # Allow Nginx dynamic DNS resolver (valid=5s) to pick up all replica A records cleanly
        time.sleep(5.5)
        wait_for_gateway(200)

        replicas = subprocess.check_output(
            ["docker", "ps", "--filter", f"name={PROJECT}-backend-", "--format", "{{.Names}}"],
            text=True,
        ).splitlines()
        assert len(replicas) == 2, f"Expected 2 replicas, got {replicas}"

        # Verify cross-replica auth session consistency + CSRF + custom alias race
        cookies, csrf = login_session(user["email"], user["password"])
        with httpx.Client(base_url=BASE_URL, cookies=cookies, timeout=10.0) as c:
            for _ in range(8):
                assert c.get("/api/v1/auth/me").json()["authenticated"] is True

        race_alias = f"rep-{uuid.uuid4().hex[:8]}"
        race_statuses = Counter()

        def race_call(_):
            with httpx.Client(base_url=BASE_URL, cookies=cookies, timeout=10.0) as c:
                return c.post(
                    "/api/v1/shorten",
                    json={"url": "https://bench.example.invalid/replica-race", "custom_alias": race_alias},
                    headers={"X-CSRF-Token": csrf},
                ).status_code

        with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
            for st in pool.map(race_call, range(10)):
                race_statuses[st] += 1
        assert race_statuses.get(201) == 1 and race_statuses.get(409) == 9, race_statuses

        # Warm and measure 2-replica redirect throughput at c=10 and c=25
        bench_redirects(hot_anon, n=40, concurrency=4)
        c10 = bench_redirects(hot_anon, n=600, concurrency=10)
        c25 = bench_redirects(hot_anon, n=600, concurrency=25)

        stats_raw = subprocess.check_output(
            ["docker", "stats", "--no-stream", "--format", "{{.Name}}|{{.MemUsage}}", *replicas],
            text=True,
        ).splitlines()
    finally:
        subprocess.check_call([*COMPOSE_ARGS, "up", "-d", "--scale", "backend=1", "--wait"], stdout=subprocess.DEVNULL)
        time.sleep(5.5)
        wait_for_gateway(200)

    return {
        "replicas": replicas,
        "cross_replica_alias_race": dict(race_statuses),
        "redirect_c10_2replicas": c10,
        "redirect_c25_2replicas": c25,
        "replica_mem": stats_raw,
    }


def run_failure_suite(manifest: dict) -> dict:
    anon_code = manifest["sample_codes"]["anon_active"][1]
    user = manifest["primary_user"]
    cookies, csrf = login_session(user["email"], user["password"])
    results = {}

    # 1. URL cache Redis down -> /health degraded (200), redirect fails open to PG (302 MISS)
    subprocess.check_call([*COMPOSE_ARGS, "stop", "redis"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    with httpx.Client(base_url=BASE_URL, follow_redirects=False, timeout=15.0) as c:
        h = c.get("/health").json()
        r_redir = c.get(f"/{anon_code}")
        t_cb0 = time.perf_counter()
        r_redir_2 = c.get(f"/{anon_code}")
        cb_fast_ms = round((time.perf_counter() - t_cb0) * 1000.0, 2)
    t0 = time.perf_counter()
    subprocess.check_call([*COMPOSE_ARGS, "start", "redis"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    wait_until_service_ready(f"{PROJECT}-redis-1")
    results["redis_cache_outage"] = {
        "health_during_outage": h["services"]["redis"],
        "redirect_status_during_outage": r_redir.status_code,
        "redirect_second_call_status": r_redir_2.status_code,
        "redirect_second_call_ms": cb_fast_ms,
        "xcache_during_outage": r_redir.headers.get("X-Cache"),
        "recovery_s": round(time.perf_counter() - t0, 2),
    }

    # 2. Rate-limit Redis down -> POST /shorten fails closed (503), redirect fails open (302)
    subprocess.check_call([*COMPOSE_ARGS, "stop", "redis-ratelimit"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    with httpx.Client(base_url=BASE_URL, follow_redirects=False, timeout=15.0) as c:
        h_rl = c.get("/health").json()
        r_sh = c.post("/api/v1/shorten", json={"url": "https://bench.example.invalid/fail-closed"})
        r_red = c.get(f"/{anon_code}")
    t0 = time.perf_counter()
    subprocess.check_call([*COMPOSE_ARGS, "start", "redis-ratelimit"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    wait_until_service_ready(f"{PROJECT}-redis-ratelimit-1")
    results["redis_ratelimit_outage"] = {
        "health_during_outage": h_rl["services"]["rate_limiter"],
        "shorten_status_fail_closed": r_sh.status_code,
        "redirect_status_fail_open": r_red.status_code,
        "recovery_s": round(time.perf_counter() - t0, 2),
    }

    # 3. Analytics Redis down -> redirect still 302, /health reports degraded
    subprocess.check_call([*COMPOSE_ARGS, "stop", "redis-analytics"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    with httpx.Client(base_url=BASE_URL, follow_redirects=False, timeout=15.0) as c:
        h_an = c.get("/health").json()
        r_red_an = c.get(f"/{anon_code}")
    t0 = time.perf_counter()
    subprocess.check_call([*COMPOSE_ARGS, "start", "redis-analytics"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    wait_until_service_ready(f"{PROJECT}-redis-analytics-1")
    results["redis_analytics_outage"] = {
        "health_during_outage": h_an["services"]["analytics"],
        "redirect_status_during_outage": r_red_an.status_code,
        "recovery_s": round(time.perf_counter() - t0, 2),
    }

    # 4. PostgreSQL temporarily stopped -> /health returns 503, auth returns 503, then recovers cleanly
    subprocess.check_call([*COMPOSE_ARGS, "stop", "postgres"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    with httpx.Client(base_url=BASE_URL, cookies=cookies, follow_redirects=False, timeout=12.0) as c:
        h_pg = c.get("/health")
        me_pg = c.get("/api/v1/auth/me")
    t0 = time.perf_counter()
    subprocess.check_call([*COMPOSE_ARGS, "start", "postgres"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    wait_until_service_ready(f"{PROJECT}-postgres-1")
    gw_rec = wait_for_gateway(200)
    results["postgres_outage"] = {
        "health_status_during_outage": h_pg.status_code,
        "auth_me_status_during_outage": me_pg.status_code,
        "recovery_s": round(time.perf_counter() - t0, 2),
        "gateway_healthy_after_s": gw_rec,
    }

    # 5. Controlled backend & nginx restart recovery
    t0 = time.perf_counter()
    subprocess.check_call([*COMPOSE_ARGS, "restart", "backend"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    wait_until_service_ready(f"{PROJECT}-backend-1")
    be_rec = round(time.perf_counter() - t0, 2)

    t0 = time.perf_counter()
    subprocess.check_call([*COMPOSE_ARGS, "restart", "nginx"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    wait_until_service_ready(f"{PROJECT}-nginx-1")
    nx_rec = round(time.perf_counter() - t0, 2)

    results["controlled_restarts"] = {
        "backend_restart_healthy_s": be_rec,
        "nginx_restart_healthy_s": nx_rec,
    }
    return results


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", default=DEFAULT_MANIFEST)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    wait_for_gateway(200)
    out = {
        "load_c50": bench_redirects(manifest["sample_codes"]["anon_active"][0], n=1000, concurrency=50),
        "horizontal_scaling": run_scaling_test(manifest),
        "failure_recovery": run_failure_suite(manifest),
    }
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
