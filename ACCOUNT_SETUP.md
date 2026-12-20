# Sonic Compass account rollout

This branch adds account registration, email confirmation, login, logout, password recovery, server-side sessions, and individual exploration histories.

## Architecture

- Supabase Auth handles email/password identities, confirmation, and password recovery.
- Flask stores only an opaque session identifier in its signed, HttpOnly, Secure production cookie.
- Supabase access and refresh tokens are encrypted in the server-side auth_session table using the Flask SECRET_KEY.
- Genre and Album remain a shared catalogue.
- user_album_progress stores progress separately for each Supabase user.
- The legacy album.explored and album.explored_at columns are retained and are not used by signed-in profiles.

## 1. Apply the schema migration

Before deploying the branch, open Supabase Dashboard -> SQL Editor and run the complete contents of migrations/001_multi_user_accounts.sql.

This creates the application account, progress, and session tables. It does not delete or modify the existing album catalogue or legacy progress columns.

## 2. Add Vercel environment variables

Keep the existing DATABASE_URL and SECRET_KEY.

Add these variables to Vercel:

| Name | Value |
|---|---|
| SUPABASE_URL | Project URL from Supabase -> Project Settings -> API |
| SUPABASE_ANON_KEY | Supabase anon/public key, or use SUPABASE_PUBLISHABLE_KEY with its publishable key value |
| SITE_URL | The canonical production origin, e.g. https://your-project.vercel.app (no path) |

Set the variables for Production and Preview if you want preview deployments to run the new account code.

Never use a Supabase service_role or secret key in this application or in Vercel for this integration.

## 3. Configure Supabase Auth URLs

In Supabase -> Authentication -> URL Configuration:

- Set Site URL to your canonical production origin.
- Add the exact redirect URL https://your-production-host/auth/callback.
- For local development, add http://localhost:5000/auth/callback.
- If testing Vercel preview deployments, add a narrowly scoped Vercel preview wildcard matching your account/team slug and /auth/callback.

The exact production URL must match the value of SITE_URL.

## 4. Configure email delivery

Hosted Supabase projects use a restricted built-in email sender for testing. It sends only to project-team addresses and has a 2-email-per-hour limit. Before allowing friends to register, configure a custom SMTP provider in Supabase -> Authentication -> SMTP Settings.

Use a provider that supports SMTP (for example Resend, Postmark, AWS SES, SendGrid, or Brevo). Store SMTP credentials only in Supabase's SMTP settings, not in the source repository or Vercel environment variables.

Keep email confirmation enabled for public signups. Test both confirmation and password-recovery emails.

## 5. Preserve the existing owner's 57 explored albums

Do this only after:
1. The database schema migration has run.
2. The application is deployed to a private preview or otherwise ready for testing.
3. The owner has successfully created and confirmed their account and signed in once.

Then run the SQL in migrations/002_import_owner_legacy_progress.sql after replacing YOUR_ACCOUNT_ID with the owner account ID returned by:

SELECT id, email, display_name FROM public.app_user ORDER BY created_at;

The script copies the old album.explored = true rows and their existing timestamps into that owner's progress table. It leaves the old album columns untouched and can be safely rerun for that same owner.

Do not run the legacy import using another user's account ID.

## 6. Local development

From the project folder, activate the virtual environment, install requirements, unset DATABASE_URL so SQLite is used, then run python app.py.

To test local authentication, also define SUPABASE_URL, SUPABASE_ANON_KEY (or SUPABASE_PUBLISHABLE_KEY), and SITE_URL=http://localhost:5000 in your local environment. Do not commit .env.

## 7. Verification checklist

- /signup, /login, /forgot-password render.
- The music pages redirect signed-out visitors to /login.
- A new account can register and confirm their email.
- Login and logout work.
- Password recovery sends a usable link and allows a password change.
- User A explores an album; User B still sees it locked/unexplored.
- User A's timeline and analytics do not include User B's progress.
- The owner's imported legacy progress contains 57 albums.
- All 126 catalogue albums and cover artwork still load.
