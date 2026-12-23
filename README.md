# WatchNextAI 🎬

> A movie, TV show, and anime discovery web app powered by Flask and the TMDB API, with recommendations scored from your watch history, an AI chat about each title, user authentication, and a personal watchlist.

---

## 🌟 Features

- **Movies, TV Shows & Anime** — Browse all three content types with dedicated detail pages
- **Categories** — Discover, Trending, Popular, Top Rated, Upcoming, Now Playing, On Air, Airing Today
- **Recommendations** — A fixed scoring formula over TMDB's "recommended" and "similar" lists, weighted by your watch history, ratings and genres (no machine learning). Anime suggestions come from MyAnimeList via Jikan
- **AI Chat** — Ask about a movie, show or anime on its page, answered by a language model through the Groq API
- **Search** — Movies and TV from TMDB, anime from Jikan
- **User Auth** — Sign up / sign in / sign out via Supabase (email + password)
- **Watchlist** — Save titles to your personal watchlist (requires sign in)
- **Comments** — Signed-in users can comment on movies and TV shows
- **Dark / Light Mode** — Theme toggle remembered in the browser
- **Responsive UI** — Works on desktop and mobile
- **Password Strength Meter** — Visual feedback during sign-up
- **Profile Page** — View and manage your account

---

## 🛠 Tech Stack

| Layer | Technology |
|-------|-----------|
| Backend | Python, Flask |
| Frontend | HTML, CSS, Vanilla JavaScript, Jinja2 |
| Auth & DB | Supabase (PostgreSQL) |
| Movie & TV Data | TMDB API |
| Anime Data | Jikan API (unofficial MyAnimeList) |
| AI Chat | Groq API |
| Deployment | Vercel |

---

## 📦 Getting Started

### 1. Clone the repo
```bash
git clone https://github.com/tirth6851/watchnextai.git
cd watchnextai
```

### 2. Install dependencies
```bash
pip install -r requirements.txt
```

### 3. Set up environment variables

Create a `.env` file in the root:
```env
TMDB_API_KEY=your_tmdb_api_key
GROQ_API_KEY=your_groq_api_key
```

> TMDB keys are free at [themoviedb.org](https://www.themoviedb.org/settings/api).
> Groq keys are free at [console.groq.com](https://console.groq.com).

### 4. Configure Supabase auth

In `static/js/auth.js`, replace the placeholders with your own project values from the [Supabase dashboard](https://supabase.com):
```js
const SUPABASE_URL  = 'https://your-project.supabase.co';
const SUPABASE_ANON_KEY = 'your-anon-key';
```
Set the same values as `SUPABASE_URL` and `SUPABASE_ANON_KEY` for the backend, and create the tables with `supabase/schema.sql` (read the warning at the top first: it resets the list tables).

### 5. Run locally
```bash
flask run
```

Open [http://localhost:5000](http://localhost:5000).

### 6. Run the tests
```bash
python -m unittest discover -s tests
```
No API keys are needed. The tests of the browser code are skipped if Node.js is not installed.

---

## 🚀 Deploy to Vercel

1. Push the repo to GitHub
2. Import into [vercel.com](https://vercel.com) — it auto-detects `vercel.json`
3. Add these environment variables in the Vercel dashboard:

| Variable | Required | Description |
|----------|----------|-------------|
| `TMDB_API_KEY` | ✅ Yes | [themoviedb.org](https://www.themoviedb.org/settings/api) |
| `GROQ_API_KEY` | For chat | [console.groq.com](https://console.groq.com) |
| `GROQ_MODEL` | Optional | Chat model, default `openai/gpt-oss-120b` |
| `SUPABASE_URL` | Optional | Defaults to shared instance |
| `SUPABASE_ANON_KEY` | Optional | Defaults to shared instance |
| `SMTP_USER` / `SMTP_PASS` | Optional | For welcome emails, and check-in emails that are only sent if the server process stays alive for hours (not reliable on Vercel) |

4. Deploy — Vercel builds and serves automatically on every push to `main`

---

## 🌐 Live Demo

[watchnextai-orpin.vercel.app](https://watchnextai-orpin.vercel.app)

---

## 📁 Project Structure

```
watchnextai/
├── api/
│   └── index.py          # Vercel serverless entry point
├── backend/
│   ├── app.py            # Flask app & routes
│   └── recommender.py    # Recommendation scoring (TMDB lists + watch history)
├── static/
│   ├── css/style.css
│   ├── images/            # Placeholder poster and person
│   └── js/
│       ├── util.js        # Shared helpers (escaping, placeholders)
│       ├── auth.js        # Supabase auth functions
│       ├── auth-modal.js  # Sign in / sign up modal UI
│       ├── home.js        # Home page
│       └── script.js      # Browse page logic
├── templates/
│   ├── home.html          # Home page
│   ├── index.html         # Browse page
│   ├── movie_detail.html  # Movie detail page
│   ├── tv_detail.html     # TV show detail page
│   ├── anime_detail.html  # Anime detail page
│   ├── person_detail.html # Cast member page
│   ├── onboarding.html    # First-run title picker
│   ├── profile.html       # User profile page
│   ├── privacy.html
│   └── terms.html
├── supabase/schema.sql    # Tables and row-level security
├── tests/
├── requirements.txt
└── vercel.json
```

---

## 👨‍💻 About

Built by **Tirth Patel**, a CS student passionate about AI, Python, and media tech.

- [GitHub](https://github.com/tirth6851)
- [LinkedIn](https://www.linkedin.com/in/tirth-patel-949197346/)

---

## 📝 License

MIT — see [LICENSE](LICENSE).

**Last updated: March 2026**
