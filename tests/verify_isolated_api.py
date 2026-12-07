"""Reusable end-to-end API and gateway security verification for the isolated test stack (:18080)."""

import http.cookiejar
import json
import os
import re
import subprocess
import urllib.error
import urllib.request
import uuid

BASE = os.environ.get("TEST_GATEWAY_URL", "http://localhost:18080")
TEST_PROJECT = os.environ.get("TEST_COMPOSE_PROJECT", "url-shortener-test")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


opener = urllib.request.build_opener(NoRedirect)


def new_session_opener():
    jar = http.cookiejar.CookieJar()
    return urllib.request.build_opener(NoRedirect, urllib.request.HTTPCookieProcessor(jar)), jar


def request(method, path, body=None, extra_headers=None, custom_opener=None):
    headers = dict(extra_headers or {})
    data = None
    if body is not None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    active_opener = custom_opener or opener
    try:
        with active_opener.open(req, timeout=5) as resp:
            hdrs = {k.lower(): v for k, v in resp.headers.items()}
            return resp.status, hdrs, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        hdrs = {k.lower(): v for k, v in e.headers.items()}
        return e.code, hdrs, e.read().decode("utf-8", errors="replace")


def assert_security_headers(hdrs: dict[str, str]):
    assert hdrs.get("x-content-type-options") == "nosniff", hdrs
    assert hdrs.get("x-frame-options") == "DENY", hdrs
    assert hdrs.get("referrer-policy") == "strict-origin-when-cross-origin", hdrs
    csp = hdrs.get("content-security-policy", "")
    assert "frame-ancestors 'none'" in csp, hdrs
    assert "img-src 'self' data: blob:" in csp, hdrs
    assert "'unsafe-inline'" not in csp and "'unsafe-eval'" not in csp, hdrs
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
    rl_c = f"{TEST_PROJECT}-redis-ratelimit-1"
    pg_c = f"{TEST_PROJECT}-postgres-1"
    be_c = f"{TEST_PROJECT}-backend-1"

    reset_isolated_rate_limits(rl_c)

    # 1. Gateway security headers, dual-Redis health & API docs routing when enabled
    s, h, b_health = request("GET", "/health?check=1")
    assert s == 200
    assert_security_headers(h)
    health_data = json.loads(b_health)
    assert health_data["services"]["rate_limiter"] == "healthy", health_data
    s_doc, h_doc, _ = request("GET", "/openapi.json")
    assert s_doc == 200
    assert_security_headers(h_doc)
    print("1. Security headers, dual-Redis health + /openapi.json gateway routing PASS")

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

    # 7. Phase 4: Custom aliases, case sensitivity, 409 conflicts, reserved rejection, negative-cache overwrite
    reset_isolated_rate_limits(rl_c)
    run_tag = uuid.uuid4().hex[:6]
    ca_lower = f"api-{run_tag}_1"
    ca_upper = ca_lower.upper()
    neg_alias = f"Neg_{run_tag}"

    s_ca, h_ca, b_ca = request(
        "POST",
        "/api/v1/shorten",
        {"url": "https://example.com/custom-1?src=api", "custom_alias": ca_lower, "expires_in_minutes": 120},
    )
    assert s_ca == 201, (s_ca, b_ca)
    assert_security_headers(h_ca)
    ca_body = json.loads(b_ca)
    assert ca_body["short_code"] == ca_lower
    assert ca_body["short_url"] == f"{BASE}/{ca_lower}"

    s_redir, h_redir, _ = request("GET", f"/{ca_lower}")
    assert s_redir == 302 and h_redir.get("location") == "https://example.com/custom-1?src=api"

    # Case-sensitive distinct alias succeeds; exact duplicate returns 409; colliding random code returns 409
    s_case, _, _ = request(
        "POST",
        "/api/v1/shorten",
        {"url": "https://example.com/custom-UPPER", "custom_alias": ca_upper},
    )
    assert s_case == 201, s_case
    s_upper_redir, h_upper_redir, _ = request("GET", f"/{ca_upper}")
    assert s_upper_redir == 302 and h_upper_redir.get("location") == "https://example.com/custom-UPPER"

    s_dup, h_dup, b_dup = request(
        "POST",
        "/api/v1/shorten",
        {"url": "https://example.com/dup", "custom_alias": ca_lower},
    )
    assert s_dup == 409, (s_dup, b_dup)
    assert_security_headers(h_dup)
    assert "already in use" in b_dup.lower()

    s_rand_dup, _, _ = request(
        "POST",
        "/api/v1/shorten",
        {"url": "https://example.com/hijack", "custom_alias": code},
    )
    assert s_rand_dup == 409, s_rand_dup

    # Reserved / invalid alias format rejected with 422
    for reserved in ("Admin", "API", "ab", "-bad"):
        s_res, _, _ = request(
            "POST",
            "/api/v1/shorten",
            {"url": "https://example.com/res", "custom_alias": reserved},
        )
        assert s_res == 422, (reserved, s_res)

    # Negative-cache invalidation on custom alias creation
    s_neg1, _, _ = request("GET", f"/{neg_alias}")
    assert s_neg1 == 404
    s_neg_create, _, b_neg_create = request(
        "POST",
        "/api/v1/shorten",
        {"url": "https://example.com/neg-overwritten", "custom_alias": neg_alias},
    )
    assert s_neg_create == 201, (s_neg_create, b_neg_create)
    s_neg2, h_neg2, _ = request("GET", f"/{neg_alias}")
    assert s_neg2 == 302 and h_neg2.get("location") == "https://example.com/neg-overwritten"

    # Gateway reserved path (/Admin) serves SPA without querying backend DB
    logs_pre_admin = subprocess.check_output(["docker", "logs", be_c], stderr=subprocess.STDOUT, text=True)
    miss_pre_admin = logs_pre_admin.count("CACHE MISS")
    s_admin_spa, h_admin_spa, _ = request("GET", "/Admin")
    assert s_admin_spa == 200 and "text/html" in h_admin_spa.get("content-type", ""), (s_admin_spa, h_admin_spa)
    logs_post_admin = subprocess.check_output(["docker", "logs", be_c], stderr=subprocess.STDOUT, text=True)
    assert logs_post_admin.count("CACHE MISS") == miss_pre_admin
    print("7. Phase 4 custom aliases, 409 conflicts, case sensitivity, negative cache & SPA reservation PASS")

    # 8. Phase 5: Auth, CSRF, ownership, lifecycle edits, cross-account isolation & cache consistency
    reset_isolated_rate_limits(rl_c)
    subprocess.check_call(
        ["docker", "compose", "-p", TEST_PROJECT, "-f", "tests/docker-compose.test.yml", "restart", "nginx"],
        stdout=subprocess.DEVNULL,
    )

    op_a, _ = new_session_opener()
    op_b, _ = new_session_opener()

    assert request("GET", "/api/v1/links", custom_opener=op_a)[0] == 401
    s_csrf, h_csrf, b_csrf = request("GET", "/api/v1/auth/csrf", custom_opener=op_a)
    assert s_csrf == 200 and "no-store" in h_csrf.get("cache-control", "")
    pre_csrf_a = json.loads(b_csrf)["csrf_token"]

    email_a = f"e2e.a.{uuid.uuid4().hex[:8]}@example.com"
    pwd_a = "GatewayAuth-Password-2026!"
    s_reg_a, h_reg_a, b_reg_a = request(
        "POST",
        "/api/v1/auth/register",
        {"email": email_a, "password": pwd_a},
        extra_headers={"X-CSRF-Token": pre_csrf_a, "Origin": BASE},
        custom_opener=op_a,
    )
    assert s_reg_a == 201, (s_reg_a, b_reg_a)
    assert "no-store" in h_reg_a.get("cache-control", "")
    assert "password" not in b_reg_a.lower()
    csrf_a = json.loads(b_reg_a)["csrf_token"]

    # Client-supplied owner_id rejected, CSRF missing/cross-origin rejected
    assert request("POST", "/api/v1/shorten", {"url": "https://example.com/f", "owner_id": 1}, extra_headers={"X-CSRF-Token": csrf_a}, custom_opener=op_a)[0] == 422
    assert request("POST", "/api/v1/shorten", {"url": "https://example.com/nocsrf"}, custom_opener=op_a)[0] == 403
    assert request("POST", "/api/v1/shorten", {"url": "https://example.com/evil"}, extra_headers={"X-CSRF-Token": csrf_a, "Origin": "https://evil.example"}, custom_opener=op_a)[0] == 403

    own_alias = f"p5own-{uuid.uuid4().hex[:6]}"
    s_own, _, b_own = request(
        "POST",
        "/api/v1/shorten",
        {"url": "https://example.com/owned-1", "custom_alias": own_alias, "title": "Gateway Owned"},
        extra_headers={"X-CSRF-Token": csrf_a},
        custom_opener=op_a,
    )
    assert s_own == 201 and json.loads(b_own)["is_owned"] is True

    # Edit destination & test immediate redirect update, deactivate, reactivate
    assert request("PATCH", f"/api/v1/links/{own_alias}", {"url": "https://example.com/owned-2"}, extra_headers={"X-CSRF-Token": csrf_a}, custom_opener=op_a)[0] == 200
    s_r2, h_r2, _ = request("GET", f"/{own_alias}")
    assert s_r2 == 302 and h_r2.get("location") == "https://example.com/owned-2"

    assert request("PATCH", f"/api/v1/links/{own_alias}", {"is_active": False}, extra_headers={"X-CSRF-Token": csrf_a}, custom_opener=op_a)[0] == 200
    assert request("GET", f"/{own_alias}")[0] == 404
    assert request("PATCH", f"/api/v1/links/{own_alias}", {"is_active": True}, extra_headers={"X-CSRF-Token": csrf_a}, custom_opener=op_a)[0] == 200
    assert request("GET", f"/{own_alias}")[0] == 302

    # Account B cross-account isolation
    pre_csrf_b = json.loads(request("GET", "/api/v1/auth/csrf", custom_opener=op_b)[2])["csrf_token"]
    s_reg_b, _, b_reg_b = request(
        "POST",
        "/api/v1/auth/register",
        {"email": f"e2e.b.{uuid.uuid4().hex[:8]}@example.com", "password": pwd_a},
        extra_headers={"X-CSRF-Token": pre_csrf_b},
        custom_opener=op_b,
    )
    assert s_reg_b == 201
    csrf_b = json.loads(b_reg_b)["csrf_token"]
    assert request("GET", f"/api/v1/links/{own_alias}", custom_opener=op_b)[0] == 404
    assert request("PATCH", f"/api/v1/links/{own_alias}", {"title": "Hijack"}, extra_headers={"X-CSRF-Token": csrf_b}, custom_opener=op_b)[0] == 404
    assert request("DELETE", f"/api/v1/links/{own_alias}", extra_headers={"X-CSRF-Token": csrf_b}, custom_opener=op_b)[0] == 404

    # Soft delete stops redirect AND blocks alias reuse
    assert request("DELETE", f"/api/v1/links/{own_alias}", extra_headers={"X-CSRF-Token": csrf_a}, custom_opener=op_a)[0] == 200
    assert request("GET", f"/{own_alias}")[0] == 404
    assert request("POST", "/api/v1/shorten", {"url": "https://example.com/reclaim", "custom_alias": own_alias}, extra_headers={"X-CSRF-Token": csrf_a}, custom_opener=op_a)[0] == 409

    # Logout invalidates session
    assert request("POST", "/api/v1/auth/logout", extra_headers={"X-CSRF-Token": csrf_a}, custom_opener=op_a)[0] == 200
    assert request("GET", "/api/v1/links", custom_opener=op_a)[0] == 401
    print("8. Phase 5 gateway auth, CSRF, ownership, lifecycle & cross-account isolation PASS")

    # 9. Forged X-Forwarded-For / X-Real-IP headers MUST NOT bypass rate limit
    reset_isolated_rate_limits(rl_c)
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
    print("9. Forged forwarding headers blocked; rate limit enforced (10x 201, 11th 429) PASS")

    # Reset isolated rate limits cleanly after saturation test
    reset_isolated_rate_limits(rl_c)


if __name__ == "__main__":
    main()
