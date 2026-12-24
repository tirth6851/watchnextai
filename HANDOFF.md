# Handoff

Current state as of 2026-12-23. Older notes are in git history.

## Live
Streaming platform filter, trailers page, email-code two-step sign-in, opt-in recommendation emails, welcome email, account deletion on the Profile page. The chatbot and anime sections were removed.

## Working on it
- Tests: `python -m unittest discover -s tests` (no keys needed).
- Push to `main` deploys to Vercel.
- Database changes are not automatic. After re-running `supabase/schema.sql`, run `supabase/comment_guard.sql` again.
- Email settings are environment variables; see `REQUIRED_ENV` in `backend/digest.py`.

## Not yet verified
- Trailer sound staying on after a tab switch.
- A recommendation email arriving from the daily job.
- A real deletion through the Profile button.
