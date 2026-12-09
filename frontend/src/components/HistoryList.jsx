import React, { useEffect, useMemo, useRef, useState } from "react";
import { Check, Copy, Download, ExternalLink, History, QrCode, Trash2 } from "lucide-react";
import {
  serializeHistoryToCsv,
  serializeHistoryToJson,
  triggerTextDownload,
} from "../utils/exportHistory";
import { formatExpirationDateTime, isLinkExpired } from "../utils/validation";
import QRPreview from "./QRPreview";
import {
  Alert,
  Badge,
  Button,
  ConfirmationDialog,
  Dialog,
  EmptyState,
  SearchInput,
  Switch,
} from "./ui";

export default function HistoryList({
  history,
  historyEnabled,
  storageWarning,
  onToggleHistory,
  onRemoveEntry,
  onClearHistory,
  onStatusError,
  onNotify,
}) {
  const [confirmClearOpen, setConfirmClearOpen] = useState(false);
  const [qrEntry, setQrEntry] = useState(null);
  const [searchTerm, setSearchTerm] = useState("");
  const [copiedCode, setCopiedCode] = useState(null);
  const copyTimerRef = useRef(null);

  useEffect(() => {
    return () => {
      if (copyTimerRef.current) {
        clearTimeout(copyTimerRef.current);
      }
    };
  }, []);

  const filteredHistory = useMemo(() => {
    const q = searchTerm.trim().toLowerCase();
    if (!q) return history;
    return history.filter(
      (item) =>
        item.short_code.toLowerCase().includes(q) ||
        item.short_url.toLowerCase().includes(q) ||
        item.original_url.toLowerCase().includes(q)
    );
  }, [history, searchTerm]);

  const handleCopy = async (entry) => {
    try {
      if (!navigator.clipboard?.writeText) {
        throw new Error("Clipboard unavailable");
      }
      await navigator.clipboard.writeText(entry.short_url);
      setCopiedCode(entry.short_code);
      onNotify?.(`Copied ${entry.short_url} to clipboard.`);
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
          <History size={17} className="inline-icon" aria-hidden="true" />
          <h2>Recent Links ({history.length})</h2>
        </div>

        <Switch
          id="history-enabled-toggle"
          label="Save link history locally"
          checked={historyEnabled}
          onChange={onToggleHistory}
        />
      </div>

      <p className="privacy-notice">
        Links created here are saved only in this browser&apos;s localStorage (not encrypted and
        visible to others using this browser profile). Removing local history does not delete the
        shortened link from the server.
      </p>

      {!historyEnabled && (
        <Alert variant="warning">
          <div className="history-disabled-row">
            <span>Local history recording is paused.</span>
            {history.length > 0 && (
              <Button
                size="sm"
                variant="danger"
                onClick={() => {
                  onClearHistory();
                  setConfirmClearOpen(false);
                }}
              >
                <Trash2 size={14} aria-hidden="true" />
                Delete saved entries
              </Button>
            )}
          </div>
        </Alert>
      )}

      {storageWarning && <Alert variant="error">{storageWarning}</Alert>}

      {history.length > 0 && (
        <>
          <div className="history-toolbar">
            <div className="history-toolbar-left">
              <SearchInput
                id="history-search"
                label="Filter local history"
                placeholder="Filter local links..."
                value={searchTerm}
                onChange={(e) => setSearchTerm(e.target.value)}
              />
            </div>

            <div className="export-actions">
              <Button size="sm" onClick={handleExportJson}>
                <Download size={14} aria-hidden="true" />
                Export JSON
              </Button>
              <Button size="sm" onClick={handleExportCsv}>
                <Download size={14} aria-hidden="true" />
                Export CSV
              </Button>
              <Button size="sm" variant="danger" onClick={() => setConfirmClearOpen(true)}>
                <Trash2 size={14} aria-hidden="true" />
                Clear all
              </Button>
            </div>
          </div>

          <p className="ui-hint">
            Notice: exported files may contain destination URLs with sensitive query parameters.
          </p>

          {filteredHistory.length === 0 ? (
            <EmptyState
              icon={History}
              title="No matching local links"
              description="Try adjusting your filter query."
            />
          ) : (
            <ul className="history-list">
              {filteredHistory.map((entry) => {
                const expired = isLinkExpired(entry.expires_at);
                const isCopied = copiedCode === entry.short_code;
                return (
                  <li key={entry.short_code} className="history-item">
                    <div className="history-item-top">
                      <a
                        href={entry.short_url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="history-short-url"
                      >
                        {entry.short_url}
                      </a>
                      <div className="history-item-actions">
                        <Button
                          size="sm"
                          copied={isCopied}
                          className={`action-btn ${isCopied ? "copied" : ""}`}
                          onClick={() => handleCopy(entry)}
                          aria-label={`Copy ${entry.short_code}`}
                        >
                          {isCopied ? (
                            <Check size={13} aria-hidden="true" />
                          ) : (
                            <Copy size={13} aria-hidden="true" />
                          )}
                          <span>{isCopied ? "Copied" : "Copy"}</span>
                        </Button>
                        <a
                          href={entry.short_url}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="ui-btn ui-btn-sm action-btn"
                          aria-label={`Open ${entry.short_code}`}
                        >
                          <ExternalLink size={13} aria-hidden="true" />
                          <span>Open</span>
                        </a>
                        <Button
                          size="sm"
                          onClick={() => setQrEntry(entry)}
                          aria-label={`QR for ${entry.short_code}`}
                        >
                          <QrCode size={13} aria-hidden="true" />
                          <span>QR</span>
                        </Button>
                        <Button
                          size="sm"
                          variant="danger"
                          onClick={() => onRemoveEntry(entry.short_code)}
                          aria-label={`Remove ${entry.short_code} from local history`}
                        >
                          <Trash2 size={13} aria-hidden="true" />
                          <span>Remove</span>
                        </Button>
                      </div>
                    </div>

                    <div className="history-dest">{entry.original_url}</div>

                    <div className="history-meta">
                      <span>
                        Created: {formatExpirationDateTime(entry.created_at)}
                        {entry.expires_at
                          ? ` · Expires: ${formatExpirationDateTime(entry.expires_at)}`
                          : ""}
                      </span>
                      {entry.expires_at ? (
                        <Badge tone={expired ? "danger" : "warning"}>
                          {expired ? "Expired" : "Expiring"}
                        </Badge>
                      ) : (
                        <Badge tone="active">Permanent</Badge>
                      )}
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </>
      )}

      {history.length === 0 && (
        <EmptyState
          icon={History}
          title="No recent links saved in this browser"
          description={
            historyEnabled
              ? "Shortened guest links appear here automatically and stay strictly local to this browser profile."
              : "Local history capture is disabled."
          }
        />
      )}

      <ConfirmationDialog
        open={confirmClearOpen}
        title="Clear all local history?"
        description="This deletes only the history saved in this browser's localStorage. Existing shortened links remain active on the server."
        confirmLabel="Confirm clear"
        destructive
        onConfirm={() => {
          onClearHistory();
          setConfirmClearOpen(false);
        }}
        onClose={() => setConfirmClearOpen(false)}
      />

      <Dialog
        open={Boolean(qrEntry)}
        title={qrEntry ? `QR Code for /${qrEntry.short_code}` : "QR Code"}
        description={qrEntry ? `Generated locally for ${qrEntry.short_url}.` : ""}
        onClose={() => setQrEntry(null)}
      >
        {qrEntry && (
          <QRPreview
            key={`history-qr-${qrEntry.short_code}`}
            shortUrl={qrEntry.short_url}
            shortCode={qrEntry.short_code}
            large
          />
        )}
      </Dialog>
    </section>
  );
}
