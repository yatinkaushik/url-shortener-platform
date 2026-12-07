import React, { useState } from "react";
import { createShortUrl } from "./api/urlShortenerApi";
import HistoryList from "./components/HistoryList";
import ResultCard from "./components/ResultCard";
import ShortenForm from "./components/ShortenForm";
import { useLinkHistory } from "./hooks/useLinkHistory";
import "./App.css";

export default function App() {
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

  const handleShorten = async ({ url, expiresInMinutes, customAlias }) => {
    setError(null);
    setResult(null);
    setLoading(true);
    try {
      const data = await createShortUrl({ url, expiresInMinutes, customAlias });
      setResult(data);
      addEntry(data);
      return true;
    } catch (err) {
      setError(err?.message || "An unexpected error occurred.");
      return false;
    } finally {
      setLoading(false);
    }
  };

  return (
    <main className="container">
      <div className="header">
        <h1>URL Shortener</h1>
        <p>Fast, reliable links backed by Redis &amp; PostgreSQL</p>
      </div>

      <ShortenForm loading={loading} onShorten={handleShorten} />

      {error && (
        <div className="error-banner" role="alert">
          {error}
        </div>
      )}

      <ResultCard key={result?.short_url || "none"} result={result} onStatusError={setError} />

      <HistoryList
        history={history}
        historyEnabled={historyEnabled}
        storageWarning={storageWarning}
        onToggleHistory={setHistoryEnabled}
        onRemoveEntry={removeEntry}
        onClearHistory={clearHistory}
        onStatusError={setError}
      />
    </main>
  );
}
