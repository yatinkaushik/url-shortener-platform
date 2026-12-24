import React, { useEffect, useState } from "react";
import {
  ArrowLeft,
  BarChart3,
  Bot,
  CalendarClock,
  Download,
  ExternalLink,
  MousePointerClick,
  Users,
} from "lucide-react";
import {
  ApiError,
  downloadAnalyticsExport,
  fetchAnalyticsOverview,
  fetchLinkAnalytics,
} from "../api/urlShortenerApi";
import { useAuth } from "../context/authState";
import { triggerTextDownload } from "../utils/exportHistory";
import { formatClicksCount, formatUtcBucketLabel } from "../utils/validation";
import AnalyticsTrendChart from "./AnalyticsTrendChart";
import {
  Alert,
  Badge,
  Button,
  Card,
  Checkbox,
  DataTable,
  EmptyState,
  PageHeader,
  Skeleton,
  StatCard,
} from "./ui";

const PRESETS = [
  { id: "24h", label: "Last 24h", days: 1, granularity: "hour" },
  { id: "7d", label: "Last 7d", days: 7, granularity: "day" },
  { id: "30d", label: "Last 30d", days: 30, granularity: "day" },
  { id: "90d", label: "Last 90d", days: 90, granularity: "day" },
];

function computePresetDates(presetId) {
  const now = new Date();
  const preset = PRESETS.find((p) => p.id === presetId) || PRESETS[1];
  if (preset.id === "24h") {
    const start = new Date(now.getTime() - 24 * 3600 * 1000);
    return {
      startDate: start.toISOString(),
      endDate: now.toISOString(),
      granularity: "hour",
    };
  }
  const end = now.toISOString().slice(0, 10);
  const startDt = new Date(
    Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate() - (preset.days - 1))
  );
  return {
    startDate: startDt.toISOString().slice(0, 10),
    endDate: end,
    granularity: "day",
  };
}

function BreakdownCard({ title, items }) {
  const maxVal = items.length ? Math.max(...items.map((x) => x.clicks), 1) : 1;
  const totalVal = items.reduce((acc, x) => acc + x.clicks, 0) || 1;
  return (
    <Card className="breakdown-card">
      <div className="breakdown-card-header">
        <h2 className="section-title">{title}</h2>
        {items.length > 0 && <span className="breakdown-meta">Share</span>}
      </div>
      {items.length === 0 ? (
        <p className="breakdown-empty">No data in this range.</p>
      ) : (
        <ul className="breakdown-list">
          {items.map((item) => {
            const pct = Math.round((item.clicks / totalVal) * 100);
            return (
              <li key={item.name} className="breakdown-item">
                <div className="breakdown-label-row">
                  <span className="breakdown-name">{item.name}</span>
                  <span className="breakdown-meta">
                    {formatClicksCount(item.clicks)} · {pct}%
                  </span>
                </div>
                <progress
                  className="breakdown-meter"
                  value={item.clicks}
                  max={maxVal}
                  aria-label={`${item.name}: ${formatClicksCount(item.clicks)}`}
                />
              </li>
            );
          })}
        </ul>
      )}
    </Card>
  );
}

export default function AnalyticsView({ shortCode = null, onNavigate }) {
  const { authenticated, loading: authLoading, handleSessionExpired } = useAuth();

  const [preset, setPreset] = useState("7d");
  const [customStart, setCustomStart] = useState(() => computePresetDates("7d").startDate);
  const [customEnd, setCustomEnd] = useState(() => computePresetDates("7d").endDate);
  const [appliedRange, setAppliedRange] = useState(() => computePresetDates("7d"));
  const [includeBots, setIncludeBots] = useState(true);

  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [exporting, setExporting] = useState(false);

  useEffect(() => {
    if (!authLoading && !authenticated) {
      onNavigate("/login");
    }
  }, [authLoading, authenticated, onNavigate]);

  useEffect(() => {
    if (!authenticated) return undefined;
    const controller = new AbortController();
    let active = true;
    const req = shortCode
      ? fetchLinkAnalytics(shortCode, { ...appliedRange, includeBots, signal: controller.signal })
      : fetchAnalyticsOverview({ ...appliedRange, includeBots, signal: controller.signal });

    req
      .then((res) => {
        if (active) {
          setError(null);
          setData(res);
        }
      })
      .catch(async (err) => {
        if (!active || (err instanceof DOMException && err.name === "AbortError")) return;
        if (err instanceof ApiError && err.status === 401) {
          await handleSessionExpired();
          onNavigate("/login");
          return;
        }
        setData(null);
        setError(err?.message || "Unable to load analytics right now.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => {
      active = false;
      controller.abort();
    };
  }, [appliedRange, authenticated, handleSessionExpired, includeBots, onNavigate, shortCode]);

  if (authLoading || !authenticated) {
    return (
      <div className="page-loading-stack" aria-label="Checking authentication">
        <Skeleton variant="card" />
        <Skeleton variant="row" />
      </div>
    );
  }

  const selectPreset = (nextPreset) => {
    setPreset(nextPreset);
    if (nextPreset !== "custom") {
      setLoading(true);
      const next = computePresetDates(nextPreset);
      setCustomStart(next.startDate.slice(0, 10));
      setCustomEnd(next.endDate.slice(0, 10));
      setAppliedRange(next);
    }
  };

  const applyCustomRange = (e) => {
    e.preventDefault();
    if (!customStart || !customEnd) {
      setError("Please select both start and end dates.");
      return;
    }
    setLoading(true);
    setAppliedRange({
      startDate: customStart,
      endDate: customEnd,
      granularity: "day",
    });
  };

  const handleExport = async (format) => {
    setExporting(true);
    setError(null);
    try {
      const out = await downloadAnalyticsExport({
        format,
        shortCode: shortCode || undefined,
        startDate: appliedRange.startDate,
        endDate: appliedRange.endDate,
        includeBots,
      });
      triggerTextDownload(out.text, out.contentType, out.filename);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        await handleSessionExpired();
        onNavigate("/login");
        return;
      }
      setError(err?.message || "Failed to export analytics.");
    } finally {
      setExporting(false);
    }
  };

  return (
    <section aria-labelledby="analytics-heading">
      {shortCode && (
        <div className="mb-3">
          <Button size="sm" onClick={() => onNavigate("/analytics")}>
            <ArrowLeft size={14} aria-hidden="true" />
            <span>All Link Analytics</span>
          </Button>
        </div>
      )}

      <PageHeader
        id="analytics-heading"
        icon={BarChart3}
        title={shortCode ? `Analytics: /${shortCode}` : "Analytics"}
        description={`Aggregated in UTC (~1–5s delay). Data retained for ${data?.retention_days || 90} days; unique counts are privacy-safe estimates.`}
        actions={
          <div className="export-actions">
            <Button
              size="sm"
              disabled={exporting || loading || Boolean(error)}
              onClick={() => handleExport("csv")}
            >
              <Download size={14} aria-hidden="true" />
              <span>Export CSV</span>
            </Button>
            <Button
              size="sm"
              disabled={exporting || loading || Boolean(error)}
              onClick={() => handleExport("json")}
            >
              <Download size={14} aria-hidden="true" />
              <span>Export JSON</span>
            </Button>
          </div>
        }
      />

      <div className="analytics-controls">
        <div className="analytics-controls-wrap">
          <div className="ui-segmented" role="group" aria-label="Date range presets">
            {PRESETS.map((p) => (
              <button
                key={p.id}
                type="button"
                className={`ui-seg-btn ${preset === p.id ? "is-active primary-action-btn" : ""}`}
                onClick={() => selectPreset(p.id)}
              >
                {p.label}
              </button>
            ))}
            <button
              type="button"
              className={`ui-seg-btn ${preset === "custom" ? "is-active primary-action-btn" : ""}`}
              onClick={() => selectPreset("custom")}
            >
              Custom
            </button>
          </div>
        </div>

        <Checkbox
          id="analytics-include-bots"
          label="Include detected bots / prefetch"
          checked={includeBots}
          onChange={(e) => {
            setLoading(true);
            setIncludeBots(e.target.checked);
          }}
        />
      </div>

      {preset === "custom" && (
        <Card className="custom-range-card">
          <form className="custom-range-form" onSubmit={applyCustomRange}>
            <div className="ui-field">
              <label htmlFor="analytics-start-date" className="ui-label">
                Start Date (UTC)
              </label>
              <input
                id="analytics-start-date"
                type="date"
                className="ui-input"
                value={customStart}
                onChange={(e) => setCustomStart(e.target.value)}
                required
              />
            </div>
            <div className="ui-field">
              <label htmlFor="analytics-end-date" className="ui-label">
                End Date (UTC)
              </label>
              <input
                id="analytics-end-date"
                type="date"
                className="ui-input"
                value={customEnd}
                onChange={(e) => setCustomEnd(e.target.value)}
                required
              />
            </div>
            <Button type="submit" variant="primary" className="primary-action-btn">
              Apply Range
            </Button>
          </form>
        </Card>
      )}

      {error && <Alert variant="error">{error}</Alert>}

      {loading ? (
        <div className="page-loading-stack" aria-label="Loading analytics">
          <div className="kpi-strip kpi-strip-4">
            <Skeleton variant="card" />
            <Skeleton variant="card" />
            <Skeleton variant="card" />
            <Skeleton variant="card" />
          </div>
          <Skeleton variant="card" />
        </div>
      ) : data ? (
        <>
          {shortCode && (
            <Card className="mb-4">
              <div className="history-item-top">
                <div>
                  {data.title && <div className="link-item-title">{data.title}</div>}
                  <a
                    href={data.short_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="table-short-url"
                  >
                    {data.short_url} <ExternalLink size={13} className="inline-icon" aria-hidden="true" />
                  </a>
                </div>
                <Badge
                  tone={
                    data.status === "active"
                      ? "active"
                      : data.status === "expired"
                        ? "danger"
                        : "warning"
                  }
                >
                  {data.status}
                </Badge>
              </div>
            </Card>
          )}

          <div className="kpi-strip kpi-strip-4">
            <StatCard
              label="Total clicks"
              value={data.total_clicks}
              valueTestId="analytics-total-clicks"
              hint={`${data.human_clicks.toLocaleString()} standard · ${data.bot_clicks.toLocaleString()} bot`}
              icon={MousePointerClick}
            />
            <StatCard
              label="Est. unique visitors"
              value={data.estimated_unique_visitors}
              valueTestId="analytics-unique-visitors"
              tone="active"
              tooltip="Estimated upper bound partitioned by UTC day using rotated HMAC digests. Raw visitor IPs are never stored."
              hint="UTC daily estimate"
              icon={Users}
            />
            <StatCard
              label="Daily average"
              value={data.daily_average_clicks}
              hint={includeBots ? "All clicks / day" : "Standard / day"}
              icon={CalendarClock}
            />
            <StatCard
              label={`Peak ${data.granularity === "hour" ? "hour" : "day"}`}
              value={data.peak_bucket ? data.peak_bucket.clicks : 0}
              hint={
                data.peak_bucket
                  ? `${formatUtcBucketLabel(data.peak_bucket.bucket_utc, data.granularity)}${data.granularity === "day" ? " (UTC)" : ""}`
                  : "No clicks yet"
              }
              icon={Bot}
            />
          </div>

          {data.total_clicks === 0 ? (
            <EmptyState
              icon={BarChart3}
              title="No redirects recorded yet"
              description="No eligible redirects have been recorded for this range. Pre-Phase-6 links accumulate analytics starting from Phase 6 onward."
            />
          ) : (
            <div className="analytics-sections-stack">
              <AnalyticsTrendChart
                timeseries={data.timeseries}
                granularity={data.granularity}
                title={`Click Trend (${data.granularity === "hour" ? "Hourly" : "Daily"})`}
              />

              <div className="analytics-breakdown-grid">
                <BreakdownCard title="Referrer Hosts" items={data.referrers} />
                <BreakdownCard title="Device Categories" items={data.devices} />
                <BreakdownCard title="Browsers" items={data.browsers} />
                <BreakdownCard title="Operating Systems" items={data.operating_systems} />
              </div>

              {!shortCode && data.top_links && (
                <div>
                  <div className="history-header-row mb-2">
                    <h2 className="section-title">Top Performing Owned Links</h2>
                    {data.deleted_links_included && (
                      <Badge tone="neutral">Deleted links included</Badge>
                    )}
                  </div>
                  {data.top_links.length === 0 ? (
                    <Card>
                      <p className="ui-hint">No link clicks in this period.</p>
                    </Card>
                  ) : (
                    <DataTable
                      ariaLabel="Top performing owned links"
                      caption="Top performing owned links by redirect count"
                      columns={[
                        { key: "code", label: "Short Link" },
                        { key: "title", label: "Title" },
                        { key: "clicks", label: "Redirects" },
                        { key: "unique", label: "Est. Unique" },
                      ]}
                    >
                      {data.top_links.map((item) => (
                        <tr key={item.short_code}>
                          <td>
                            <button
                              type="button"
                              className="link-inline-btn"
                              onClick={() => onNavigate(`/analytics/${item.short_code}`)}
                            >
                              /{item.short_code}
                            </button>
                          </td>
                          <td>
                            <span className="table-dest">{item.title || "—"}</span>
                          </td>
                          <td className="mono">{item.clicks.toLocaleString()}</td>
                          <td className="mono">{item.estimated_unique_visitors.toLocaleString()}</td>
                        </tr>
                      ))}
                    </DataTable>
                  )}
                </div>
              )}
            </div>
          )}
        </>
      ) : null}
    </section>
  );
}
