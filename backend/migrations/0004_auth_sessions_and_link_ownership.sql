-- Phase 5: User accounts, opaque server sessions, and ownership-based link lifecycle.
-- Rollback note: Reverting this migration after Phase 5 traffic would drop user accounts,
-- active sessions, and link ownership/lifecycle columns; restore from a pre-migration backup instead.

CREATE TABLE IF NOT EXISTS users (
    id BIGSERIAL PRIMARY KEY,
    email VARCHAR(254) NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    password_changed_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT chk_users_email_nonempty CHECK (char_length(trim(email)) BETWEEN 3 AND 254),
    CONSTRAINT chk_users_email_lowercase CHECK (email = lower(email))
);

CREATE TABLE IF NOT EXISTS user_sessions (
    id UUID PRIMARY KEY,
    user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token_hash CHAR(64) NOT NULL UNIQUE,
    csrf_secret CHAR(64) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_seen_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    idle_expires_at TIMESTAMPTZ NOT NULL,
    absolute_expires_at TIMESTAMPTZ NOT NULL,
    revoked_at TIMESTAMPTZ NULL,
    user_agent VARCHAR(255) NULL,
    CONSTRAINT chk_user_sessions_expires_order CHECK (idle_expires_at <= absolute_expires_at)
);

CREATE INDEX IF NOT EXISTS idx_user_sessions_user_id
    ON user_sessions (user_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_user_sessions_active_expiry
    ON user_sessions (idle_expires_at, absolute_expires_at)
    WHERE revoked_at IS NULL;

ALTER TABLE urls
    ADD COLUMN IF NOT EXISTS owner_id BIGINT NULL REFERENCES users(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS title VARCHAR(120) NULL,
    ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    ADD COLUMN IF NOT EXISTS deactivated_at TIMESTAMPTZ NULL,
    ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMPTZ NULL;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'public.urls'::regclass AND conname = 'chk_urls_title_length'
    ) THEN
        ALTER TABLE urls
            ADD CONSTRAINT chk_urls_title_length CHECK (title IS NULL OR char_length(title) <= 120);
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_urls_owner_created
    ON urls (owner_id, created_at DESC, id DESC)
    WHERE owner_id IS NOT NULL AND deleted_at IS NULL;

CREATE INDEX IF NOT EXISTS idx_urls_owner_updated
    ON urls (owner_id, updated_at DESC, id DESC)
    WHERE owner_id IS NOT NULL AND deleted_at IS NULL;
