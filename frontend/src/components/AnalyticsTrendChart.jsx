import React, { useMemo, useState } from "react";
import { formatClicksCount, formatExpirationDateTime } from "../utils/validation";
import { Card } from "./ui";

export default function AnalyticsTrendChart({
  timeseries = [],
  granularity = "day",
  title = "Click Trend",
  compact = false,
}) {
  const [activeIndex, setActiveIndex] = useState(null);

  const viewWidth = 640;
  const viewHeight = compact ? 150 : 210;
  const leftPad = 42;
  const rightPad = 14;
  const topPad = 14;
  const bottomPad = 24;
  const plotW = viewWidth - leftPad - rightPad;
  const plotH = viewHeight - topPad - bottomPad;

  const { maxClicks, gridLines, totalInSeries, slotW, barW } = useMemo(() => {
    const maxVal = timeseries.length ? Math.max(1, ...timeseries.map((pt) => pt.clicks)) : 1;
    const mid = Math.ceil(maxVal / 2);
    const total = timeseries.reduce((acc, pt) => acc + pt.clicks, 0);
    const slot = plotW / Math.max(1, timeseries.length);
    const bar = Math.max(4, Math.min(26, slot * 0.56));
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

  return (
    <Card className="chart-card">
      <div className="chart-header-row">
        <div>
          <h2 className="section-title">{title}</h2>
          <p className="ui-hint" aria-live="polite">
            {activePoint
              ? `${formatExpirationDateTime(activePoint.bucket_utc)}: ${formatClicksCount(activePoint.clicks)} (${activePoint.estimated_unique_visitors} est. unique)`
              : `Total across range: ${formatClicksCount(totalInSeries)}. Hover or focus bars for bucket totals.`}
          </p>
        </div>

        <div className="chart-legend" aria-hidden="true">
          <span className="chart-legend-swatch" />
          <span>Redirects ({granularity === "hour" ? "Hourly UTC" : "Daily UTC"})</span>
        </div>
      </div>

      <svg
        viewBox={`0 0 ${viewWidth} ${viewHeight}`}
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
          const label = `${formatExpirationDateTime(pt.bucket_utc)}: ${formatClicksCount(pt.clicks)}, ${pt.estimated_unique_visitors} est. unique`;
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
        <span>{formatExpirationDateTime(timeseries[0].bucket_utc)}</span>
        <span>{formatExpirationDateTime(timeseries[timeseries.length - 1].bucket_utc)}</span>
      </div>

      {!compact && (
        <details className="chart-summary-details">
          <summary>View chart data table ({timeseries.length} buckets)</summary>
          <div className="ui-table-wrap mt-2">
            <table className="ui-table">
              <thead>
                <tr>
                  <th scope="col">Bucket (UTC)</th>
                  <th scope="col">Redirects</th>
                  <th scope="col">Est. Unique</th>
                </tr>
              </thead>
              <tbody>
                {timeseries.map((pt) => (
                  <tr key={pt.bucket_utc}>
                    <td>{formatExpirationDateTime(pt.bucket_utc)}</td>
                    <td>{pt.clicks}</td>
                    <td>{pt.estimated_unique_visitors}</td>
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
