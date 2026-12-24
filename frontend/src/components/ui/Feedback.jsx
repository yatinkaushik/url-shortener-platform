import React from "react";
import { AlertCircle, AlertTriangle, CheckCircle2, Info, X } from "lucide-react";

const ALERT_ICONS = {
  info: Info,
  success: CheckCircle2,
  warning: AlertTriangle,
  error: AlertCircle,
};

export function Alert({ variant = "info", onDismiss, className = "", children }) {
  const Icon = ALERT_ICONS[variant] || Info;
  const role = variant === "error" ? "alert" : "status";
  const semanticBannerClass =
    variant === "error" ? "error-banner" : variant === "success" ? "success-banner" : "";
  return (
    <div
      className={["ui-alert", `ui-alert-${variant}`, semanticBannerClass, className]
        .filter(Boolean)
        .join(" ")}
      role={role}
    >
      <div className="ui-alert-body">
        <Icon size={16} className="ui-alert-icon" aria-hidden="true" />
        <div>{children}</div>
      </div>
      {onDismiss && (
        <button
          type="button"
          className="ui-icon-btn ui-icon-btn-ghost"
          aria-label="Dismiss notification"
          onClick={onDismiss}
        >
          <X size={14} aria-hidden="true" />
        </button>
      )}
    </div>
  );
}

export function ToastRegion({ toasts = [], onDismiss }) {
  if (!toasts.length) return null;
  return (
    <div className="ui-toast-region" aria-live="polite" aria-label="Notifications">
      {toasts.map((toast) => (
        <div key={toast.id} className="ui-toast" role="status">
          <span>{toast.message}</span>
          {onDismiss && (
            <button
              type="button"
              className="ui-icon-btn ui-icon-btn-ghost"
              aria-label="Close notification"
              onClick={() => onDismiss(toast.id)}
            >
              <X size={14} aria-hidden="true" />
            </button>
          )}
        </div>
      ))}
    </div>
  );
}

export function Skeleton({ variant = "row", className = "", label }) {
  return (
    <div
      className={["ui-skeleton", `ui-skeleton-${variant}`, className].filter(Boolean).join(" ")}
      aria-busy="true"
      aria-label={label}
    />
  );
}

export function EmptyState({ icon: Icon, title, description, action }) {
  return (
    <div className="ui-empty-state">
      {Icon && (
        <span className="ui-empty-icon-wrap" aria-hidden="true">
          <Icon size={18} className="ui-empty-icon" />
        </span>
      )}
      <h2 className="ui-empty-title">{title}</h2>
      {description && <p className="ui-empty-desc">{description}</p>}
      {action}
    </div>
  );
}

export function Badge({ tone = "neutral", className = "", children }) {
  const toneClass =
    tone === "active"
      ? "ui-badge-active"
      : tone === "warning"
      ? "ui-badge-warning"
      : tone === "danger"
      ? "ui-badge-danger"
      : tone === "accent"
      ? "ui-badge-accent"
      : "";

  return <span className={["ui-badge", toneClass, className].filter(Boolean).join(" ")}>{children}</span>;
}
