import React from "react";
import zlib from "node:zlib";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import jsQR from "jsqr";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as urlApi from "../api/urlShortenerApi";
import App from "../App";
import { HISTORY_ENABLED_KEY, HISTORY_STORAGE_KEY } from "../hooks/useLinkHistory";
import { serializeHistoryToCsv, serializeHistoryToJson } from "../utils/exportHistory";
import * as qrGenerator from "../utils/qrGenerator";

function mockJsonResponse(status, body) {
  return {
    ok: status >= 200 && status < 300,
    status,
    text: async () => JSON.stringify(body),
  };
}

describe("URL Shortener Frontend", () => {
  beforeEach(() => {
    window.history.pushState({}, "", "/");
    vi.spyOn(urlApi, "fetchAuthStatus").mockResolvedValue({
      authenticated: false,
      user: null,
      csrf_token: "a.1.sig",
      auth_mode: "local_dev",
    });
    vi.spyOn(qrGenerator, "generateQrAssets").mockImplementation(async (shortUrl) => ({
      pngDataUrl: `data:image/png;base64,${btoa(shortUrl)}`,
      svgString: `<svg xmlns="http://www.w3.org/2000/svg"><text>${shortUrl}</text></svg>`,
    }));
  });

  it("creates a default random short link, renders result, copies, and saves to history", async () => {
    const user = userEvent.setup();
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });

    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      mockJsonResponse(201, {
        short_code: "AbC1234",
        short_url: "http://localhost:8081/AbC1234",
        original_url: "https://example.com/random",
        created_at: "2026-12-07T12:00:00Z",
        expires_at: null,
      })
    );

    render(<App />);
    await user.type(screen.getByLabelText(/Destination URL/i), "https://example.com/random");
    await user.click(screen.getByRole("button", { name: /Shorten URL/i }));

    const matches = await screen.findAllByText("http://localhost:8081/AbC1234");
    expect(matches.length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("https://example.com/random").length).toBeGreaterThanOrEqual(1);
    expect(fetchSpy).toHaveBeenCalledWith(
      "/api/v1/shorten",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ url: "https://example.com/random" }),
      })
    );

    // QR preview & PNG download attribute (QRPreview mounts asynchronously)
    const qrImg = await screen.findByAltText("QR code for AbC1234");
    expect(qrImg).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Download PNG/i })).toHaveAttribute(
      "download",
      "AbC1234-qr.png"
    );

    // Clipboard copy
    const resultCard = screen.getByText("Your Short Link").closest(".result-card");
    await user.click(within(resultCard).getByRole("button", { name: /^Copy$/i }));
    expect(writeText).toHaveBeenCalledWith("http://localhost:8081/AbC1234");
    expect(await within(resultCard).findByText("Copied")).toBeInTheDocument();

    // History persisted
    const saved = JSON.parse(window.localStorage.getItem(HISTORY_STORAGE_KEY));
    expect(saved).toHaveLength(1);
    expect(saved[0].short_code).toBe("AbC1234");
  });

  it("validates custom aliases and rejects reserved aliases client-side", async () => {
    const user = userEvent.setup();
    const fetchSpy = vi.spyOn(globalThis, "fetch");
    render(<App />);

    await user.type(screen.getByLabelText(/Destination URL/i), "https://example.com/path");
    const optionsToggle = screen.getByRole("button", { name: /Link options/i });
    expect(optionsToggle).toHaveAttribute("aria-expanded", "false");
    await user.click(optionsToggle);
    expect(optionsToggle).toHaveAttribute("aria-expanded", "true");
    const aliasInput = screen.getByLabelText(/Custom Alias/i);

    await user.type(aliasInput, "-bad");
    await user.click(screen.getByRole("button", { name: /Shorten URL/i }));
    expect(screen.getAllByText(/starting and ending with a letter or number/i).length).toBeGreaterThan(0);

    await user.clear(aliasInput);
    await user.type(aliasInput, "Admin");
    await user.click(screen.getByRole("button", { name: /Shorten URL/i }));
    expect(screen.getAllByText(/reserved by the application/i).length).toBeGreaterThan(0);
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("handles HTTP 409 custom alias conflict and API/network errors", async () => {
    const user = userEvent.setup();
    vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        mockJsonResponse(409, { detail: "This custom alias is already in use. Please choose another." })
      )
      .mockRejectedValueOnce(new TypeError("Failed to fetch"));

    render(<App />);
    await user.type(screen.getByLabelText(/Destination URL/i), "https://example.com/a");
    await user.click(screen.getByRole("button", { name: /Link options/i }));
    await user.type(screen.getByLabelText(/Custom Alias/i), "my-alias");
    await user.click(screen.getByRole("button", { name: /Shorten URL/i }));

    expect(
      await screen.findByText("This custom alias is already in use. Please choose another.")
    ).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Shorten URL/i }));
    expect(await screen.findByText(/Unable to reach the server/i)).toBeInTheDocument();
  });

  it("supports expiration presets and validates custom expiration minutes", async () => {
    const user = userEvent.setup();
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      mockJsonResponse(201, {
        short_code: "exp-1",
        short_url: "http://localhost:8081/exp-1",
        original_url: "https://example.com/exp",
        created_at: "2026-12-07T12:00:00Z",
        expires_at: "2026-12-07T12:45:00Z",
      })
    );

    render(<App />);
    await user.type(screen.getByLabelText(/Destination URL/i), "https://example.com/exp");
    await user.click(screen.getByRole("button", { name: /Link options/i }));
    await user.selectOptions(screen.getByLabelText(/Expiration Period/i), "custom");

    const customInput = screen.getByLabelText(/Custom Expiration/i);
    await user.type(customInput, "999999");
    await user.click(screen.getByRole("button", { name: /Shorten URL/i }));
    expect(screen.getByText(/Expiration must be between 1 and 525600/i)).toBeInTheDocument();
    expect(fetchSpy).not.toHaveBeenCalled();

    await user.clear(customInput);
    await user.type(customInput, "45");
    await user.click(screen.getByRole("button", { name: /Shorten URL/i }));

    await waitFor(() =>
      expect(fetchSpy).toHaveBeenCalledWith(
        "/api/v1/shorten",
        expect.objectContaining({
          body: JSON.stringify({ url: "https://example.com/exp", expires_in_minutes: 45 }),
        })
      )
    );
  });

  it("handles clipboard failures and QR generation failures without breaking the short link", async () => {
    const user = userEvent.setup();
    qrGenerator.generateQrAssets.mockRejectedValueOnce(new Error("canvas failure"));
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText: vi.fn().mockRejectedValue(new Error("denied")) },
      configurable: true,
    });
    Object.defineProperty(navigator, "share", { value: undefined, configurable: true });

    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      mockJsonResponse(201, {
        short_code: "qrfail1",
        short_url: "http://localhost:8081/qrfail1",
        original_url: "https://example.com/ok",
        created_at: "2026-12-07T12:00:00Z",
        expires_at: null,
      })
    );

    render(<App />);
    await user.type(screen.getByLabelText(/Destination URL/i), "https://example.com/ok");
    await user.click(screen.getByRole("button", { name: /Shorten URL/i }));

    expect((await screen.findAllByText("http://localhost:8081/qrfail1")).length).toBeGreaterThanOrEqual(1);
    expect(await screen.findByText(/QR preview unavailable/i)).toBeInTheDocument();

    const resultCard = screen.getByText("Your Short Link").closest(".result-card");
    await user.click(within(resultCard).getByRole("button", { name: /^Copy$/i }));
    expect(await screen.findByText(/Could not copy to clipboard automatically/i)).toBeInTheDocument();
  });

  it("generates real scannable PNG and SVG QR codes matching the exact short URL via generateQrAssets", async () => {
    vi.restoreAllMocks();
    const targetUrl = "http://localhost:8081/qr-real";
    const assets = await qrGenerator.generateQrAssets(targetUrl);

    expect(assets.pngDataUrl.startsWith("data:image/png;base64,")).toBe(true);
    expect(assets.svgString).toContain("<svg");
    expect(assets.svgString).not.toMatch(/<script/i);

    // Independently decode the actual PNG produced by generateQrAssets into RGBA pixels
    const pngBuf = Buffer.from(assets.pngDataUrl.split(",")[1], "base64");
    expect(pngBuf.subarray(0, 8).equals(Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]))).toBe(true);

    let offset = 8;
    let width = 0;
    let height = 0;
    const idatChunks = [];
    while (offset < pngBuf.length) {
      const length = pngBuf.readUInt32BE(offset);
      const chunkType = pngBuf.subarray(offset + 4, offset + 8).toString("ascii");
      const chunkData = pngBuf.subarray(offset + 8, offset + 8 + length);
      if (chunkType === "IHDR") {
        width = chunkData.readUInt32BE(0);
        height = chunkData.readUInt32BE(4);
        expect(chunkData[8]).toBe(8);
        expect(chunkData[9]).toBe(6); // 8-bit RGBA
      } else if (chunkType === "IDAT") {
        idatChunks.push(chunkData);
      } else if (chunkType === "IEND") {
        break;
      }
      offset += 12 + length;
    }

    const raw = zlib.inflateSync(Buffer.concat(idatChunks));
    const stride = width * 4;
    const rgba = new Uint8ClampedArray(width * height * 4);
    for (let y = 0; y < height; y++) {
      const filterType = raw[y * (stride + 1)];
      const rowStart = y * (stride + 1) + 1;
      for (let x = 0; x < stride; x++) {
        const val = raw[rowStart + x];
        const a = x >= 4 ? rgba[y * stride + x - 4] : 0;
        const b = y > 0 ? rgba[(y - 1) * stride + x] : 0;
        const c = x >= 4 && y > 0 ? rgba[(y - 1) * stride + x - 4] : 0;
        let recon = val;
        if (filterType === 1) recon = (val + a) & 0xff;
        else if (filterType === 2) recon = (val + b) & 0xff;
        else if (filterType === 3) recon = (val + ((a + b) >> 1)) & 0xff;
        else if (filterType === 4) {
          const p = a + b - c;
          const pa = Math.abs(p - a);
          const pb = Math.abs(p - b);
          const pc = Math.abs(p - c);
          const pr = pa <= pb && pa <= pc ? a : pb <= pc ? b : c;
          recon = (val + pr) & 0xff;
        }
        rgba[y * stride + x] = recon;
      }
    }

    const decoded = jsQR(rgba, width, height);
    expect(decoded?.data).toBe(targetUrl);
  });

  it("recovers malformed storage and enforces 100-entry deduplication cap with expired badge", async () => {
    const user = userEvent.setup({ delay: null });
    // 1. Malformed localStorage recovery
    window.localStorage.setItem(HISTORY_STORAGE_KEY, "{bad-json");
    const { unmount } = render(<App />);
    expect(screen.getByText(/Unable to read local browser history/i)).toBeInTheDocument();
    unmount();

    // 2. Cap at 100 + dedup + expired badge
    const entries = Array.from({ length: 105 }, (_, i) => ({
      short_code: `code_${i}`,
      short_url: `http://localhost:8081/code_${i}`,
      original_url: `https://example.com/${i}`,
      created_at: new Date(Date.UTC(2026, 11, 1, 0, 0, i)).toISOString(),
      expires_at: i === 104 ? "2020-01-01T00:00:00Z" : null,
    }));
    // Add duplicate short_code
    entries.push({ ...entries[104] });
    window.localStorage.setItem(HISTORY_STORAGE_KEY, JSON.stringify(entries));

    render(<App />);
    expect(screen.getByText(/Recent Links \(100\)/i)).toBeInTheDocument();
    expect(screen.getByText("Expired")).toBeInTheDocument();

    // Remove one entry
    await user.click(screen.getByRole("button", { name: /Remove code_104 from local history/i }));
    expect(screen.getByText(/Recent Links \(99\)/i)).toBeInTheDocument();
  });

  it("supports clearing all history with confirmation and disabling future history persistence", async () => {
    const user = userEvent.setup({ delay: null });
    window.localStorage.setItem(
      HISTORY_STORAGE_KEY,
      JSON.stringify([
        {
          short_code: "keep_1",
          short_url: "http://localhost:8081/keep_1",
          original_url: "https://example.com/1",
          created_at: "2026-12-07T11:00:00Z",
          expires_at: null,
        },
      ])
    );

    render(<App />);
    expect(screen.getByText(/Recent Links \(1\)/i)).toBeInTheDocument();

    // Clear all requires confirmation
    await user.click(screen.getByRole("button", { name: /Clear all/i }));
    expect(screen.getByText(/Clear all local history\?/i)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Confirm clear/i }));
    expect(screen.getByText(/Recent Links \(0\)/i)).toBeInTheDocument();

    // Disable history stops future writes
    await user.click(screen.getByLabelText(/Save link history locally/i));
    expect(window.localStorage.getItem(HISTORY_ENABLED_KEY)).toBe("false");

    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      mockJsonResponse(201, {
        short_code: "NoSave1",
        short_url: "http://localhost:8081/NoSave1",
        original_url: "https://example.com/private",
        created_at: "2026-12-07T12:00:00Z",
        expires_at: null,
      })
    );
    await user.type(screen.getByLabelText(/Destination URL/i), "https://example.com/private");
    await user.click(screen.getByRole("button", { name: /Shorten URL/i }));
    expect(await screen.findByText("http://localhost:8081/NoSave1")).toBeInTheDocument();
    expect(screen.getByText(/Recent Links \(0\)/i)).toBeInTheDocument();
    expect(window.localStorage.getItem(HISTORY_STORAGE_KEY)).toBeNull();
  });

  it("exports history safely as JSON and formula-injection-neutralized CSV", () => {
    const sample = [
      {
        short_code: "csv-1",
        short_url: "http://localhost:8081/csv-1",
        original_url: "=CMD|'/C calc'!A0",
        created_at: "2026-12-07T12:00:00Z",
        expires_at: null,
      },
      {
        short_code: "+evil",
        short_url: "http://localhost:8081/+evil",
        original_url: "https://example.com/?a=1&b=\"quoted\"",
        created_at: "2026-12-07T12:01:00Z",
        expires_at: "2026-12-08T12:01:00Z",
      },
    ];
    const jsonOut = serializeHistoryToJson(sample);
    expect(JSON.parse(jsonOut)).toEqual(sample);

    const csvOut = serializeHistoryToCsv(sample);
    expect(csvOut).toContain("\"'=CMD|'/C calc'!A0\"");
    expect(csvOut).toContain("\"'+evil\"");
    expect(csvOut).toContain("\"https://example.com/?a=1&b=\"\"quoted\"\"\"");
  });
});
