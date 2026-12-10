-- Phase 8: Support owner-scoped analytics joins including soft-deleted links without scanning all URLs.
-- Rollback note: DROP INDEX IF EXISTS idx_urls_owner_id_all; is lossless and leaves all data intact.

CREATE INDEX IF NOT EXISTS idx_urls_owner_id_all
    ON urls (owner_id, id)
    WHERE owner_id IS NOT NULL;
