// Default to same-origin relative requests (""), avoiding localhost fallback in production builds.
const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL ?? "").replace(/\/$/, "");

export class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

async function apiRequest(path, { method = "GET", body, csrfToken, signal } = {}) {
  const headers = {};
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
  }
  if (csrfToken && method !== "GET" && method !== "HEAD") {
    headers["X-CSRF-Token"] = csrfToken;
  }

  let res;
  try {
    res = await fetch(`${API_BASE_URL}${path}`, {
      method,
      credentials: "same-origin",
      headers: Object.keys(headers).length ? headers : undefined,
      body: body !== undefined ? JSON.stringify(body) : undefined,
      signal,
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      throw err;
    }
    if (err instanceof TypeError) {
      throw new ApiError(
        "Unable to reach the server. Please verify the service is running and try again.",
        0
      );
    }
    throw err;
  }

  const rawText = await res.text();
  let data = null;
  if (rawText) {
    try {
      data = JSON.parse(rawText);
    } catch {
      data = null;
    }
  }

  if (!res.ok) {
    if (res.status === 409) {
      throw new ApiError(
        typeof data?.detail === "string"
          ? data.detail
          : "A conflict occurred with an existing resource.",
        409
      );
    }
    if (res.status === 413) {
      throw new ApiError("Request payload is too large.", 413);
    }
    if (res.status === 429) {
      throw new ApiError(
        "Too many requests. Please wait before trying again.",
        429
      );
    }
    if (res.status >= 500) {
      const serverDetail = typeof data?.detail === "string" ? data.detail : null;
      throw new ApiError(
        serverDetail || `Server or gateway error (${res.status}). Please try again shortly.`,
        res.status
      );
    }
    const detailMsg =
      typeof data?.detail === "string"
        ? data.detail
        : data?.detail?.[0]?.msg || `Request failed (${res.status}).`;
    throw new ApiError(detailMsg, res.status);
  }

  return data;
}

export async function createShortUrl({ url, expiresInMinutes, customAlias, title, csrfToken }) {
  const payload = { url };
  if (expiresInMinutes !== undefined && expiresInMinutes !== null) {
    payload.expires_in_minutes = expiresInMinutes;
  }
  if (customAlias) {
    payload.custom_alias = customAlias;
  }
  if (title) {
    payload.title = title;
  }

  const data = await apiRequest("/api/v1/shorten", {
    method: "POST",
    body: payload,
    csrfToken,
  });
  if (!data || !data.short_url) {
    throw new ApiError("Received an unexpected response from the server.", 500);
  }
  return data;
}

export async function fetchAuthStatus() {
  return apiRequest("/api/v1/auth/me", { method: "GET" });
}

export async function fetchCsrfToken() {
  return apiRequest("/api/v1/auth/csrf", { method: "GET" });
}

export async function registerAccount({ email, password, inviteCode, csrfToken }) {
  const payload = { email, password };
  if (inviteCode) {
    payload.invite_code = inviteCode;
  }
  return apiRequest("/api/v1/auth/register", {
    method: "POST",
    body: payload,
    csrfToken,
  });
}

export async function loginAccount({ email, password, csrfToken }) {
  return apiRequest("/api/v1/auth/login", {
    method: "POST",
    body: { email, password },
    csrfToken,
  });
}

export async function logoutAccount({ csrfToken }) {
  return apiRequest("/api/v1/auth/logout", {
    method: "POST",
    csrfToken,
  });
}

export async function changeAccountPassword({ currentPassword, newPassword, csrfToken }) {
  return apiRequest("/api/v1/auth/change-password", {
    method: "POST",
    body: { current_password: currentPassword, new_password: newPassword },
    csrfToken,
  });
}

export async function fetchSessions() {
  return apiRequest("/api/v1/auth/sessions", { method: "GET" });
}

export async function revokeUserSession(sessionId, { csrfToken }) {
  return apiRequest(`/api/v1/auth/sessions/${encodeURIComponent(sessionId)}`, {
    method: "DELETE",
    csrfToken,
  });
}

export async function fetchOwnedLinks({
  page = 1,
  pageSize = 10,
  search = "",
  status = "all",
  sortBy = "created_at",
  sortOrder = "desc",
  signal,
} = {}) {
  const params = new URLSearchParams({
    page: String(page),
    page_size: String(pageSize),
    status,
    sort_by: sortBy,
    sort_order: sortOrder,
  });
  if (search.trim()) {
    params.set("search", search.trim());
  }
  return apiRequest(`/api/v1/links?${params.toString()}`, { method: "GET", signal });
}

export async function updateOwnedLink(shortCode, patch, { csrfToken }) {
  return apiRequest(`/api/v1/links/${encodeURIComponent(shortCode)}`, {
    method: "PATCH",
    body: patch,
    csrfToken,
  });
}

export async function deleteOwnedLink(shortCode, { csrfToken }) {
  return apiRequest(`/api/v1/links/${encodeURIComponent(shortCode)}`, {
    method: "DELETE",
    csrfToken,
  });
}

function buildAnalyticsParams({ startDate, endDate, granularity, includeBots } = {}) {
  const params = new URLSearchParams();
  if (startDate) params.set("start_date", startDate);
  if (endDate) params.set("end_date", endDate);
  if (granularity) params.set("granularity", granularity);
  if (includeBots !== undefined) params.set("include_bots", String(Boolean(includeBots)));
  return params;
}

export async function fetchAnalyticsOverview(options = {}) {
  const { signal, ...rest } = options;
  const params = buildAnalyticsParams(rest);
  return apiRequest(`/api/v1/analytics/overview?${params.toString()}`, { method: "GET", signal });
}

export async function fetchLinkAnalytics(shortCode, options = {}) {
  const { signal, ...rest } = options;
  const params = buildAnalyticsParams(rest);
  return apiRequest(
    `/api/v1/analytics/links/${encodeURIComponent(shortCode)}?${params.toString()}`,
    { method: "GET", signal }
  );
}

export async function downloadAnalyticsExport({
  format = "csv",
  shortCode,
  startDate,
  endDate,
  includeBots = true,
} = {}) {
  const params = buildAnalyticsParams({ startDate, endDate, includeBots });
  params.set("format", format);
  if (shortCode) {
    params.set("short_code", shortCode);
  }
  let res;
  try {
    res = await fetch(`${API_BASE_URL}/api/v1/analytics/export?${params.toString()}`, {
      method: "GET",
      credentials: "same-origin",
    });
  } catch (err) {
    if (err instanceof TypeError) {
      throw new ApiError(
        "Unable to reach the server. Please verify the service is running and try again.",
        0
      );
    }
    throw err;
  }
  if (!res.ok) {
    let detail = `Export failed (${res.status}).`;
    try {
      const json = await res.json();
      if (typeof json?.detail === "string") detail = json.detail;
    } catch {
      // ignore non-JSON body
    }
    throw new ApiError(detail, res.status);
  }
  const text = await res.text();
  return {
    text,
    contentType: res.headers.get("Content-Type") || (format === "json" ? "application/json" : "text/csv"),
    filename: shortCode ? `analytics-${shortCode}.${format}` : `analytics-overview.${format}`,
  };
}
