# Repository Guidelines

## Project Structure & Module Organization
`backend/app.py` contains the Flask app, page routes, and `/api/*` endpoints. `backend/recommender.py` holds recommendation logic. `api/index.py` is the Vercel entry point that imports the Flask app. Movie and TV pages are server-rendered with meta tags and JSON-LD (`templates/_seo.html`); `/robots.txt`, `/sitemap.xml` and `/llms.txt` use `SITE_URL` (optional env var). `/`, `/browse`, `/trailers` and `/about` get their head tags from `_front_meta` in `backend/app.py`. `/about` (`templates/about.html`) is the plain description of the site for people, search engines and AI assistants; its questions (`ABOUT_FAQ`, also its FAQPage JSON-LD) and the `/llms.txt` facts (`ABOUT_FACTS`) are in `backend/app.py`, and both must stay true of the code when a feature changes. Every template includes `_icons.html`; the icons and the link preview picture are redrawn with `python tools/make_images.py`.

IndexNow: the public key (`backend/indexnow_key.py`) is served at `/<key>.txt`; after a deploy that adds or changes pages, `python tools/indexnow.py` submits the live sitemap to search engines.

`/api/providers` and `/api/regions` list streaming platforms per country (JustWatch data, credit required). `/api/movies` and `/api/tv_shows` take `provider`, `region` and `pay=free|paid`; the UI is in `static/js/providers.js`.

`backend/trailers.py` serves the `/trailers` page and `/api/trailers` (official YouTube trailers); the UI is in `static/js/trailers.js`, and `static/js/trailer-mix.js` picks what plays next (taste per genre, kept in the browser). `backend/digest.py` handles email: opt-in recommendation and check-in emails sent by the daily cron in `vercel.json` (`/api/cron/digest`), a one-time welcome email, and `/digest/unsubscribe`. `backend/bug_report.py` serves the `/report` page and stores reports in `bug_reports` (`supabase/bug_reports.sql`). Email needs `supabase/digest.sql` and the variables in `REQUIRED_ENV`; the opt-in emails also need `DIGEST_ENABLED=1` and `CRON_SECRET`.

UI files live in `templates/` (Jinja2 pages) and `static/` (`static/js/` for browser logic, `static/css/style.css` for global styles). Database schema and RLS policies live in `supabase/schema.sql`. Keep new server code in `backend/`, not `api/`, unless it is Vercel-specific wiring.

Repository-specific agent notes also exist in `CLAUDE.md`. Keep `AGENTS.md` aligned with it when workflow, architecture, or local command guidance changes.

## Build, Test, and Development Commands
Install dependencies with:

```bash
pip install -r requirements.txt
```

Run the local dev server:

```bash
flask run
FLASK_DEBUG=1 flask run
```

The app serves at `http://localhost:5000`. There is no separate build step; deployment is driven by `vercel.json` and Vercel’s Python runtime.

## Coding Style & Naming Conventions
Follow existing style in each layer. Python uses PEP 8 style with 4-space indentation and `snake_case` for functions and helpers. JavaScript in `static/js/` uses `camelCase` for functions and state fields. Template filenames are lowercase with underscores, such as `movie_detail.html`.

Prefer small helper functions over adding more inline logic to long route handlers. Reuse existing naming patterns like `*_detail.html`, `/api/<type>/<id>`, and `tmdb_get(...)`.

## Testing Guidelines
A small smoke suite lives in `tests/test_app_smoke.py` (run `python -m unittest discover -s tests`; it needs no API keys). There is no lint configuration. For UI changes also verify manually by running `flask run` and exercising the affected page or API route locally.

Read `HANDOFF.md` at the start of a session for the current state, unpushed commits, verification gaps and next steps.

When adding tests later, place them under `tests/` and use filenames like `test_recommender.py`. Focus first on API behavior, recommendation scoring, and auth-sensitive flows.

## Commit & Pull Request Guidelines
Recent history uses short conventional subjects such as `feat: ...` and `fix: ...`. Keep commit messages imperative and scoped, for example `fix: handle empty TMDB responses`.

Pull requests should include a concise summary, linked issue numbers when applicable, and screenshots or short recordings for UI changes. Note any required env vars or Supabase schema changes in the PR description.

## Security & Configuration Tips
Set `TMDB_API_KEY` in a local `.env`. Do not commit secrets. If you change auth or database behavior, update `supabase/schema.sql` and document any required client-side Supabase config changes in `static/js/auth.js`.
