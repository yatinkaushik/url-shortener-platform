import { useCallback, useState } from "react";

export const HISTORY_STORAGE_KEY = "url_shortener_history_v1";
export const HISTORY_ENABLED_KEY = "url_shortener_history_enabled_v1";
export const MAX_HISTORY_ENTRIES = 100;

function isValidEntry(item) {
  return (
    item &&
    typeof item === "object" &&
    typeof item.short_code === "string" &&
    item.short_code.length > 0 &&
    typeof item.short_url === "string" &&
    item.short_url.length > 0 &&
    typeof item.original_url === "string" &&
    item.original_url.length > 0 &&
    typeof item.created_at === "string"
  );
}

function readHistoryEnabled() {
  try {
    const raw = window.localStorage.getItem(HISTORY_ENABLED_KEY);
    return raw !== "false";
  } catch {
    return true;
  }
}

function readStoredHistory() {
  try {
    const raw = window.localStorage.getItem(HISTORY_STORAGE_KEY);
    if (!raw) return { items: [], warning: null };
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) {
      return { items: [], warning: "Saved history was corrupted and has been reset." };
    }
    const valid = parsed.filter(isValidEntry);
    const seen = new Set();
    const deduped = [];
    for (const item of valid.sort((a, b) => new Date(b.created_at) - new Date(a.created_at))) {
      if (!seen.has(item.short_code)) {
        seen.add(item.short_code);
        deduped.push({
          short_code: item.short_code,
          short_url: item.short_url,
          original_url: item.original_url,
          created_at: item.created_at,
          expires_at: item.expires_at ?? null,
        });
      }
      if (deduped.length >= MAX_HISTORY_ENTRIES) break;
    }
    return { items: deduped, warning: null };
  } catch {
    return {
      items: [],
      warning: "Unable to read local browser history (storage unavailable or malformed).",
    };
  }
}

export function useLinkHistory() {
  const [initial] = useState(() => readStoredHistory());
  const [history, setHistory] = useState(initial.items);
  const [historyEnabled, setHistoryEnabledState] = useState(() => readHistoryEnabled());
  const [storageWarning, setStorageWarning] = useState(initial.warning);

  const persistHistory = useCallback((nextItems) => {
    try {
      window.localStorage.setItem(HISTORY_STORAGE_KEY, JSON.stringify(nextItems));
      setStorageWarning(null);
    } catch {
      setStorageWarning(
        "Could not persist link history to browser storage (storage disabled or quota exceeded)."
      );
    }
  }, []);

  const addEntry = useCallback(
    (entry) => {
      if (!historyEnabled || !isValidEntry(entry)) return;
      const sanitized = {
        short_code: entry.short_code,
        short_url: entry.short_url,
        original_url: entry.original_url,
        created_at: entry.created_at,
        expires_at: entry.expires_at ?? null,
      };
      setHistory((prev) => {
        const filtered = prev.filter((item) => item.short_code !== sanitized.short_code);
        const next = [sanitized, ...filtered].slice(0, MAX_HISTORY_ENTRIES);
        persistHistory(next);
        return next;
      });
    },
    [historyEnabled, persistHistory]
  );

  const removeEntry = useCallback(
    (shortCode) => {
      setHistory((prev) => {
        const next = prev.filter((item) => item.short_code !== shortCode);
        persistHistory(next);
        return next;
      });
    },
    [persistHistory]
  );

  const clearHistory = useCallback(() => {
    setHistory([]);
    try {
      window.localStorage.removeItem(HISTORY_STORAGE_KEY);
      setStorageWarning(null);
    } catch {
      setStorageWarning("Could not clear browser storage.");
    }
  }, []);

  const setHistoryEnabled = useCallback((enabled) => {
    setHistoryEnabledState(Boolean(enabled));
    try {
      window.localStorage.setItem(HISTORY_ENABLED_KEY, enabled ? "true" : "false");
    } catch {
      setStorageWarning("Could not save history preference in browser storage.");
    }
  }, []);

  return {
    history,
    historyEnabled,
    storageWarning,
    addEntry,
    removeEntry,
    clearHistory,
    setHistoryEnabled,
  };
}
