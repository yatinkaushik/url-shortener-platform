import React, { useState } from "react";
import { Link2 } from "lucide-react";
import {
  ALIAS_MAX_LENGTH,
  MAX_EXPIRATION_MINUTES,
  MAX_TITLE_LENGTH,
  validateCustomAliasInput,
  validateCustomExpirationInput,
  validateDestinationUrlInput,
  validateTitleInput,
} from "../utils/validation";

export default function ShortenForm({ loading, showTitle = false, onShorten }) {
  const [url, setUrl] = useState("");
  const [title, setTitle] = useState("");
  const [customAlias, setCustomAlias] = useState("");
  const [expiryPreset, setExpiryPreset] = useState("");
  const [customMinutes, setCustomMinutes] = useState("");
  const [validationError, setValidationError] = useState(null);

  const handleSubmit = async (e) => {
    e.preventDefault();
    setValidationError(null);

    const urlErr = validateDestinationUrlInput(url);
    if (urlErr) {
      setValidationError(urlErr);
      return;
    }

    if (showTitle) {
      const titleErr = validateTitleInput(title);
      if (titleErr) {
        setValidationError(titleErr);
        return;
      }
    }

    const aliasErr = validateCustomAliasInput(customAlias);
    if (aliasErr) {
      setValidationError(aliasErr);
      return;
    }

    let expiresInMinutes;
    if (expiryPreset === "custom") {
      const expErr = validateCustomExpirationInput(customMinutes);
      if (expErr) {
        setValidationError(expErr);
        return;
      }
      expiresInMinutes = Number.parseInt(customMinutes.trim(), 10);
    } else if (expiryPreset) {
      expiresInMinutes = Number.parseInt(expiryPreset, 10);
    }

    const ok = await onShorten({
      url: url.trim(),
      expiresInMinutes,
      customAlias: customAlias || undefined,
      title: showTitle && title.trim() ? title.trim() : undefined,
    });

    if (ok) {
      setUrl("");
      setTitle("");
      setCustomAlias("");
      setExpiryPreset("");
      setCustomMinutes("");
    }
  };

  const aliasInlineHint = customAlias ? validateCustomAliasInput(customAlias) : null;

  return (
    <form onSubmit={handleSubmit} noValidate>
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

      {showTitle && (
        <div className="form-group">
          <label htmlFor="link-title">
            Link Title <span className="label-optional">(optional)</span>
          </label>
          <input
            id="link-title"
            type="text"
            placeholder="e.g. Documentation Homepage"
            maxLength={MAX_TITLE_LENGTH}
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            disabled={loading}
          />
        </div>
      )}

      <div className="form-row">
        <div className="form-group">
          <label htmlFor="custom-alias">
            Custom Alias <span className="label-optional">(optional)</span>
          </label>
          <input
            id="custom-alias"
            type="text"
            placeholder="e.g. my-link-2026"
            maxLength={ALIAS_MAX_LENGTH}
            value={customAlias}
            onChange={(e) => setCustomAlias(e.target.value)}
            disabled={loading}
            aria-describedby="alias-help"
          />
          <div id="alias-help" className="field-hint">
            3–32 chars (A–Z, a–z, 0–9, &apos;-&apos;, &apos;_&apos;; case-sensitive).
          </div>
          {aliasInlineHint && (
            <div className="field-error" role="alert">
              {aliasInlineHint}
            </div>
          )}
        </div>

        <div className="form-group">
          <label htmlFor="expiry">Expiration Period</label>
          <select
            id="expiry"
            value={expiryPreset}
            onChange={(e) => setExpiryPreset(e.target.value)}
            disabled={loading}
          >
            <option value="">Never expires</option>
            <option value="60">1 hour</option>
            <option value="1440">24 hours</option>
            <option value="10080">7 days</option>
            <option value="43200">30 days</option>
            <option value="custom">Custom duration</option>
          </select>
        </div>
      </div>

      {expiryPreset === "custom" && (
        <div className="form-group">
          <label htmlFor="custom-expiry-minutes">Custom Expiration (minutes)</label>
          <input
            id="custom-expiry-minutes"
            type="number"
            min={1}
            max={MAX_EXPIRATION_MINUTES}
            step={1}
            placeholder={`1 to ${MAX_EXPIRATION_MINUTES}`}
            value={customMinutes}
            onChange={(e) => setCustomMinutes(e.target.value)}
            disabled={loading}
            aria-describedby="custom-expiry-help"
          />
          <div id="custom-expiry-help" className="field-hint">
            Maximum {MAX_EXPIRATION_MINUTES.toLocaleString()} minutes (1 year).
          </div>
        </div>
      )}

      <button type="submit" className="submit-btn" disabled={loading}>
        <Link2 size={18} />
        {loading ? "Generating..." : "Shorten URL"}
      </button>

      {validationError && (
        <div className="error-banner" role="alert">
          {validationError}
        </div>
      )}
    </form>
  );
}
