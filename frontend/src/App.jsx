import React, { Suspense, lazy, useCallback, useEffect, useRef, useState } from "react";
import { BarChart3, QrCode, ShieldCheck } from "lucide-react";
import { ApiError, createShortUrl } from "./api/urlShortenerApi";
import HistoryList from "./components/HistoryList";
import { LoginPage, RegisterPage } from "./components/AuthPages";
import Navbar from "./components/Navbar";
import ResultCard from "./components/ResultCard";
import ShortenForm from "./components/ShortenForm";
import { Alert, Card, Skeleton, ToastRegion } from "./components/ui";
import { AuthProvider } from "./context/AuthContext";
import { ThemeProvider } from "./context/ThemeContext";
import { useAuth } from "./context/authState";
import { useLinkHistory } from "./hooks/useLinkHistory";
import "./styles/tokens.css";
import "./styles/components.css";
import "./App.css";

const DashboardPage = lazy(() => import("./components/DashboardPage"));
const AnalyticsView = lazy(() => import("./components/AnalyticsView"));
const AccountPage = lazy(() =>
  import("./components/AccountPages").then((m) => ({ default: m.AccountPage }))
);
const SettingsPage = lazy(() =>
  import("./components/AccountPages").then((m) => ({ default: m.SettingsPage }))
);

function normalizeRoutePath(pathname) {
  return (pathname || "/").replace(/\/+$/, "") || "/";
}

function PageFallback() {
  return (
    <div className="page-loading-stack" aria-label="Loading view">
      <Skeleton variant="card" />
      <Skeleton variant="row" />
      <Skeleton variant="row" />
    </div>
  );
}

function AppShell() {
  const [currentPath, setCurrentPath] = useState(() =>
    normalizeRoutePath(window.location.pathname)
  );
  const { authenticated, user, csrfToken, ensureCsrf, handleSessionExpired } = useAuth();

  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const [result, setResult] = useState(null);
  const [toasts, setToasts] = useState([]);
  const toastIdRef = useRef(0);

  const {
    history,
    historyEnabled,
    storageWarning,
    addEntry,
    removeEntry,
    clearHistory,
    setHistoryEnabled,
  } = useLinkHistory();

  useEffect(() => {
    const onPopState = () => {
      setCurrentPath(normalizeRoutePath(window.location.pathname));
    };
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);

  const notify = useCallback((message) => {
    toastIdRef.current += 1;
    const id = toastIdRef.current;
    setToasts((prev) => [...prev.slice(-2), { id, message }]);
    window.setTimeout(() => {
      setToasts((prev) => prev.filter((t) => t.id !== id));
    }, 3200);
  }, []);

  const dismissToast = useCallback((id) => {
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);

  const navigate = useCallback((nextPath) => {
    const target = normalizeRoutePath(nextPath);
    if (window.location.pathname !== target) {
      window.history.pushState({}, "", target);
    }
    setCurrentPath(target);
    setError(null);
  }, []);

  const handleShorten = async ({ url, expiresInMinutes, customAlias, title }) => {
    setError(null);
    setResult(null);
    setLoading(true);
    try {
      const token = authenticated ? csrfToken || (await ensureCsrf()) : undefined;
      const data = await createShortUrl({
        url,
        expiresInMinutes,
        customAlias,
        title,
        csrfToken: token,
      });
      setResult(data);
      if (!authenticated) {
        addEntry(data);
      }
      notify(`Created short link /${data.short_code}`);
      return true;
    } catch (err) {
      if (authenticated && err instanceof ApiError && err.status === 401) {
        await handleSessionExpired();
        navigate("/login");
        return false;
      }
      setError(err?.message || "An unexpected error occurred.");
      return false;
    } finally {
      setLoading(false);
    }
  };

  let content;
  if (currentPath === "/login") {
    content = <LoginPage onNavigate={navigate} />;
  } else if (currentPath === "/register") {
    content = <RegisterPage onNavigate={navigate} />;
  } else if (currentPath === "/dashboard") {
    content = <DashboardPage mode="overview" onNavigate={navigate} onNotify={notify} />;
  } else if (currentPath === "/links") {
    content = <DashboardPage mode="links" onNavigate={navigate} onNotify={notify} />;
  } else if (currentPath === "/analytics") {
    content = <AnalyticsView onNavigate={navigate} />;
  } else if (currentPath.startsWith("/analytics/")) {
    const code = decodeURIComponent(currentPath.slice("/analytics/".length));
    content = <AnalyticsView shortCode={code} onNavigate={navigate} />;
  } else if (currentPath === "/account") {
    content = <AccountPage onNavigate={navigate} onNotify={notify} />;
  } else if (currentPath === "/settings") {
    content = (
      <SettingsPage
        onNavigate={navigate}
        historyCount={history.length}
        historyEnabled={historyEnabled}
        onToggleHistory={setHistoryEnabled}
        onClearHistory={clearHistory}
      />
    );
  } else {
    content = (
      <div className="landing-layout">
        <div className="landing-hero">
          <h1>URL Shortener</h1>
          <p className="landing-subtitle">
            Short links with custom aliases, expiration controls, client-side QR codes, and
            privacy-safe click analytics.
          </p>
        </div>

        <Card className="landing-shortener-card">
          <ShortenForm loading={loading} showTitle={authenticated} onShorten={handleShorten} />

          {error && (
            <Alert variant="error" className="mt-4">
              {error}
            </Alert>
          )}

          <ResultCard
            key={result?.short_url || "none"}
            result={result}
            onStatusError={setError}
            onNotify={notify}
          />

          <p className="landing-mode-note">
            {authenticated ? (
              <>
                Signed in as <strong>{user?.email}</strong> — new links are saved privately to your{" "}
                <a
                  href="/dashboard"
                  onClick={(e) => {
                    e.preventDefault();
                    navigate("/dashboard");
                  }}
                >
                  Dashboard
                </a>{" "}
                (separate from browser-local guest history).
              </>
            ) : (
              <>
                Guest mode: links created before logging in stay in browser-local history only and
                are not automatically imported into an account.
              </>
            )}
          </p>
        </Card>

        <section className="landing-spec-row" aria-label="Platform capabilities">
          <div className="landing-spec-item">
            <ShieldCheck size={16} className="landing-spec-icon" aria-hidden="true" />
            <div>
              <strong>Validated destinations</strong>
              <span>Blocks embedded credentials, loopback, private IPs, and reserved routes.</span>
            </div>
          </div>
          <div className="landing-spec-item">
            <QrCode size={16} className="landing-spec-icon" aria-hidden="true" />
            <div>
              <strong>Local QR codes</strong>
              <span>PNG and sanitized SVG generated directly in the browser without external APIs.</span>
            </div>
          </div>
          <div className="landing-spec-item">
            <BarChart3 size={16} className="landing-spec-icon" aria-hidden="true" />
            <div>
              <strong>Privacy-safe analytics</strong>
              <span>Account links track daily UTC-rotated counts without storing raw visitor IPs.</span>
            </div>
          </div>
        </section>

        <HistoryList
          history={history}
          historyEnabled={historyEnabled}
          storageWarning={storageWarning}
          onToggleHistory={setHistoryEnabled}
          onRemoveEntry={removeEntry}
          onClearHistory={clearHistory}
          onStatusError={setError}
          onNotify={notify}
        />
      </div>
    );
  }

  return (
    <div
      className={[
        "app-shell",
        authenticated ? "app-shell-workspace" : "app-shell-guest",
        authenticated && sidebarCollapsed ? "sidebar-is-collapsed" : "",
      ]
        .filter(Boolean)
        .join(" ")}
    >
      <a href="#main-content" className="skip-link">
        Skip to main content
      </a>

      <Navbar
        currentPath={currentPath}
        onNavigate={navigate}
        sidebarCollapsed={sidebarCollapsed}
        onToggleSidebar={() => setSidebarCollapsed((c) => !c)}
      />

      <main
        id="main-content"
        tabIndex={-1}
        className={authenticated ? "workspace-main container" : "guest-main container"}
      >
        <Suspense fallback={<PageFallback />}>{content}</Suspense>
      </main>

      {!authenticated && (
        <footer className="site-footer">
          <div className="site-footer-inner">
            <span>Shortener · MIT License</span>
            <nav className="footer-links" aria-label="Footer navigation">
              <a
                href="/"
                onClick={(e) => {
                  e.preventDefault();
                  navigate("/");
                }}
              >
                Home
              </a>
              <a
                href="/login"
                onClick={(e) => {
                  e.preventDefault();
                  navigate("/login");
                }}
              >
                Sign in
              </a>
              <a
                href="/register"
                onClick={(e) => {
                  e.preventDefault();
                  navigate("/register");
                }}
              >
                Create account
              </a>
            </nav>
          </div>
        </footer>
      )}

      <ToastRegion toasts={toasts} onDismiss={dismissToast} />
    </div>
  );
}

export default function App() {
  return (
    <ThemeProvider>
      <AuthProvider>
        <AppShell />
      </AuthProvider>
    </ThemeProvider>
  );
}
