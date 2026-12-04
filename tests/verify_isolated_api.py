"""Reusable end-to-end API verification script for the isolated test stack (:18080)."""

import json
import os
import re
import subprocess
import urllib.error
import urllib.request

BASE = os.environ.get("TEST_GATEWAY_URL", "http://localhost:18080")
TEST_PROJECT = os.environ.get("TEST_COMPOSE_PROJECT", "url-shortener-test")
HEADERS_TEST_IP = {"X-Forwarded-For": "10.99.99.1"}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


opener = urllib.request.build_opener(NoRedirect)


def request(method, path, body=None, extra_headers=None):
    headers = dict(HEADERS_TEST_IP)
    if extra_headers:
        headers.update(extra_headers)
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    try:
        with opener.open(req, timeout=5) as resp:
            hdrs = {k.lower(): v for k, v in resp.headers.items()}
            return resp.status, hdrs, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        hdrs = {k.lower(): v for k, v in e.headers.items()}
        return e.code, hdrs, e.read().decode("utf-8", errors="replace")


def main():
    redis_c = f"{TEST_PROJECT}-redis-1"
    pg_c = f"{TEST_PROJECT}-postgres-1"
    be_c = f"{TEST_PROJECT}-backend-1"

    # 1. Shorten permanent URL
    s, h, b = request("POST", "/api/v1/shorten", {"url": "https://example.com/perm?a=1&b=2"})
    assert s == 201, (s, b)
    perm = json.loads(b)
    code = perm["short_code"]
    assert re.fullmatch(r"[0-9a-zA-Z]{7}", code), perm
    assert perm["short_url"] == f"{BASE}/{code}", perm
    assert perm["expires_at"] is None, perm
    print("1. Permanent shorten 201 PASS:", perm["short_url"])

    # 2. First redirect -> Redis HIT (write-through on create)
    s, h, b = request("GET", f"/{code}")
    assert s == 302, (s, b)
    assert h.get("location") == "https://example.com/perm?a=1&b=2", h
    assert h.get("x-cache") == "HIT", h
    print("2. Redirect cache HIT PASS:", h.get("location"), "X-Cache=", h.get("x-cache"))

    # 3. Delete Redis key in test redis -> next GET must be MISS, subsequent GET must be HIT
    subprocess.check_call(["docker", "exec", redis_c, "redis-cli", "DEL", f"url:{code}"], stdout=subprocess.DEVNULL)
    s, h, b = request("GET", f"/{code}")
    assert s == 302 and h.get("x-cache") == "MISS" and h.get("location") == "https://example.com/perm?a=1&b=2", (s, h)
    s2, h2, _ = request("GET", f"/{code}")
    assert s2 == 302 and h2.get("x-cache") == "HIT", (s2, h2)
    print("3. Cache MISS -> repopulate -> HIT PASS")

    # 4. Expiring link -> expire in test DB & clear Redis -> verify 404
    s, h, b = request("POST", "/api/v1/shorten", {"url": "https://example.com/exp", "expires_in_minutes": 10})
    assert s == 201, (s, b)
    exp_code = json.loads(b)["short_code"]
    s, h, _ = request("GET", f"/{exp_code}")
    assert s == 302, s
    subprocess.check_call([
        "docker", "exec", pg_c, "psql", "-U", "test_user", "-d", "test_db",
        "-c", f"UPDATE urls SET created_at = NOW() - INTERVAL '2 minutes', expires_at = NOW() - INTERVAL '1 minute' WHERE short_code = '{exp_code}';",
    ], stdout=subprocess.DEVNULL)
    subprocess.check_call(["docker", "exec", redis_c, "redis-cli", "DEL", f"url:{exp_code}"], stdout=subprocess.DEVNULL)
    s, h, b = request("GET", f"/{exp_code}")
    assert s == 404, (s, b)
    print("4. Expired link rejection 404 PASS")

    # 5. Invalid-format short code directly on backend -> 404 WITHOUT DB/Redis query log
    logs_before = subprocess.check_output(["docker", "logs", be_c], stderr=subprocess.STDOUT, text=True)
    miss_before = logs_before.count("CACHE MISS")
    res_invalid = subprocess.check_output([
        "docker", "exec", be_c, "python", "-c",
        "import urllib.request, urllib.error\ntry:\n urllib.request.urlopen('http://127.0.0.1:8000/bad!code')\nexcept urllib.error.HTTPError as e:\n print(e.code)",
    ], text=True).strip()
    logs_after = subprocess.check_output(["docker", "logs", be_c], stderr=subprocess.STDOUT, text=True)
    miss_after = logs_after.count("CACHE MISS")
    assert res_invalid == "404" and miss_before == miss_after, (res_invalid, miss_before, miss_after)
    print("5. Invalid-format short code skipped DB/cache lookup PASS (404, CACHE MISS delta=0)")

    # 6. Rate limiting on POST /api/v1/shorten (10 per 60s) using dedicated test IP 10.99.99.2
    statuses = []
    for i in range(11):
        st, _, _ = request(
            "POST",
            "/api/v1/shorten",
            {"url": f"https://example.com/rl/{i}"},
            extra_headers={"X-Forwarded-For": "10.99.99.2"},
        )
        statuses.append(st)
    assert statuses[:10] == [201] * 10 and statuses[10] == 429, statuses
    print("6. Rate limiting threshold (10x 201, 11th 429) PASS:", statuses)

    # 7. Query string check on gateway
    s, _, _ = request("GET", "/health?check=1")
    assert s == 200
    print("7. Gateway query string check PASS")


if __name__ == "__main__":
    main()
