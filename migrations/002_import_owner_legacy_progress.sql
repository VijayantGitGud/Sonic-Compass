-- Run this ONCE AFTER creating and confirming your own Sonic Compass account.
-- Find your account ID with:
-- SELECT id, email, display_name FROM public.app_user ORDER BY created_at;
--
-- Replace YOUR_ACCOUNT_ID below with the id belonging to your own account.
-- This copies the legacy shared explored flags/timestamps into your personal profile.
-- It does not alter the original album.explored or album.explored_at columns.

INSERT INTO public.user_album_progress (user_id, album_id, explored, explored_at)
SELECT 'YOUR_ACCOUNT_ID', album.id, TRUE, album.explored_at
FROM public.album AS album
WHERE album.explored IS TRUE
ON CONFLICT (user_id, album_id)
DO UPDATE SET
    explored = TRUE,
    explored_at = COALESCE(
        public.user_album_progress.explored_at,
        EXCLUDED.explored_at
    );
