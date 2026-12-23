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
import { Alert, Button, Input, Select } from "./ui";

export default function ShortenForm({ loading, showTitle = false, onShorten }) {
  const [url, setUrl] = useState("");
  const [title, setTitle] = useState("");
  const [customAlias, setCustomAlias] = useState("");
  const [expiryPreset, setExpiryPreset] = useState("");
  const [customMinutes, setCustomMinutes] = useState("");
  const [validationError, setValidationError] = useState(null);

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (loading) return;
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
      <Input
        id="url"
        type="url"
        label="Destination URL"
        placeholder="https://example.com/very-long-url-path"
        value={url}
        onChange={(e) => setUrl(e.target.value)}
        disabled={loading}
        required
      />

      {showTitle && (
        <Input
          id="link-title"
          type="text"
          label="Link Title"
          optional
          placeholder="e.g. Documentation Homepage"
          maxLength={MAX_TITLE_LENGTH}
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          disabled={loading}
        />
      )}

      <div className="form-row">
        <div className="ui-field">
          <label htmlFor="custom-alias" className="ui-label">
            <span>Custom Alias</span>
            <span className="ui-label-optional">(optional)</span>
          </label>
          <input
            id="custom-alias"
            type="text"
            className={`ui-input mono ${aliasInlineHint ? "ui-input-error" : ""}`}
            placeholder="e.g. my-link-2026"
            maxLength={ALIAS_MAX_LENGTH}
            value={customAlias}
            onChange={(e) => setCustomAlias(e.target.value)}
            disabled={loading}
            aria-describedby="alias-help"
            aria-invalid={aliasInlineHint ? "true" : undefined}
          />
          <div id="alias-help" className={aliasInlineHint ? "ui-field-error field-error" : "ui-hint"}>
            {aliasInlineHint || "3–32 chars (A–Z, a–z, 0–9, '-', '_'; case-sensitive)."}
          </div>
        </div>

        <Select
          id="expiry"
          label="Expiration Period"
          value={expiryPreset}
          onChange={(e) => setExpiryPreset(e.target.value)}
          disabled={loading}
        >
          <option value="">Never expires</option>
          <option value="60">1 hour</option>
          <option value="1440">24 hours</option>
          <option value="10080">7 days</option>
          <option value="43200">30 days</option>
          <option value="custom">Custom duration...</option>
        </Select>
      </div>

      {expiryPreset === "custom" && (
        <Input
          id="custom-expiry-minutes"
          type="number"
          label="Custom Expiration (minutes)"
          min={1}
          max={MAX_EXPIRATION_MINUTES}
          step={1}
          placeholder={`1 to ${MAX_EXPIRATION_MINUTES} (1 year)`}
          hint="Maximum 525,600 minutes (365 days)."
          value={customMinutes}
          onChange={(e) => setCustomMinutes(e.target.value)}
          disabled={loading}
          required
        />
      )}

      <Button
        type="submit"
        variant="primary"
        size="lg"
        fullWidth
        className="submit-btn"
        disabled={loading}
      >
        <Link2 size={18} aria-hidden="true" />
        <span>{loading ? "Shortening..." : "Shorten URL"}</span>
      </Button>

      {validationError && (
        <Alert variant="error" className="mt-4">
          {validationError}
        </Alert>
      )}
    </form>
  );
}
