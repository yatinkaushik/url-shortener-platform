import React, { useState } from "react";
import { Eye, EyeOff, Search } from "lucide-react";

export function Input({
  id,
  label,
  optional = false,
  hint,
  error,
  className = "",
  ...props
}) {
  const describedBy = [hint ? `${id}-hint` : "", error ? `${id}-error` : ""]
    .filter(Boolean)
    .join(" ");

  return (
    <div className="ui-field">
      {label && (
        <label htmlFor={id} className="ui-label">
          <span>{label}</span>
          {optional && <span className="ui-label-optional">(optional)</span>}
        </label>
      )}
      <input
        id={id}
        className={["ui-input", error ? "ui-input-error" : "", className].filter(Boolean).join(" ")}
        aria-invalid={error ? "true" : undefined}
        aria-describedby={describedBy || props["aria-describedby"]}
        {...props}
      />
      {hint && (
        <div id={`${id}-hint`} className="ui-hint">
          {hint}
        </div>
      )}
      {error && (
        <div id={`${id}-error`} className="ui-field-error field-error" role="alert">
          {error}
        </div>
      )}
    </div>
  );
}

export function PasswordInput({
  id,
  label,
  hint,
  error,
  className = "",
  ...props
}) {
  const [visible, setVisible] = useState(false);
  const describedBy = [hint ? `${id}-hint` : "", error ? `${id}-error` : ""]
    .filter(Boolean)
    .join(" ");

  return (
    <div className="ui-field">
      {label && (
        <label htmlFor={id} className="ui-label">
          <span>{label}</span>
        </label>
      )}
      <div className="ui-input-wrap">
        <input
          id={id}
          type={visible ? "text" : "password"}
          className={["ui-input", error ? "ui-input-error" : "", className]
            .filter(Boolean)
            .join(" ")}
          aria-invalid={error ? "true" : undefined}
          aria-describedby={describedBy || props["aria-describedby"]}
          {...props}
        />
        <button
          type="button"
          className="ui-input-suffix-btn"
          aria-label={visible ? "Hide input value" : "Show input value"}
          aria-pressed={visible}
          onClick={() => setVisible((v) => !v)}
          disabled={props.disabled}
        >
          {visible ? <EyeOff size={16} aria-hidden="true" /> : <Eye size={16} aria-hidden="true" />}
        </button>
      </div>
      {hint && (
        <div id={`${id}-hint`} className="ui-hint">
          {hint}
        </div>
      )}
      {error && (
        <div id={`${id}-error`} className="ui-field-error field-error" role="alert">
          {error}
        </div>
      )}
    </div>
  );
}

export function Textarea({ id, label, optional = false, hint, error, className = "", ...props }) {
  return (
    <div className="ui-field">
      {label && (
        <label htmlFor={id} className="ui-label">
          <span>{label}</span>
          {optional && <span className="ui-label-optional">(optional)</span>}
        </label>
      )}
      <textarea
        id={id}
        className={["ui-textarea", error ? "ui-input-error" : "", className]
          .filter(Boolean)
          .join(" ")}
        aria-invalid={error ? "true" : undefined}
        {...props}
      />
      {hint && <div className="ui-hint">{hint}</div>}
      {error && (
        <div className="ui-field-error" role="alert">
          {error}
        </div>
      )}
    </div>
  );
}

export function Select({ id, label, hint, className = "", children, ...props }) {
  return (
    <div className="ui-field">
      {label && (
        <label htmlFor={id} className="ui-label">
          {label}
        </label>
      )}
      <select id={id} className={["ui-select", className].filter(Boolean).join(" ")} {...props}>
        {children}
      </select>
      {hint && <div className="ui-hint">{hint}</div>}
    </div>
  );
}

export function Checkbox({ id, label, checked, onChange, disabled = false }) {
  return (
    <label htmlFor={id} className="ui-checkbox-label">
      <input
        id={id}
        type="checkbox"
        checked={checked}
        onChange={onChange}
        disabled={disabled}
      />
      <span>{label}</span>
    </label>
  );
}

export function Switch({ id, label, description, checked, onChange, disabled = false }) {
  return (
    <div className="ui-switch-row">
      <div>
        <label htmlFor={id} className="ui-label">
          {label}
        </label>
        {description && <div className="ui-hint">{description}</div>}
      </div>
      <button
        id={id}
        type="button"
        role="switch"
        aria-checked={checked}
        className="ui-switch"
        disabled={disabled}
        onClick={() => onChange(!checked)}
      >
        <span className="ui-switch-thumb" aria-hidden="true" />
      </button>
    </div>
  );
}

export function SearchInput({ id, label = "Search", value, onChange, placeholder, maxLength = 100 }) {
  return (
    <div className="ui-input-wrap ui-input-wrap-left search-input-control">
      <label htmlFor={id} className="sr-only">
        {label}
      </label>
      <span className="ui-input-icon-left" aria-hidden="true">
        <Search size={15} />
      </span>
      <input
        id={id}
        type="search"
        className="ui-input"
        maxLength={maxLength}
        placeholder={placeholder}
        value={value}
        onChange={onChange}
      />
    </div>
  );
}
