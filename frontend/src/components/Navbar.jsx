import React, { useEffect, useState } from "react";
import {
  BarChart3,
  ChevronLeft,
  ChevronRight,
  FolderKanban,
  LayoutDashboard,
  Link2,
  LogIn,
  LogOut,
  Menu,
  Monitor,
  Moon,
  Settings,
  Shield,
  Sun,
  UserPlus,
  X,
} from "lucide-react";
import { useAuth } from "../context/authState";
import { useTheme } from "../context/themeState";

export function ThemeSelect({ id = "theme-select", compact = false }) {
  const { theme, setTheme, resolvedTheme } = useTheme();
  const ThemeIcon = theme === "light" ? Sun : theme === "dark" ? Moon : Monitor;

  return (
    <div className="theme-picker-wrap">
      <ThemeIcon size={15} className="theme-picker-icon" aria-hidden="true" />
      <label htmlFor={id} className="sr-only">
        Color theme
      </label>
      <select
        id={id}
        aria-label="Color theme"
        value={theme}
        onChange={(e) => setTheme(e.target.value)}
        className={["ui-select", "theme-select", compact ? "theme-select-compact" : ""]
          .filter(Boolean)
          .join(" ")}
        title={`Theme: ${theme} (active: ${resolvedTheme})`}
      >
        <option value="system">System</option>
        <option value="light">Light</option>
        <option value="dark">Dark</option>
      </select>
    </div>
  );
}

export default function Navbar({
  currentPath,
  onNavigate,
  sidebarCollapsed = false,
  onToggleSidebar,
}) {
  const { authenticated, user, logout } = useAuth();
  const [mobileOpen, setMobileOpen] = useState(false);

  useEffect(() => {
    if (!mobileOpen) return undefined;
    const onKeyDown = (e) => {
      if (e.key === "Escape") {
        setMobileOpen(false);
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [mobileOpen]);

  const handleLinkClick = (e, path) => {
    e.preventDefault();
    setMobileOpen(false);
    onNavigate(path);
  };

  const handleLogout = async () => {
    setMobileOpen(false);
    await logout();
    onNavigate("/");
  };

  if (!authenticated) {
    return (
      <header className="guest-header">
        <nav className="top-nav guest-top-nav" aria-label="Main navigation">
          <a
            href="/"
            className={`nav-brand ${currentPath === "/" ? "active" : ""}`}
            onClick={(e) => handleLinkClick(e, "/")}
          >
            <span className="brand-mark" aria-hidden="true">
              <Link2 size={16} />
            </span>
            <span>Shortener</span>
          </a>

          <div className="nav-links">
            <a
              href="/"
              className={`nav-link ${currentPath === "/" ? "active" : ""}`}
              onClick={(e) => handleLinkClick(e, "/")}
            >
              Shorten
            </a>
            <ThemeSelect id="guest-theme-select" compact />
            <a
              href="/login"
              className={`nav-link ${currentPath === "/login" ? "active" : ""}`}
              onClick={(e) => handleLinkClick(e, "/login")}
            >
              <LogIn size={14} aria-hidden="true" />
              <span>Log in</span>
            </a>
            <a
              href="/register"
              className={`nav-link nav-link-primary ${
                currentPath === "/register" ? "active" : ""
              }`}
              onClick={(e) => handleLinkClick(e, "/register")}
            >
              <UserPlus size={14} aria-hidden="true" />
              <span>Register</span>
            </a>
          </div>
        </nav>
      </header>
    );
  }

  const navItems = [
    { path: "/", label: "Shorten", icon: Link2, match: (p) => p === "/" },
    {
      path: "/dashboard",
      label: "Dashboard",
      icon: LayoutDashboard,
      match: (p) => p === "/dashboard",
    },
    { path: "/links", label: "My Links", icon: FolderKanban, match: (p) => p === "/links" },
    {
      path: "/analytics",
      label: "Analytics",
      icon: BarChart3,
      match: (p) => p.startsWith("/analytics"),
    },
    { path: "/account", label: "Account", icon: Shield, match: (p) => p === "/account" },
    { path: "/settings", label: "Settings", icon: Settings, match: (p) => p === "/settings" },
  ];

  return (
    <>
      <header className="workspace-topbar">
        <div className="workspace-topbar-left">
          <button
            type="button"
            className="ui-icon-btn mobile-menu-btn"
            aria-label={mobileOpen ? "Close navigation menu" : "Open navigation menu"}
            aria-expanded={mobileOpen}
            aria-controls="workspace-sidebar-nav"
            onClick={() => setMobileOpen((v) => !v)}
          >
            {mobileOpen ? <X size={18} aria-hidden="true" /> : <Menu size={18} aria-hidden="true" />}
          </button>

          <a
            href="/"
            className="nav-brand mobile-brand-link"
            onClick={(e) => handleLinkClick(e, "/")}
          >
            <span className="brand-mark" aria-hidden="true">
              <Link2 size={15} />
            </span>
            <span>Shortener</span>
          </a>
        </div>

        <div className="workspace-topbar-right">
          <ThemeSelect id="workspace-theme-select" compact />
          <span className="user-pill" title={user?.email || ""}>
            {user?.email}
          </span>
        </div>
      </header>

      {mobileOpen && (
        <div
          className="sidebar-backdrop"
          role="presentation"
          onClick={() => setMobileOpen(false)}
        />
      )}

      <aside
        id="workspace-sidebar-nav"
        className={[
          "workspace-sidebar",
          sidebarCollapsed ? "is-collapsed" : "",
          mobileOpen ? "is-mobile-open" : "",
        ]
          .filter(Boolean)
          .join(" ")}
      >
        <div className="sidebar-brand-row">
          <a
            href="/"
            aria-label="Shortener Home"
            className="nav-brand"
            onClick={(e) => handleLinkClick(e, "/")}
          >
            <span className="brand-mark" aria-hidden="true">
              <Link2 size={16} />
            </span>
            <span className={sidebarCollapsed ? "sr-only" : ""}>Shortener</span>
          </a>

          {onToggleSidebar && (
            <button
              type="button"
              className="ui-icon-btn ui-icon-btn-ghost desktop-collapse-btn"
              aria-label={sidebarCollapsed ? "Expand sidebar" : "Collapse sidebar"}
              aria-expanded={!sidebarCollapsed}
              onClick={onToggleSidebar}
            >
              {sidebarCollapsed ? (
                <ChevronRight size={16} aria-hidden="true" />
              ) : (
                <ChevronLeft size={16} aria-hidden="true" />
              )}
            </button>
          )}
        </div>

        <nav className="sidebar-nav" aria-label="Main navigation">
          {navItems.map((item) => {
            const Icon = item.icon;
            const active = item.match(currentPath);
            return (
              <a
                key={item.path}
                href={item.path}
                title={item.label}
                aria-current={active ? "page" : undefined}
                className={`sidebar-nav-link ${active ? "active" : ""}`}
                onClick={(e) => handleLinkClick(e, item.path)}
              >
                <Icon size={17} aria-hidden="true" />
                <span className={sidebarCollapsed ? "sr-only" : ""}>{item.label}</span>
              </a>
            );
          })}

          <div className="sidebar-footer">
            <button
              type="button"
              className="sidebar-nav-link sidebar-logout-btn"
              title="Log out"
              onClick={handleLogout}
            >
              <LogOut size={17} aria-hidden="true" />
              <span className={sidebarCollapsed ? "sr-only" : ""}>Log out</span>
            </button>
          </div>
        </nav>
      </aside>
    </>
  );
}
