# ADR-0009: Permanent Alias Non-Reuse & Soft Deletion

**Status:** Accepted (Phases 4–5)

## Context
Expired or deleted short links shared publicly may still exist in bookmarks, QR prints, or search indexes; reusing aliases could silently hijack old destinations or rewrite historical click attribution.

## Decision
Never recycle expired or soft-deleted `short_code` values (`deleted_at` marks deletion while keeping the `UNIQUE (short_code)` row permanently and retaining historical `click_events` attribution for account overviews).

## Alternatives Considered
- **Hard deleting expired/deleted rows:** Risks hijacking stale external links and breaks `click_events` historical integrity.

## Consequences & Limitations
- Prevents alias hijacking and preserves analytics referential integrity (`ON DELETE RESTRICT` on `click_events.url_id`).
- Deleted aliases remain permanently claimed in `urls`.
