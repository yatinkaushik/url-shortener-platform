-- Remove redundant non-unique index (unique constraint urls_short_code_key already provides a unique B-tree index).
DROP INDEX IF EXISTS idx_urls_short_code;

-- Partial index to support future expired-link cleanup queries without indexing permanent links.
CREATE INDEX IF NOT EXISTS idx_urls_expires_at_active
    ON urls (expires_at)
    WHERE expires_at IS NOT NULL;

-- Database-level integrity constraints verified compatible with all existing records.
ALTER TABLE urls
    ADD CONSTRAINT chk_urls_short_code_format
    CHECK (short_code ~ '^[0-9a-zA-Z]{7}$');

ALTER TABLE urls
    ADD CONSTRAINT chk_urls_expires_after_created
    CHECK (expires_at IS NULL OR expires_at > created_at);

ALTER TABLE urls
    ADD CONSTRAINT chk_urls_original_url_nonempty
    CHECK (char_length(original_url) > 0);
