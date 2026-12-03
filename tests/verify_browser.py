"""Reusable browser verification for primary gateway (read-only) and isolated test stack (E2E)."""

import os
import re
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
    assert first_opt == "Never", first_opt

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

    visit_href = page.locator("a.action-btn").get_attribute("href")
    assert visit_href == short_url, visit_href
    redirect_resp = ctx.request.get(visit_href, max_redirects=0)
    assert redirect_resp.status == 302, redirect_resp.status
    assert redirect_resp.headers.get("location") == "https://example.com/playwright-e2e-test", redirect_resp.headers

    page.set_viewport_size({"width": 375, "height": 812})
    mobile = page.evaluate("() => ({ vw: window.innerWidth, sw: document.documentElement.scrollWidth })")
    assert mobile["sw"] <= mobile["vw"], mobile

    assert not console_errs and not page_errs, (console_errs, page_errs)
    print(f"ISOLATED {ISOLATED_URL} E2E PASS:", {
        "api_url": api_resp.url,
        "short_url": short_url,
        "meta_text": meta_text,
        "clipboard_match": clip_val == short_url,
        "visit_redirect_status": redirect_resp.status,
        "mobile": mobile,
    })
    ctx.close()


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            verify_primary_readonly(browser)
            if os.environ.get("SKIP_ISOLATED_E2E") != "1":
                verify_isolated_e2e(browser)
        finally:
            browser.close()


if __name__ == "__main__":
    main()
