import React, { useEffect, useRef, useState } from "react";
import { Check, Clock, Copy, ExternalLink, Share2 } from "lucide-react";
import { formatExpirationDateTime } from "../utils/validation";
import QRPreview from "./QRPreview";

export default function ResultCard({ result, onStatusError }) {
  const [copied, setCopied] = useState(false);
  const [shareMessage, setShareMessage] = useState(null);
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
      <div className="result-header">Your Short Link</div>
      <div className="result-row">
        <span className="result-url">{result.short_url}</span>
        <div className="result-actions">
          <button
            type="button"
            className={`action-btn ${copied ? "copied" : ""}`}
            onClick={handleCopy}
          >
            {copied ? <Check size={16} /> : <Copy size={16} />}
            {copied ? "Copied" : "Copy"}
          </button>
          <a
            href={result.short_url}
            target="_blank"
            rel="noopener noreferrer"
            className="action-btn"
          >
            <ExternalLink size={16} />
            Visit
          </a>
          <button
            type="button"
            className="action-btn"
            onClick={handleShare}
            aria-label="Share short link"
          >
            <Share2 size={16} />
            Share
          </button>
        </div>
      </div>

      {shareMessage && (
        <div className="field-hint" role="status">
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
            <Clock size={12} className="inline-icon" />
            Expires: {formatExpirationDateTime(result.expires_at)}
          </span>
        ) : (
          <span>Never expires</span>
        )}
      </div>

      <QRPreview key={result.short_url} shortUrl={result.short_url} shortCode={result.short_code} />
    </div>
  );
}
