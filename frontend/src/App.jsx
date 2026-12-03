import React, { useEffect, useRef, useState } from "react";
import { Link2, Copy, Check, ExternalLink, Clock } from "lucide-react";
import "./App.css";

// Default to same-origin relative requests (""), avoiding localhost:8000 fallback in production builds.
const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL ?? "").replace(/\/$/, "");

export default function App() {
  const [url, setUrl] = useState("");
  const [expiresInMinutes, setExpiresInMinutes] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const [result, setResult] = useState(null);
  const [copied, setCopied] = useState(false);
  const copyTimerRef = useRef(null);

  useEffect(() => {
    return () => {
      if (copyTimerRef.current) {
        clearTimeout(copyTimerRef.current);
      }
    };
  }, []);

  const handleSubmit = async (e) => {
    e.preventDefault();
    setError(null);
    setResult(null);
    setCopied(false);

    if (!url.trim()) {
      setError("Please provide a valid URL.");
      return;
    }

    setLoading(true);

    try {
      const payload = { url: url.trim() };
      if (expiresInMinutes) {
        payload.expires_in_minutes = parseInt(expiresInMinutes, 10);
      }

      const res = await fetch(`${API_BASE_URL}/api/v1/shorten`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });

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

      setResult(data);
      setUrl("");
    } catch (err) {
      if (err instanceof TypeError) {
        setError("Unable to reach the server. Please verify the service is running and try again.");
      } else {
        setError(err.message || "An unexpected error occurred.");
      }
    } finally {
      setLoading(false);
    }
  };

  const handleCopy = async () => {
    if (!result?.short_url) return;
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
      setError("Could not copy to clipboard automatically. Please copy the link manually.");
    }
  };

  const formatExpiry = (isoString) => {
    const dt = new Date(isoString);
    if (Number.isNaN(dt.getTime())) return "Unknown";
    return dt.toLocaleString([], {
      dateStyle: "medium",
      timeStyle: "short",
    });
  };

  return (
    <div className="container">
      <div className="header">
        <h1>URL Shortener</h1>
        <p>Fast, reliable links backed by Redis & PostgreSQL</p>
      </div>

      <form onSubmit={handleSubmit}>
        <div className="form-group">
          <label htmlFor="url">Destination URL</label>
          <input
            id="url"
            type="url"
            placeholder="https://example.com/very-long-url-path"
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            disabled={loading}
            required
          />
        </div>

        <div className="form-group">
          <label htmlFor="expiry">Expiration Period</label>
          <select
            id="expiry"
            value={expiresInMinutes}
            onChange={(e) => setExpiresInMinutes(e.target.value)}
            disabled={loading}
          >
            <option value="">Never</option>
            <option value="5">5 Minutes</option>
            <option value="60">1 Hour</option>
            <option value="1440">24 Hours</option>
            <option value="10080">7 Days</option>
          </select>
        </div>

        <button type="submit" className="submit-btn" disabled={loading}>
          <Link2 size={18} />
          {loading ? "Generating..." : "Shorten URL"}
        </button>
      </form>

      {error && <div className="error-banner" role="alert">{error}</div>}

      {result && (
        <div className="result-card">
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
                rel="noreferrer"
                className="action-btn"
              >
                <ExternalLink size={16} />
                Visit
              </a>
            </div>
          </div>
          <div className="original-url">
            Destination: <span>{result.original_url}</span>
          </div>
          <div className="meta-info">
            <span>Code: <strong>{result.short_code}</strong></span>
            {result.expires_at ? (
              <span>
                <Clock size={12} style={{ display: "inline", marginRight: "4px" }} />
                Expires: {formatExpiry(result.expires_at)}
              </span>
            ) : (
              <span>Never expires</span>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
