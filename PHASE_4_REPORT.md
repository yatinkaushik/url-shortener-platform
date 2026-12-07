# Phase 4 Report: Custom Aliases, QR Codes, Link History and Sharing

**Date:** 2026-12-07  
**Workspace:** `d:\VS code\url-shortener`  
**Previous Commit (Phase 3):** `841aa74`  

---

## 1. Executive Summary

Phase 4 introduced user-requested link features — optional custom aliases, client-side PNG/SVG QR codes, browser-local link history with privacy controls and JSON/CSV export, improved expiration presets/custom duration, and one-click sharing — while preserving all Phase 1–3 engineering and security foundations, keeping all 8 primary PostgreSQL records intact (`SHA256` digest `687363931619953c`), and leaving unrelated host services untouched.

**Key Outcomes:**
- **Custom Aliases & Database Migration `0003`:** Expanded `urls.short_code` from `VARCHAR(10)` to `VARCHAR(32)` and updated `chk_urls_short_code_format` to `^[0-9a-zA-Z][0-9a-zA-Z_-]{1,30}[0-9a-zA-Z]$` in [0003_support_custom_aliases.sql](backend/migrations/0003_support_custom_aliases.sql), keeping migrations `0001` and `0002` unmodified (`checksum_mismatches: []`).
- **Reserved-Namespace & Conflict Defense:** Added [alias_validator.py](backend/app/core/alias_validator.py) enforcing `3–32` chars, boundary alphanumerics, `[0-9a-zA-Z_-]`, and case-insensitive `RESERVED_ALIASES`; random `generate_short_code()` skips reserved words; duplicate or random-code collisions return HTTP `409` (`AliasConflictError`) atomically via PostgreSQL `UNIQUE`, without reusing or overwriting expired aliases; `create_short_url` overwrites any negative-cache entry on creation.
- **Gateway Routing & Strict CSP:** Updated [nginx.conf](nginx/nginx.conf) with `location ^~ /api/`, `location ^~ /assets/`, a case-insensitive reserved-route regex (`location ~ "^(?i)/..."`) evaluated before `location ~ "^/[0-9a-zA-Z][0-9a-zA-Z_-]{1,30}[0-9a-zA-Z]$"`, and `img-src 'self' data: blob:` in CSP (with zero `'unsafe-inline'` or `'unsafe-eval'`).
- **Client-Side QR Codes, Browser-Local History & Modular React Refactor:** Refactored [App.jsx](frontend/src/App.jsx) into focused modules (`src/api/`, `src/components/`, `src/hooks/`, `src/utils/`), added client-side PNG/sanitized-SVG QR generation (`qrcode`), `localStorage` link history (`urlShortener.linkHistory.v1`, 100-entry cap, deduplication, malformed-storage recovery, opt-out toggle, remove/confirm clear-all, JSON/CSV formula-safe export), Web Share + Clipboard API support, and preset + custom (`1–525600` min) expiration selection.
- **Verification:** **122/122 backend tests passed (`92%` coverage)**, **8/8 frontend Vitest unit/integration tests passed**, `oxlint` reported **0 warnings / 0 errors**, `pip-audit` and `npm audit` reported **0 vulnerabilities**, restored-copy backup migration (`0001`–`0003`) preserved all 8 rows with least privilege (`can_sel=t, can_ins=t, can_upd=f, can_del=f`), isolated API (`8/8`) and Playwright E2E checks passed on `:18080`, and read-only Playwright + security-header checks passed on `:8081`.

---

## 2. Database Backup & Migration `0003` Verification

- **Pre-Phase-4 Backup (Outside Tracked Tree):** `C:\Users\kaush\.gemini\antigravity\brain\c8df637b-6e51-4431-99a6-f6b8bdb915aa\scratch\urlshortener_pre_phase4_backup_20261207.sql` (`5,675` bytes).
- **Restored-Copy Migration Rehearsal:** Restored the pre-Phase-4 SQL backup into an ephemeral `restore_copy_p4` DB inside the isolated Postgres container, executed `python -m app.db.migrate up` (`Applied migration 0003_support_custom_aliases in 9ms.`), verified `['0001', '0002', '0003']`, `row_count=8, min_id=1, max_id=8`, `character_maximum_length=32`, and runtime role privileges (`can_sel=t, can_ins=t, can_upd=f, can_del=f`).
- **Live Primary Verification:**
  - `migrate status`: `{'applied': ['0001', '0002', '0003'], 'pending': [], 'checksum_mismatches': [], 'is_up_to_date': True}`.
  - Live primary `urls` row verification: `8` rows (`min_id=1`, `max_id=8`), canonical row SHA-256 digest `687363931619953c` identical before and after Phase 4 (`sha256_match: True`).
  - `short_code` max length: `32`; `shortener_app` runtime role remains non-superuser (`rolsuper=f`) with `SELECT`/`INSERT` only (`UPDATE=f`, `DELETE=f`).

---

## 3. Custom Alias Specification, Reserved Namespaces & Conflict Handling

| Rule / Behavior | Implementation |
| :--- | :--- |
| **Syntax & Bounds** | `^[0-9a-zA-Z][0-9a-zA-Z_-]{1,30}[0-9a-zA-Z]$` (`ALIAS_MIN_LENGTH=3`, `ALIAS_MAX_LENGTH=32`), no whitespace/control chars/slashes/dots/`%`. Enforced in Pydantic schema (`ShortenRequest`), Postgres `CHECK` constraint, Nginx gateway regex, and frontend `validation.js`. |
| **Case Sensitivity** | Aliases are stored and compared case-sensitively (`MyLink` and `mylink` resolve independently). |
| **Reserved Namespaces** | `RESERVED_ALIASES` checked case-insensitively (`api`, `v1`, `shorten`, `health`, `ready`, `live`, `docs`, `redoc`, `openapi`, `assets`, `static`, `admin`, `login`, `logout`, `register`, `auth`, `account`, `profile`, `users`, `dashboard`, `settings`, `metrics`, `status`, `favicon`, `robots`, `sitemap`, `manifest`, `well-known`, `urls`, `links`, `qr`, `history`, `export`). |
| **Gateway Route Precedence** | [nginx.conf](nginx/nginx.conf) evaluates `^~ /api/`, `^~ /assets/`, exact health endpoints, and case-insensitive reserved routes `(?i)` **before** the short-code proxy regex; `/Admin` serves the frontend SPA directly without querying PostgreSQL. |
| **Collision & Expiration Policy** | Duplicate custom aliases or collisions with existing random 7-char codes raise `AliasConflictError` -> HTTP `409` (`"This custom alias is already in use. Please choose another."`). Expired aliases continue returning `404` on `GET` and `409` on `POST` (no overwrite/reuse; append-only runtime role). |
| **Concurrency & Negative Cache** | Tested with 6 concurrent `POST` threads claiming the same alias -> strictly `1 x 201` and `5 x 409`. Creating a custom alias overwrites any active negative-cache sentinel in Redis (`set_cached_url`), so subsequent `GET /{alias}` resolves `302` immediately. |
| **Malformed Path Bypass** | `is_valid_lookup_code` rejects malformed or reserved paths (`/ab`, `/-bad`, `/bad.txt`, `/Admin`, `/API`, 33-char strings) with HTTP `404` before calling Redis or PostgreSQL. |

---

## 4. Client-Side QR Codes, Browser-Local History & Frontend Modules

- **QR Code Generation ([qrGenerator.js](frontend/src/utils/qrGenerator.js), [QRPreview.jsx](frontend/src/components/QRPreview.jsx)):**
  - Uses local `qrcode@1.5.4` (`QRCode.toDataURL` PNG & `QRCode.toString` SVG) — zero external requests.
  - Renders PNG data URL in `<img className="qr-image" />` under strict CSP (`img-src 'self' data: blob:`).
  - SVG export passes `DOMParser` XML parsing + strict element/attribute allowlist sanitization (stripping `<script>`, `<foreignObject>`, `on*`, non-SVG elements) and exports via `Blob` URL.
- **Browser-Local Link History ([useLinkHistory.js](frontend/src/hooks/useLinkHistory.js), [HistoryList.jsx](frontend/src/components/HistoryList.jsx), [exportHistory.js](frontend/src/utils/exportHistory.js)):**
  - Persists to `localStorage` (`urlShortener.linkHistory.v1`, opt-out flag `urlShortener.historyEnabled.v1`).
  - Caps history at `100` entries, deduplicates repeated creations (`short_code` key), recovers cleanly from malformed JSON without crashing, and computes client-side expired badge indicators.
  - Provides per-entry `Remove`, two-step `Clear all` -> `Confirm clear`, opt-out toggle (`#history-enabled-toggle`), and JSON / CSV downloads (`serializeHistoryToCsv` prefixes leading `=`, `+`, `-`, `@`, `\t`, `\r` with `'` to neutralize CSV formula injection).
- **Build & Test Dependency Isolation:** Production frontend container copies only Vite's `/app/dist` output into `nginx:alpine`; confirmed `/usr/share/nginx/html/assets` contains strictly `index-*.js` and `index-*.css` with zero Vitest/test artifacts.

---

## 5. Verification Results Summary

| Check | Outcome | Observed Result |
| :--- | :--- | :--- |
| **Backend Pytest + Coverage (Isolated)** | Passed | **122 passed, 2 third-party deprecation warnings**, **92% coverage** (`alias_validator.py` `100%`, `shortener.py` `100%`, `redirect.py` `100%`, `urls.py` `100%`, `url_repository.py` `100%`) |
| **Frontend Vitest Unit/Component Suite** | Passed | **1 file, 8 passed** (random shorten, alias validation/reserved rejection, `409`/network errors, custom expiry bounds, QR PNG decodability verified via `jsqr`, clipboard fallback, history cap/dedup/malformed recovery/opt-out/remove/clear, CSV formula neutralization) |
| **Frontend Lint & Build (`frontend/`)** | Passed | `oxlint`: **0 warnings, 0 errors** on 14 files; `vite build`: `267.04 kB` JS bundle (`built in 1.01s`) |
| **Dependency Security Audits** | Passed | `pip-audit -r requirements.txt`: `No known vulnerabilities found`; `pip-audit -r requirements-dev.txt`: `No known vulnerabilities found`; `npm audit`: `0` vulnerabilities across `210` packages |
| **Nginx Syntax Validation** | Passed | `nginx -t` inside gateway container: `syntax is ok` / `test is successful` |
| **Restored-Backup Migration Rehearsal** | Passed | `0001`–`0003` applied on restored `urlshortener_pre_phase4_backup_20261207.sql`; `8` rows preserved; `test_app` has `SELECT/INSERT` only |
| **Isolated API Security & Feature Verification (`:18080`)** | Passed | **8/8 checks passed** (security headers/CSP, random link, cache `HIT`/`MISS`, unsafe URL `422` & `16k` body `413`, expired link `404`, negative caching & invalid-format DB skip, custom aliases/`409`/case sensitivity/negative-cache overwrite/`/Admin` SPA bypass, forged `X-Forwarded-For` blocked + `10x 201`, 11th `429`) |
| **Isolated Playwright E2E (`:18080`)** | Passed | Verified same-origin API, random + custom alias creation, `90m` custom expiry, `200x200` QR PNG render + download, clipboard copy, `302` redirect, `409` banner, inline reserved rejection, reload history persistence (`2 -> 1 -> 0`), opt-out toggle, mobile `375x812` (`sw=375 <= vw=375`), zero console/page errors (excluding the deliberate `409` network log) |
| **Primary Stack Health, Recovery & Read-Only Browser Check (`:8081`)** | Passed | All 5 runtime containers `Up (healthy)`, `migrator Exited (0)`, `127.0.0.1:8081->8080/tcp`, `/`, `/health`, `/Admin` return `200` with CSP (`img-src 'self' data: blob:`, zero `unsafe-inline`/`unsafe-eval`), controlled `backend` + `nginx` restart recovered cleanly, read-only Playwright passed (`layout` + mobile `375x812`) |

---

## 6. Residual Risks & Scope Notes

- See [SECURITY.md](SECURITY.md) for the updated threat model, including the pre-existing Redis `--maxmemory 128mb --maxmemory-policy allkeys-lru` configuration (shared between cache and rate-limit keys; documented as a multi-node/production hardening item to split into an un-evicted rate-limit keyspace).
- Unrelated host processes, volumes, and services were untouched, and no Git remote or external push was created.
