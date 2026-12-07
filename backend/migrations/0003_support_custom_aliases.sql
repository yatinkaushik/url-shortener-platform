-- Expand short_code column to support 3-32 character custom aliases alongside 7-character random Base62 codes.
-- Rollback note: narrowing short_code back to VARCHAR(10) or restoring the 7-char regex
-- will fail if any alias with length != 7 or '-'/'_' characters has been stored.
ALTER TABLE urls
    ALTER COLUMN short_code TYPE VARCHAR(32);

ALTER TABLE urls
    DROP CONSTRAINT chk_urls_short_code_format;

ALTER TABLE urls
    ADD CONSTRAINT chk_urls_short_code_format
    CHECK (short_code ~ '^[0-9a-zA-Z][0-9a-zA-Z_-]{1,30}[0-9a-zA-Z]$');
