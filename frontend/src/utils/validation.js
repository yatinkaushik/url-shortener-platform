export const ALIAS_MIN_LENGTH = 3;
export const ALIAS_MAX_LENGTH = 32;
export const MAX_DESTINATION_URL_LENGTH = 2048;
export const MAX_EXPIRATION_MINUTES = 525600; // 1 year

const ALIAS_REGEX = /^[0-9a-zA-Z][0-9a-zA-Z_-]{1,30}[0-9a-zA-Z]$/;

export const RESERVED_ALIASES = new Set([
  "api",
  "v1",
  "shorten",
  "health",
  "ready",
  "live",
  "docs",
  "redoc",
  "openapi",
  "assets",
  "static",
  "admin",
  "login",
  "logout",
  "register",
  "auth",
  "account",
  "profile",
  "users",
  "dashboard",
  "settings",
  "metrics",
  "status",
  "favicon",
  "robots",
  "sitemap",
  "manifest",
  "well-known",
  "urls",
  "links",
  "qr",
  "history",
  "export",
]);

export function validateDestinationUrlInput(rawUrl) {
  const trimmed = rawUrl.trim();
  if (!trimmed) {
    return "Please provide a valid HTTP or HTTPS URL.";
  }
  if (trimmed.length > MAX_DESTINATION_URL_LENGTH) {
    return `Destination URL cannot exceed ${MAX_DESTINATION_URL_LENGTH} characters.`;
  }
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
      return "Only HTTP and HTTPS URLs are supported.";
    }
    if (parsed.username || parsed.password) {
      return "URLs containing embedded credentials are not allowed.";
    }
  } catch {
    return "Please enter a valid URL (for example, https://example.com).";
  }
  return null;
}

export function validateCustomAliasInput(rawAlias) {
  if (!rawAlias) {
    return null; // Optional field
  }
  if (/[\s/.%]/.test(rawAlias)) {
    return "Alias cannot contain spaces, slashes, dots, or percent signs.";
  }
  if (rawAlias.length < ALIAS_MIN_LENGTH || rawAlias.length > ALIAS_MAX_LENGTH) {
    return `Alias must be ${ALIAS_MIN_LENGTH}–${ALIAS_MAX_LENGTH} characters.`;
  }
  if (!ALIAS_REGEX.test(rawAlias)) {
    return "Use letters, numbers, '-' or '_', starting and ending with a letter or number.";
  }
  if (RESERVED_ALIASES.has(rawAlias.toLowerCase())) {
    return "This alias is reserved by the application. Please choose another.";
  }
  return null;
}

export function validateCustomExpirationInput(rawMinutes) {
  if (rawMinutes === "" || rawMinutes === null || rawMinutes === undefined) {
    return "Please enter an expiration duration in minutes.";
  }
  if (!/^\d+$/.test(String(rawMinutes).trim())) {
    return "Expiration minutes must be a whole positive number.";
  }
  const value = Number.parseInt(String(rawMinutes).trim(), 10);
  if (value < 1 || value > MAX_EXPIRATION_MINUTES) {
    return `Expiration must be between 1 and ${MAX_EXPIRATION_MINUTES} minutes (1 year).`;
  }
  return null;
}

export function formatExpirationDateTime(isoString) {
  if (!isoString) return "Never expires";
  const dt = new Date(isoString);
  if (Number.isNaN(dt.getTime())) return "Unknown";
  return dt.toLocaleString([], {
    dateStyle: "medium",
    timeStyle: "short",
  });
}

export function isLinkExpired(expiresAt, nowMs = Date.now()) {
  if (!expiresAt) return false;
  const ts = new Date(expiresAt).getTime();
  if (Number.isNaN(ts)) return false;
  return ts <= nowMs;
}
