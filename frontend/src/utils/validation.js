export const ALIAS_MIN_LENGTH = 3;
export const ALIAS_MAX_LENGTH = 32;
export const MAX_DESTINATION_URL_LENGTH = 2048;
export const MAX_EXPIRATION_MINUTES = 525600; // 1 year
export const MAX_TITLE_LENGTH = 120;
export const MIN_PASSWORD_LENGTH = 12;
export const MAX_PASSWORD_LENGTH = 128;

const ALIAS_REGEX = /^[0-9a-zA-Z][0-9a-zA-Z_-]{1,30}[0-9a-zA-Z]$/;
const EMAIL_REGEX = /^[a-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[a-z0-9-]+(?:\.[a-z0-9-]+)+$/;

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
  "analytics",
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

export function formatUtcBucketLabel(isoString, granularity = "day") {
  if (!isoString) return "";
  const dt = new Date(isoString);
  if (Number.isNaN(dt.getTime())) return "";
  if (granularity === "hour") {
    const datePart = dt.toLocaleDateString("en-US", {
      timeZone: "UTC",
      month: "short",
      day: "numeric",
    });
    const hh = String(dt.getUTCHours()).padStart(2, "0");
    return `${datePart}, ${hh}:00 UTC`;
  }
  return dt.toLocaleDateString("en-US", {
    timeZone: "UTC",
    month: "short",
    day: "numeric",
    year: "numeric",
  });
}

export function formatClicksCount(n) {
  return `${n} ${n === 1 ? "click" : "clicks"}`;
}

export function isLinkExpired(expiresAt, nowMs = Date.now()) {
  if (!expiresAt) return false;
  const ts = new Date(expiresAt).getTime();
  if (Number.isNaN(ts)) return false;
  return ts <= nowMs;
}

export function validateEmailInput(rawEmail) {
  const normalized = (rawEmail || "").trim().toLowerCase();
  if (!normalized || normalized.length < 3 || normalized.length > 254) {
    return "Please enter a valid email address.";
  }
  if (normalized.includes("..") || !EMAIL_REGEX.test(normalized)) {
    return "Please enter a valid email address.";
  }
  const [localPart, domain] = normalized.split("@");
  if (!localPart || !domain || localPart.startsWith(".") || localPart.endswith?.(".")) {
    return "Please enter a valid email address.";
  }
  if (localPart.endsWith(".")) {
    return "Please enter a valid email address.";
  }
  const labels = domain.split(".");
  if (
    labels.length < 2 ||
    labels[labels.length - 1].length < 2 ||
    labels.some((lbl) => !lbl || lbl.startsWith("-") || lbl.endsWith("-") || lbl.length > 63)
  ) {
    return "Please enter a valid email address.";
  }
  return null;
}

export function validatePasswordInput(password, { minLength = MIN_PASSWORD_LENGTH } = {}) {
  if (typeof password !== "string" || password.length < minLength) {
    return `Password must be at least ${minLength} characters long.`;
  }
  if (password.length > MAX_PASSWORD_LENGTH) {
    return `Password must not exceed ${MAX_PASSWORD_LENGTH} characters.`;
  }
  return null;
}

export function validateTitleInput(rawTitle) {
  const trimmed = (rawTitle || "").trim();
  if (!trimmed) return null;
  if (trimmed.length > MAX_TITLE_LENGTH) {
    return `Title must not exceed ${MAX_TITLE_LENGTH} characters.`;
  }
  return null;
}
