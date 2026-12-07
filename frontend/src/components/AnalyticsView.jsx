import React, { useEffect, useState } from "react";
import { ArrowLeft, BarChart3, Download } from "lucide-react";
import {
  ApiError,
  downloadAnalyticsExport,
  fetchAnalyticsOverview,
  fetchLinkAnalytics,
} from "../api/urlShortenerApi";
import { useAuth } from "../context/authState";
import { triggerTextDownload } from "../utils/exportHistory";
import { formatExpirationDateTime } from "../utils/validation";

function computePresetDates(preset) {
  const now = new Date();
  const endStr = now.toISOString().slice(0, 10);
  if (preset === "24h") {
    const start24 = new Date(now.getTime() - 24 * 3600 * 1000);
    return {
      startDate: start24.toISOString(),
      endDate: now.toISOString(),
      granularity: "hour",
    };
  }
  const daysBack = preset === "90d" ? 89 : preset === "30d" ? 29 : 6;
  const startDt = new Date(now.getTime() - daysBack * 86400 * 1000);
  return {
    startDate: startDt.toISOString().slice(0, 10),
    endDate: endStr,
    granularity: "day",
  };
}

function BreakdownSection({ title, items }) {
  const maxClicks = items.length ? Math.max(...items.map((i) => i.clicks), 1) : 1;
  return (
    <div className="analytics-card">
      <h3>{title}</h3>
      {items.length === 0 ? (
        <p className="field-hint">No traffic recorded in this window.</p>
      ) : (
        <ul className="breakdown-list">
          {items.map((item) => (
            <li key={item.name} className="breakdown-row">
              <div className="breakdown-meta">
                <span className="breakdown-name">{item.name}</span>
                <span className="breakdown-count">
                  {item.clicks} clicks ({item.estimated_unique_visitors} est. unique)
                </span>
              </div>
              <progress
                className="breakdown-meter"
                value={item.clicks}
                max={maxClicks}
                aria-label={`${item.name}: ${item.clicks} clicks`}
              />
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function ClickTrendSvgChart({ series, granularity }) {
  if (!series || series.length === 0) {
    return <p className="field-hint">No trend buckets available for the selected range.</p>;
  }
  const width = 600;
  const height = 160;
  const padX = 16;
  const padY = 16;
  const plotW = width - padX * 2;
  const plotH = height - padY * 2;
  const maxClicks = Math.max(...series.map((p) => p.clicks), 1);
  const slotW = plotW / series.length;
  const barW = Math.max(2, slotW * 0.72);

  return (
    <div className="chart-wrap">
      <svg
        viewBox={`0 0 ${width} ${height}`}
        className="chart-svg"
        role="img"
        aria-label={`Click trend bar chart across ${series.length} ${granularity} buckets`}
      >
        <title>Click Trend ({granularity})</title>
        <line
          x1={padX}
          y1={height - padY}
          x2={width - padX}
          y2={height - padY}
          className="chart-axis"
        />
        {series.map((point, idx) => {
          const barH = point.clicks > 0 ? Math.max(3, (point.clicks / maxClicks) * plotH) : 1;
          const x = padX + idx * slotW + (slotW - barW) / 2;
          const y = height - padY - barH;
          const label = new Date(point.bucket_utc).toLocaleString([], {
            dateStyle: "short",
            timeStyle: granularity === "hour" ? "short" : undefined,
          });
          return (
            <rect
              key={point.bucket_utc}
              x={x}
              y={y}
              width={barW}
              height={barH}
              rx={2}
              className={point.clicks > 0 ? "chart-bar" : "chart-bar-empty"}
            >
              <title>{`${label}: ${point.clicks} clicks (${point.estimated_unique_visitors} est. unique)`}</title>
            </rect>
          );
        })}
      </svg>
      <div className="chart-axis-labels">
        <span>{formatExpirationDateTime(series[0].bucket_utc)}</span>
        <span>Peak bucket: {Math.max(...series.map((p) => p.clicks), 0)} clicks</span>
        <span>{formatExpirationDateTime(series[series.length - 1].bucket_utc)}</span>
      </div>
    </div>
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
    let active = true;
    const req = shortCode
      ? fetchLinkAnalytics(shortCode, { ...appliedRange, includeBots })
      : fetchAnalyticsOverview({ ...appliedRange, includeBots });

    req
      .then((res) => {
        if (active) {
          setError(null);
          setData(res);
        }
      })
      .catch(async (err) => {
        if (!active) return;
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
    };
  }, [appliedRange, authenticated, handleSessionExpired, includeBots, onNavigate, shortCode]);

  if (authLoading || !authenticated) {
    return <p className="loading-state">Checking authentication...</p>;
  }

  const selectPreset = (nextPreset) => {
    setPreset(nextPreset);
    setLoading(true);
    if (nextPreset !== "custom") {
      const next = computePresetDates(nextPreset);
      setCustomStart(next.startDate.slice(0, 10));
      setCustomEnd(next.endDate.slice(0, 10));
      setAppliedRange(next);
    }
  };

  const handleApplyCustom = (e) => {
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
      <div className="dashboard-header">
        <div>
          {shortCode && (
            <button
              type="button"
              className="action-btn back-btn"
              onClick={() => onNavigate("/analytics")}
            >
              <ArrowLeft size={14} />
              All Link Analytics
            </button>
          )}
          <h1 id="analytics-heading">
            <BarChart3 size={20} className="inline-icon" />{" "}
            {shortCode ? `Analytics: /${shortCode}` : "Click Analytics Overview"}
          </h1>
          <p className="field-hint">
            Processed asynchronously via Redis Streams (typical delay ~1–5s). Events are retained
            for {data?.retention_days ?? 90} days; totals cover the selected retained range.
          </p>
        </div>

        <div className="export-actions">
          <button
            type="button"
            className="action-btn"
            disabled={exporting || loading}
            onClick={() => handleExport("csv")}
          >
            <Download size={14} />
            Export CSV
          </button>
          <button
            type="button"
            className="action-btn"
            disabled={exporting || loading}
            onClick={() => handleExport("json")}
          >
            <Download size={14} />
            Export JSON
          </button>
        </div>
      </div>

      <div className="analytics-controls">
        <div className="date-preset-row" role="group" aria-label="Date range presets">
          {[
            ["24h", "Last 24h"],
            ["7d", "Last 7d"],
            ["30d", "Last 30d"],
            ["90d", "Last 90d"],
            ["custom", "Custom"],
          ].map(([key, label]) => (
            <button
              key={key}
              type="button"
              className={`action-btn ${preset === key ? "primary-action-btn" : ""}`}
              onClick={() => selectPreset(key)}
            >
              {label}
            </button>
          ))}
        </div>

        <label className="toggle-label" htmlFor="analytics-include-bots">
          <input
            id="analytics-include-bots"
            type="checkbox"
            checked={includeBots}
            onChange={(e) => {
              setLoading(true);
              setIncludeBots(e.target.checked);
            }}
          />
          <span>Include detected bots / prefetch</span>
        </label>
      </div>

      {preset === "custom" && (
        <form className="filter-bar custom-range-form" onSubmit={handleApplyCustom}>
          <div className="filter-selects">
            <div>
              <label htmlFor="analytics-start-date">Start Date (UTC)</label>
              <input
                id="analytics-start-date"
                type="date"
                value={customStart.slice(0, 10)}
                onChange={(e) => setCustomStart(e.target.value)}
              />
            </div>
            <div>
              <label htmlFor="analytics-end-date">End Date (UTC)</label>
              <input
                id="analytics-end-date"
                type="date"
                value={customEnd.slice(0, 10)}
                onChange={(e) => setCustomEnd(e.target.value)}
              />
            </div>
          </div>
          <button type="submit" className="action-btn primary-action-btn">
            Apply Range
          </button>
        </form>
      )}

      {error && (
        <div className="error-banner" role="alert">
          {error}
        </div>
      )}

      {loading ? (
        <p className="loading-state">Loading analytics...</p>
      ) : data ? (
        <>
          <div className="stats-grid" aria-label="Analytics summary">
            <div className="stat-card">
              <span className="stat-label">Total Redirects</span>
              <strong className="stat-value" data-testid="analytics-total-clicks">
                {data.total_clicks}
              </strong>
              <span className="field-hint">
                {data.human_clicks} standard · {data.bot_clicks} bot/prefetch
              </span>
            </div>
            <div className="stat-card">
              <span className="stat-label">Est. Unique Visitors</span>
              <strong className="stat-value stat-active" data-testid="analytics-unique-visitors">
                {data.estimated_unique_visitors}
              </strong>
              <span className="field-hint">Daily-rotated HMAC estimate</span>
            </div>
            <div className="stat-card">
              <span className="stat-label">Daily Average</span>
              <strong className="stat-value">{data.daily_average_clicks}</strong>
              <span className="field-hint">Clicks / day</span>
            </div>
            <div className="stat-card">
              <span className="stat-label">Peak {data.granularity === "hour" ? "Hour" : "Day"}</span>
              <strong className="stat-value">{data.peak_bucket ? data.peak_bucket.clicks : 0}</strong>
              <span className="field-hint">
                {data.peak_bucket ? formatExpirationDateTime(data.peak_bucket.bucket_utc) : "No traffic"}
              </span>
            </div>
          </div>

          <div className="analytics-card trend-card">
            <h2>Click Trend ({data.granularity === "hour" ? "Hourly" : "Daily"})</h2>
            <ClickTrendSvgChart series={data.timeseries} granularity={data.granularity} />
          </div>

          {data.total_clicks === 0 && (
            <div className="info-banner" role="status">
              No eligible redirects have been recorded for this window yet. Note: missing, expired,
              deactivated, deleted, and HEAD requests are excluded, and privacy policies may omit
              referrer headers.
            </div>
          )}

          <div className="analytics-grid">
            <BreakdownSection title="Referrer Hosts" items={data.referrers} />
            <BreakdownSection title="Device Categories" items={data.devices} />
            <BreakdownSection title="Browsers" items={data.browsers} />
            <BreakdownSection title="Operating Systems" items={data.operating_systems} />
          </div>

          {!shortCode && data.top_links && (
            <div className="analytics-card trend-card">
              <h2>Top Performing Owned Links</h2>
              {data.top_links.length === 0 ? (
                <p className="field-hint">No link clicks recorded yet.</p>
              ) : (
                <ul className="breakdown-list">
                  {data.top_links.map((tl) => (
                    <li key={tl.short_code} className="top-link-row">
                      <div>
                        <button
                          type="button"
                          className="link-inline-btn"
                          onClick={() => onNavigate(`/analytics/${tl.short_code}`)}
                        >
                          /{tl.short_code}
                        </button>
                        {tl.title && <span className="field-hint"> · {tl.title}</span>}
                      </div>
                      <span>
                        {tl.clicks} clicks ({tl.estimated_unique_visitors} est. unique)
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
        </>
      ) : null}
    </section>
  );
}
