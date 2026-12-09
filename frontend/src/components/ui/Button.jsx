import React from "react";

export function Button({
  variant = "default",
  size = "md",
  fullWidth = false,
  className = "",
  type = "button",
  copied = false,
  children,
  ...props
}) {
  const classes = [
    "ui-btn",
    variant !== "default" ? `ui-btn-${variant}` : "",
    size !== "md" ? `ui-btn-${size}` : "",
    fullWidth ? "ui-btn-full" : "",
    copied ? "ui-btn-copied" : "",
    className,
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <button type={type} className={classes} {...props}>
      {children}
    </button>
  );
}

export function IconButton({
  label,
  ghost = false,
  className = "",
  type = "button",
  children,
  ...props
}) {
  return (
    <button
      type={type}
      aria-label={label}
      title={props.title || label}
      className={["ui-icon-btn", ghost ? "ui-icon-btn-ghost" : "", className]
        .filter(Boolean)
        .join(" ")}
      {...props}
    >
      {children}
    </button>
  );
}
