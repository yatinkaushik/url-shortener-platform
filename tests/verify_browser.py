"""Reusable browser verification for primary gateway (read-only) and isolated test stack (E2E)."""

import os
import re
import uuid
from playwright.sync_api import sync_playwright

PRIMARY_URL = os.environ.get("PRIMARY_GATEWAY_URL", "http://localhost:8081")
ISOLATED_URL = os.environ.get("TEST_GATEWAY_URL", "http://localhost:18080")


def verify_primary_readonly(browser):
    ctx = browser.new_context(viewport={"width": 1280, "height": 800})
    page = ctx.new_page()
    console_errs = []
    page_errs = []
    failed_reqs = []
    page.on("console", lambda m: console_errs.append(m.text) if m.type == "error" else None)
    page.on("pageerror", lambda e: page_errs.append(str(e)))
    page.on("requestfailed", lambda r: failed_reqs.append(f"{r.url}: {r.failure}"))

    resp = page.goto(PRIMARY_URL, wait_until="networkidle")
    assert resp.status == 200, resp.status
    title = page.title()
    assert title == "URL Shortener", f"Unexpected title on {PRIMARY_URL}: {title}"
    heading = page.locator("h1").inner_text().strip()
    assert heading == "URL Shortener", heading

    first_opt = page.locator("#expiry option").first.inner_text()
    assert first_opt == "Never expires", first_opt

    layout = page.evaluate("""() => {
        const bodyBg = getComputedStyle(document.body).backgroundColor;
        const root = document.getElementById('root');
        const rootBorder = getComputedStyle(root).borderLeftWidth;
        const card = document.querySelector('.container').getBoundingClientRect();
        return {
            bodyBg,
            rootBorder,
            vw: window.innerWidth,
            sw: document.documentElement.scrollWidth,
            cardLeft: card.left,
            cardRight: card.right,
            cardWidth: card.width
        };
    }""")
    assert layout["bodyBg"] == "rgb(15, 23, 42)", layout
    assert layout["rootBorder"] == "0px", layout
    assert layout["sw"] <= layout["vw"], layout
    assert abs(layout["cardLeft"] - (layout["vw"] - layout["cardRight"])) <= 2.0, layout

    # Read-only health check from same-origin browser context
    health = page.evaluate("async () => { const r = await fetch('/health'); return { status: r.status, body: await r.json() }; }")
    assert health["status"] == 200 and health["body"]["status"] == "healthy", health

    # Mobile check on primary
    page.set_viewport_size({"width": 375, "height": 812})
    mobile = page.evaluate("() => ({ vw: window.innerWidth, sw: document.documentElement.scrollWidth })")
    assert mobile["sw"] <= mobile["vw"], mobile

    assert not console_errs and not page_errs and not failed_reqs, (console_errs, page_errs, failed_reqs)
    print(f"PRIMARY {PRIMARY_URL} (read-only) PASS:", {"title": title, "health": health["body"], "layout": layout, "mobile": mobile})
    ctx.close()


def verify_isolated_e2e(browser):
    ctx = browser.new_context(
        viewport={"width": 1280, "height": 800},
        permissions=["clipboard-read", "clipboard-write"],
    )
    page = ctx.new_page()
    console_errs = []
    page_errs = []
    page.on("console", lambda m: console_errs.append(m.text) if m.type == "error" else None)
    page.on("pageerror", lambda e: page_errs.append(str(e)))

    resp = page.goto(ISOLATED_URL, wait_until="networkidle")
    assert resp.status == 200, resp.status

    page.fill("#url", "https://example.com/playwright-e2e-test")
    page.select_option("#expiry", "60")

    with page.expect_response(lambda r: "/api/v1/shorten" in r.url) as api_resp_info:
        page.click("button.submit-btn")
    api_resp = api_resp_info.value
    assert api_resp.status == 201, api_resp.status
    # Verify same-origin request
    assert api_resp.url.startswith(f"{ISOLATED_URL}/api/v1/shorten"), api_resp.url

    page.wait_for_selector(".result-card")
    short_url = page.locator(".result-url").inner_text().strip()
    assert re.fullmatch(rf"{re.escape(ISOLATED_URL)}/[0-9a-zA-Z]{{7}}", short_url), short_url

    orig_text = page.locator(".original-url").inner_text().strip()
    assert "https://example.com/playwright-e2e-test" in orig_text, orig_text

    meta_text = page.locator(".meta-info").inner_text().strip()
    assert "Expires:" in meta_text and ("2026" in meta_text or "Dec" in meta_text), meta_text

    page.click("button:has-text('Copy')")
    page.wait_for_selector("button.copied")
    copied_btn_text = page.locator("button.copied").inner_text().strip()
    clip_val = page.evaluate("() => navigator.clipboard.readText()")
    assert copied_btn_text == "Copied" and clip_val == short_url, (copied_btn_text, clip_val)

    visit_href = page.locator(".result-card a.action-btn").first.get_attribute("href")
    assert visit_href == short_url, visit_href
    redirect_resp = ctx.request.get(visit_href, max_redirects=0)
    assert redirect_resp.status == 302, redirect_resp.status
    assert redirect_resp.headers.get("location") == "https://example.com/playwright-e2e-test", redirect_resp.headers

    # Phase 4: Verify client-side QR code image renders & PNG/SVG downloads exist
    page.wait_for_selector("img.qr-image")
    qr_info = page.evaluate("""() => {
        const img = document.querySelector('img.qr-image');
        return {
            srcPrefix: img ? img.src.slice(0, 22) : '',
            complete: img ? img.complete : false,
            w: img ? img.naturalWidth : 0,
            h: img ? img.naturalHeight : 0,
        };
    }""")
    assert qr_info["complete"] and qr_info["w"] >= 180 and qr_info["w"] == qr_info["h"], qr_info
    assert qr_info["srcPrefix"] == "data:image/png;base64,", qr_info
    png_dl = page.locator("a:has-text('Download PNG')").get_attribute("download")
    assert png_dl and png_dl.endswith("-qr.png"), png_dl

    # Phase 4: Custom alias + custom expiration minutes
    custom_alias = f"e2e-{uuid.uuid4().hex[:6]}"
    page.fill("#url", "https://example.com/custom-e2e")
    page.fill("#custom-alias", custom_alias)
    page.select_option("#expiry", "custom")
    page.fill("#custom-expiry-minutes", "90")
    with page.expect_response(lambda r: "/api/v1/shorten" in r.url) as custom_resp_info:
        page.click("button.submit-btn")
    assert custom_resp_info.value.status == 201
    custom_short_url = page.locator(".result-url").inner_text().strip()
    assert custom_short_url == f"{ISOLATED_URL}/{custom_alias}", custom_short_url
    custom_redir = ctx.request.get(custom_short_url, max_redirects=0)
    assert custom_redir.status == 302 and custom_redir.headers.get("location") == "https://example.com/custom-e2e"

    # Phase 4: Duplicate alias conflict banner (409)
    assert not console_errs and not page_errs, (console_errs, page_errs)
    page.fill("#url", "https://example.com/conflict-e2e")
    page.fill("#custom-alias", custom_alias)
    with page.expect_response(lambda r: "/api/v1/shorten" in r.url) as conflict_resp_info:
        page.click("button.submit-btn")
    assert conflict_resp_info.value.status == 409
    err_banner = page.locator(".error-banner").inner_text().lower()
    assert "already in use" in err_banner, err_banner
    console_errs = [c for c in console_errs if "409 (Conflict)" not in c]

    # Phase 4: Client-side reserved alias rejection
    page.fill("#url", "https://example.com/reserved-e2e")
    page.fill("#custom-alias", "admin")
    page.click("button.submit-btn")
    field_err = page.locator(".field-error").inner_text().lower()
    assert "reserved" in field_err, field_err

    # Phase 4: LocalStorage history persistence across reload, export buttons, remove & clear
    page.reload(wait_until="networkidle")
    history_items = page.locator(".history-list .history-item")
    assert history_items.count() == 2, history_items.count()
    assert page.locator("button:has-text('Export JSON')").is_visible()
    assert page.locator("button:has-text('Export CSV')").is_visible()

    history_items.first.locator("button:has-text('Remove')").click()
    assert history_items.count() == 1
    page.reload(wait_until="networkidle")
    assert page.locator(".history-list .history-item").count() == 1

    page.click("button:has-text('Clear all')")
    page.click("button:has-text('Confirm clear')")
    assert page.locator(".history-list .history-item").count() == 0

    # Privacy toggle disables saving
    page.uncheck("#history-enabled-toggle")
    page.fill("#url", "https://example.com/no-history")
    page.fill("#custom-alias", "")
    page.select_option("#expiry", "")
    with page.expect_response(lambda r: "/api/v1/shorten" in r.url) as nohist_resp:
        page.click("button.submit-btn")
    assert nohist_resp.value.status == 201
    assert page.locator(".history-list .history-item").count() == 0
    page.check("#history-enabled-toggle")

    page.set_viewport_size({"width": 375, "height": 812})
    mobile = page.evaluate("() => ({ vw: window.innerWidth, sw: document.documentElement.scrollWidth })")
    assert mobile["sw"] <= mobile["vw"], mobile

    assert not console_errs and not page_errs, (console_errs, page_errs)
    print(f"ISOLATED {ISOLATED_URL} E2E PASS:", {
        "api_url": api_resp.url,
        "short_url": short_url,
        "custom_short_url": custom_short_url,
        "qr_size": f"{qr_info['w']}x{qr_info['h']}",
        "clipboard_match": clip_val == short_url,
        "visit_redirect_status": redirect_resp.status,
        "mobile": mobile,
    })
    ctx.close()


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            if os.environ.get("SKIP_PRIMARY_READONLY") != "1":
                verify_primary_readonly(browser)
            if os.environ.get("SKIP_ISOLATED_E2E") != "1":
                verify_isolated_e2e(browser)
        finally:
            browser.close()


if __name__ == "__main__":
    main()
