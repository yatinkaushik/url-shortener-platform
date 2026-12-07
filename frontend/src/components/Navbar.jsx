import React from "react";
import { BarChart3, LayoutDashboard, Link2, LogIn, LogOut, Settings, UserPlus } from "lucide-react";
import { useAuth } from "../context/authState";

export default function Navbar({ currentPath, onNavigate }) {
  const { authenticated, user, logout } = useAuth();

  const handleLinkClick = (e, path) => {
    e.preventDefault();
    onNavigate(path);
  };

  const handleLogout = async () => {
    await logout();
    onNavigate("/");
  };

  return (
    <nav className="top-nav" aria-label="Main navigation">
      <a
        href="/"
        className={`nav-brand ${currentPath === "/" ? "active" : ""}`}
        onClick={(e) => handleLinkClick(e, "/")}
      >
        <Link2 size={16} />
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

        {authenticated ? (
          <>
            <a
              href="/dashboard"
              className={`nav-link ${currentPath === "/dashboard" ? "active" : ""}`}
              onClick={(e) => handleLinkClick(e, "/dashboard")}
            >
              <LayoutDashboard size={14} />
              <span>Dashboard</span>
            </a>
            <a
              href="/analytics"
              className={`nav-link ${currentPath.startsWith("/analytics") ? "active" : ""}`}
              onClick={(e) => handleLinkClick(e, "/analytics")}
            >
              <BarChart3 size={14} />
              <span>Analytics</span>
            </a>
            <a
              href="/account"
              className={`nav-link ${
                currentPath === "/account" || currentPath === "/settings" ? "active" : ""
              }`}
              onClick={(e) => handleLinkClick(e, "/account")}
              title={user?.email || "Account"}
            >
              <Settings size={14} />
              <span>Account</span>
            </a>
            <button type="button" className="nav-btn" onClick={handleLogout}>
              <LogOut size={14} />
              <span>Log out</span>
            </button>
          </>
        ) : (
          <>
            <a
              href="/login"
              className={`nav-link ${currentPath === "/login" ? "active" : ""}`}
              onClick={(e) => handleLinkClick(e, "/login")}
            >
              <LogIn size={14} />
              <span>Log in</span>
            </a>
            <a
              href="/register"
              className={`nav-link nav-link-primary ${
                currentPath === "/register" ? "active" : ""
              }`}
              onClick={(e) => handleLinkClick(e, "/register")}
            >
              <UserPlus size={14} />
              <span>Register</span>
            </a>
          </>
        )}
      </div>
    </nav>
  );
}
