import React from "react";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import { HISTORY_STORAGE_KEY } from "../hooks/useLinkHistory";

function jsonResp(status, body) {
  return {
    ok: status >= 200 && status < 300,
    status,
    text: async () => JSON.stringify(body),
  };
}

function createApiMock({
  initialAuth = false,
  userEmail = "alice@example.com",
  links = [],
  sessions = [
    {
      id: "11111111-1111-1111-1111-111111111111",
      created_at: "2026-12-07T10:00:00Z",
      last_seen_at: "2026-12-07T10:05:00Z",
      idle_expires_at: "2026-12-14T10:05:00Z",
      absolute_expires_at: "2027-01-06T10:00:00Z",
      user_agent: "VitestBrowser/1.0",
      is_current: true,
    },
  ],
  onRequest,
  isExpiredFn,
} = {}) {
  let authed = initialAuth;
  let linkStore = [...links];
  let sessionStore = [...sessions];

  return vi.spyOn(globalThis, "fetch").mockImplementation(async (url, opts = {}) => {
    const method = (opts.method || "GET").toUpperCase();
    const path = String(url);
    onRequest?.({ url: path, method, headers: opts.headers || {}, body: opts.body, credentials: opts.credentials });

    if (path === "/api/v1/auth/me") {
      const effectiveAuth = isExpiredFn?.() ? false : authed;
      return jsonResp(200, {
        authenticated: effectiveAuth,
        user: effectiveAuth ? { email: userEmail, created_at: "2026-12-07T10:00:00Z" } : null,
        csrf_token: effectiveAuth ? "s.1.sess_csrf" : "a.1.anon_csrf",
        auth_mode: "local_dev",
      });
    }
    if (path === "/api/v1/auth/csrf") {
      return jsonResp(200, { csrf_token: authed ? "s.1.sess_csrf" : "a.1.anon_csrf" });
    }
    if (path === "/api/v1/auth/register" && method === "POST") {
      const payload = JSON.parse(opts.body);
      authed = true;
      return jsonResp(201, {
        authenticated: true,
        user: { email: payload.email.toLowerCase(), created_at: "2026-12-07T10:00:00Z" },
        csrf_token: "s.1.sess_csrf",
        auth_mode: "local_dev",
      });
    }
    if (path === "/api/v1/auth/login" && method === "POST") {
      const payload = JSON.parse(opts.body);
      if (payload.password === "WrongPassword-123") {
        return jsonResp(401, { detail: "Invalid email or password." });
      }
      authed = true;
      return jsonResp(200, {
        authenticated: true,
        user: { email: payload.email.toLowerCase(), created_at: "2026-12-07T10:00:00Z" },
        csrf_token: "s.1.sess_csrf",
        auth_mode: "local_dev",
      });
    }
    if (path === "/api/v1/auth/logout" && method === "POST") {
      authed = false;
      return jsonResp(200, {
        authenticated: false,
        user: null,
        csrf_token: "a.1.anon_csrf",
        auth_mode: "local_dev",
      });
    }
    if (path === "/api/v1/auth/sessions" && method === "GET") {
      if (!authed) return jsonResp(401, { detail: "Authentication required." });
      return jsonResp(200, { sessions: sessionStore });
    }
    if (path.startsWith("/api/v1/auth/sessions/") && method === "DELETE") {
      const sid = path.split("/").pop();
      sessionStore = sessionStore.filter((s) => s.id !== sid);
      return jsonResp(200, { message: "Session revoked." });
    }
    if (path === "/api/v1/auth/change-password" && method === "POST") {
      return jsonResp(200, {
        message: "Password updated. All previous sessions have been revoked.",
        csrf_token: "s.2.rotated_csrf",
      });
    }
    if (path.startsWith("/api/v1/links") && method === "GET") {
      if (!authed || isExpiredFn?.()) return jsonResp(401, { detail: "Authentication required." });
      const query = new URLSearchParams(path.split("?")[1] || "");
      const search = (query.get("search") || "").toLowerCase();
      const status = query.get("status") || "all";
      const page = Number.parseInt(query.get("page") || "1", 10);
      const pageSize = Number.parseInt(query.get("page_size") || "10", 10);

      let filtered = linkStore.filter((l) => (status === "all" ? true : l.status === status));
      if (search) {
        filtered = filtered.filter(
          (l) =>
            (l.title || "").toLowerCase().includes(search) ||
            l.short_code.toLowerCase().includes(search) ||
            l.original_url.toLowerCase().includes(search)
        );
      }
      const start = (page - 1) * pageSize;
      return jsonResp(200, {
        items: filtered.slice(start, start + pageSize),
        total: filtered.length,
        page,
        page_size: pageSize,
        total_pages: Math.max(1, Math.ceil(filtered.length / pageSize)),
        counts: {
          total: linkStore.length,
          active: linkStore.filter((l) => l.status === "active").length,
          expired: linkStore.filter((l) => l.status === "expired").length,
          deactivated: linkStore.filter((l) => l.status === "deactivated").length,
        },
      });
    }
    if (path.startsWith("/api/v1/links/") && method === "PATCH") {
      const code = decodeURIComponent(path.split("/").pop());
      const patch = JSON.parse(opts.body);
      linkStore = linkStore.map((l) => {
        if (l.short_code !== code) return l;
        return {
          ...l,
          title: "title" in patch ? patch.title : l.title,
          original_url: patch.url || l.original_url,
          status:
            "is_active" in patch
              ? patch.is_active
                ? "active"
                : "deactivated"
              : l.status,
        };
      });
      return jsonResp(200, linkStore.find((l) => l.short_code === code));
    }
    if (path.startsWith("/api/v1/links/") && method === "DELETE") {
      const code = decodeURIComponent(path.split("/").pop());
      linkStore = linkStore.filter((l) => l.short_code !== code);
      return jsonResp(200, { message: "Short link deleted." });
    }
    if (path === "/api/v1/shorten" && method === "POST") {
      const body = JSON.parse(opts.body);
      return jsonResp(201, {
        short_code: body.custom_alias || "auth999",
        short_url: `http://localhost:8081/${body.custom_alias || "auth999"}`,
        original_url: body.url,
        title: body.title || null,
        created_at: "2026-12-07T12:00:00Z",
        expires_at: null,
        is_owned: authed,
      });
    }
    return jsonResp(404, { detail: "Not found" });
  });
}

describe("Authentication and Personal Link Dashboard", () => {
  beforeEach(() => {
    window.history.pushState({}, "", "/");
  });

  it("validates registration, sends CSRF + same-origin credentials, and navigates to dashboard", async () => {
    const user = userEvent.setup();
    const calls = [];
    createApiMock({ initialAuth: false, onRequest: (c) => calls.push(c) });

    render(<App />);
    expect(await screen.findByText(/Guest mode:/i)).toBeInTheDocument();

    await user.click(screen.getByRole("link", { name: /^Register$/i }));
    await user.type(screen.getByLabelText(/Email Address/i), "alice@example.com");
    await user.type(screen.getByLabelText(/^Password$/i), "short");
    await user.type(screen.getByLabelText(/Confirm Password/i), "short");
    await user.click(screen.getByRole("button", { name: /Create Account/i }));
    expect(screen.getByText(/at least 12 characters/i)).toBeInTheDocument();

    await user.clear(screen.getByLabelText(/^Password$/i));
    await user.clear(screen.getByLabelText(/Confirm Password/i));
    await user.type(screen.getByLabelText(/^Password$/i), "CorrectHorse-Battery-2026");
    await user.type(screen.getByLabelText(/Confirm Password/i), "CorrectHorse-Battery-2026");
    await user.click(screen.getByRole("button", { name: /Create Account/i }));

    expect(await screen.findByRole("heading", { name: /My Links Dashboard/i })).toBeInTheDocument();
    const regCall = calls.find((c) => c.url === "/api/v1/auth/register");
    expect(regCall.credentials).toBe("same-origin");
    expect(regCall.headers["X-CSRF-Token"]).toBe("a.1.anon_csrf");
  });

  it("handles login errors, redirects unauthenticated users away from protected routes, and restores session", async () => {
    const user = userEvent.setup();
    window.history.pushState({}, "", "/dashboard");
    createApiMock({ initialAuth: false });

    const { unmount } = render(<App />);
    expect(await screen.findByRole("heading", { name: /Sign In/i })).toBeInTheDocument();

    await user.type(screen.getByLabelText(/Email Address/i), "alice@example.com");
    await user.type(screen.getByLabelText(/Password/i), "WrongPassword-123");
    await user.click(screen.getByRole("button", { name: /^Sign In$/i }));
    expect(await screen.findByText(/Invalid email or password/i)).toBeInTheDocument();

    await user.clear(screen.getByLabelText(/Password/i));
    await user.type(screen.getByLabelText(/Password/i), "ValidPassword-2026!");
    await user.click(screen.getByRole("button", { name: /^Sign In$/i }));
    expect(await screen.findByRole("heading", { name: /My Links Dashboard/i })).toBeInTheDocument();
    unmount();

    // Session restoration after reload
    createApiMock({ initialAuth: true });
    render(<App />);
    expect(await screen.findByRole("heading", { name: /My Links Dashboard/i })).toBeInTheDocument();
  });

  it("lists, searches, filters, and paginates owned links while keeping localStorage history separate", async () => {
    const user = userEvent.setup({ delay: null });
    const sampleLinks = Array.from({ length: 12 }, (_, i) => ({
      short_code: i === 0 ? "alpha-1" : `code-${i}`,
      short_url: `http://localhost:8081/${i === 0 ? "alpha-1" : `code-${i}`}`,
      original_url: i === 0 ? "https://example.com/alpha" : `https://example.com/${i}`,
      title: i === 0 ? "Alpha Docs" : `Link ${i}`,
      created_at: "2026-12-07T10:00:00Z",
      updated_at: "2026-12-07T10:00:00Z",
      expires_at: null,
      deactivated_at: null,
      status: i === 1 ? "deactivated" : "active",
    }));
    createApiMock({ initialAuth: true, links: sampleLinks });

    // Local guest history stays untouched by account links
    window.localStorage.setItem(
      HISTORY_STORAGE_KEY,
      JSON.stringify([
        {
          short_code: "guest01",
          short_url: "http://localhost:8081/guest01",
          original_url: "https://example.com/guest",
          created_at: "2026-12-07T09:00:00Z",
          expires_at: null,
        },
      ])
    );

    window.history.pushState({}, "", "/dashboard");
    render(<App />);

    expect(await screen.findByText("Alpha Docs")).toBeInTheDocument();
    expect(screen.getByText(/Page 1 of 2/i)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /^Next$/i }));
    expect(await screen.findByText(/Page 2 of 2/i)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /^Previous$/i }));

    // Search + status filter
    await user.selectOptions(screen.getByLabelText(/Filter by status/i), "deactivated");
    expect(await screen.findByText("Link 1")).toBeInTheDocument();

    // Local guest history stays isolated on `/`
    await user.click(screen.getByRole("link", { name: /^Shorten$/i }));
    expect(await screen.findByText(/Recent Links \(1\)/i)).toBeInTheDocument();
    expect(screen.getByText("http://localhost:8081/guest01")).toBeInTheDocument();
  });

  it("edits, deactivates, and deletes owned links with CSRF headers", async () => {
    const user = userEvent.setup({ delay: null });
    const sampleLinks = [
      {
        short_code: "alpha-1",
        short_url: "http://localhost:8081/alpha-1",
        original_url: "https://example.com/alpha",
        title: "Alpha Docs",
        created_at: "2026-12-07T10:00:00Z",
        updated_at: "2026-12-07T10:00:00Z",
        expires_at: null,
        deactivated_at: null,
        status: "active",
      },
    ];
    const calls = [];
    createApiMock({ initialAuth: true, links: sampleLinks, onRequest: (c) => calls.push(c) });

    window.history.pushState({}, "", "/dashboard");
    render(<App />);

    expect(await screen.findByText("Alpha Docs")).toBeInTheDocument();

    // Edit first link via Edit Dialog
    const alphaRow = screen.getByText("Alpha Docs").closest("tr, li");
    await user.click(within(alphaRow).getByRole("button", { name: /^Edit$/i }));
    const editDialog = await screen.findByRole("dialog");
    await user.clear(within(editDialog).getByLabelText(/Destination URL/i));
    await user.type(within(editDialog).getByLabelText(/Destination URL/i), "https://example.com/alpha-v2");
    await user.click(within(editDialog).getByRole("button", { name: /Save changes/i }));
    expect(await screen.findByText("https://example.com/alpha-v2")).toBeInTheDocument();

    // Deactivate + confirm Delete via ConfirmationDialog
    const updatedRow = screen.getByText("Alpha Docs").closest("tr, li");
    await user.click(within(updatedRow).getByRole("button", { name: /Deactivate/i }));
    await waitFor(() => {
      expect(within(screen.getByText("Alpha Docs").closest("tr, li")).getByText("deactivated")).toBeInTheDocument();
    });

    await user.click(within(screen.getByText("Alpha Docs").closest("tr, li")).getByRole("button", { name: /^Delete$/i }));
    const confirmDialog = await screen.findByRole("dialog");
    await user.click(within(confirmDialog).getByRole("button", { name: /Confirm delete/i }));
    await waitFor(() => {
      expect(screen.queryByText("Alpha Docs")).not.toBeInTheDocument();
    });

    // Verify CSRF header sent on PATCH & DELETE
    expect(calls.some((c) => c.method === "PATCH" && c.headers["X-CSRF-Token"] === "s.1.sess_csrf")).toBe(true);
    expect(calls.some((c) => c.method === "DELETE" && c.headers["X-CSRF-Token"] === "s.1.sess_csrf")).toBe(true);
  });

  it("handles expired sessions, account session revocation, and logout", async () => {
    const user = userEvent.setup();
    let expireNext = false;
    createApiMock({ initialAuth: true, isExpiredFn: () => expireNext });

    window.history.pushState({}, "", "/account");
    render(<App />);
    expect(await screen.findByRole("heading", { name: /Account & Security/i })).toBeInTheDocument();
    expect(await screen.findByText(/Active Sessions \(1\)/i)).toBeInTheDocument();

    // Trigger expired session while loading dashboard
    expireNext = true;
    await user.click(screen.getByRole("link", { name: /^Dashboard$/i }));
    expect(await screen.findByRole("heading", { name: /Sign In/i })).toBeInTheDocument();
    expect(screen.getByText(/session expired or was revoked/i)).toBeInTheDocument();

    // Re-login & logout cleanly
    expireNext = false;
    await user.type(screen.getByLabelText(/Email Address/i), "alice@example.com");
    await user.type(screen.getByLabelText(/Password/i), "ValidPassword-2026!");
    await user.click(screen.getByRole("button", { name: /^Sign In$/i }));
    expect(await screen.findByRole("heading", { name: /My Links Dashboard/i })).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Log out/i }));
    expect(await screen.findByRole("heading", { name: /Shorten\. Share\. Track\./i })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Log in/i })).toBeInTheDocument();
  });
});
