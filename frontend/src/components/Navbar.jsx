import React, { useEffect, useRef, useState } from "react";
import {
  BarChart3,
  ChevronLeft,
  ChevronRight,
  FolderKanban,
  LayoutDashboard,
  Link2,
  LogOut,
  Menu,
  Monitor,
  Moon,
  Settings,
  Shield,
  Sun,
  X,
} from "lucide-react";
import { useAuth } from "../context/authState";
import { useTheme } from "../context/themeState";

export function BrandMark() {
  return (
    <span className="brand-mark" aria-hidden="true">
      <svg
        width="14"
        height="14"
        viewBox="0 0 16 16"
        fill="none"
        xmlns="http://www.w3.org/2000/svg"
      >
        <path
          d="M6.5 9.5L9.5 6.5"
          stroke="currentColor"
          strokeWidth="1.75"
          strokeLinecap="round"
        />
        <path
          d="M8.5 11L7.1 12.4a2.6 2.6 0 0 1-3.68-3.68L5 7.1"
          stroke="currentColor"
          strokeWidth="1.75"
          strokeLinecap="round"
        />
        <path
          d="M7.5 5L8.9 3.6a2.6 2.6 0 0 1 3.68 3.68L11 8.9"
          stroke="currentColor"
          strokeWidth="1.75"
          strokeLinecap="round"
        />
      </svg>
    </span>
  );
}

const THEME_OPTIONS = [
  { value: "system", label: "System theme", icon: Monitor },
  { value: "light", label: "Light theme", icon: Sun },
  { value: "dark", label: "Dark theme", icon: Moon },
];

export function ThemeSelect({ id = "theme-control" }) {
  const { theme, setTheme, resolvedTheme } = useTheme();

  return (
    <div
      id={id}
      className="theme-control"
      role="radiogroup"
      aria-label="Color theme"
      title={`Theme: ${theme} (active: ${resolvedTheme})`}
    >
      {THEME_OPTIONS.map((opt) => {
        const Icon = opt.icon;
        const checked = theme === opt.value;
        return (
          <button
            key={opt.value}
            type="button"
            role="radio"
            aria-checked={checked}
            aria-label={opt.label}
            title={opt.label}
            className="theme-control-btn"
            onClick={() => setTheme(opt.value)}
          >
            <Icon size={13} aria-hidden="true" />
          </button>
        );
      })}
    </div>
  );
}

function getAvatarInitials(email) {
  const local = (email || "").split("@")[0].trim();
  if (!local) return "U";
  const parts = local.split(/[._-]+/).filter(Boolean);
  if (parts.length >= 2) {
    return `${parts[0][0]}${parts[1][0]}`.toUpperCase();
  }
  return local.slice(0, 2).toUpperCase();
}

export default function Navbar({
  currentPath,
  onNavigate,
  sidebarCollapsed = false,
  onToggleSidebar,
}) {
  const { authenticated, user, logout } = useAuth();
  const [mobileOpen, setMobileOpen] = useState(false);
  const [profileOpen, setProfileOpen] = useState(false);
  const profileRef = useRef(null);

  useEffect(() => {
    if (!mobileOpen && !profileOpen) return undefined;
    const onKeyDown = (e) => {
      if (e.key === "Escape") {
        setMobileOpen(false);
        setProfileOpen(false);
      }
    };
    const onMouseDown = (e) => {
      if (profileOpen && profileRef.current && !profileRef.current.contains(e.target)) {
        setProfileOpen(false);
      }
    };
    document.addEventListener("keydown", onKeyDown);
    document.addEventListener("mousedown", onMouseDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      document.removeEventListener("mousedown", onMouseDown);
    };
  }, [mobileOpen, profileOpen]);

  const handleLinkClick = (e, path) => {
    e.preventDefault();
    setMobileOpen(false);
    setProfileOpen(false);
    onNavigate(path);
  };

  const handleLogout = async () => {
    setMobileOpen(false);
    setProfileOpen(false);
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
            <BrandMark />
            <span>Shortener</span>
          </a>

          <div className="nav-links">
            <ThemeSelect id="guest-theme-control" />
            <a
              href="/login"
              className={`nav-link ${currentPath === "/login" ? "active" : ""}`}
              onClick={(e) => handleLinkClick(e, "/login")}
            >
              <span>Log in</span>
            </a>
            <a
              href="/register"
              className={`nav-link nav-link-primary ${
                currentPath === "/register" ? "active" : ""
              }`}
              onClick={(e) => handleLinkClick(e, "/register")}
            >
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
            <BrandMark />
            <span>Shortener</span>
          </a>
        </div>

        <div className="workspace-topbar-right">
          <ThemeSelect id="workspace-theme-control" />
          <div className="profile-menu-wrap" ref={profileRef}>
            <button
              type="button"
              className="profile-avatar-btn"
              aria-label={`${getAvatarInitials(user?.email)} account menu for ${user?.email || "user"}`}
              aria-haspopup="menu"
              aria-expanded={profileOpen}
              onClick={() => setProfileOpen((v) => !v)}
              title={user?.email || "Account"}
            >
              {getAvatarInitials(user?.email)}
            </button>

            {profileOpen && (
              <div className="profile-dropdown" role="menu" aria-label="Account menu">
                <div className="profile-dropdown-header">
                  <span className="profile-dropdown-email" title={user?.email || ""}>
                    {user?.email}
                  </span>
                  <span className="profile-dropdown-meta">Signed in</span>
                </div>
                <a
                  href="/account"
                  role="menuitem"
                  className="profile-dropdown-item"
                  onClick={(e) => handleLinkClick(e, "/account")}
                >
                  <Shield size={14} aria-hidden="true" />
                  <span>Account &amp; Security</span>
                </a>
                <a
                  href="/settings"
                  role="menuitem"
                  className="profile-dropdown-item"
                  onClick={(e) => handleLinkClick(e, "/settings")}
                >
                  <Settings size={14} aria-hidden="true" />
                  <span>Settings</span>
                </a>
                <div className="profile-dropdown-divider" role="separator" />
                <button
                  type="button"
                  role="menuitem"
                  className="profile-dropdown-item profile-dropdown-danger"
                  onClick={handleLogout}
                >
                  <LogOut size={14} aria-hidden="true" />
                  <span>Sign out</span>
                </button>
              </div>
            )}
          </div>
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
            className="nav-brand sidebar-brand-link"
            onClick={(e) => handleLinkClick(e, "/")}
          >
            <BrandMark />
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
