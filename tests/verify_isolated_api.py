"""Reusable end-to-end API and gateway security verification for the isolated test stack (:18080)."""

import json
import os
import re
import subprocess
import urllib.error
import urllib.request

BASE = os.environ.get("TEST_GATEWAY_URL", "http://localhost:18080")
TEST_PROJECT = os.environ.get("TEST_COMPOSE_PROJECT", "url-shortener-test")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


opener = urllib.request.build_opener(NoRedirect)


def request(method, path, body=None, extra_headers=None):
    headers = dict(extra_headers or {})
    data = None
    if body is not None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    try:
        with opener.open(req, timeout=5) as resp:
            hdrs = {k.lower(): v for k, v in resp.headers.items()}
            return resp.status, hdrs, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        hdrs = {k.lower(): v for k, v in e.headers.items()}
        return e.code, hdrs, e.read().decode("utf-8", errors="replace")


def assert_security_headers(hdrs: dict[str, str]):
    assert hdrs.get("x-content-type-options") == "nosniff", hdrs
    assert hdrs.get("x-frame-options") == "DENY", hdrs
    assert hdrs.get("referrer-policy") == "strict-origin-when-cross-origin", hdrs
    assert "frame-ancestors 'none'" in hdrs.get("content-security-policy", ""), hdrs
    assert "permissions-policy" in hdrs, hdrs
    assert "strict-transport-security" not in hdrs, hdrs
    # server_tokens off -> 'nginx' without version suffix
    assert "/" not in hdrs.get("server", ""), hdrs


def reset_isolated_rate_limits(redis_c: str):
    keys = subprocess.check_output(
        ["docker", "exec", redis_c, "redis-cli", "KEYS", "ratelimit:*"],
        text=True,
    ).splitlines()
    keys = [k.strip() for k in keys if k.strip()]
    if keys:
        subprocess.check_call(["docker", "exec", redis_c, "redis-cli", "DEL", *keys], stdout=subprocess.DEVNULL)


def main():
    redis_c = f"{TEST_PROJECT}-redis-1"
    pg_c = f"{TEST_PROJECT}-postgres-1"
    be_c = f"{TEST_PROJECT}-backend-1"

    reset_isolated_rate_limits(redis_c)

    # 1. Gateway security headers & API docs routing when enabled
    s, h, _ = request("GET", "/health?check=1")
    assert s == 200
    assert_security_headers(h)
    s_doc, h_doc, _ = request("GET", "/openapi.json")
    assert s_doc == 200
    assert_security_headers(h_doc)
    print("1. Security headers + /openapi.json gateway routing PASS")

    # 2. Shorten permanent URL with path, query, fragment
    s, h, b = request("POST", "/api/v1/shorten", {"url": "https://example.com/perm?a=1&b=2#sec"})
    assert s == 201, (s, b)
    assert_security_headers(h)
    perm = json.loads(b)
    code = perm["short_code"]
    assert re.fullmatch(r"[0-9a-zA-Z]{7}", code), perm
    assert perm["short_url"] == f"{BASE}/{code}", perm
    assert perm["expires_at"] is None, perm
    print("2. Permanent shorten 201 PASS:", perm["short_url"])

    # 3. Redirect HIT -> Redis DEL -> MISS -> HIT
    s, h, _ = request("GET", f"/{code}")
    assert s == 302 and h.get("location") == "https://example.com/perm?a=1&b=2#sec" and h.get("x-cache") == "HIT", (s, h)
    subprocess.check_call(["docker", "exec", redis_c, "redis-cli", "DEL", f"url:{code}"], stdout=subprocess.DEVNULL)
    s, h, _ = request("GET", f"/{code}")
    assert s == 302 and h.get("x-cache") == "MISS", (s, h)
    s2, h2, _ = request("GET", f"/{code}")
    assert s2 == 302 and h2.get("x-cache") == "HIT", (s2, h2)
    print("3. Redirect cache HIT -> MISS -> HIT PASS")

    # 4. Unsafe destination URL rejections & oversized body (413)
    for bad in ("http://127.0.0.1/", "http://169.254.169.254/", "https://u:p@example.com/", f"{BASE}/AbCd123"):
        s_bad, h_bad, _ = request("POST", "/api/v1/shorten", {"url": bad})
        assert s_bad == 422, (bad, s_bad)
        assert_security_headers(h_bad)
    big_body = json.dumps({"url": "https://example.com/" + ("x" * 17000)}).encode()
    s_big, h_big, _ = request("POST", "/api/v1/shorten", body=big_body)
    assert s_big == 413, s_big
    assert_security_headers(h_big)
    print("4. Unsafe URL rejections (422) + oversized body (413) PASS")

    # 5. Expiring link -> backdate in test DB & clear Redis -> verify 404
    s, _, b = request("POST", "/api/v1/shorten", {"url": "https://example.com/exp", "expires_in_minutes": 10})
    assert s == 201, (s, b)
    exp_code = json.loads(b)["short_code"]
    subprocess.check_call([
        "docker", "exec", pg_c, "psql", "-U", "test_admin", "-d", "test_db",
        "-c", f"UPDATE urls SET created_at = NOW() - INTERVAL '2 minutes', expires_at = NOW() - INTERVAL '1 minute' WHERE short_code = '{exp_code}';",
    ], stdout=subprocess.DEVNULL)
    subprocess.check_call(["docker", "exec", redis_c, "redis-cli", "DEL", f"url:{exp_code}"], stdout=subprocess.DEVNULL)
    s, h_404, _ = request("GET", f"/{exp_code}")
    assert s == 404
    assert_security_headers(h_404)
    print("5. Expired link rejection 404 PASS")

    # 6. Negative caching for valid-format nonexistent code + invalid format skipping DB
    subprocess.check_call(["docker", "exec", redis_c, "redis-cli", "DEL", "url:NoCode9"], stdout=subprocess.DEVNULL)
    logs_before = subprocess.check_output(["docker", "logs", be_c], stderr=subprocess.STDOUT, text=True)
    miss_before = logs_before.count("CACHE MISS: NoCode9")
    s1, _, _ = request("GET", "/NoCode9")
    s2, _, _ = request("GET", "/NoCode9")
    logs_after = subprocess.check_output(["docker", "logs", be_c], stderr=subprocess.STDOUT, text=True)
    miss_after = logs_after.count("CACHE MISS: NoCode9")
    assert s1 == 404 and s2 == 404 and (miss_after - miss_before) == 1, (s1, s2, miss_before, miss_after)

    miss_all_before = logs_after.count("CACHE MISS")
    res_invalid = subprocess.check_output([
        "docker", "exec", be_c, "python", "-c",
        "import urllib.request, urllib.error\ntry:\n urllib.request.urlopen('http://127.0.0.1:8000/bad!code')\nexcept urllib.error.HTTPError as e:\n print(e.code)",
    ], text=True).strip()
    logs_inv = subprocess.check_output(["docker", "logs", be_c], stderr=subprocess.STDOUT, text=True)
    assert res_invalid == "404" and logs_inv.count("CACHE MISS") == miss_all_before
    print("6. Negative caching (1 DB query for 2 requests) + invalid-format skip PASS")

    # 7. Forged X-Forwarded-For / X-Real-IP headers MUST NOT bypass rate limit
    reset_isolated_rate_limits(redis_c)
    statuses = []
    for i in range(11):
        forged = {
            "X-Forwarded-For": f"203.0.113.{i + 1}",
            "X-Real-IP": f"198.51.100.{i + 1}",
        }
        st, hdrs, _ = request("POST", "/api/v1/shorten", {"url": f"https://example.com/rl/{i}"}, extra_headers=forged)
        statuses.append(st)
        if st == 429:
            assert_security_headers(hdrs)
            assert int(hdrs["retry-after"]) >= 1
    assert statuses[:10] == [201] * 10 and statuses[10] == 429, statuses
    print("7. Forged forwarding headers blocked; rate limit enforced (10x 201, 11th 429) PASS")

    # Reset isolated rate limits cleanly after saturation test
    reset_isolated_rate_limits(redis_c)


if __name__ == "__main__":
    main()
