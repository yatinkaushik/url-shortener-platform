// Default to same-origin relative requests (""), avoiding localhost fallback in production builds.
const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL ?? "").replace(/\/$/, "");

export async function createShortUrl({ url, expiresInMinutes, customAlias }) {
  const payload = { url };
  if (expiresInMinutes !== undefined && expiresInMinutes !== null) {
    payload.expires_in_minutes = expiresInMinutes;
  }
  if (customAlias) {
    payload.custom_alias = customAlias;
  }

  let res;
  try {
    res = await fetch(`${API_BASE_URL}/api/v1/shorten`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  } catch (err) {
    if (err instanceof TypeError) {
      throw new Error(
        "Unable to reach the server. Please verify the service is running and try again."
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
      throw new Error(
        typeof data?.detail === "string"
          ? data.detail
          : "This custom alias is already in use. Please choose another."
      );
    }
    if (res.status === 413) {
      throw new Error("Request payload is too large.");
    }
    if (res.status === 429) {
      throw new Error("Rate limit exceeded. Please wait a minute before creating more links.");
    }
    if (res.status >= 500) {
      const serverDetail = typeof data?.detail === "string" ? data.detail : null;
      throw new Error(
        serverDetail || `Server or gateway error (${res.status}). Please try again shortly.`
      );
    }
    const errorDetail =
      typeof data?.detail === "string"
        ? data.detail
        : data?.detail?.[0]?.msg || `Failed to shorten URL (${res.status}).`;
    throw new Error(errorDetail);
  }

  if (!data || !data.short_url) {
    throw new Error("Received an unexpected response from the server.");
  }

  return data;
}
