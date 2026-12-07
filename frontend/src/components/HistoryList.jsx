import React, { useEffect, useRef, useState } from "react";
import { Check, Copy, Download, ExternalLink, History, Trash2 } from "lucide-react";
import {
  serializeHistoryToCsv,
  serializeHistoryToJson,
  triggerTextDownload,
} from "../utils/exportHistory";
import { formatExpirationDateTime, isLinkExpired } from "../utils/validation";

export default function HistoryList({
  history,
  historyEnabled,
  storageWarning,
  onToggleHistory,
  onRemoveEntry,
  onClearHistory,
  onStatusError,
}) {
  const [confirmClear, setConfirmClear] = useState(false);
  const [copiedCode, setCopiedCode] = useState(null);
  const copyTimerRef = useRef(null);

  useEffect(() => {
    return () => {
      if (copyTimerRef.current) {
        clearTimeout(copyTimerRef.current);
      }
    };
  }, []);

  const handleCopy = async (entry) => {
    try {
      if (!navigator.clipboard?.writeText) {
        throw new Error("Clipboard unavailable");
      }
      await navigator.clipboard.writeText(entry.short_url);
      setCopiedCode(entry.short_code);
      if (copyTimerRef.current) {
        clearTimeout(copyTimerRef.current);
      }
      copyTimerRef.current = setTimeout(() => setCopiedCode(null), 2000);
    } catch {
      onStatusError?.("Could not copy to clipboard automatically. Please copy the link manually.");
    }
  };

  const handleExportJson = () => {
    if (!history.length) return;
    triggerTextDownload(
      serializeHistoryToJson(history),
      "application/json;charset=utf-8",
      "short-links-history.json"
    );
  };

  const handleExportCsv = () => {
    if (!history.length) return;
    triggerTextDownload(
      serializeHistoryToCsv(history),
      "text/csv;charset=utf-8",
      "short-links-history.csv"
    );
  };

  return (
    <section className="history-section" aria-label="Recent link history">
      <div className="history-header-row">
        <div className="history-title">
          <History size={16} className="inline-icon" />
          <h2>Recent Links ({history.length})</h2>
        </div>

        <label className="toggle-label" htmlFor="history-enabled-toggle">
          <input
            id="history-enabled-toggle"
            type="checkbox"
            checked={historyEnabled}
            onChange={(e) => onToggleHistory(e.target.checked)}
          />
          <span>Save link history locally</span>
        </label>
      </div>

      <p className="privacy-notice">
        Links created here are saved only in this browser&apos;s localStorage (not encrypted and
        visible to others using this browser profile). Removing local history does not delete the
        shortened link from the server.
      </p>

      {!historyEnabled && (
        <div className="history-disabled-banner" role="status">
          <span>Local history recording is paused.</span>
          {history.length > 0 && (
            <button
              type="button"
              className="action-btn danger-btn"
              onClick={() => {
                onClearHistory();
                setConfirmClear(false);
              }}
            >
              <Trash2 size={14} />
              Delete saved entries
            </button>
          )}
        </div>
      )}

      {storageWarning && (
        <div className="error-banner" role="status">
          {storageWarning}
        </div>
      )}

      {history.length > 0 && (
        <>
          <div className="history-toolbar">
            <div className="export-actions">
              <button type="button" className="action-btn" onClick={handleExportJson}>
                <Download size={14} />
                Export JSON
              </button>
              <button type="button" className="action-btn" onClick={handleExportCsv}>
                <Download size={14} />
                Export CSV
              </button>
            </div>

            {!confirmClear ? (
              <button
                type="button"
                className="action-btn danger-btn"
                onClick={() => setConfirmClear(true)}
              >
                <Trash2 size={14} />
                Clear all
              </button>
            ) : (
              <div className="confirm-clear-group" role="group" aria-label="Confirm clearing history">
                <span className="confirm-text">Clear all local history?</span>
                <button
                  type="button"
                  className="action-btn danger-btn"
                  onClick={() => {
                    onClearHistory();
                    setConfirmClear(false);
                  }}
                >
                  Confirm clear
                </button>
                <button
                  type="button"
                  className="action-btn"
                  onClick={() => setConfirmClear(false)}
                >
                  Cancel
                </button>
              </div>
            )}
          </div>
          <p className="field-hint">
            Warning: exported files may contain private destination URLs.
          </p>

          <ul className="history-list">
            {history.map((entry) => {
              const expired = isLinkExpired(entry.expires_at);
              const isCopied = copiedCode === entry.short_code;
              return (
                <li key={entry.short_code} className="history-item">
                  <div className="history-item-main">
                    <div className="history-item-top">
                      <span className="history-short-url">{entry.short_url}</span>
                      {expired ? (
                        <span className="badge badge-expired">Expired</span>
                      ) : entry.expires_at ? (
                        <span className="badge badge-expiring">
                          Expires {formatExpirationDateTime(entry.expires_at)}
                        </span>
                      ) : (
                        <span className="badge badge-permanent">Permanent</span>
                      )}
                    </div>
                    <div className="history-dest">{entry.original_url}</div>
                  </div>
                  <div className="history-item-actions">
                    <button
                      type="button"
                      className={`action-btn ${isCopied ? "copied" : ""}`}
                      onClick={() => handleCopy(entry)}
                      aria-label={`Copy ${entry.short_code}`}
                    >
                      {isCopied ? <Check size={14} /> : <Copy size={14} />}
                      {isCopied ? "Copied" : "Copy"}
                    </button>
                    <a
                      href={entry.short_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="action-btn"
                      aria-label={`Open ${entry.short_code}`}
                    >
                      <ExternalLink size={14} />
                      Open
                    </a>
                    <button
                      type="button"
                      className="action-btn danger-btn"
                      onClick={() => onRemoveEntry(entry.short_code)}
                      aria-label={`Remove ${entry.short_code} from local history`}
                    >
                      <Trash2 size={14} />
                      Remove
                    </button>
                  </div>
                </li>
              );
            })}
          </ul>
        </>
      )}

      {history.length === 0 && historyEnabled && (
        <p className="history-empty">No recent links saved in this browser yet.</p>
      )}
    </section>
  );
}
