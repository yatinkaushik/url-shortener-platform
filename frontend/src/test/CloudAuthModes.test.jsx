import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "../App";

function jsonResponse(body, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("Cloud Registration Policy UI", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    window.history.pushState({}, "", "/");
  });

  it("renders invite code input and submits invite_code in invite_only mode", async () => {
    window.history.pushState({}, "", "/register");
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation((url, opts = {}) => {
      if (url === "/api/v1/auth/me") {
        return Promise.resolve(
          jsonResponse({
            authenticated: false,
            user: null,
            csrf_token: "csrf-pre-invite",
            auth_mode: "production",
            registration_mode: "invite_only",
          })
        );
      }
      if (url === "/api/v1/auth/register" && opts.method === "POST") {
        const body = JSON.parse(opts.body);
        expect(body.invite_code).toBe("demo-invite-2026");
        return Promise.resolve(
          jsonResponse(
            {
              authenticated: true,
              user: { email: body.email, created_at: "2026-12-12T00:00:00Z" },
              csrf_token: "csrf-sess-1",
              auth_mode: "production",
              registration_mode: "invite_only",
            },
            201
          )
        );
      }
      if (url.startsWith("/api/v1/links")) {
        return Promise.resolve(
          jsonResponse({
            items: [],
            total: 0,
            page: 1,
            page_size: 20,
            counts: { all: 0, active: 0, expired: 0, deactivated: 0 },
          })
        );
      }
      return Promise.resolve(jsonResponse({ detail: "Not found" }, 404));
    });

    const user = userEvent.setup();
    render(<App />);

    const inviteInput = await screen.findByLabelText(/Invitation Code/i);
    await user.type(screen.getByLabelText(/Email Address/i), "portfolio@example.com");
    await user.type(inviteInput, "demo-invite-2026");
    await user.type(screen.getByLabelText(/^Password$/i), "StrongPassphrase123!");
    await user.type(screen.getByLabelText(/Confirm Password/i), "StrongPassphrase123!");
    await user.click(screen.getByRole("button", { name: /Create Account/i }));

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/v1/auth/register",
        expect.objectContaining({ method: "POST" })
      );
    });
  });

  it("hides registration form and explains demo restriction when registration is disabled", async () => {
    window.history.pushState({}, "", "/register");
    vi.spyOn(globalThis, "fetch").mockImplementation((url) => {
      if (url === "/api/v1/auth/me") {
        return Promise.resolve(
          jsonResponse({
            authenticated: false,
            user: null,
            csrf_token: "csrf-pre-disabled",
            auth_mode: "production",
            registration_mode: "disabled",
          })
        );
      }
      return Promise.resolve(jsonResponse({ detail: "Not found" }, 404));
    });

    render(<App />);
    expect(
      await screen.findByText(/Public account registration is disabled in this demo/i)
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Create Account/i })).not.toBeInTheDocument();
  });
});
