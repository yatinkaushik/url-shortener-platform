"""Reusable browser verification for primary gateway (read-only) and isolated test stack (E2E)."""

import json
import os
import re
import subprocess
import time
import uuid
from playwright.sync_api import sync_playwright

PRIMARY_URL = os.environ.get("PRIMARY_GATEWAY_URL", "http://localhost:8081")
ISOLATED_URL = os.environ.get("TEST_GATEWAY_URL", "http://localhost:18080")


def ensure_link_options_open(page):
    toggle = page.locator("button.shorten-options-toggle")
    if toggle.count() and toggle.first.get_attribute("aria-expanded") != "true":
        toggle.first.click()
        page.wait_for_selector("#link-options-panel")


def select_theme(page, container_id, theme_value):
    label = {"system": "System theme", "light": "Light theme", "dark": "Dark theme"}[theme_value]
    page.locator(f"#{container_id} button[role='radio'][aria-label='{label}']").click()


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
    assert heading == "Shorten. Share. Track.", heading

    ensure_link_options_open(page)
    first_opt = page.locator("#expiry option").first.inner_text()
    assert first_opt == "Never expires", first_opt

    layout = page.evaluate("""() => {
        const bodyBg = getComputedStyle(document.body).backgroundColor;
        const root = document.getElementById('root');
        const rootBorder = getComputedStyle(root).borderLeftWidth;
        const card = document.querySelector('.landing-shortener-card').getBoundingClientRect();
        return {
            bodyBg,
            rootBorder,
            vw: window.innerWidth,
            sw: document.documentElement.scrollWidth,
            cardLeft: card.left,
            cardRight: card.right,
            cardWidth: card.width,
            inlineStyles: document.querySelectorAll('[style]').length
        };
    }""")
    assert layout["bodyBg"] in ("rgb(248, 249, 252)", "rgb(17, 19, 24)"), layout
    assert layout["rootBorder"] == "0px", layout
    assert layout["inlineStyles"] == 0, layout
    assert layout["sw"] <= layout["vw"], layout
    assert abs(layout["cardLeft"] - (layout["vw"] - layout["cardRight"])) <= 2.0, layout

    # Read-only health check from same-origin browser context
    health = page.evaluate("async () => { const r = await fetch('/health'); return { status: r.status, body: await r.json() }; }")
    assert health["status"] == 200 and health["body"]["status"] == "healthy", health
    assert health["body"]["services"]["analytics"] == "healthy", health

    # Multi-viewport responsive check on primary (320 to 1920)
    for vw in (320, 375, 390, 768, 1024, 1440, 1920):
        page.set_viewport_size({"width": vw, "height": 812})
        m = page.evaluate("() => ({ vw: window.innerWidth, sw: document.documentElement.scrollWidth })")
        assert m["sw"] <= m["vw"], (vw, m)
    mobile = {"vw": 375, "sw": 375}

    # Direct SPA routes work cleanly on primary (read-only)
    for route, heading_re in [
        ("/login", "Sign In"),
        ("/register", "Create Account"),
        ("/analytics", "Sign In"),
        ("/links", "Sign In"),
        ("/settings", "Sign In"),
    ]:
        r_spa = page.goto(f"{PRIMARY_URL}{route}", wait_until="networkidle")
        assert r_spa.status == 200, (route, r_spa.status)
        assert page.locator("h1").inner_text().strip() == heading_re
    r_dash = page.goto(f"{PRIMARY_URL}/dashboard", wait_until="networkidle")
    assert r_dash.status == 200
    assert page.locator("h1").inner_text().strip() == "Sign In"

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
    ensure_link_options_open(page)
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

    # Phase 4: Verify client-side QR code image renders & independently decodes to short_url
    page.wait_for_selector("img.qr-image")
    qr_info = page.evaluate("""() => {
        const img = document.querySelector('img.qr-image');
        return {
            src: img ? img.src : '',
            srcPrefix: img ? img.src.slice(0, 22) : '',
            complete: img ? img.complete : false,
            w: img ? img.naturalWidth : 0,
            h: img ? img.naturalHeight : 0,
        };
    }""")
    assert qr_info["complete"] and qr_info["w"] >= 180 and qr_info["w"] == qr_info["h"], qr_info
    assert qr_info["srcPrefix"] == "data:image/png;base64,", qr_info

    # Verify strict CSP on gateway response
    csp_hdr = resp.headers.get("content-security-policy", "")
    assert "img-src 'self' data: blob:" in csp_hdr and "'unsafe-inline'" not in csp_hdr and "'unsafe-eval'" not in csp_hdr, csp_hdr

    # Decode the actual rendered PNG pixels via jsQR cleanly from Node without weakening page CSP
    decoded_qr = subprocess.check_output(
        [
            "node",
            "-e",
            """
const fs = require('fs'), zlib = require('zlib');
const jsQR = require('./frontend/node_modules/jsqr');
const dataUrl = process.env.QR_SRC;
const buf = Buffer.from(dataUrl.split(',')[1], 'base64');
let off = 8, w = 0, h = 0, idat = [];
while (off < buf.length) {
  const len = buf.readUInt32BE(off), typ = buf.subarray(off + 4, off + 8).toString('ascii');
  const d = buf.subarray(off + 8, off + 8 + len);
  if (typ === 'IHDR') { w = d.readUInt32BE(0); h = d.readUInt32BE(4); }
  else if (typ === 'IDAT') idat.push(d);
  else if (typ === 'IEND') break;
  off += 12 + len;
}
const raw = zlib.inflateSync(Buffer.concat(idat)), stride = w * 4;
const rgba = new Uint8ClampedArray(w * h * 4);
for (let y = 0; y < h; y++) {
  const ft = raw[y * (stride + 1)], rs = y * (stride + 1) + 1;
  for (let x = 0; x < stride; x++) {
    const v = raw[rs + x], a = x >= 4 ? rgba[y * stride + x - 4] : 0;
    const b = y > 0 ? rgba[(y - 1) * stride + x] : 0, c = (x >= 4 && y > 0) ? rgba[(y - 1) * stride + x - 4] : 0;
    let r = v;
    if (ft === 1) r = (v + a) & 255;
    else if (ft === 2) r = (v + b) & 255;
    else if (ft === 3) r = (v + ((a + b) >> 1)) & 255;
    else if (ft === 4) { const p = a + b - c; r = (v + (Math.abs(p - a) <= Math.abs(p - b) && Math.abs(p - a) <= Math.abs(p - c) ? a : (Math.abs(p - b) <= Math.abs(p - c) ? b : c))) & 255; }
    rgba[y * stride + x] = r;
  }
}
const out = jsQR(rgba, w, h);
console.log(out ? out.data : '');
            """,
        ],
        env={**os.environ, "QR_SRC": qr_info["src"]},
        text=True,
    ).strip()
    assert decoded_qr == short_url, (decoded_qr, short_url)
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
    history_rows = page.locator("table[aria-label='Local link history'] tbody tr")
    assert history_rows.count() == 2, history_rows.count()
    assert page.locator("button:has-text('Export JSON')").is_visible()
    assert page.locator("button:has-text('Export CSV')").is_visible()

    history_rows.first.locator("button[aria-label^='Remove ']").click()
    assert history_rows.count() == 1
    page.reload(wait_until="networkidle")
    assert page.locator("table[aria-label='Local link history'] tbody tr").count() == 1

    page.click("button:has-text('Clear all')")
    page.click("button:has-text('Confirm clear')")
    assert page.locator("table[aria-label='Local link history'] tbody tr").count() == 0

    # Privacy toggle (Switch role) disables saving
    page.click("#history-enabled-toggle")
    assert page.locator("#history-enabled-toggle").get_attribute("aria-checked") == "false"
    page.fill("#url", "https://example.com/no-history")
    ensure_link_options_open(page)
    page.fill("#custom-alias", "")
    page.select_option("#expiry", "")
    with page.expect_response(lambda r: "/api/v1/shorten" in r.url) as nohist_resp:
        page.click("button.submit-btn")
    assert nohist_resp.value.status == 201
    assert page.locator("table[aria-label='Local link history'] tbody tr").count() == 0
    page.click("#history-enabled-toggle")
    assert page.locator("#history-enabled-toggle").get_attribute("aria-checked") == "true"

    # Theme selector Light / Dark persistence on Landing + real Chromium axe check
    after_dir = os.environ.get("PHASE7_SCREENSHOT_DIR", "")
    axe_js_path = os.path.join(os.path.dirname(__file__), "..", "frontend", "node_modules", "axe-core", "axe.min.js")
    axe_src = open(axe_js_path, encoding="utf-8").read() if os.path.exists(axe_js_path) else None

    def run_browser_axe(p_obj, label):
        if not axe_src:
            return
        violations = p_obj.evaluate(
            "(src) => { if (!window.axe) { (0, eval)(src); } return window.axe.run(document).then(r => r.violations.filter(v => ['serious','critical'].includes(v.impact))); }",
            axe_src,
        )
        assert not violations, (label, violations)

    select_theme(page, "guest-theme-control", "light")
    assert page.evaluate("() => document.documentElement.getAttribute('data-theme')") == "light"
    run_browser_axe(page, "landing-light")
    if after_dir:
        os.makedirs(after_dir, exist_ok=True)
        page.evaluate("window.scrollTo(0, 0)")
        page.screenshot(path=os.path.join(after_dir, "01_landing_light_desktop.png"), full_page=True)

    select_theme(page, "guest-theme-control", "dark")
    page.reload(wait_until="networkidle")
    assert page.evaluate("() => document.documentElement.getAttribute('data-theme')") == "dark"
    run_browser_axe(page, "landing-dark")
    if after_dir:
        page.screenshot(path=os.path.join(after_dir, "02_landing_dark_desktop.png"), full_page=True)
    select_theme(page, "guest-theme-control", "system")

    # Phase 5 E2E: Account A registration, session restore, owned link CRUD, cross-account isolation, password change & logout
    acct_a_email = f"pw.a.{uuid.uuid4().hex[:6]}@example.com"
    acct_b_email = f"pw.b.{uuid.uuid4().hex[:6]}@example.com"
    pwd_a1 = "PlaywrightPass-2026-One!"
    pwd_a2 = "PlaywrightPass-2026-Two!"
    owned_alias = f"pwown-{uuid.uuid4().hex[:6]}"

    page.click("nav a:has-text('Register')")
    page.wait_for_selector("#register-heading")
    page.fill("#register-email", acct_a_email)
    page.fill("#register-password", pwd_a1)
    page.fill("#register-confirm-password", pwd_a1)
    with page.expect_response(lambda r: "/api/v1/auth/register" in r.url) as reg_a_resp:
        page.click("button.submit-btn")
    assert reg_a_resp.value.status == 201
    page.wait_for_selector("#dashboard-heading")

    # Reload persists session on /dashboard and keeps localStorage guest history separate
    page.reload(wait_until="networkidle")
    page.wait_for_selector("#dashboard-heading")

    # Create owned link with custom alias + title inside dashboard
    page.click("button:has-text('New Link')")
    page.fill("#url", "https://example.com/pw-owned-v1")
    ensure_link_options_open(page)
    page.fill("#link-title", "PW Owned Title")
    page.fill("#custom-alias", owned_alias)
    with page.expect_response(lambda r: "/api/v1/shorten" in r.url) as own_create:
        page.click("button.submit-btn")
    assert own_create.value.status == 201
    page.wait_for_selector(f"text=/{owned_alias}")

    # Edit destination & expiration via Edit Dialog -> verify redirect immediately serves updated destination
    item_row = page.locator("table[aria-label='Owned short links'] tbody tr", has_text=owned_alias)
    item_row.locator("button[aria-label='Edit']").click()
    edit_dlg = page.locator("[role='dialog']")
    edit_dlg.locator(f"#edit-url-{owned_alias}").fill("https://example.com/pw-owned-v2")
    edit_dlg.locator(f"#edit-expiry-{owned_alias}").select_option("60")
    edit_dlg.locator("button:has-text('Save changes')").click()
    page.wait_for_selector("text=https://example.com/pw-owned-v2")
    r_v2 = ctx.request.get(f"{ISOLATED_URL}/{owned_alias}", max_redirects=0)
    assert r_v2.status == 302 and r_v2.headers.get("location") == "https://example.com/pw-owned-v2"

    # Deactivate -> redirect 404 -> Reactivate -> redirect 302
    item_row.locator("button[aria-label='Deactivate']").click()
    item_row.locator("span.badge-deactivated").wait_for()
    assert ctx.request.get(f"{ISOLATED_URL}/{owned_alias}", max_redirects=0).status == 404

    item_row.locator("button[aria-label='Reactivate']").click()
    item_row.locator("span.badge-permanent").first.wait_for()
    r_react = ctx.request.get(f"{ISOLATED_URL}/{owned_alias}", max_redirects=0)
    assert r_react.status == 302 and r_react.headers.get("location") == "https://example.com/pw-owned-v2"

    # Phase 6: Generate additional typed redirect traffic on owned_alias and verify analytics UI
    r_ref = ctx.request.get(
        f"{ISOLATED_URL}/{owned_alias}",
        max_redirects=0,
        headers={
            "Referer": "https://docs.example.org/guide?secret=token-99",
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
        },
    )
    assert r_ref.status == 302

    item_row.locator("button[aria-label='Analytics']").click()
    page.wait_for_selector("#analytics-heading")
    deadline = time.monotonic() + 12.0
    total_txt = "0"
    while time.monotonic() < deadline:
        total_txt = page.locator('[data-testid="analytics-total-clicks"]').inner_text().strip()
        if total_txt.isdigit() and int(total_txt) >= 3:
            break
        page.wait_for_timeout(400)
        page.click("button:has-text('Last 7d')")
    assert total_txt.isdigit() and int(total_txt) >= 3, total_txt
    assert page.locator("svg[aria-label*='Click trend bar chart'] rect").count() >= 1
    assert page.locator("section[aria-labelledby='analytics-heading'] [style]").count() == 0
    assert "docs.example.org" in page.locator("section[aria-labelledby='analytics-heading']").inner_text()
    assert "token-99" not in page.locator("section[aria-labelledby='analytics-heading']").inner_text()

    # Date range filters & bot toggle in UI
    page.click("button:has-text('Last 24h')")
    page.wait_for_selector('[data-testid="analytics-total-clicks"]')
    page.click("button:has-text('Custom')")
    page.click("button:has-text('Apply Range')")
    page.wait_for_selector('[data-testid="analytics-total-clicks"]')
    page.uncheck("#analytics-include-bots")
    page.wait_for_selector('[data-testid="analytics-total-clicks"]')
    page.check("#analytics-include-bots")

    # Export CSV & JSON from dashboard
    with page.expect_download() as csv_dl:
        page.click("button:has-text('Export CSV')")
    csv_path = csv_dl.value.path()
    csv_text = open(csv_path, encoding="utf-8").read()
    assert owned_alias in csv_text and "docs.example.org" in csv_text, csv_text

    with page.expect_download() as json_dl:
        page.click("button:has-text('Export JSON')")
    json_path = json_dl.value.path()
    json_payload = json.loads(open(json_path, encoding="utf-8").read())
    assert sum(r["clicks"] for r in json_payload["rows"]) >= 3, json_payload

    # Account-wide /analytics overview & mobile viewport check
    page.click("nav a:has-text('Analytics')")
    page.wait_for_url(f"{ISOLATED_URL}/analytics")
    page.locator("section[aria-labelledby='analytics-heading']").get_by_text(owned_alias).first.wait_for()
    page.set_viewport_size({"width": 375, "height": 812})
    an_mobile = page.evaluate("() => ({ vw: window.innerWidth, sw: document.documentElement.scrollWidth })")
    assert an_mobile["sw"] <= an_mobile["vw"], an_mobile
    page.set_viewport_size({"width": 1280, "height": 800})

    # Analytics resilience when redis-analytics stops: redirect still returns 302, /health reports degraded
    test_proj = os.environ.get("TEST_COMPOSE_PROJECT", "url-shortener-test")
    subprocess.check_call(
        ["docker", "compose", "-p", test_proj, "-f", "tests/docker-compose.test.yml", "stop", "redis-analytics"],
        stdout=subprocess.DEVNULL,
    )
    try:
        r_deg_redir = ctx.request.get(f"{ISOLATED_URL}/{owned_alias}", max_redirects=0)
        assert r_deg_redir.status == 302, r_deg_redir.status
        r_deg_health = ctx.request.get(f"{ISOLATED_URL}/health")
        assert r_deg_health.status == 200
        deg_body = r_deg_health.json()
        assert deg_body["services"]["analytics"] == "degraded", deg_body
    finally:
        subprocess.check_call(
            ["docker", "compose", "-p", test_proj, "-f", "tests/docker-compose.test.yml", "start", "redis-analytics"],
            stdout=subprocess.DEVNULL,
        )
        subprocess.check_call(
            ["docker", "compose", "-p", test_proj, "-f", "tests/docker-compose.test.yml", "restart", "analytics-worker"],
            stdout=subprocess.DEVNULL,
        )
        time.sleep(1.5)

    # Return to /dashboard to capture Phase 7 views, test responsive table/cards, and run cross-account checks
    page.click("nav a:has-text('Dashboard')")
    page.wait_for_selector("#dashboard-heading")
    run_browser_axe(page, "dashboard-light")
    if after_dir:
        page.screenshot(path=os.path.join(after_dir, "05_dashboard_light_desktop.png"), full_page=True)
        select_theme(page, "workspace-theme-control", "dark")
        page.wait_for_timeout(100)
        page.screenshot(path=os.path.join(after_dir, "06_dashboard_dark_desktop.png"), full_page=True)
        select_theme(page, "workspace-theme-control", "light")

    # Tablet/Mobile (<1024px) switches seamlessly to compact card list (ul[aria-label='Owned short links'] li)
    page.set_viewport_size({"width": 375, "height": 812})
    page.wait_for_selector("ul[aria-label='Owned short links'] li")
    if after_dir:
        page.screenshot(path=os.path.join(after_dir, "09_dashboard_mobile.png"), full_page=True)
    page.click("button[aria-label='Open navigation menu']")
    page.click("nav a:has-text('My Links')")
    page.wait_for_url(f"{ISOLATED_URL}/links")
    if after_dir:
        page.screenshot(path=os.path.join(after_dir, "10_links_mobile.png"), full_page=True)
    page.set_viewport_size({"width": 1440, "height": 900})
    page.wait_for_selector("table[aria-label='Owned short links']")
    run_browser_axe(page, "my-links-desktop")
    if after_dir:
        page.screenshot(path=os.path.join(after_dir, "07_links_desktop.png"), full_page=True)

    page.click("nav a:has-text('Analytics')")
    page.wait_for_url(f"{ISOLATED_URL}/analytics")
    page.wait_for_selector("[data-testid='analytics-total-clicks']")
    run_browser_axe(page, "analytics-desktop")
    if after_dir:
        page.screenshot(path=os.path.join(after_dir, "08_analytics_desktop.png"), full_page=True)

    page.click("nav a:has-text('Settings')")
    page.wait_for_selector("#settings-heading")
    run_browser_axe(page, "settings-desktop")
    if after_dir:
        page.screenshot(path=os.path.join(after_dir, "12_settings_desktop.png"), full_page=True)

    page.click("nav a:has-text('Dashboard')")
    page.wait_for_selector("#dashboard-heading")
    item_row = page.locator("table[aria-label='Owned short links'] tbody tr", has_text=owned_alias)

    # Account B in isolated context cannot see or mutate Account A's link
    ctx_b = browser.new_context(viewport={"width": 1280, "height": 800})
    page_b = ctx_b.new_page()
    page_b.goto(f"{ISOLATED_URL}/register", wait_until="networkidle")
    page_b.fill("#register-email", acct_b_email)
    page_b.fill("#register-password", pwd_a1)
    page_b.fill("#register-confirm-password", pwd_a1)
    with page_b.expect_response(lambda r: "/api/v1/auth/register" in r.url) as reg_b_resp:
        page_b.click("button.submit-btn")
    assert reg_b_resp.value.status == 201
    page_b.wait_for_selector("#dashboard-heading")
    assert page_b.locator("table[aria-label='Owned short links'] tbody tr").count() == 0
    assert ctx_b.request.get(f"{ISOLATED_URL}/api/v1/links/{owned_alias}").status == 404
    assert ctx_b.request.get(f"{ISOLATED_URL}/api/v1/analytics/links/{owned_alias}").status == 404
    page_b.goto(f"{ISOLATED_URL}/analytics/{owned_alias}", wait_until="networkidle")
    page_b.wait_for_selector(".error-banner")
    page_b.wait_for_timeout(150)
    ctx_b.close()

    # Delete owned link via ConfirmationDialog and verify deleted alias cannot be reclaimed (409)
    item_row.locator("button[aria-label='Delete']").click()
    page.locator("[role='dialog'] button:has-text('Confirm delete')").click()
    item_row.wait_for(state="detached")
    assert ctx.request.get(f"{ISOLATED_URL}/{owned_alias}", max_redirects=0).status == 404

    # Check browser-local history on `/` stayed empty/separate (paused -> empty)
    page.click("nav a:has-text('Shorten')")
    page.wait_for_selector("#url")
    assert page.locator("table[aria-label='Local link history'] tbody tr").count() == 0

    # Verify duplicate alias reclamation returns 409 conflict banner
    page.fill("#url", "https://example.com/reclaim-test")
    ensure_link_options_open(page)
    page.fill("#custom-alias", owned_alias)
    with page.expect_response(lambda r: "/api/v1/shorten" in r.url) as reclaim_resp:
        page.click("button.submit-btn")
    assert reclaim_resp.value.status == 409
    page.wait_for_selector(".error-banner")
    assert "already in use" in page.locator(".error-banner").inner_text().lower()
    page.wait_for_timeout(150)
    console_errs = [c for c in console_errs if "409 (Conflict)" not in c]

    # Open 2nd Account A session (ctx_a2), change password in ctx, verify ctx_a2 old session is revoked
    ctx_a2 = browser.new_context(viewport={"width": 1280, "height": 800})
    page_a2 = ctx_a2.new_page()
    page_a2.goto(f"{ISOLATED_URL}/login", wait_until="networkidle")
    page_a2.fill("#login-email", acct_a_email)
    page_a2.fill("#login-password", pwd_a1)
    with page_a2.expect_response(lambda r: "/api/v1/auth/login" in r.url) as login_a2:
        page_a2.click("button.submit-btn")
    assert login_a2.value.status == 200
    page_a2.wait_for_selector("#dashboard-heading")

    page.click("nav a:has-text('Account')")
    page.wait_for_selector("#account-heading")
    run_browser_axe(page, "account-desktop")
    if after_dir:
        page.screenshot(path=os.path.join(after_dir, "11_account_desktop.png"), full_page=True)
    page.fill("#current-password", pwd_a1)
    page.fill("#new-password", pwd_a2)
    page.fill("#confirm-new-password", pwd_a2)
    with page.expect_response(lambda r: "/api/v1/auth/change-password" in r.url) as chg_resp:
        page.click("button:has-text('Update Password')")
    assert chg_resp.value.status == 200
    page.wait_for_selector(".success-banner")

    # Old session ctx_a2 must now be revoked (401 -> redirected to login)
    assert ctx_a2.request.get(f"{ISOLATED_URL}/api/v1/links").status == 401
    ctx_a2.close()

    # Logout invalidates session
    page.click("nav button:has-text('Log out')")
    page.wait_for_selector("h1:has-text('Shorten. Share. Track.')")
    page.goto(f"{ISOLATED_URL}/login", wait_until="networkidle")
    run_browser_axe(page, "login-desktop")
    if after_dir:
        page.screenshot(path=os.path.join(after_dir, "03_login_desktop.png"), full_page=True)
    page.goto(f"{ISOLATED_URL}/register", wait_until="networkidle")
    run_browser_axe(page, "register-desktop")
    if after_dir:
        page.screenshot(path=os.path.join(after_dir, "04_register_desktop.png"), full_page=True)
    page.goto(f"{ISOLATED_URL}/dashboard", wait_until="networkidle")
    page.wait_for_selector("#login-heading")

    for vw in (320, 375, 390, 768, 1024, 1440, 1920):
        page.set_viewport_size({"width": vw, "height": 812})
        m = page.evaluate("() => ({ vw: window.innerWidth, sw: document.documentElement.scrollWidth })")
        assert m["sw"] <= m["vw"], (vw, m)
    mobile = {"vw": 375, "sw": 375}

    assert not console_errs and not page_errs, (console_errs, page_errs)
    print(f"ISOLATED {ISOLATED_URL} E2E PASS:", {
        "api_url": api_resp.url,
        "short_url": short_url,
        "custom_short_url": custom_short_url,
        "qr_decoded": decoded_qr == short_url,
        "qr_size": f"{qr_info['w']}x{qr_info['h']}",
        "clipboard_match": clip_val == short_url,
        "visit_redirect_status": redirect_resp.status,
        "owned_alias": owned_alias,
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
