-- Sonic Compass: switch from Supabase email auth to local username/password auth.
-- Existing account/progress rows are preserved. Legacy accounts receive generated
-- usernames and must create a new username/password account to sign in.

ALTER TABLE public.app_user
    ADD COLUMN IF NOT EXISTS username VARCHAR(24),
    ADD COLUMN IF NOT EXISTS password_hash VARCHAR(256);

ALTER TABLE public.app_user
    ALTER COLUMN email DROP NOT NULL;

UPDATE public.app_user
SET username = 'legacy_' || substr(md5(id), 1, 12)
WHERE username IS NULL;

-- Legacy users cannot authenticate with this new local-password system.
-- Give the column a temporary random unusable hash rather than a plaintext password.
UPDATE public.app_user
SET password_hash = '!'
WHERE password_hash IS NULL;

ALTER TABLE public.app_user
    ALTER COLUMN username SET NOT NULL,
    ALTER COLUMN password_hash SET NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS ix_app_user_username
    ON public.app_user (username);
