import { isIP } from "node:net";

const DEFAULT_BACKEND_ORIGIN = "https://url-shortener-backend-1oia.onrender.com";
const MAX_BODY_BYTES = 128 * 1024;
const UPSTREAM_TIMEOUT_MS = 25_000;

const RESERVED_PATHS = new Set([
  "api", "v1", "shorten", "health", "ready", "live", "docs", "redoc", "openapi",
  "assets", "static", "admin", "login", "logout", "register", "auth", "account",
  "profile", "users", "dashboard", "settings", "metrics", "status", "favicon",
  "robots", "sitemap", "manifest", "well-known", "urls", "links", "qr",
  "history", "export", "analytics",
]);

const SHORT_CODE_RE = /^\/([0-9a-zA-Z][0-9a-zA-Z_-]{1,30}[0-9a-zA-Z])$/;
const API_V1_PATH_RE = /^\/api\/v1\/[A-Za-z0-9/_-]+$/;
const HEALTH_PATHS = new Set(["/health", "/ready", "/live"]);

// Headers that must never be forwarded from untrusted clients to the origin backend.
const STRIPPED_REQUEST_HEADERS = new Set([
  "host",
  "connection",
  "keep-alive",
  "proxy-authenticate",
  "proxy-authorization",
  "te",
  "trailers",
  "transfer-encoding",
  "upgrade",
  "content-length",
  "forwarded",
  "x-forwarded-for",
  "x-forwarded-host",
  "x-forwarded-proto",
  "x-forwarded-port",
  "x-real-ip",
  "true-client-ip",
  "cf-connecting-ip",
  "x-vercel-forwarded-for",
  "x-edge-proxy-secret",
  "x-original-forwarded-for",
  "fastly-client-ip",
  "x-cluster-client-ip",
  "x-client-ip",
]);

// Hop-by-hop and encoding headers recalculated by Node's fetch/response layer.
const STRIPPED_RESPONSE_HEADERS = new Set([
  "connection",
  "keep-alive",
  "transfer-encoding",
  "content-encoding",
  "content-length",
  "upgrade",
]);

export const config = {
  api: {
    bodyParser: false,
  },
};

function getHeaderString(headers, name) {
  if (!headers) return "";
  const val = headers[name.toLowerCase()];
  if (Array.isArray(val)) return val[0] ?? "";
  return typeof val === "string" ? val : "";
}

function normalizeIp(raw) {
  if (typeof raw !== "string") return "";
  let candidate = raw.trim();
  if (!candidate) return "";
  if (candidate.startsWith("[") && candidate.includes("]")) {
    candidate = candidate.slice(1, candidate.indexOf("]"));
  }
  const lower = candidate.toLowerCase();
  if (lower.startsWith("::ffff:") && isIP(candidate.slice(7)) === 4) {
    return candidate.slice(7);
  }
  return isIP(candidate) ? candidate : "";
}

/**
 * Extract the real client IP strictly from Vercel's edge-overwritten header.
 * Never trusts client-supplied X-Real-IP, True-Client-IP, or CF-Connecting-IP.
 */
export function extractTrustedClientIp(headers) {
  const vercelForwarded = getHeaderString(headers, "x-vercel-forwarded-for");
  if (vercelForwarded) {
    for (const part of vercelForwarded.split(",")) {
      const normalized = normalizeIp(part);
      if (normalized) return normalized;
    }
  }
  const xff = getHeaderString(headers, "x-forwarded-for");
  if (xff) {
    const first = xff.split(",")[0];
    const normalized = normalizeIp(first);
    if (normalized) return normalized;
  }
  return "";
}

function hasControlChar(str) {
  for (let i = 0; i < str.length; i += 1) {
    const code = str.charCodeAt(i);
    if (code < 0x20 || code === 0x7f) return true;
  }
  return false;
}

/**
 * Validate and extract the rewritten upstream path + sanitized query string.
 * Rejects missing/duplicate __vp parameters, traversal, reserved routes, and /api/proxy.
 * Allows percent-encoded forward slashes (%2F) because Vercel's rewrite engine encodes
 * captured path segments in query strings; the decoded path is strictly allowlisted below.
 */
export function resolveTargetPath(rawUrl) {
  if (typeof rawUrl !== "string" || !rawUrl.startsWith("/")) return null;
  let parsed;
  try {
    parsed = new URL(rawUrl, "http://localhost");
  } catch {
    return null;
  }

  // Reject encoded backslashes (%5C) in raw __vp BEFORE URLSearchParams decodes them.
  const qIdx = rawUrl.indexOf("?");
  if (qIdx >= 0) {
    const rawQuery = rawUrl.slice(qIdx + 1).split("#", 1)[0];
    for (const pair of rawQuery.split("&")) {
      if (pair.startsWith("__vp=")) {
        const rawVal = pair.slice(5);
        if (/%5c/i.test(rawVal)) return null;
      }
    }
  }

  let targetPath;
  if (parsed.pathname === "/api/proxy") {
    const vpValues = parsed.searchParams.getAll("__vp");
    if (vpValues.length !== 1) return null;
    targetPath = vpValues[0];
    parsed.searchParams.delete("__vp");
  } else {
    targetPath = parsed.pathname;
  }

  if (
    !targetPath ||
    !targetPath.startsWith("/") ||
    targetPath.startsWith("//") ||
    targetPath.includes("//") ||
    targetPath.includes("..") ||
    targetPath.includes("\\") ||
    hasControlChar(targetPath) ||
    targetPath === "/api/proxy" ||
    targetPath.startsWith("/api/proxy/")
  ) {
    return null;
  }

  const isHealth = HEALTH_PATHS.has(targetPath);
  const isApi = API_V1_PATH_RE.test(targetPath);
  const codeMatch = SHORT_CODE_RE.exec(targetPath);
  const isShortCode = Boolean(codeMatch && !RESERVED_PATHS.has(codeMatch[1].toLowerCase()));

  if (!isHealth && !isApi && !isShortCode) return null;

  const qs = parsed.searchParams.toString();
  return {
    path: targetPath,
    pathWithQuery: qs ? `${targetPath}?${qs}` : targetPath,
    isApi,
  };
}

/**
 * Build sanitized headers for the upstream Render backend request.
 */
export function buildUpstreamHeaders(rawHeaders, edgeProxySecret) {
  const out = new Headers();
  if (rawHeaders && typeof rawHeaders === "object") {
    for (const [key, value] of Object.entries(rawHeaders)) {
      const lower = key.toLowerCase();
      if (STRIPPED_REQUEST_HEADERS.has(lower) || value == null) continue;
      if (Array.isArray(value)) {
        for (const item of value) {
          if (item != null) out.append(lower, String(item));
        }
      } else {
        out.set(lower, String(value));
      }
    }
  }

  const clientIp = extractTrustedClientIp(rawHeaders);
  if (clientIp) {
    out.set("X-Vercel-Forwarded-For", clientIp);
  }
  if (edgeProxySecret && edgeProxySecret.length >= 16) {
    out.set("X-Edge-Proxy-Secret", edgeProxySecret);
  }
  out.set("X-Forwarded-Proto", "https");
  return out;
}

async function readRequestBody(req) {
  if (req.body !== undefined && req.body !== null) {
    if (Buffer.isBuffer(req.body)) {
      if (req.body.length > MAX_BODY_BYTES) return { tooLarge: true };
      return { body: req.body };
    }
    if (typeof req.body === "string") {
      const buf = Buffer.from(req.body, "utf-8");
      if (buf.length > MAX_BODY_BYTES) return { tooLarge: true };
      return { body: buf };
    }
    const buf = Buffer.from(JSON.stringify(req.body), "utf-8");
    if (buf.length > MAX_BODY_BYTES) return { tooLarge: true };
    return { body: buf };
  }

  const chunks = [];
  let total = 0;
  for await (const chunk of req) {
    const buf = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
    total += buf.length;
    if (total > MAX_BODY_BYTES) return { tooLarge: true };
    chunks.push(buf);
  }
  return { body: total > 0 ? Buffer.concat(chunks) : undefined };
}

function sendJson(res, statusCode, payload) {
  res.statusCode = statusCode;
  res.setHeader("Content-Type", "application/json; charset=utf-8");
  res.setHeader("Cache-Control", "no-store, no-cache, must-revalidate, private");
  res.end(JSON.stringify(payload));
}

function resolveBackendOrigin(rawOrigin) {
  const candidate = (rawOrigin || DEFAULT_BACKEND_ORIGIN).trim().replace(/\/+$/, "");
  try {
    const parsed = new URL(candidate);
    if (parsed.protocol !== "https:" || !parsed.host) return null;
    if (parsed.pathname !== "/" || parsed.search || parsed.hash) return null;
    return `https://${parsed.host}`;
  } catch {
    return null;
  }
}

export function createProxyHandler(options = {}) {
  const fetchImpl = options.fetchImpl ?? globalThis.fetch;

  return async function handler(req, res) {
    const edgeProxySecret = (options.edgeProxySecret ?? process.env.EDGE_PROXY_SECRET ?? "").trim();
    const requireSecret = options.requireSecret ?? (process.env.PROXY_REQUIRE_SECRET === "true");
    const backendOrigin = options.allowHttpForTests
      ? String(options.backendOrigin).replace(/\/+$/, "")
      : resolveBackendOrigin(options.backendOrigin ?? process.env.BACKEND_ORIGIN);

    if (!backendOrigin) {
      return sendJson(res, 500, { detail: "Backend proxy origin is invalid." });
    }
    if (requireSecret && edgeProxySecret.length < 16) {
      return sendJson(res, 503, { detail: "Edge proxy authentication is not configured." });
    }

    const target = resolveTargetPath(req.url);
    if (!target) {
      return sendJson(res, 404, { detail: "Not found." });
    }

    const method = String(req.method || "GET").toUpperCase();
    let body;
    if (method !== "GET" && method !== "HEAD" && method !== "OPTIONS") {
      const readResult = await readRequestBody(req);
      if (readResult.tooLarge) {
        return sendJson(res, 413, { detail: "Request payload exceeds maximum allowed size." });
      }
      body = readResult.body;
    }

    const upstreamUrl = `${backendOrigin}${target.pathWithQuery}`;
    const headers = buildUpstreamHeaders(req.headers, edgeProxySecret);

    let upstream;
    try {
      upstream = await fetchImpl(upstreamUrl, {
        method,
        headers,
        body,
        redirect: "manual",
        signal: AbortSignal.timeout(UPSTREAM_TIMEOUT_MS),
      });
    } catch (err) {
      const isTimeout = err && (err.name === "TimeoutError" || err.name === "AbortError");
      return sendJson(res, isTimeout ? 504 : 502, {
        detail: isTimeout ? "Upstream backend timed out." : "Upstream backend unavailable.",
      });
    }

    res.statusCode = upstream.status;

    for (const [key, value] of upstream.headers.entries()) {
      const lower = key.toLowerCase();
      if (lower === "set-cookie" || STRIPPED_RESPONSE_HEADERS.has(lower)) continue;
      res.setHeader(key, value);
    }

    if (typeof upstream.headers.getSetCookie === "function") {
      const cookies = upstream.headers.getSetCookie();
      if (cookies.length > 0) {
        res.setHeader("Set-Cookie", cookies);
      }
    } else {
      const singleCookie = upstream.headers.get("set-cookie");
      if (singleCookie) res.setHeader("Set-Cookie", singleCookie);
    }

    if (target.isApi) {
      res.setHeader("Cache-Control", "no-store, no-cache, must-revalidate, private");
      res.setHeader("Pragma", "no-cache");
      res.setHeader("Expires", "0");
    }

    if (method === "HEAD" || upstream.status === 204 || upstream.status === 304) {
      res.end();
      return;
    }

    const payload = Buffer.from(await upstream.arrayBuffer());
    res.end(payload);
  };
}

export default createProxyHandler();
