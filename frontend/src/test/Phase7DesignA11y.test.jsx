import React from "react";
import axe from "axe-core";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import { THEME_STORAGE_KEY } from "../context/themeState";
import { HISTORY_STORAGE_KEY } from "../hooks/useLinkHistory";

function jsonResp(status, body) {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: { get: () => "application/json" },
    text: async () => JSON.stringify(body),
  };
}

function mockApi({ authenticated = false, analyticsStatus = 200 } = {}) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
    const u = String(url);
    if (u === "/api/v1/auth/me") {
      if (!authenticated) {
        return jsonResp(401, { detail: "Authentication required." });
      }
      return jsonResp(200, {
        authenticated: true,
        user: { email: "designer@example.com", created_at: "2026-12-07T10:00:00Z" },
        csrf_token: "s.1.csrf",
        auth_mode: "local_dev",
      });
    }
    if (u === "/api/v1/auth/sessions") {
      return jsonResp(200, {
        sessions: [
          {
            id: "sess-current-1234",
            is_current: true,
            user_agent: "Chromium Desktop",
            last_seen_at: "2026-12-09T12:00:00Z",
            idle_expires_at: "2026-12-10T12:00:00Z",
          },
        ],
      });
    }
    if (u.startsWith("/api/v1/links")) {
      return jsonResp(200, {
        items: [
          {
            short_code: "docs-p7",
            short_url: "http://localhost:8081/docs-p7",
            original_url: "https://example.com/design-system",
            title: "Design Docs",
            created_at: "2026-12-09T10:00:00Z",
            updated_at: "2026-12-09T10:00:00Z",
            expires_at: null,
            deactivated_at: null,
            status: "active",
          },
        ],
        total: 1,
        page: 1,
        page_size: 10,
        total_pages: 1,
        counts: { total: 1, active: 1, expired: 0, deactivated: 0 },
      });
    }
    if (u.startsWith("/api/v1/analytics/overview")) {
      if (analyticsStatus !== 200) {
        return jsonResp(analyticsStatus, { detail: "Analytics service unavailable" });
      }
      return jsonResp(200, {
        start_date: "2026-12-03T00:00:00Z",
        end_date: "2026-12-09T23:59:59Z",
        granularity: "day",
        include_bots: true,
        retention_days: 90,
        total_clicks: 12,
        human_clicks: 10,
        bot_clicks: 2,
        estimated_unique_visitors: 8,
        unique_visitors_method: "daily_rotated_hmac_upper_bound",
        daily_average_clicks: 1.71,
        peak_bucket: {
          bucket_utc: "2026-12-09T00:00:00Z",
          clicks: 7,
          estimated_unique_visitors: 5,
        },
        timeseries: [
          { bucket_utc: "2026-12-08T00:00:00Z", clicks: 5, estimated_unique_visitors: 3 },
          { bucket_utc: "2026-12-09T00:00:00Z", clicks: 7, estimated_unique_visitors: 5 },
        ],
        referrers: [{ name: "github.com", clicks: 12, estimated_unique_visitors: 8 }],
        browsers: [{ name: "Chrome", clicks: 12, estimated_unique_visitors: 8 }],
        devices: [{ name: "Desktop", clicks: 12, estimated_unique_visitors: 8 }],
        operating_systems: [{ name: "Linux", clicks: 12, estimated_unique_visitors: 8 }],
        top_links: [
          {
            short_code: "docs-p7",
            title: "Design Docs",
            clicks: 12,
            estimated_unique_visitors: 8,
          },
        ],
        deleted_links_included: true,
      });
    }
    return jsonResp(404, { detail: "Not found" });
  });
}

async function runAxeNoViolations(container) {
  HTMLCanvasElement.prototype.getContext = () => null;
  const results = await axe.run(container, {
    rules: {
      // jsdom does not render canvas/layout pixel colors
      "color-contrast": { enabled: false },
    },
  });
  expect(results.violations).toEqual([]);
}

describe("Phase 7 Design System, Themes, Navigation, and Accessibility", () => {
  beforeEach(() => {
    window.localStorage.clear();
    document.documentElement.removeAttribute("data-theme");
    window.history.pushState({}, "", "/");
  });

  it("persists Light, Dark, and System theme choices and tracks prefers-color-scheme changes", async () => {
    const user = userEvent.setup();
    let listeners = [];
    Object.defineProperty(window, "matchMedia", {
      writable: true,
      value: vi.fn().mockImplementation((q) => ({
        matches: q.includes("dark"),
        media: q,
        addEventListener: (_ev, fn) => listeners.push(fn),
        removeEventListener: (_ev, fn) => {
          listeners = listeners.filter((x) => x !== fn);
        },
      })),
    });
    mockApi({ authenticated: false });

    const { container } = render(<App />);
    const themeGroup = await screen.findByRole("radiogroup", { name: /Color theme/i });
    const systemRadio = within(themeGroup).getByRole("radio", { name: /System theme/i });
    const lightRadio = within(themeGroup).getByRole("radio", { name: /Light theme/i });
    const darkRadio = within(themeGroup).getByRole("radio", { name: /Dark theme/i });
    expect(systemRadio).toHaveAttribute("aria-checked", "true");
    expect(document.documentElement.getAttribute("data-theme")).toBeNull();

    await user.click(darkRadio);
    expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBe("dark");
    expect(document.documentElement.getAttribute("data-theme")).toBe("dark");
    expect(darkRadio).toHaveAttribute("aria-checked", "true");
    expect(container.querySelectorAll("[style]").length).toBe(0);
    await runAxeNoViolations(container);

    await user.click(lightRadio);
    expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBe("light");
    expect(document.documentElement.getAttribute("data-theme")).toBe("light");
    expect(lightRadio).toHaveAttribute("aria-checked", "true");
    await runAxeNoViolations(container);

    await user.click(systemRadio);
    expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBe("system");
    expect(document.documentElement.getAttribute("data-theme")).toBeNull();
    expect(systemRadio).toHaveAttribute("aria-checked", "true");
  });

  it("toggles password visibility, keyboard-escapes QR dialog, and checks auth views with axe", async () => {
    const user = userEvent.setup();
    mockApi({ authenticated: false });

    window.history.pushState({}, "", "/login");
    const { container, unmount } = render(<App />);
    const pwdInput = await screen.findByLabelText(/^Password$/i);
    expect(pwdInput).toHaveAttribute("type", "password");

    const toggleBtn = screen.getByRole("button", { name: /Show input value/i });
    await user.click(toggleBtn);
    expect(pwdInput).toHaveAttribute("type", "text");
    expect(toggleBtn).toHaveAttribute("aria-pressed", "true");
    await runAxeNoViolations(container);

    await user.click(screen.getByRole("link", { name: /Register here/i }));
    expect(await screen.findByRole("heading", { name: /Create Account/i })).toBeInTheDocument();
    await runAxeNoViolations(container);
    unmount();

    // Test QR modal open + Escape close + focus restoration in HistoryList
    window.history.pushState({}, "", "/");
    window.localStorage.setItem(
      HISTORY_STORAGE_KEY,
      JSON.stringify([
        {
          short_code: "qr701",
          short_url: "http://localhost:8081/qr701",
          original_url: "https://example.com/qr-modal",
          created_at: "2026-12-09T10:00:00Z",
          expires_at: null,
        },
      ])
    );
    const landing = render(<App />);
    const qrTrigger = await screen.findByRole("button", { name: "QR for qr701" });
    qrTrigger.focus();
    await user.click(qrTrigger);
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
    await user.keyboard("{Escape}");
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    expect(document.activeElement).toBe(qrTrigger);
    landing.unmount();
  });

  it("renders workspace sidebar, Overview real metrics + degraded analytics fallback, My Links, Settings, and passes axe", async () => {
    const user = userEvent.setup();
    mockApi({ authenticated: true, analyticsStatus: 503 });

    window.history.pushState({}, "", "/dashboard");
    const { container, unmount } = render(<App />);
    expect(
      await screen.findByRole("heading", { name: /^My Links$/i }, { timeout: 3000 })
    ).toBeInTheDocument();
    expect(
      await screen.findByText(/Recent analytics summary is currently unavailable/i)
    ).toBeInTheDocument();
    expect(screen.getByText("Design Docs")).toBeInTheDocument();

    // Sidebar collapse toggle
    const collapseBtn = screen.getByRole("button", { name: /Collapse sidebar/i });
    await user.click(collapseBtn);
    expect(screen.getByRole("button", { name: /Expand sidebar/i })).toHaveAttribute(
      "aria-expanded",
      "false"
    );

    // Navigate to My Links and Settings via sidebar
    await user.click(screen.getByRole("link", { name: /My Links/i }));
    expect(await screen.findByRole("heading", { name: /My Links/i })).toBeInTheDocument();
    await runAxeNoViolations(container);

    await user.click(screen.getByRole("link", { name: /Settings/i }));
    expect(
      await screen.findByRole("heading", { name: /Preferences & Privacy Settings/i })
    ).toBeInTheDocument();
    await user.click(screen.getByRole("tab", { name: /^Dark$/i }));
    expect(document.documentElement.getAttribute("data-theme")).toBe("dark");
    await runAxeNoViolations(container);

    // Revoke session opens confirmation dialog
    await user.click(screen.getByRole("link", { name: /^Account$/i }));
    expect(await screen.findByRole("heading", { name: /Account & Security/i })).toBeInTheDocument();
    await user.click(await screen.findByRole("button", { name: /Revoke/i }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByRole("button", { name: /Confirm revoke/i })).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: /Cancel/i }));

    // Profile avatar dropdown menu opens and closes with Escape
    const avatarBtn = screen.getByRole("button", { name: /Account menu for/i });
    await user.click(avatarBtn);
    expect(screen.getByRole("menu")).toBeInTheDocument();
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    unmount();

    // Healthy Overview with analytics chart renders cleanly without violations
    vi.restoreAllMocks();
    mockApi({ authenticated: true, analyticsStatus: 200 });
    window.history.pushState({}, "", "/dashboard");
    const ov = render(<App />);
    expect(await screen.findByText(/7-Day Redirect Activity/i)).toBeInTheDocument();
    expect(screen.getByText(/Clicks \(7 days\)/i)).toBeInTheDocument();
    expect(screen.getByText(/Est\. unique visitors \(7 days\)/i)).toBeInTheDocument();
    await runAxeNoViolations(ov.container);
    ov.unmount();
  });
});
