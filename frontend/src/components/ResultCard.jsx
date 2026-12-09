import React, { useEffect, useRef, useState } from "react";
import { Check, Clock, Copy, ExternalLink, QrCode, Share2 } from "lucide-react";
import { formatExpirationDateTime } from "../utils/validation";
import QRPreview from "./QRPreview";
import { Badge, Button, Dialog } from "./ui";

export default function ResultCard({ result, onStatusError, onNotify }) {
  const [copied, setCopied] = useState(false);
  const [shareMessage, setShareMessage] = useState(null);
  const [qrModalOpen, setQrModalOpen] = useState(false);
  const copyTimerRef = useRef(null);

  useEffect(() => {
    return () => {
      if (copyTimerRef.current) {
        clearTimeout(copyTimerRef.current);
      }
    };
  }, []);

  if (!result) return null;

  const canNativeShare = typeof navigator !== "undefined" && typeof navigator.share === "function";

  const handleCopy = async () => {
    try {
      if (!navigator.clipboard?.writeText) {
        throw new Error("Clipboard unavailable");
      }
      await navigator.clipboard.writeText(result.short_url);
      setCopied(true);
      onNotify?.(`Copied ${result.short_url} to clipboard.`);
      if (copyTimerRef.current) {
        clearTimeout(copyTimerRef.current);
      }
      copyTimerRef.current = setTimeout(() => setCopied(false), 2500);
    } catch {
      onStatusError?.("Could not copy to clipboard automatically. Please copy the link manually.");
    }
  };

  const handleShare = async () => {
    setShareMessage(null);
    if (!canNativeShare) {
      await handleCopy();
      setShareMessage("Native share is unavailable in this browser; copied link instead.");
      return;
    }
    try {
      await navigator.share({
        title: "Shortened URL",
        text: `Short link (${result.short_code})`,
        url: result.short_url,
      });
    } catch (err) {
      if (err?.name !== "AbortError") {
        setShareMessage("Could not open share sheet. Use Copy instead.");
      }
    }
  };

  return (
    <div className="result-card" aria-live="polite">
      <div className="result-card-top">
        <div>
          <div className="result-header">Your Short Link</div>
          <div className="result-url">{result.short_url}</div>
        </div>
        <Badge tone={result.expires_at ? "warning" : "active"}>
          {result.expires_at ? "Expiring" : "Permanent"}
        </Badge>
      </div>

      <div className="result-actions">
        <Button
          size="sm"
          copied={copied}
          className={`action-btn ${copied ? "copied" : ""}`}
          onClick={handleCopy}
        >
          {copied ? <Check size={15} aria-hidden="true" /> : <Copy size={15} aria-hidden="true" />}
          <span>{copied ? "Copied" : "Copy"}</span>
        </Button>

        <a
          href={result.short_url}
          target="_blank"
          rel="noopener noreferrer"
          className="ui-btn ui-btn-sm action-btn"
        >
          <ExternalLink size={15} aria-hidden="true" />
          <span>Visit</span>
        </a>

        <Button size="sm" className="action-btn" onClick={handleShare} aria-label="Share short link">
          <Share2 size={15} aria-hidden="true" />
          <span>Share</span>
        </Button>

        <Button size="sm" className="action-btn" onClick={() => setQrModalOpen(true)}>
          <QrCode size={15} aria-hidden="true" />
          <span>QR modal</span>
        </Button>
      </div>

      {shareMessage && (
        <div className="ui-hint" role="status">
          {shareMessage}
        </div>
      )}

      <div className="original-url">
        Destination: <span>{result.original_url}</span>
      </div>

      <div className="meta-info">
        <span>
          Code: <strong>{result.short_code}</strong>
        </span>
        {result.expires_at ? (
          <span>
            <Clock size={12} className="inline-icon" aria-hidden="true" />
            Expires: {formatExpirationDateTime(result.expires_at)}
          </span>
        ) : (
          <span>Never expires</span>
        )}
      </div>

      <QRPreview key={result.short_url} shortUrl={result.short_url} shortCode={result.short_code} />

      <Dialog
        open={qrModalOpen}
        title={`QR Code for /${result.short_code}`}
        description={`Generated locally in your browser for ${result.short_url}.`}
        onClose={() => setQrModalOpen(false)}
      >
        <QRPreview
          key={`modal-${result.short_url}`}
          shortUrl={result.short_url}
          shortCode={result.short_code}
          large
        />
      </Dialog>
    </div>
  );
}
