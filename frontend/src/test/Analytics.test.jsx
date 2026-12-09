import React from "react";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import * as exportUtils from "../utils/exportHistory";

function jsonResp(status, body, contentType = "application/json") {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: {
      get: (name) => (name.toLowerCase() === "content-type" ? contentType : null),
    },
    json: async () => body,
    text: async () => (typeof body === "string" ? body : JSON.stringify(body)),
  };
}

const SAMPLE_OVERVIEW = {
  start_date: "2026-12-01T00:00:00Z",
  end_date: "2026-12-07T23:59:59Z",
  granularity: "day",
  include_bots: true,
  retention_days: 90,
  total_clicks: 15,
  human_clicks: 12,
  bot_clicks: 3,
  estimated_unique_visitors: 9,
  unique_visitors_method: "daily_rotated_hmac_upper_bound",
  daily_average_clicks: 2.14,
  peak_bucket: {
    bucket_utc: "2026-12-07T00:00:00Z",
    clicks: 8,
    estimated_unique_visitors: 5,
  },
  timeseries: [
    { bucket_utc: "2026-12-06T00:00:00Z", clicks: 7, estimated_unique_visitors: 4 },
    { bucket_utc: "2026-12-07T00:00:00Z", clicks: 8, estimated_unique_visitors: 5 },
  ],
  referrers: [
    { name: "github.com", clicks: 10, estimated_unique_visitors: 6 },
    { name: "Direct / Unknown", clicks: 5, estimated_unique_visitors: 3 },
  ],
  browsers: [{ name: "Chrome", clicks: 12, estimated_unique_visitors: 7 }],
  devices: [{ name: "Desktop", clicks: 12, estimated_unique_visitors: 7 }],
  operating_systems: [{ name: "Windows", clicks: 12, estimated_unique_visitors: 7 }],
  top_links: [
    { short_code: "docs-1", title: "Docs Link", clicks: 15, estimated_unique_visitors: 9 },
  ],
  deleted_links_included: true,
};

const ZERO_LINK_ANALYTICS = {
  short_code: "empty-1",
  short_url: "http://localhost:8081/empty-1",
  title: "Empty Link",
  status: "active",
  start_date: "2026-12-01T00:00:00Z",
  end_date: "2026-12-07T23:59:59Z",
  granularity: "day",
  include_bots: true,
  retention_days: 90,
  total_clicks: 0,
  human_clicks: 0,
  bot_clicks: 0,
  estimated_unique_visitors: 0,
  unique_visitors_method: "daily_rotated_hmac_upper_bound",
  daily_average_clicks: 0,
  peak_bucket: null,
  timeseries: [{ bucket_utc: "2026-12-07T00:00:00Z", clicks: 0, estimated_unique_visitors: 0 }],
  referrers: [],
  browsers: [],
  devices: [],
  operating_systems: [],
};

describe("Click Analytics Dashboard", () => {
  beforeEach(() => {
    window.history.pushState({}, "", "/analytics");
  });

  it("renders account analytics overview, charts, breakdowns, date filters, and per-link drilldown without inline CSS styles", async () => {
    const user = userEvent.setup();
    const requests = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
      const u = String(url);
      requests.push(u);
      if (u === "/api/v1/auth/me") {
        return jsonResp(200, {
          authenticated: true,
          user: { email: "alice@example.com", created_at: "2026-12-07T10:00:00Z" },
          csrf_token: "s.1.csrf",
          auth_mode: "local_dev",
        });
      }
      if (u.startsWith("/api/v1/analytics/overview")) {
        return jsonResp(200, SAMPLE_OVERVIEW);
      }
      if (u.startsWith("/api/v1/analytics/links/docs-1")) {
        return jsonResp(200, {
          ...ZERO_LINK_ANALYTICS,
          short_code: "docs-1",
          short_url: "http://localhost:8081/docs-1",
          total_clicks: 15,
          estimated_unique_visitors: 9,
        });
      }
      return jsonResp(404, { detail: "Not found" });
    });

    const { container } = render(<App />);
    expect(await screen.findByRole("heading", { name: /Click Analytics Overview/i })).toBeInTheDocument();
    expect(await screen.findByTestId("analytics-total-clicks")).toHaveTextContent("15");
    expect(screen.getByTestId("analytics-unique-visitors")).toHaveTextContent("9");
    expect(screen.getByRole("img", { name: /Click trend bar chart/i })).toBeInTheDocument();
    expect(screen.getByText("github.com")).toBeInTheDocument();
    expect(screen.getByText("Chrome")).toBeInTheDocument();

    // Strict CSP: zero inline style attributes in analytics DOM
    expect(container.querySelectorAll("[style]").length).toBe(0);

    // Date range preset + include_bots toggle
    await user.click(screen.getByRole("button", { name: /Last 24h/i }));
    await waitFor(() => {
      expect(requests.some((r) => r.includes("granularity=hour"))).toBe(true);
    });

    await user.click(screen.getByLabelText(/Include detected bots/i));
    await waitFor(() => {
      expect(requests.some((r) => r.includes("include_bots=false"))).toBe(true);
    });

    // Drill down to per-link analytics
    await user.click(screen.getByRole("button", { name: "/docs-1" }));
    expect(await screen.findByRole("heading", { name: /Analytics: \/docs-1/i })).toBeInTheDocument();
  });

  it("renders zero-data state, custom date range, and triggers aggregated CSV/JSON exports", async () => {
    const user = userEvent.setup();
    const downloadSpy = vi.spyOn(exportUtils, "triggerTextDownload").mockImplementation(() => {});
    window.history.pushState({}, "", "/analytics/empty-1");

    vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
      const u = String(url);
      if (u === "/api/v1/auth/me") {
        return jsonResp(200, {
          authenticated: true,
          user: { email: "alice@example.com", created_at: "2026-12-07T10:00:00Z" },
          csrf_token: "s.1.csrf",
          auth_mode: "local_dev",
        });
      }
      if (u.startsWith("/api/v1/analytics/links/empty-1")) {
        return jsonResp(200, ZERO_LINK_ANALYTICS);
      }
      if (u.startsWith("/api/v1/analytics/export")) {
        return jsonResp(200, "date_utc,short_code\n2026-12-07,empty-1\n", "text/csv");
      }
      return jsonResp(404, { detail: "Not found" });
    });

    render(<App />);
    expect(await screen.findByText(/No eligible redirects have been recorded/i)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /^Custom$/i }));
    await user.click(screen.getByRole("button", { name: /Apply Range/i }));

    await user.click(screen.getByRole("button", { name: /Export CSV/i }));
    await waitFor(() => {
      expect(downloadSpy).toHaveBeenCalledWith(
        expect.stringContaining("date_utc,short_code"),
        "text/csv",
        "analytics-empty-1.csv"
      );
    });
  });

  it("handles unauthorized 404 errors and 401 session expiry cleanly", async () => {
    let mode = "notfound";
    window.history.pushState({}, "", "/analytics/secret-link");
    vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
      const u = String(url);
      if (u === "/api/v1/auth/me") {
        return jsonResp(200, {
          authenticated: mode !== "expired",
          user: mode !== "expired" ? { email: "b@example.com", created_at: "2026-12-07T10:00:00Z" } : null,
          csrf_token: "s.1.csrf",
          auth_mode: "local_dev",
        });
      }
      if (u.startsWith("/api/v1/analytics/links/")) {
        if (mode === "expired") return jsonResp(401, { detail: "Authentication required." });
        return jsonResp(404, { detail: "Short link not found" });
      }
      return jsonResp(404, { detail: "Not found" });
    });

    const { rerender } = render(<App />);
    expect(await screen.findByText(/Short link not found/i)).toBeInTheDocument();

    mode = "expired";
    window.history.pushState({}, "", "/analytics");
    rerender(<App />);
    // Navigate via preset click to trigger 401
    await userEvent.click(screen.getByRole("button", { name: /Last 7d/i }));
    expect(await screen.findByRole("heading", { name: /Sign In/i })).toBeInTheDocument();
  });
});
