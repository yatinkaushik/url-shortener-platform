import React, { useCallback, useEffect, useState } from "react";
import { ApiError, createShortUrl } from "./api/urlShortenerApi";
import AnalyticsView from "./components/AnalyticsView";
import { AccountPage, LoginPage, RegisterPage } from "./components/AuthPages";
import DashboardPage from "./components/DashboardPage";
import HistoryList from "./components/HistoryList";
import Navbar from "./components/Navbar";
import ResultCard from "./components/ResultCard";
import ShortenForm from "./components/ShortenForm";
import { AuthProvider } from "./context/AuthContext";
import { useAuth } from "./context/authState";
import { useLinkHistory } from "./hooks/useLinkHistory";
import "./App.css";

function normalizeRoutePath(pathname) {
  const clean = (pathname || "/").replace(/\/+$/, "") || "/";
  if (clean === "/settings") return "/account";
  return clean;
}

function AppShell() {
  const [currentPath, setCurrentPath] = useState(() =>
    normalizeRoutePath(window.location.pathname)
  );
  const { authenticated, user, csrfToken, ensureCsrf, handleSessionExpired } = useAuth();

  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const [result, setResult] = useState(null);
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
    content = <DashboardPage onNavigate={navigate} />;
  } else if (currentPath === "/analytics") {
    content = <AnalyticsView onNavigate={navigate} />;
  } else if (currentPath.startsWith("/analytics/")) {
    const code = decodeURIComponent(currentPath.slice("/analytics/".length));
    content = <AnalyticsView shortCode={code} onNavigate={navigate} />;
  } else if (currentPath === "/account") {
    content = <AccountPage onNavigate={navigate} />;
  } else {
    content = (
      <>
        <div className="header">
          <h1>URL Shortener</h1>
          <p>Fast, reliable links backed by Redis &amp; PostgreSQL</p>
        </div>

        <div className="ownership-banner" role="note">
          {authenticated ? (
            <>
              Signed in as <strong>{user?.email}</strong> — new links are saved to your{" "}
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
              Guest mode: links created before logging in stay in browser-local history only and are
              not automatically imported into an account.
            </>
          )}
        </div>

        <ShortenForm loading={loading} showTitle={authenticated} onShorten={handleShorten} />

        {error && (
          <div className="error-banner" role="alert">
            {error}
          </div>
        )}

        <ResultCard
          key={result?.short_url || "none"}
          result={result}
          onStatusError={setError}
        />

        <HistoryList
          history={history}
          historyEnabled={historyEnabled}
          storageWarning={storageWarning}
          onToggleHistory={setHistoryEnabled}
          onRemoveEntry={removeEntry}
          onClearHistory={clearHistory}
          onStatusError={setError}
        />
      </>
    );
  }

  return (
    <main className="container">
      <Navbar currentPath={currentPath} onNavigate={navigate} />
      {content}
    </main>
  );
}

export default function App() {
  return (
    <AuthProvider>
      <AppShell />
    </AuthProvider>
  );
}
