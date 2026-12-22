import { Readable } from "node:stream";
import { describe, expect, it, vi } from "vitest";
import {
  buildUpstreamHeaders,
  createProxyHandler,
  extractTrustedClientIp,
  resolveTargetPath,
} from "../../api/proxy.js";

function createMockRes() {
  const headers = {};
  let body = Buffer.alloc(0);
  return {
    statusCode: 200,
    setHeader(key, value) {
      headers[key.toLowerCase()] = value;
    },
    getHeader(key) {
      return headers[key.toLowerCase()];
    },
    end(chunk) {
      if (chunk !== undefined && chunk !== null) {
        body = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
      }
    },
    headers,
    get body() {
      return body;
    },
    json() {
      return JSON.parse(body.toString("utf-8"));
    },
  };
}

function createMockReq({ url, method = "GET", headers = {}, rawBody = null, parsedBody = undefined }) {
  const stream = rawBody ? Readable.from([Buffer.from(rawBody)]) : Readable.from([]);
  stream.url = url;
  stream.method = method;
  stream.headers = Object.fromEntries(
    Object.entries(headers).map(([k, v]) => [k.toLowerCase(), v]),
  );
  if (parsedBody !== undefined) {
    stream.body = parsedBody;
  }
  return stream;
}

describe("Vercel authenticated edge proxy", () => {
  it("extracts client IP strictly from Vercel edge headers and normalizes IPv4-mapped IPv6", () => {
    expect(
      extractTrustedClientIp({
        "x-vercel-forwarded-for": "::ffff:203.0.113.42, 198.51.100.1",
        "x-real-ip": "1.1.1.1",
        "true-client-ip": "2.2.2.2",
        "cf-connecting-ip": "3.3.3.3",
      }),
    ).toBe("203.0.113.42");

    expect(
      extractTrustedClientIp({
        "x-real-ip": "1.1.1.1",
        "true-client-ip": "2.2.2.2",
        "cf-connecting-ip": "3.3.3.3",
      }),
    ).toBe("");
  });

  it("strips spoofable forwarding headers and injects trusted secret + client IP", () => {
    const secret = "s".repeat(32);
    const out = buildUpstreamHeaders(
      {
        host: "evil.example",
        "x-forwarded-for": "9.9.9.9",
        "x-real-ip": "8.8.8.8",
        "true-client-ip": "7.7.7.7",
        "cf-connecting-ip": "6.6.6.6",
        forwarded: "for=5.5.5.5",
        "x-edge-proxy-secret": "attacker-forged-secret",
        "x-vercel-forwarded-for": "198.51.100.77",
        "x-csrf-token": "csrf-ok",
        cookie: "url_shortener_session=abc",
        origin: "https://url-shortener-platform-bice.vercel.app",
        "user-agent": "Vitest/1.0",
      },
      secret,
    );

    expect(out.get("host")).toBeNull();
    expect(out.get("x-forwarded-for")).toBeNull();
    expect(out.get("x-real-ip")).toBeNull();
    expect(out.get("true-client-ip")).toBeNull();
    expect(out.get("cf-connecting-ip")).toBeNull();
    expect(out.get("forwarded")).toBeNull();
    expect(out.get("x-vercel-forwarded-for")).toBe("198.51.100.77");
    expect(out.get("x-edge-proxy-secret")).toBe(secret);
    expect(out.get("x-forwarded-proto")).toBe("https");
    expect(out.get("x-csrf-token")).toBe("csrf-ok");
    expect(out.get("cookie")).toBe("url_shortener_session=abc");
    expect(out.get("origin")).toBe("https://url-shortener-platform-bice.vercel.app");
  });

  it("validates rewritten paths and rejects smuggling, traversal, and internal routes", () => {
    expect(resolveTargetPath("/api/proxy?__vp=/api/v1/links&page=2&search=docs")).toEqual({
      path: "/api/v1/links",
      pathWithQuery: "/api/v1/links?page=2&search=docs",
      isApi: true,
    });
    expect(resolveTargetPath("/api/proxy?__vp=/AbC1234")).toEqual({
      path: "/AbC1234",
      pathWithQuery: "/AbC1234",
      isApi: false,
    });
    expect(resolveTargetPath("/api/proxy?__vp=/health")).toEqual({
      path: "/health",
      pathWithQuery: "/health",
      isApi: false,
    });

    expect(resolveTargetPath("/api/proxy?__vp=%2Fapi%2Fv1%2Fauth%2Fme")).toEqual({
      path: "/api/v1/auth/me",
      pathWithQuery: "/api/v1/auth/me",
      isApi: true,
    });
    expect(resolveTargetPath("/api/proxy?__vp=%2Flive")).toEqual({
      path: "/live",
      pathWithQuery: "/live",
      isApi: false,
    });
    expect(resolveTargetPath("/api/proxy?__vp=%2F2SntVjJ")).toEqual({
      path: "/2SntVjJ",
      pathWithQuery: "/2SntVjJ",
      isApi: false,
    });
    expect(resolveTargetPath("/api/v1/links?page=2")).toEqual({
      path: "/api/v1/links",
      pathWithQuery: "/api/v1/links?page=2",
      isApi: true,
    });

    for (const bad of [
      "/api/proxy",
      "/api/proxy?__vp=/api/v1/shorten&__vp=/live",
      "/api/proxy?__vp=/api/proxy",
      "/api/proxy?__vp=/metrics",
      "/api/proxy?__vp=/docs",
      "/api/proxy?__vp=/openapi.json",
      "/api/proxy?__vp=/api/v1/../metrics",
      "/api/proxy?__vp=//evil.example/foo",
      "/api/proxy?__vp=/api/v1/bad%5cpath",
      "/api/proxy?__vp=/api/v1//double",
      "/api/proxy?__vp=/login",
    ]) {
      expect(resolveTargetPath(bad)).toBeNull();
    }
  });

  it("preserves multiple Set-Cookie headers, redirect Location, Retry-After, and no-store on /api/*", async () => {
    const fetchImpl = vi.fn(async (_url, _init) => {
      const headers = new Headers({
        "Content-Type": "application/json",
        "X-Request-ID": "req-123",
        "Retry-After": "42",
      });
      headers.append("Set-Cookie", "url_shortener_pre_csrf=; Max-Age=0; Path=/; HttpOnly; Secure");
      headers.append("Set-Cookie", "url_shortener_session=tok; Path=/; HttpOnly; SameSite=Lax; Secure");
      return new Response(JSON.stringify({ ok: true }), { status: 201, headers });
    });

    const handler = createProxyHandler({
      backendOrigin: "https://backend.example.com",
      edgeProxySecret: "s".repeat(32),
      requireSecret: true,
      fetchImpl,
    });
    const req = createMockReq({
      url: "/api/proxy?__vp=/api/v1/shorten",
      method: "POST",
      headers: {
        "content-type": "application/json",
        "x-vercel-forwarded-for": "203.0.113.5",
        "x-forwarded-for": "1.2.3.4",
      },
      rawBody: JSON.stringify({ url: "https://example.com" }),
    });
    const res = createMockRes();
    await handler(req, res);

    expect(fetchImpl).toHaveBeenCalledTimes(1);
    const [calledUrl, calledInit] = fetchImpl.mock.calls[0];
    expect(calledUrl).toBe("https://backend.example.com/api/v1/shorten");
    expect(calledInit.redirect).toBe("manual");
    expect(calledInit.headers.get("x-vercel-forwarded-for")).toBe("203.0.113.5");
    expect(calledInit.headers.get("x-edge-proxy-secret")).toBe("s".repeat(32));
    expect(calledInit.headers.get("x-forwarded-for")).toBeNull();
    expect(calledInit.body.toString("utf-8")).toBe(JSON.stringify({ url: "https://example.com" }));

    expect(res.statusCode).toBe(201);
    expect(res.getHeader("set-cookie")).toHaveLength(2);
    expect(res.getHeader("retry-after")).toBe("42");
    expect(res.getHeader("cache-control")).toContain("no-store");
    expect(res.json()).toEqual({ ok: true });
  });

  it("passes 302 redirects without following them and handles HEAD cleanly", async () => {
    const fetchImpl = vi.fn(async () => new Response(null, {
      status: 302,
      headers: { Location: "https://example.com/dest", "X-Cache": "HIT" },
    }));
    const handler = createProxyHandler({
      backendOrigin: "https://backend.example.com",
      edgeProxySecret: "s".repeat(32),
      fetchImpl,
    });

    const req = createMockReq({ url: "/api/proxy?__vp=/AbC1234", method: "HEAD" });
    const res = createMockRes();
    await handler(req, res);

    expect(res.statusCode).toBe(302);
    expect(res.getHeader("location")).toBe("https://example.com/dest");
    expect(res.getHeader("x-cache")).toBe("HIT");
    expect(res.body.length).toBe(0);
  });

  it("fails closed with 503 when requireSecret is true and EDGE_PROXY_SECRET is missing", async () => {
    const fetchImpl = vi.fn();
    const handler = createProxyHandler({
      backendOrigin: "https://backend.example.com",
      edgeProxySecret: "",
      requireSecret: true,
      fetchImpl,
    });
    const req = createMockReq({ url: "/api/proxy?__vp=/api/v1/auth/me" });
    const res = createMockRes();
    await handler(req, res);
    expect(res.statusCode).toBe(503);
    expect(fetchImpl).not.toHaveBeenCalled();
  });

  it("rejects oversized request bodies with 413 and maps upstream errors to 502/504", async () => {
    const fetchImpl = vi.fn();
    const handler = createProxyHandler({
      backendOrigin: "https://backend.example.com",
      edgeProxySecret: "s".repeat(32),
      fetchImpl,
    });
    const bigReq = createMockReq({
      url: "/api/proxy?__vp=/api/v1/shorten",
      method: "POST",
      rawBody: "a".repeat(130 * 1024),
    });
    const bigRes = createMockRes();
    await handler(bigReq, bigRes);
    expect(bigRes.statusCode).toBe(413);
    expect(fetchImpl).not.toHaveBeenCalled();

    const failHandler = createProxyHandler({
      backendOrigin: "https://backend.example.com",
      edgeProxySecret: "s".repeat(32),
      fetchImpl: vi.fn(async () => {
        throw new Error("connection reset");
      }),
    });
    const failRes = createMockRes();
    await failHandler(createMockReq({ url: "/api/proxy?__vp=/health" }), failRes);
    expect(failRes.statusCode).toBe(502);
  });
});
