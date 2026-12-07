-- Phase 6: Privacy-conscious click analytics events table.
-- Stores coarse client classifications and daily-rotated HMAC visitor hashes only;
-- zero raw IPs, zero raw User-Agent strings, zero referrer paths/queries, and zero
-- destination URL copies are persisted.

CREATE TABLE IF NOT EXISTS click_events (
    id BIGSERIAL PRIMARY KEY,
    event_id UUID NOT NULL UNIQUE,
    url_id BIGINT NOT NULL REFERENCES urls(id) ON DELETE RESTRICT,
    occurred_at TIMESTAMPTZ NOT NULL,
    received_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    visitor_hash CHAR(64) NOT NULL,
    referrer_host VARCHAR(128) NOT NULL DEFAULT 'Direct / Unknown',
    browser VARCHAR(32) NOT NULL DEFAULT 'Unknown',
    os VARCHAR(32) NOT NULL DEFAULT 'Unknown',
    device VARCHAR(16) NOT NULL DEFAULT 'Other',
    is_bot BOOLEAN NOT NULL DEFAULT FALSE,
    CONSTRAINT chk_click_events_visitor_hash_len CHECK (char_length(visitor_hash) = 64),
    CONSTRAINT chk_click_events_referrer_nonempty CHECK (char_length(trim(referrer_host)) BETWEEN 1 AND 128),
    CONSTRAINT chk_click_events_device_valid CHECK (device IN ('Desktop', 'Mobile', 'Tablet', 'Bot', 'Other'))
);

CREATE INDEX IF NOT EXISTS idx_click_events_url_occurred
    ON click_events (url_id, occurred_at DESC);

CREATE INDEX IF NOT EXISTS idx_click_events_occurred_at
    ON click_events (occurred_at);
