-- Sonic Compass: multi-user account and exploration-progress schema.
-- Run once in Supabase Dashboard -> SQL Editor before deploying the new code.
-- Existing genre, album and legacy exploration columns are not altered or deleted.

CREATE TABLE IF NOT EXISTS public.app_user (
    id VARCHAR(36) PRIMARY KEY,
    email VARCHAR(320) NOT NULL UNIQUE,
    display_name VARCHAR(80) NOT NULL,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS public.user_album_progress (
    id BIGSERIAL PRIMARY KEY,
    user_id VARCHAR(36) NOT NULL REFERENCES public.app_user(id) ON DELETE CASCADE,
    album_id INTEGER NOT NULL REFERENCES public.album(id) ON DELETE CASCADE,
    explored BOOLEAN NOT NULL DEFAULT FALSE,
    explored_at TIMESTAMP WITHOUT TIME ZONE,
    CONSTRAINT uq_user_album_progress_user_album UNIQUE (user_id, album_id)
);

CREATE INDEX IF NOT EXISTS ix_user_album_progress_user_explored
    ON public.user_album_progress (user_id, explored);

CREATE TABLE IF NOT EXISTS public.auth_session (
    id VARCHAR(36) PRIMARY KEY,
    user_id VARCHAR(36) NOT NULL REFERENCES public.app_user(id) ON DELETE CASCADE,
    access_token TEXT NOT NULL,
    refresh_token TEXT NOT NULL,
    access_expires_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    expires_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS ix_auth_session_user_id ON public.auth_session (user_id);

-- These tables are accessed only by the Flask backend through DATABASE_URL.
ALTER TABLE public.app_user ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.user_album_progress ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.auth_session ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.app_user FROM anon, authenticated;
REVOKE ALL ON TABLE public.user_album_progress FROM anon, authenticated;
REVOKE ALL ON TABLE public.auth_session FROM anon, authenticated;
