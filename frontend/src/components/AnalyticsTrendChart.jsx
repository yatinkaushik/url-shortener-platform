import React, { useMemo, useState } from "react";
import { formatClicksCount, formatUtcBucketLabel } from "../utils/validation";
import { Card } from "./ui";

export default function AnalyticsTrendChart({
  timeseries = [],
  granularity = "day",
  title = "Click Trend",
  compact = false,
}) {
  const [activeIndex, setActiveIndex] = useState(null);

  const viewWidth = compact ? 720 : 960;
  const viewHeight = compact ? 190 : 240;
  const leftPad = 42;
  const rightPad = 14;
  const topPad = 16;
  const bottomPad = 20;
  const plotW = viewWidth - leftPad - rightPad;
  const plotH = viewHeight - topPad - bottomPad;

  const { maxClicks, gridLines, totalInSeries, slotW, barW } = useMemo(() => {
    const maxVal = timeseries.length ? Math.max(1, ...timeseries.map((pt) => pt.clicks)) : 1;
    const mid = Math.ceil(maxVal / 2);
    const total = timeseries.reduce((acc, pt) => acc + pt.clicks, 0);
    const slot = plotW / Math.max(1, timeseries.length);
    const bar = Math.max(6, Math.min(34, slot * 0.52));
    return {
      maxClicks: maxVal,
      totalInSeries: total,
      slotW: slot,
      barW: bar,
      gridLines: [
        { val: maxVal, y: topPad },
        { val: mid, y: topPad + plotH * 0.5 },
        { val: 0, y: topPad + plotH },
      ],
    };
  }, [plotH, plotW, timeseries]);

  if (!timeseries.length) {
    return null;
  }

  const activePoint =
    activeIndex !== null && timeseries[activeIndex] ? timeseries[activeIndex] : null;
  const formatBucket = (iso) => formatUtcBucketLabel(iso, granularity);

  return (
    <Card className={`chart-card ${compact ? "chart-card-compact" : ""}`}>
      <div className="chart-header-row">
        <div>
          <h2 className="section-title">{title}</h2>
          <p className="ui-hint" aria-live="polite">
            {activePoint
              ? `${formatBucket(activePoint.bucket_utc)}${granularity === "day" ? " UTC" : ""}: ${formatClicksCount(activePoint.clicks)} (${activePoint.estimated_unique_visitors} est. unique)`
              : `${totalInSeries.toLocaleString()} total clicks in range. Hover bars for details.`}
          </p>
        </div>

        <div className="chart-legend" aria-hidden="true">
          <span className="chart-legend-swatch" />
          <span>{granularity === "hour" ? "Hourly (UTC)" : "Daily (UTC)"}</span>
        </div>
      </div>

      <svg
        viewBox={`0 0 ${viewWidth} ${viewHeight}`}
        preserveAspectRatio="xMidYMid meet"
        role="img"
        aria-label={`Click trend bar chart (${granularity}) showing ${totalInSeries} total clicks`}
        className="analytics-svg-chart"
      >
        {gridLines.map((gl, idx) => (
          <g key={`${gl.val}-${idx}`}>
            <line
              x1={leftPad}
              y1={gl.y}
              x2={viewWidth - rightPad}
              y2={gl.y}
              className="chart-grid-line"
            />
            <text
              x={leftPad - 8}
              y={gl.y + 4}
              textAnchor="end"
              className="chart-axis-text"
            >
              {gl.val}
            </text>
          </g>
        ))}

        {timeseries.map((pt, idx) => {
          const heightPx = pt.clicks === 0 ? 2 : Math.max(4, (pt.clicks / maxClicks) * plotH);
          const x = leftPad + idx * slotW + (slotW - barW) / 2;
          const y = topPad + plotH - heightPx;
          const bucketText = `${formatBucket(pt.bucket_utc)}${granularity === "day" ? " UTC" : ""}`;
          const label = `${bucketText}: ${formatClicksCount(pt.clicks)}, ${pt.estimated_unique_visitors} est. unique`;
          const isZero = pt.clicks === 0;
          const isSelected = activeIndex === idx;
          return (
            <rect
              key={pt.bucket_utc}
              x={Number(x.toFixed(2))}
              y={Number(y.toFixed(2))}
              width={Number(barW.toFixed(2))}
              height={Number(heightPx.toFixed(2))}
              rx={2}
              className={[
                isZero ? "chart-bar-zero" : "chart-bar-fill",
                isSelected ? "chart-bar-active" : "",
              ]
                .filter(Boolean)
                .join(" ")}
              onMouseEnter={() => setActiveIndex(idx)}
              onMouseLeave={() => setActiveIndex(null)}
            >
              <title>{label}</title>
            </rect>
          );
        })}
      </svg>

      <div className="chart-axis-row">
        <span>{formatBucket(timeseries[0].bucket_utc)}</span>
        <span className="chart-utc-note">
          {granularity === "hour" ? "UTC hourly buckets" : "UTC daily buckets"}
        </span>
        <span>{formatBucket(timeseries[timeseries.length - 1].bucket_utc)}</span>
      </div>

      {!compact && (
        <details className="chart-summary-details">
          <summary>View data table ({timeseries.length} buckets)</summary>
          <div className="ui-table-wrap mt-2">
            <table className="ui-table">
              <thead>
                <tr>
                  <th scope="col">{granularity === "hour" ? "Hour (UTC)" : "Date (UTC)"}</th>
                  <th scope="col">Clicks</th>
                  <th scope="col">Est. unique</th>
                </tr>
              </thead>
              <tbody>
                {timeseries.map((pt) => (
                  <tr key={pt.bucket_utc}>
                    <td>{formatBucket(pt.bucket_utc)}</td>
                    <td>{pt.clicks.toLocaleString()}</td>
                    <td>{pt.estimated_unique_visitors.toLocaleString()}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      )}
    </Card>
  );
}
