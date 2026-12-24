import React from "react";
import { ChevronLeft, ChevronRight, Info } from "lucide-react";
import { Button } from "./Button";

export function Card({ subtle = false, className = "", children, ...props }) {
  return (
    <div
      className={["ui-card", subtle ? "ui-card-subtle" : "", className].filter(Boolean).join(" ")}
      {...props}
    >
      {children}
    </div>
  );
}

export function StatCard({ label, value, hint, tooltip, valueTestId, tone = "default", icon: Icon }) {
  const valueClass =
    tone === "active"
      ? "stat-active"
      : tone === "warning"
      ? "stat-deactivated"
      : tone === "danger"
      ? "stat-expired"
      : "";

  const displayValue = typeof value === "number" ? value.toLocaleString() : value;

  return (
    <div className="ui-stat-card">
      <div className="ui-stat-top">
        <span className="ui-stat-label-wrap">
          <span className="ui-stat-label">{label}</span>
          {tooltip && (
            <button
              type="button"
              className="ui-info-tip"
              data-tooltip={tooltip}
              aria-label={`${label}: ${tooltip}`}
              title={tooltip}
            >
              <Info size={12} aria-hidden="true" />
            </button>
          )}
        </span>
        {Icon && <Icon size={13} className="text-muted-icon" aria-hidden="true" />}
      </div>
      <strong className={["ui-stat-value", valueClass].filter(Boolean).join(" ")} data-testid={valueTestId}>
        {displayValue}
      </strong>
      {hint && <span className="ui-stat-hint">{hint}</span>}
    </div>
  );
}

export function PageHeader({ id, icon: Icon, title, description, actions }) {
  return (
    <div className="ui-page-header">
      <div className="ui-page-header-copy">
        <h1 id={id}>
          {Icon && <Icon size={18} className="text-muted-icon" aria-hidden="true" />}
          <span>{title}</span>
        </h1>
        {description && <p>{description}</p>}
      </div>
      {actions && <div className="ui-page-header-actions">{actions}</div>}
    </div>
  );
}

export function Tabs({ label, items, activeValue, onChange }) {
  return (
    <div role="tablist" aria-label={label} className="ui-tabs">
      {items.map((item) => {
        const selected = activeValue === item.value;
        return (
          <button
            key={item.value}
            type="button"
            role="tab"
            aria-selected={selected}
            className="ui-tab"
            onClick={() => onChange(item.value)}
          >
            {item.label}
          </button>
        );
      })}
    </div>
  );
}

export function Pagination({ page, totalPages, totalItems, itemLabel = "items", onPageChange }) {
  if (totalPages <= 1 && totalItems === 0) return null;
  return (
    <div className="ui-pagination">
      <span>
        Page {page} of {totalPages} ({totalItems} {itemLabel})
      </span>
      {totalPages > 1 && (
        <div className="export-actions">
          <Button
            size="sm"
            disabled={page <= 1}
            onClick={() => onPageChange(Math.max(1, page - 1))}
          >
            <ChevronLeft size={14} aria-hidden="true" />
            Previous
          </Button>
          <Button
            size="sm"
            disabled={page >= totalPages}
            onClick={() => onPageChange(page + 1)}
          >
            Next
            <ChevronRight size={14} aria-hidden="true" />
          </Button>
        </div>
      )}
    </div>
  );
}

export function DataTable({ caption, columns, children, ariaLabel }) {
  return (
    <div className="ui-table-wrap">
      <table className="ui-table" aria-label={ariaLabel}>
        {caption && <caption className="sr-only">{caption}</caption>}
        <thead>
          <tr>
            {columns.map((col) => (
              <th key={col.key} scope="col" className={col.className || undefined}>
                {col.srOnly ? <span className="sr-only">{col.label}</span> : col.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>{children}</tbody>
      </table>
    </div>
  );
}
