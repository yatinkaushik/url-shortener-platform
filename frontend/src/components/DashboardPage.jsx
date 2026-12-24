import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity,
  BarChart3,
  Check,
  Clock,
  Copy,
  Edit3,
  ExternalLink,
  FolderKanban,
  LayoutDashboard,
  Link2,
  MousePointerClick,
  PauseCircle,
  PlayCircle,
  Plus,
  QrCode,
  Search,
  Trash2,
  Users,
} from "lucide-react";
import {
  ApiError,
  createShortUrl,
  deleteOwnedLink,
  fetchAnalyticsOverview,
  fetchOwnedLinks,
  updateOwnedLink,
} from "../api/urlShortenerApi";
import { useAuth } from "../context/authState";
import { useMediaQuery } from "../hooks/useMediaQuery";
import {
  MAX_EXPIRATION_MINUTES,
  MAX_TITLE_LENGTH,
  formatClicksCount,
  formatExpirationDateTime,
  validateCustomExpirationInput,
  validateDestinationUrlInput,
  validateTitleInput,
} from "../utils/validation";
import AnalyticsTrendChart from "./AnalyticsTrendChart";
import QRPreview from "./QRPreview";
import ShortenForm from "./ShortenForm";
import {
  Alert,
  Badge,
  Button,
  Card,
  ConfirmationDialog,
  DataTable,
  Dialog,
  EmptyState,
  Input,
  PageHeader,
  Pagination,
  SearchInput,
  Select,
  Skeleton,
  StatCard,
} from "./ui";

function getStatusBadgeTone(status) {
  if (status === "active") return "active";
  if (status === "expired") return "danger";
  return "warning";
}

function getLegacyStatusClass(status) {
  if (status === "active") return "badge-permanent";
  if (status === "expired") return "badge-expired";
  return "badge-deactivated";
}

export default function DashboardPage({ mode = "overview", onNavigate, onNotify }) {
  const { authenticated, loading: authLoading, csrfToken, ensureCsrf, handleSessionExpired } =
    useAuth();
  const isMobile = useMediaQuery("(max-width: 1023px)");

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

  const [overviewAnalytics, setOverviewAnalytics] = useState(null);
  const [analyticsDegraded, setAnalyticsDegraded] = useState(false);

  const [page, setPage] = useState(1);
  const [searchInput, setSearchInput] = useState("");
  const [searchQuery, setSearchQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState("all");
  const [sortOption, setSortOption] = useState("created_at:desc");

  const [showCreateForm, setShowCreateForm] = useState(false);
  const [creating, setCreating] = useState(false);

  const [copiedCode, setCopiedCode] = useState(null);
  const [qrItem, setQrItem] = useState(null);
  const [editingItem, setEditingItem] = useState(null);
  const [editTitle, setEditTitle] = useState("");
  const [editUrl, setEditUrl] = useState("");
  const [editExpiryMode, setEditExpiryMode] = useState("unchanged");
  const [editCustomMinutes, setEditCustomMinutes] = useState("");
  const [editError, setEditError] = useState(null);
  const [actionBusyCode, setActionBusyCode] = useState(null);
  const [confirmDeleteItem, setConfirmDeleteItem] = useState(null);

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

  const tableColumns = useMemo(
    () => [
      { key: "link", label: "Short Link" },
      { key: "dest", label: "Destination" },
      { key: "status", label: "Status" },
      { key: "dates", label: "Created / Expires" },
      { key: "actions", label: "Actions", srOnly: true },
    ],
    []
  );

  // Debounce incremental typing so rapid keystrokes avoid spamming /api/v1/links
  useEffect(() => {
    if (searchInput === searchQuery) return undefined;
    const timer = window.setTimeout(() => {
      setPage(1);
      setSearchQuery(searchInput);
    }, 250);
    return () => window.clearTimeout(timer);
  }, [searchInput, searchQuery]);

  useEffect(() => {
    if (!authenticated) return undefined;
    const controller = new AbortController();
    let active = true;
    const [sortBy, sortOrder] = sortOption.split(":");
    fetchOwnedLinks({
      page,
      pageSize: 10,
      search: searchQuery,
      status: statusFilter,
      sortBy,
      sortOrder,
      signal: controller.signal,
    })
      .then((data) => {
        if (active) {
          setError(null);
          setLinksData(data);
        }
      })
      .catch(async (err) => {
        if (!active || (err instanceof DOMException && err.name === "AbortError")) return;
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
      controller.abort();
    };
  }, [authenticated, handleSessionExpired, onNavigate, page, searchQuery, sortOption, statusFilter]);

  useEffect(() => {
    if (!authenticated || mode !== "overview") return undefined;
    const controller = new AbortController();
    let active = true;
    fetchAnalyticsOverview({ granularity: "day", includeBots: true, signal: controller.signal })
      .then((res) => {
        if (active) {
          setOverviewAnalytics(res);
          setAnalyticsDegraded(false);
        }
      })
      .catch((err) => {
        if (!active || (err instanceof DOMException && err.name === "AbortError")) return;
        setOverviewAnalytics(null);
        setAnalyticsDegraded(true);
      });
    return () => {
      active = false;
      controller.abort();
    };
  }, [authenticated, mode]);

  if (authLoading || !authenticated) {
    return (
      <div className="page-loading-stack" aria-label="Checking authentication">
        <Skeleton variant="card" />
        <Skeleton variant="row" />
        <Skeleton variant="row" />
      </div>
    );
  }

  const handleSearchSubmit = (e) => {
    e.preventDefault();
    setLoading(true);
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
      onNotify?.("Short link created and added to your account.");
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
    setEditingItem(item);
    setEditTitle(item.title || "");
    setEditUrl(item.original_url);
    setEditExpiryMode("unchanged");
    setEditCustomMinutes("");
    setEditError(null);
  };

  const handleEditSubmit = async (e) => {
    e.preventDefault();
    if (!editingItem) return;
    const shortCode = editingItem.short_code;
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
      setEditingItem(null);
      onNotify?.(`Updated /${shortCode}.`);
      await loadLinks();
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        await handleSessionExpired();
        onNavigate("/login");
        return;
      }
      setEditError(err?.message || "Unable to update link.");
    } finally {
      setActionBusyCode(null);
    }
  };

  const handleToggleActive = async (item) => {
    setActionBusyCode(item.short_code);
    setError(null);
    try {
      const token = csrfToken || (await ensureCsrf());
      await updateOwnedLink(
        item.short_code,
        { is_active: item.status === "deactivated" },
        { csrfToken: token }
      );
      onNotify?.(
        item.status === "deactivated"
          ? `Reactivated /${item.short_code}.`
          : `Deactivated /${item.short_code}.`
      );
      await loadLinks();
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        await handleSessionExpired();
        onNavigate("/login");
        return;
      }
      setError(err?.message || "Unable to update link status.");
    } finally {
      setActionBusyCode(null);
    }
  };

  const handleDelete = async (item) => {
    if (!item) return;
    setActionBusyCode(item.short_code);
    setError(null);
    try {
      const token = csrfToken || (await ensureCsrf());
      await deleteOwnedLink(item.short_code, { csrfToken: token });
      setConfirmDeleteItem(null);
      onNotify?.(`Deleted /${item.short_code}.`);
      await loadLinks();
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        await handleSessionExpired();
        onNavigate("/login");
        return;
      }
      setError(err?.message || "Unable to delete link.");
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
      onNotify?.(`Copied ${item.short_url} to clipboard.`);
      setTimeout(() => setCopiedCode(null), 2000);
    } catch {
      setError("Could not copy link automatically.");
    }
  };

  const { counts } = linksData;
  const isOverview = mode === "overview";

  return (
    <section aria-labelledby="dashboard-heading">
      <PageHeader
        id="dashboard-heading"
        icon={isOverview ? LayoutDashboard : FolderKanban}
        title="My Links"
        description={
          isOverview
            ? "Manage and track your account links."
            : "Search, edit, deactivate, or delete your account links."
        }
        actions={
          <>
            {isOverview && (
              <Button size="sm" onClick={() => onNavigate("/analytics")}>
                <BarChart3 size={15} aria-hidden="true" />
                <span>Full Analytics</span>
              </Button>
            )}
            <Button
              variant="primary"
              size="sm"
              onClick={() => setShowCreateForm((v) => !v)}
            >
              <Plus size={15} aria-hidden="true" />
              <span>{showCreateForm ? "Close" : "New Link"}</span>
            </Button>
          </>
        }
      />

      {isOverview && (
        <>
          <div
            className={`kpi-strip ${overviewAnalytics ? "kpi-strip-6" : "kpi-strip-overview-4"}`}
            aria-label="Owned link summary"
          >
            <StatCard label="Total links" value={counts.total} icon={Link2} />
            <StatCard label="Active" value={counts.active} tone="active" icon={Activity} />
            <StatCard label="Expired" value={counts.expired} tone="danger" icon={Clock} />
            <StatCard
              label="Deactivated"
              value={counts.deactivated}
              tone="warning"
              icon={PauseCircle}
            />
            {overviewAnalytics && (
              <>
                <StatCard
                  label="Clicks (7 days)"
                  value={overviewAnalytics.total_clicks}
                  tooltip={`Eligible redirects in the last 7 days. Events are retained for ${overviewAnalytics.retention_days} days (~1–5s processing delay).`}
                  icon={MousePointerClick}
                />
                <StatCard
                  label="Est. unique visitors (7 days)"
                  value={overviewAnalytics.estimated_unique_visitors}
                  tooltip="Estimated upper bound using daily UTC-rotated HMAC visitor digests. Raw visitor IPs are never stored."
                  icon={Users}
                />
              </>
            )}
          </div>

          {analyticsDegraded && (
            <Alert variant="warning">
              Recent analytics summary is currently unavailable; link creation and management
              continue normally.
            </Alert>
          )}

          {overviewAnalytics && overviewAnalytics.total_clicks > 0 && (
            <div className="overview-analytics-grid">
              <AnalyticsTrendChart
                timeseries={overviewAnalytics.timeseries}
                granularity={overviewAnalytics.granularity}
                title="7-Day Redirect Activity"
                compact
              />

              <Card className="breakdown-card">
                <div className="breakdown-card-header">
                  <h2 className="section-title">Top Links (7d)</h2>
                  <button
                    type="button"
                    className="link-inline-btn"
                    onClick={() => onNavigate("/analytics")}
                  >
                    View all
                  </button>
                </div>
                {overviewAnalytics.top_links.length === 0 ? (
                  <p className="breakdown-empty">No link clicks recorded yet in the selected period.</p>
                ) : (
                  <ul className="breakdown-list">
                    {overviewAnalytics.top_links.slice(0, 5).map((item) => (
                      <li key={item.short_code} className="breakdown-item">
                        <div className="breakdown-label-row">
                          <button
                            type="button"
                            className="link-inline-btn"
                            onClick={() => onNavigate(`/analytics/${item.short_code}`)}
                          >
                            /{item.short_code}
                          </button>
                          <span className="breakdown-meta">
                            {formatClicksCount(item.clicks)} ({item.estimated_unique_visitors} est.)
                          </span>
                        </div>
                        {item.title && <div className="ui-hint">{item.title}</div>}
                      </li>
                    ))}
                  </ul>
                )}
              </Card>
            </div>
          )}
        </>
      )}

      {showCreateForm && (
        <Card className="mb-4">
          <h2 className="section-title mb-4">Create Account Link</h2>
          <ShortenForm
            loading={creating}
            showTitle={true}
            defaultOptionsOpen={true}
            onShorten={handleCreateOwned}
          />
        </Card>
      )}

      <form className="filter-bar" onSubmit={handleSearchSubmit}>
        <div className="search-input-wrap">
          <SearchInput
            id="dashboard-search"
            label="Search links"
            placeholder="Search by title, alias, or destination..."
            value={searchInput}
            onChange={(e) => setSearchInput(e.target.value)}
          />
          <Button type="submit">
            <Search size={14} aria-hidden="true" />
            <span>Search</span>
          </Button>
        </div>

        <div className="filter-selects">
          <label htmlFor="dashboard-status" className="sr-only">
            Filter by status
          </label>
          <select
            id="dashboard-status"
            className="ui-select"
            value={statusFilter}
            onChange={(e) => {
              setLoading(true);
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
            className="ui-select"
            value={sortOption}
            onChange={(e) => {
              setLoading(true);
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
        <Alert variant="error" className="mt-4">
          {error}
        </Alert>
      )}

      {loading ? (
        <div className="page-loading-stack" aria-label="Loading your links">
          <Skeleton variant="row" />
          <Skeleton variant="row" />
          <Skeleton variant="row" />
        </div>
      ) : linksData.items.length === 0 ? (
        <EmptyState
          icon={Link2}
          title={searchQuery || statusFilter !== "all" ? "No matching links" : "No owned links yet"}
          description="No owned links match the current filter. Create one using New Link or from the Shorten page while signed in."
          action={
            <Button size="sm" variant="primary" onClick={() => setShowCreateForm(true)}>
              <Plus size={14} aria-hidden="true" />
              Create short link
            </Button>
          }
        />
      ) : isMobile ? (
        <ul className="history-list" aria-label="Owned short links">
          {linksData.items.map((item) => {
            const busy = actionBusyCode === item.short_code;
            return (
              <li key={item.short_code} className="history-item">
                <div className="history-item-top">
                  <div>
                    {item.title && <div className="link-item-title">{item.title}</div>}
                    <a
                      href={item.short_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="history-short-url"
                      title={item.short_url}
                    >
                      /{item.short_code}
                    </a>
                  </div>
                  <Badge
                    tone={getStatusBadgeTone(item.status)}
                    className={getLegacyStatusClass(item.status)}
                  >
                    {item.status}
                  </Badge>
                </div>

                <div className="history-dest">{item.original_url}</div>
                <div className="ui-hint">
                  Created: {formatExpirationDateTime(item.created_at)}
                  {item.expires_at
                    ? ` · Expires: ${formatExpirationDateTime(item.expires_at)}`
                    : " · Permanent"}
                </div>

                <div className="history-item-actions">
                  <Button size="sm" copied={copiedCode === item.short_code} onClick={() => handleCopy(item)}>
                    {copiedCode === item.short_code ? <Check size={14} aria-hidden="true" /> : <Copy size={14} aria-hidden="true" />}
                    {copiedCode === item.short_code ? "Copied" : "Copy"}
                  </Button>
                  <a
                    href={item.short_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="ui-btn ui-btn-sm"
                  >
                    <ExternalLink size={14} aria-hidden="true" />
                    Open
                  </a>
                  <Button size="sm" onClick={() => setQrItem(item)}>
                    <QrCode size={14} aria-hidden="true" />
                    QR
                  </Button>
                  <Button size="sm" onClick={() => onNavigate(`/analytics/${item.short_code}`)}>
                    <BarChart3 size={14} aria-hidden="true" />
                    Analytics
                  </Button>
                  <Button size="sm" onClick={() => startEditing(item)}>
                    <Edit3 size={14} aria-hidden="true" />
                    Edit
                  </Button>
                  <Button size="sm" disabled={busy} onClick={() => handleToggleActive(item)}>
                    {item.status === "deactivated" ? (
                      <>
                        <PlayCircle size={14} aria-hidden="true" />
                        Reactivate
                      </>
                    ) : (
                      <>
                        <PauseCircle size={14} aria-hidden="true" />
                        Deactivate
                      </>
                    )}
                  </Button>
                  <Button
                    size="sm"
                    variant="danger"
                    disabled={busy}
                    onClick={() => setConfirmDeleteItem(item)}
                  >
                    <Trash2 size={14} aria-hidden="true" />
                    Delete
                  </Button>
                </div>
              </li>
            );
          })}
        </ul>
      ) : (
        <DataTable
          ariaLabel="Owned short links"
          caption="Account-owned short links"
          columns={tableColumns}
        >
          {linksData.items.map((item) => {
            const busy = actionBusyCode === item.short_code;
            return (
              <tr key={item.short_code}>
                <td>
                  <div className="link-cell">
                    {item.title && (
                      <div className="link-item-title" title={item.title}>
                        {item.title}
                      </div>
                    )}
                    <a
                      href={item.short_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="table-short-url"
                      title={item.short_url}
                    >
                      /{item.short_code}
                    </a>
                  </div>
                </td>
                <td>
                  <span className="table-dest" title={item.original_url}>
                    {item.original_url}
                  </span>
                </td>
                <td>
                  <Badge
                    tone={getStatusBadgeTone(item.status)}
                    className={getLegacyStatusClass(item.status)}
                  >
                    {item.status}
                  </Badge>
                </td>
                <td>
                  <div className="table-date">{formatExpirationDateTime(item.created_at)}</div>
                  <div className="table-date">
                    {item.expires_at
                      ? `Exp ${formatExpirationDateTime(item.expires_at)}`
                      : "Permanent"}
                  </div>
                </td>
                <td>
                  <div className="table-actions">
                    <button
                      type="button"
                      className={`ui-icon-btn ${copiedCode === item.short_code ? "ui-btn-copied" : ""}`}
                      title={copiedCode === item.short_code ? "Copied" : "Copy"}
                      aria-label={copiedCode === item.short_code ? "Copied" : "Copy"}
                      onClick={() => handleCopy(item)}
                    >
                      {copiedCode === item.short_code ? (
                        <Check size={14} aria-hidden="true" />
                      ) : (
                        <Copy size={14} aria-hidden="true" />
                      )}
                    </button>
                    <button
                      type="button"
                      className="ui-icon-btn"
                      title="QR"
                      aria-label="QR"
                      onClick={() => setQrItem(item)}
                    >
                      <QrCode size={14} aria-hidden="true" />
                    </button>
                    <button
                      type="button"
                      className="ui-icon-btn"
                      title="Analytics"
                      aria-label="Analytics"
                      onClick={() => onNavigate(`/analytics/${item.short_code}`)}
                    >
                      <BarChart3 size={14} aria-hidden="true" />
                    </button>
                    <button
                      type="button"
                      className="ui-icon-btn"
                      title="Edit"
                      aria-label="Edit"
                      onClick={() => startEditing(item)}
                    >
                      <Edit3 size={14} aria-hidden="true" />
                    </button>
                    <button
                      type="button"
                      className="ui-icon-btn"
                      disabled={busy}
                      title={item.status === "deactivated" ? "Reactivate" : "Deactivate"}
                      aria-label={item.status === "deactivated" ? "Reactivate" : "Deactivate"}
                      onClick={() => handleToggleActive(item)}
                    >
                      {item.status === "deactivated" ? (
                        <PlayCircle size={14} aria-hidden="true" />
                      ) : (
                        <PauseCircle size={14} aria-hidden="true" />
                      )}
                    </button>
                    <button
                      type="button"
                      className="ui-icon-btn ui-icon-btn-danger"
                      disabled={busy}
                      title="Delete"
                      aria-label="Delete"
                      onClick={() => setConfirmDeleteItem(item)}
                    >
                      <Trash2 size={14} aria-hidden="true" />
                    </button>
                  </div>
                </td>
              </tr>
            );
          })}
        </DataTable>
      )}

      <Pagination
        page={linksData.page}
        totalPages={linksData.total_pages}
        totalItems={linksData.total}
        itemLabel="matching"
        onPageChange={(nextPage) => {
          setLoading(true);
          setPage(nextPage);
        }}
      />

      <Dialog
        open={Boolean(qrItem)}
        title={qrItem ? `QR Code for /${qrItem.short_code}` : "QR Code"}
        description={qrItem ? `Share or download QR assets for ${qrItem.short_url}.` : ""}
        onClose={() => setQrItem(null)}
      >
        {qrItem && (
          <QRPreview
            key={`dash-qr-${qrItem.short_url}`}
            shortUrl={qrItem.short_url}
            shortCode={qrItem.short_code}
            large
          />
        )}
      </Dialog>

      <Dialog
        open={Boolean(editingItem)}
        title={editingItem ? `Edit /${editingItem.short_code}` : "Edit Link"}
        description="Short codes are immutable. Update title, destination URL, or expiration window."
        onClose={() => setEditingItem(null)}
      >
        {editingItem && (
          <form onSubmit={handleEditSubmit} noValidate>
            <Input
              id={`edit-title-${editingItem.short_code}`}
              label="Title"
              optional
              type="text"
              maxLength={MAX_TITLE_LENGTH}
              value={editTitle}
              onChange={(e) => setEditTitle(e.target.value)}
              disabled={actionBusyCode === editingItem.short_code}
            />

            <Input
              id={`edit-url-${editingItem.short_code}`}
              label="Destination URL"
              type="url"
              value={editUrl}
              onChange={(e) => setEditUrl(e.target.value)}
              disabled={actionBusyCode === editingItem.short_code}
              required
            />

            <Select
              id={`edit-expiry-${editingItem.short_code}`}
              label="Expiration"
              value={editExpiryMode}
              onChange={(e) => setEditExpiryMode(e.target.value)}
              disabled={actionBusyCode === editingItem.short_code}
            >
              <option value="unchanged">Keep current expiration</option>
              <option value="never">Never expires</option>
              <option value="60">1 hour from now</option>
              <option value="1440">24 hours from now</option>
              <option value="10080">7 days from now</option>
              <option value="custom">Custom minutes from now</option>
            </Select>

            {editExpiryMode === "custom" && (
              <Input
                id={`edit-custom-exp-${editingItem.short_code}`}
                label={`Custom minutes (1 to ${MAX_EXPIRATION_MINUTES})`}
                type="number"
                min={1}
                max={MAX_EXPIRATION_MINUTES}
                value={editCustomMinutes}
                onChange={(e) => setEditCustomMinutes(e.target.value)}
                disabled={actionBusyCode === editingItem.short_code}
              />
            )}

            {editError && <Alert variant="error">{editError}</Alert>}

            <div className="ui-dialog-actions">
              <Button
                disabled={actionBusyCode === editingItem.short_code}
                onClick={() => setEditingItem(null)}
              >
                Cancel
              </Button>
              <Button
                type="submit"
                variant="primary"
                disabled={actionBusyCode === editingItem.short_code}
              >
                {actionBusyCode === editingItem.short_code ? "Saving..." : "Save changes"}
              </Button>
            </div>
          </form>
        )}
      </Dialog>

      <ConfirmationDialog
        open={Boolean(confirmDeleteItem)}
        title={confirmDeleteItem ? `Delete /${confirmDeleteItem.short_code}?` : "Delete link?"}
        description="Deleting an owned link immediately stops redirects and keeps this alias permanently reserved against future reuse."
        confirmLabel="Confirm delete"
        destructive
        busy={Boolean(confirmDeleteItem && actionBusyCode === confirmDeleteItem.short_code)}
        onConfirm={() => handleDelete(confirmDeleteItem)}
        onClose={() => setConfirmDeleteItem(null)}
      />
    </section>
  );
}
