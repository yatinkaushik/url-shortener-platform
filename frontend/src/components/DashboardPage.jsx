import React, { useCallback, useEffect, useState } from "react";
import {
  BarChart3,
  Check,
  Copy,
  Edit3,
  ExternalLink,
  PauseCircle,
  PlayCircle,
  Plus,
  QrCode,
  Search,
  Trash2,
} from "lucide-react";
import {
  ApiError,
  createShortUrl,
  deleteOwnedLink,
  fetchOwnedLinks,
  updateOwnedLink,
} from "../api/urlShortenerApi";
import { useAuth } from "../context/authState";
import {
  MAX_EXPIRATION_MINUTES,
  MAX_TITLE_LENGTH,
  formatExpirationDateTime,
  validateCustomExpirationInput,
  validateDestinationUrlInput,
  validateTitleInput,
} from "../utils/validation";
import QRPreview from "./QRPreview";
import ShortenForm from "./ShortenForm";

export default function DashboardPage({ onNavigate }) {
  const { authenticated, loading: authLoading, csrfToken, ensureCsrf, handleSessionExpired } =
    useAuth();

  const [linksData, setLinksData] = useState({
    items: [],
    total: 0,
    page: 1,
    page_size: 10,
    total_pages: 1,
    counts: { total: 0, active: 0, expired: 0, deactivated: 0 },
  });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  const [page, setPage] = useState(1);
  const [searchInput, setSearchInput] = useState("");
  const [searchQuery, setSearchQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState("all");
  const [sortOption, setSortOption] = useState("created_at:desc");

  const [showCreateForm, setShowCreateForm] = useState(false);
  const [creating, setCreating] = useState(false);

  const [copiedCode, setCopiedCode] = useState(null);
  const [qrOpenCode, setQrOpenCode] = useState(null);
  const [editingCode, setEditingCode] = useState(null);
  const [editTitle, setEditTitle] = useState("");
  const [editUrl, setEditUrl] = useState("");
  const [editExpiryMode, setEditExpiryMode] = useState("unchanged");
  const [editCustomMinutes, setEditCustomMinutes] = useState("");
  const [editError, setEditError] = useState(null);
  const [actionBusyCode, setActionBusyCode] = useState(null);
  const [confirmDeleteCode, setConfirmDeleteCode] = useState(null);

  useEffect(() => {
    if (!authLoading && !authenticated) {
      onNavigate("/login");
    }
  }, [authLoading, authenticated, onNavigate]);

  const loadLinks = useCallback(async () => {
    if (!authenticated) return;
    setLoading(true);
    setError(null);
    const [sortBy, sortOrder] = sortOption.split(":");
    try {
      const data = await fetchOwnedLinks({
        page,
        pageSize: 10,
        search: searchQuery,
        status: statusFilter,
        sortBy,
        sortOrder,
      });
      setLinksData(data);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        await handleSessionExpired();
        onNavigate("/login");
        return;
      }
      setError(err?.message || "Unable to load your links.");
    } finally {
      setLoading(false);
    }
  }, [authenticated, handleSessionExpired, onNavigate, page, searchQuery, sortOption, statusFilter]);

  useEffect(() => {
    if (!authenticated) return undefined;
    let active = true;
    const [sortBy, sortOrder] = sortOption.split(":");
    fetchOwnedLinks({
      page,
      pageSize: 10,
      search: searchQuery,
      status: statusFilter,
      sortBy,
      sortOrder,
    })
      .then((data) => {
        if (active) {
          setError(null);
          setLinksData(data);
        }
      })
      .catch(async (err) => {
        if (!active) return;
        if (err instanceof ApiError && err.status === 401) {
          await handleSessionExpired();
          onNavigate("/login");
          return;
        }
        setError(err?.message || "Unable to load your links.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [authenticated, handleSessionExpired, onNavigate, page, searchQuery, sortOption, statusFilter]);

  if (authLoading || !authenticated) {
    return <p className="loading-state">Checking authentication...</p>;
  }

  const handleSearchSubmit = (e) => {
    e.preventDefault();
    setPage(1);
    setSearchQuery(searchInput);
  };

  const handleCreateOwned = async ({ url, expiresInMinutes, customAlias, title }) => {
    setError(null);
    setCreating(true);
    try {
      const token = csrfToken || (await ensureCsrf());
      await createShortUrl({ url, expiresInMinutes, customAlias, title, csrfToken: token });
      setShowCreateForm(false);
      setPage(1);
      await loadLinks();
      return true;
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        await handleSessionExpired();
        onNavigate("/login");
        return false;
      }
      setError(err?.message || "Failed to create short link.");
      return false;
    } finally {
      setCreating(false);
    }
  };

  const startEditing = (item) => {
    setEditingCode(item.short_code);
    setEditTitle(item.title || "");
    setEditUrl(item.original_url);
    setEditExpiryMode("unchanged");
    setEditCustomMinutes("");
    setEditError(null);
  };

  const handleEditSubmit = async (e, shortCode) => {
    e.preventDefault();
    setEditError(null);

    const urlErr = validateDestinationUrlInput(editUrl);
    if (urlErr) {
      setEditError(urlErr);
      return;
    }
    const titleErr = validateTitleInput(editTitle);
    if (titleErr) {
      setEditError(titleErr);
      return;
    }

    const patch = {
      title: editTitle.trim() ? editTitle.trim() : null,
      url: editUrl.trim(),
    };

    if (editExpiryMode === "never") {
      patch.clear_expiration = true;
    } else if (editExpiryMode === "custom") {
      const expErr = validateCustomExpirationInput(editCustomMinutes);
      if (expErr) {
        setEditError(expErr);
        return;
      }
      patch.expires_in_minutes = Number.parseInt(editCustomMinutes.trim(), 10);
    } else if (editExpiryMode !== "unchanged") {
      patch.expires_in_minutes = Number.parseInt(editExpiryMode, 10);
    }

    setActionBusyCode(shortCode);
    try {
      const token = csrfToken || (await ensureCsrf());
      await updateOwnedLink(shortCode, patch, { csrfToken: token });
      setEditingCode(null);
      await loadLinks();
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        await handleSessionExpired();
        onNavigate("/login");
        return;
      }
      setEditError(err?.message || "Failed to update link.");
    } finally {
      setActionBusyCode(null);
    }
  };

  const handleToggleActive = async (item) => {
    const nextActive = item.status === "deactivated";
    setActionBusyCode(item.short_code);
    setError(null);
    try {
      const token = csrfToken || (await ensureCsrf());
      await updateOwnedLink(
        item.short_code,
        { is_active: nextActive },
        { csrfToken: token }
      );
      await loadLinks();
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        await handleSessionExpired();
        onNavigate("/login");
        return;
      }
      setError(err?.message || "Failed to update link state.");
    } finally {
      setActionBusyCode(null);
    }
  };

  const handleDelete = async (shortCode) => {
    setActionBusyCode(shortCode);
    setError(null);
    try {
      const token = csrfToken || (await ensureCsrf());
      await deleteOwnedLink(shortCode, { csrfToken: token });
      setConfirmDeleteCode(null);
      await loadLinks();
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        await handleSessionExpired();
        onNavigate("/login");
        return;
      }
      setError(err?.message || "Failed to delete link.");
    } finally {
      setActionBusyCode(null);
    }
  };

  const handleCopy = async (item) => {
    try {
      if (!navigator.clipboard?.writeText) {
        throw new Error("Clipboard unavailable");
      }
      await navigator.clipboard.writeText(item.short_url);
      setCopiedCode(item.short_code);
      setTimeout(() => setCopiedCode(null), 2000);
    } catch {
      setError("Could not copy automatically. Please copy the link manually.");
    }
  };

  const { counts } = linksData;

  return (
    <section aria-labelledby="dashboard-heading">
      <div className="dashboard-header">
        <div>
          <h1 id="dashboard-heading">My Links Dashboard</h1>
          <p className="field-hint">
            Account-owned links are stored privately in your account, separate from browser-local
            guest history. Deleting an owned link permanently disables redirects and keeps its
            alias reserved.
          </p>
        </div>

        <button
          type="button"
          className="action-btn primary-action-btn"
          onClick={() => setShowCreateForm((v) => !v)}
        >
          <Plus size={15} />
          {showCreateForm ? "Close" : "New Link"}
        </button>
      </div>

      <div className="stats-grid" aria-label="Owned link summary">
        <div className="stat-card">
          <span className="stat-label">Total</span>
          <strong className="stat-value">{counts.total}</strong>
        </div>
        <div className="stat-card">
          <span className="stat-label">Active</span>
          <strong className="stat-value stat-active">{counts.active}</strong>
        </div>
        <div className="stat-card">
          <span className="stat-label">Expired</span>
          <strong className="stat-value stat-expired">{counts.expired}</strong>
        </div>
        <div className="stat-card">
          <span className="stat-label">Deactivated</span>
          <strong className="stat-value stat-deactivated">{counts.deactivated}</strong>
        </div>
      </div>

      {showCreateForm && (
        <div className="account-block">
          <ShortenForm loading={creating} showTitle={true} onShorten={handleCreateOwned} />
        </div>
      )}

      <form className="filter-bar" onSubmit={handleSearchSubmit}>
        <div className="search-input-wrap">
          <label htmlFor="dashboard-search" className="sr-only">
            Search links
          </label>
          <input
            id="dashboard-search"
            type="search"
            maxLength={100}
            placeholder="Search by title, alias, or destination..."
            value={searchInput}
            onChange={(e) => setSearchInput(e.target.value)}
          />
          <button type="submit" className="action-btn">
            <Search size={14} />
            Search
          </button>
        </div>

        <div className="filter-selects">
          <label htmlFor="dashboard-status" className="sr-only">
            Filter by status
          </label>
          <select
            id="dashboard-status"
            value={statusFilter}
            onChange={(e) => {
              setStatusFilter(e.target.value);
              setPage(1);
            }}
          >
            <option value="all">All statuses</option>
            <option value="active">Active</option>
            <option value="expired">Expired</option>
            <option value="deactivated">Deactivated</option>
          </select>

          <label htmlFor="dashboard-sort" className="sr-only">
            Sort links
          </label>
          <select
            id="dashboard-sort"
            value={sortOption}
            onChange={(e) => {
              setSortOption(e.target.value);
              setPage(1);
            }}
          >
            <option value="created_at:desc">Newest created</option>
            <option value="created_at:asc">Oldest created</option>
            <option value="updated_at:desc">Recently updated</option>
            <option value="updated_at:asc">Least recently updated</option>
          </select>
        </div>
      </form>

      {error && (
        <div className="error-banner" role="alert">
          {error}
        </div>
      )}

      {loading ? (
        <p className="loading-state">Loading your links...</p>
      ) : linksData.items.length === 0 ? (
        <p className="history-empty">
          No owned links match the current filter. Create one using &ldquo;New Link&rdquo; or from
          the Shorten page while signed in.
        </p>
      ) : (
        <ul className="history-list" aria-label="Owned short links">
          {linksData.items.map((item) => {
            const busy = actionBusyCode === item.short_code;
            const isEditing = editingCode === item.short_code;
            const statusClass =
              item.status === "active"
                ? "badge-permanent"
                : item.status === "expired"
                ? "badge-expired"
                : "badge-deactivated";

            return (
              <li key={item.short_code} className="history-item">
                <div className="history-item-top">
                  <div>
                    {item.title && <div className="link-item-title">{item.title}</div>}
                    <div className="history-short-url">{item.short_url}</div>
                  </div>
                  <span className={`badge ${statusClass}`}>{item.status}</span>
                </div>

                <div className="history-dest">{item.original_url}</div>
                <div className="field-hint">
                  Created: {formatExpirationDateTime(item.created_at)}
                  {item.expires_at
                    ? ` · Expires: ${formatExpirationDateTime(item.expires_at)}`
                    : " · Permanent"}
                </div>

                <div className="history-item-actions">
                  <button type="button" className="action-btn" onClick={() => handleCopy(item)}>
                    {copiedCode === item.short_code ? <Check size={14} /> : <Copy size={14} />}
                    {copiedCode === item.short_code ? "Copied" : "Copy"}
                  </button>

                  <a
                    href={item.short_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="action-btn"
                  >
                    <ExternalLink size={14} />
                    Open
                  </a>

                  <button
                    type="button"
                    className="action-btn"
                    onClick={() =>
                      setQrOpenCode((prev) => (prev === item.short_code ? null : item.short_code))
                    }
                  >
                    <QrCode size={14} />
                    QR
                  </button>

                  <button
                    type="button"
                    className="action-btn"
                    onClick={() => onNavigate(`/analytics/${item.short_code}`)}
                  >
                    <BarChart3 size={14} />
                    Analytics
                  </button>

                  <button type="button" className="action-btn" onClick={() => startEditing(item)}>
                    <Edit3 size={14} />
                    Edit
                  </button>

                  <button
                    type="button"
                    className="action-btn"
                    disabled={busy}
                    onClick={() => handleToggleActive(item)}
                  >
                    {item.status === "deactivated" ? (
                      <>
                        <PlayCircle size={14} />
                        Reactivate
                      </>
                    ) : (
                      <>
                        <PauseCircle size={14} />
                        Deactivate
                      </>
                    )}
                  </button>

                  {confirmDeleteCode === item.short_code ? (
                    <span className="confirm-clear-group">
                      <button
                        type="button"
                        className="action-btn danger-btn"
                        disabled={busy}
                        onClick={() => handleDelete(item.short_code)}
                      >
                        Confirm delete
                      </button>
                      <button
                        type="button"
                        className="action-btn"
                        disabled={busy}
                        onClick={() => setConfirmDeleteCode(null)}
                      >
                        Cancel
                      </button>
                    </span>
                  ) : (
                    <button
                      type="button"
                      className="action-btn danger-btn"
                      disabled={busy}
                      onClick={() => setConfirmDeleteCode(item.short_code)}
                    >
                      <Trash2 size={14} />
                      Delete
                    </button>
                  )}
                </div>

                {qrOpenCode === item.short_code && (
                  <QRPreview
                    key={item.short_url}
                    shortUrl={item.short_url}
                    shortCode={item.short_code}
                    onStatusError={setError}
                  />
                )}

                {isEditing && (
                  <form
                    className="edit-link-form"
                    onSubmit={(e) => handleEditSubmit(e, item.short_code)}
                    noValidate
                  >
                    <div className="form-group">
                      <label htmlFor={`edit-title-${item.short_code}`}>Title (optional)</label>
                      <input
                        id={`edit-title-${item.short_code}`}
                        type="text"
                        maxLength={MAX_TITLE_LENGTH}
                        value={editTitle}
                        onChange={(e) => setEditTitle(e.target.value)}
                        disabled={busy}
                      />
                    </div>

                    <div className="form-group">
                      <label htmlFor={`edit-url-${item.short_code}`}>Destination URL</label>
                      <input
                        id={`edit-url-${item.short_code}`}
                        type="url"
                        value={editUrl}
                        onChange={(e) => setEditUrl(e.target.value)}
                        disabled={busy}
                        required
                      />
                    </div>

                    <div className="form-group">
                      <label htmlFor={`edit-expiry-${item.short_code}`}>Expiration</label>
                      <select
                        id={`edit-expiry-${item.short_code}`}
                        value={editExpiryMode}
                        onChange={(e) => setEditExpiryMode(e.target.value)}
                        disabled={busy}
                      >
                        <option value="unchanged">Keep current expiration</option>
                        <option value="never">Never expires</option>
                        <option value="60">1 hour from now</option>
                        <option value="1440">24 hours from now</option>
                        <option value="10080">7 days from now</option>
                        <option value="custom">Custom minutes from now</option>
                      </select>
                    </div>

                    {editExpiryMode === "custom" && (
                      <div className="form-group">
                        <label htmlFor={`edit-custom-exp-${item.short_code}`}>
                          Custom minutes (1 to {MAX_EXPIRATION_MINUTES})
                        </label>
                        <input
                          id={`edit-custom-exp-${item.short_code}`}
                          type="number"
                          min={1}
                          max={MAX_EXPIRATION_MINUTES}
                          value={editCustomMinutes}
                          onChange={(e) => setEditCustomMinutes(e.target.value)}
                          disabled={busy}
                        />
                      </div>
                    )}

                    {editError && (
                      <div className="error-banner" role="alert">
                        {editError}
                      </div>
                    )}

                    <div className="history-item-actions">
                      <button type="submit" className="action-btn primary-action-btn" disabled={busy}>
                        {busy ? "Saving..." : "Save changes"}
                      </button>
                      <button
                        type="button"
                        className="action-btn"
                        disabled={busy}
                        onClick={() => setEditingCode(null)}
                      >
                        Cancel
                      </button>
                    </div>
                  </form>
                )}
              </li>
            );
          })}
        </ul>
      )}

      {linksData.total_pages > 1 && (
        <div className="pagination-row" aria-label="Dashboard pagination">
          <button
            type="button"
            className="action-btn"
            disabled={page <= 1}
            onClick={() => setPage((p) => Math.max(1, p - 1))}
          >
            Previous
          </button>
          <span className="field-hint">
            Page {linksData.page} of {linksData.total_pages} ({linksData.total} matching)
          </span>
          <button
            type="button"
            className="action-btn"
            disabled={page >= linksData.total_pages}
            onClick={() => setPage((p) => p + 1)}
          >
            Next
          </button>
        </div>
      )}
    </section>
  );
}
