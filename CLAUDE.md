# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

> `AGENTS.md` serves the same purpose for OpenAI Codex. Keep both files aligned when architecture, commands, or workflow guidance changes.

## Commands

```bash
# Install dependencies
pip install -r requirements.txt

# Run locally (Flask dev server at http://localhost:5000)
flask run

# Run with debug mode
FLASK_DEBUG=1 flask run

# Set env vars (required)
# TMDB_API_KEY
# Optional (Supabase has hardcoded fallbacks): SUPABASE_URL, SUPABASE_ANON_KEY
```

No build step or lint tools. Smoke tests exist: `python -m unittest discover -s tests` (they patch the TMDB key and upstream calls, so no keys are needed). Deployment is via Vercel (push to main → automatic deploy).

**Session handoff:** read `HANDOFF.md` first. It lists what is live and what is not yet verified.

## Architecture

**Stack:** Python/Flask backend, Vanilla JS frontend, Jinja2 templates, Supabase (PostgreSQL + auth), TMDB API.

**Entry point:** `api/index.py` → imports Flask app from `backend/app.py`. Vercel routes all requests here.

### Backend (`backend/app.py`)

Most routes and business logic are in this file (~950 lines); trailers and email are blueprints in `backend/trailers.py` and `backend/digest.py`. Two categories:

- **Page routes** (`/`, `/browse`, `/movie/<id>`, `/tv/<id>`, `/person/<id>`, `/profile`) — render Jinja2 templates
- Movie and TV pages are server-rendered with meta tags and JSON-LD (`templates/_seo.html`); `/robots.txt`, `/sitemap.xml` and `/llms.txt` use `SITE_URL` (optional env var). `/`, `/browse`, `/trailers` and `/about` get their head tags from `_front_meta` in `backend/app.py`. `/about` (`templates/about.html`) is the plain description of the site for people, search engines and AI assistants; its questions (`ABOUT_FAQ`, also its FAQPage JSON-LD) and the `/llms.txt` facts (`ABOUT_FACTS`) are in `backend/app.py`, and both must stay true of the code when a feature changes. Every template includes `_icons.html`; the icons and the link preview picture are redrawn with `python tools/make_images.py`.
- IndexNow: the public key (`backend/indexnow_key.py`) is served at `/<key>.txt`; after a deploy that adds or changes pages, `python tools/indexnow.py` submits the live sitemap to search engines.
- **API routes** (`/api/*`) — return JSON, consumed by frontend JS

Key API groups:
- `/api/movies`, `/api/tv_shows` — paginated content lists with category/genre/search params
- `/api/providers`, `/api/regions` — streaming platforms per country (JustWatch data, credit required). `/api/movies` and `/api/tv_shows` take `provider`, `region` and `pay=free|paid`; UI in `static/js/providers.js`
- `/api/movie/<id>`, `/api/tv/<id>` — details, trailers, credits, watch providers, reviews
- `/api/person/<id>` — cast/crew details and filmography
- `/api/recommendations` — personalized recs (requires user JWT), delegates to `recommender.py`
- `/trailers`, `/api/trailers?ids=movie:N,tv:N` (`backend/trailers.py`) — trailer feed page and lookup of official YouTube trailers, up to 8 IDs per call; UI in `static/js/trailers.js`; what plays next is picked in `static/js/trailer-mix.js` (taste per genre, kept in the browser)
- `/api/cron/digest`, `/digest/unsubscribe` (`backend/digest.py`) — opt-in recommendation and check-in emails, sent by the daily cron in `vercel.json`. Needs `supabase/digest.sql`, the `REQUIRED_ENV` vars, `DIGEST_ENABLED=1` and `CRON_SECRET`. The one-time welcome email is not opt-in and does not need `DIGEST_ENABLED`
- `/api/comments` — user reviews stored in Supabase
- `/report` (`backend/bug_report.py`) — "Report a bug" form; reports go to the `bug_reports` table (`supabase/bug_reports.sql`), readable only in the Supabase dashboard
- `/api/search`, `/api/autocomplete` — unified cross-type search

Helper: `tmdb_get(endpoint, params)` — wraps all TMDB API calls with base URL and API key.

### Recommendation Engine (`backend/recommender.py`)

Content-based filtering:
1. Fetch user's 50 most recent watched items + ratings from Supabase
2. Pick top 8 seeds (rated items preferred)
3. Fetch TMDB `/recommendations` + `/similar` for each seed in parallel (4 threads)
4. Score candidates: freq_score (40%) + weight_score (25%) + genre_score (25%) + quality (10%)
5. Filter already-watched, return top-N

### Frontend (`static/js/`)

- **script.js** — Main browse page: infinite scroll, tab switching (Movies/TV/ForYou), genre sidebar, category buttons, search. Manages `state` object with page/category/contentType/query.
- **auth.js** — Supabase auth functions (signUp, signIn, signOut, passwordReset)
- **auth-modal.js** — Sign in/up modal UI, form validation, password strength meter
- **home.js** — Landing page carousels and hero section

Supabase JS client is initialized client-side in templates with the anon key (public, safe per Supabase's design).

### Database (`supabase/schema.sql`)

Three tables with Row-Level Security (`auth.uid() = user_id`):
- **watchlist** — items to watch
- **watched** — finished items with optional 1–10 rating
- **watching** — in-progress with season/episode tracking

### Templates (`templates/`)

Jinja2. Each content type has its own detail template (`movie_detail.html`, `tv_detail.html`). Browse/discover uses `index.html`. Auth modals are included via partials.

### Styling (`static/css/style.css`)

CSS custom properties for dark/light theming (`--bg`, `--fg`, `--primary`, etc.). Dark by default; light via `html[data-theme="light"]`. Responsive grid with `auto-fit` columns.
