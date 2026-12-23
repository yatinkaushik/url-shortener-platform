import React, { useState } from "react";
import { ChevronDown, SlidersHorizontal } from "lucide-react";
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

export default function ShortenForm({
  loading,
  showTitle = false,
  defaultOptionsOpen = false,
  onShorten,
}) {
  const [url, setUrl] = useState("");
  const [title, setTitle] = useState("");
  const [customAlias, setCustomAlias] = useState("");
  const [expiryPreset, setExpiryPreset] = useState("");
  const [customMinutes, setCustomMinutes] = useState("");
  const [optionsOpen, setOptionsOpen] = useState(defaultOptionsOpen);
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
        setOptionsOpen(true);
        setValidationError(titleErr);
        return;
      }
    }

    const aliasErr = validateCustomAliasInput(customAlias);
    if (aliasErr) {
      setOptionsOpen(true);
      setValidationError(aliasErr);
      return;
    }

    let expiresInMinutes;
    if (expiryPreset === "custom") {
      const expErr = validateCustomExpirationInput(customMinutes);
      if (expErr) {
        setOptionsOpen(true);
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
  const hasConfiguredOptions = Boolean(customAlias || expiryPreset || title.trim());

  return (
    <form onSubmit={handleSubmit} noValidate>
      <div className="shorten-primary-row">
        <div className="ui-field">
          <label htmlFor="url" className="sr-only">
            Destination URL
          </label>
          <input
            id="url"
            type="url"
            className="ui-input shorten-url-input"
            placeholder="Paste a long URL (https://example.com/...)"
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            disabled={loading}
            required
          />
        </div>

        <Button
          type="submit"
          variant="primary"
          className="submit-btn shorten-submit-btn"
          disabled={loading}
        >
          <span>{loading ? "Shortening..." : "Shorten URL"}</span>
        </Button>
      </div>

      <div className="shorten-options-bar">
        <button
          type="button"
          className="shorten-options-toggle"
          aria-expanded={optionsOpen}
          aria-controls="link-options-panel"
          onClick={() => setOptionsOpen((open) => !open)}
        >
          <SlidersHorizontal size={13} aria-hidden="true" />
          <span>Link options</span>
          <ChevronDown
            size={13}
            className={`shorten-options-chevron ${optionsOpen ? "is-open" : ""}`}
            aria-hidden="true"
          />
        </button>

        {!optionsOpen && hasConfiguredOptions && (
          <span className="ui-hint">Custom settings applied</span>
        )}
      </div>

      {optionsOpen && (
        <div
          id="link-options-panel"
          className="shorten-options-panel shorten-panel-compact"
        >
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
                placeholder="e.g. my-link"
                maxLength={ALIAS_MAX_LENGTH}
                value={customAlias}
                onChange={(e) => setCustomAlias(e.target.value)}
                disabled={loading}
                aria-describedby="alias-help"
                aria-invalid={aliasInlineHint ? "true" : undefined}
              />
              <div
                id="alias-help"
                className={aliasInlineHint ? "ui-field-error field-error" : "ui-hint"}
              >
                {aliasInlineHint || "3–32 characters: letters, numbers, hyphens, underscores."}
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
            <div className="mt-3">
              <Input
                id="custom-expiry-minutes"
                type="number"
                label="Custom Expiration (minutes)"
                min={1}
                max={MAX_EXPIRATION_MINUTES}
                step={1}
                placeholder={`1 to ${MAX_EXPIRATION_MINUTES}`}
                hint="Maximum 525,600 minutes (1 year)."
                value={customMinutes}
                onChange={(e) => setCustomMinutes(e.target.value)}
                disabled={loading}
                required
              />
            </div>
          )}
        </div>
      )}

      {validationError && (
        <Alert variant="error" className="mt-3">
          {validationError}
        </Alert>
      )}
    </form>
  );
}
