const FORMULA_PREFIX_RE = /^[=+\-@\t\r]/;

export function sanitizeCsvCell(value) {
  const str = value === null || value === undefined ? "" : String(value);
  const safe = FORMULA_PREFIX_RE.test(str) ? `'${str}` : str;
  const escaped = safe.replace(/"/g, '""');
  return `"${escaped}"`;
}

export function serializeHistoryToJson(entries) {
  return JSON.stringify(entries, null, 2);
}

export function serializeHistoryToCsv(entries) {
  const header = ["short_code", "short_url", "original_url", "created_at", "expires_at"]
    .map(sanitizeCsvCell)
    .join(",");
  const rows = entries.map((entry) =>
    [
      entry.short_code,
      entry.short_url,
      entry.original_url,
      entry.created_at,
      entry.expires_at ?? "",
    ]
      .map(sanitizeCsvCell)
      .join(",")
  );
  return [header, ...rows].join("\r\n");
}

export function triggerTextDownload(content, mimeType, filename) {
  const blob = new Blob([content], { type: mimeType });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  document.body.removeChild(anchor);
  URL.revokeObjectURL(url);
}
