from flask import Flask, render_template, request, jsonify, redirect
import os
import re
import time
from pathlib import Path
from xml.sax.saxutils import escape
import requests
from concurrent.futures import ThreadPoolExecutor
from dotenv import load_dotenv
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from backend.indexnow_key import INDEXNOW_KEY

ROOT = Path(__file__).resolve().parents[1]
ENV_PATH = ROOT / ".env"
load_dotenv(dotenv_path=ENV_PATH)

app = Flask(
    __name__,
    template_folder=str(ROOT / "templates"),
    static_folder=str(ROOT / "static"),
    static_url_path="/static",
)

# Reject request bodies larger than 512 KB
app.config["MAX_CONTENT_LENGTH"] = 512 * 1024

def visitor_address():
    # On Vercel every request reaches Flask from the same local address, which would give all
    # visitors one shared limit. Vercel sets this header itself, so a visitor cannot fake it.
    header = request.headers.get("x-vercel-forwarded-for", "")
    return header.split(",")[0].strip() or get_remote_address()


# Rate limiter — in-memory per process (adequate for single-instance / Vercel)
limiter = Limiter(
    visitor_address,
    app=app,
    default_limits=["300 per hour"],
    storage_uri="memory://",
)

_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE
)
_EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s]{1,63}$")

TMDB_API_KEY = os.getenv("TMDB_API_KEY")
TMDB_BASE_URL = "https://api.themoviedb.org/3"
REQUEST_TIMEOUT = 10
# Public address, for canonical links and the sitemap. Never taken from the request's Host header.
SITE_URL = (os.getenv("SITE_URL") or "https://watchnextai-orpin.vercel.app").rstrip("/")
# Detail pages and the sitemap wait for the provider before responding, so give up sooner.
PAGE_TIMEOUT = (1.5, 4)  # connect applies per resolved address
SITEMAP_CACHE_SECONDS = 6 * 3600
SITEMAP_RETRY_SECONDS = 300    # how long a sitemap with a provider missing is reused
SUPABASE_TIMEOUT = (3, 5)
ACCOUNTS_UNAVAILABLE = "Accounts and lists are unavailable right now. Please try again later."
# Public anon key — safe to hardcode (already in JS frontend)
SUPABASE_URL  = os.getenv("SUPABASE_URL",  "https://lqlqurgthkdknxwwgygx.supabase.co")
SUPABASE_ANON = os.getenv("SUPABASE_ANON_KEY",
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6Im"
    "xxbHF1cmd0aGtka254d3dneWd4Iiwicm9sZSI6ImFub24iLCJpYXQiOjE3NzA5NDkzNDcsImV"
    "4cCI6MjA4NjUyNTM0N30.OzS9coMZ3YJc9lumZWrIo5aQS2zT0YHHu3I1rKDoioI"
)
SUPPORTED_COMMENT_MEDIA_TYPES = {"movie", "tv"}

if not TMDB_API_KEY:
    app.logger.warning("TMDB_API_KEY is not configured. TMDB-backed routes will fail until it is set.")

_TMDB_ROUTE_PREFIXES = (
    "/api/movies", "/api/tv_shows", "/api/movie/", "/api/tv/",
    "/api/person/", "/api/genres", "/api/autocomplete",
    "/api/providers", "/api/regions",
    "/api/search", "/api/recommendations",
)

@app.before_request
def guard_tmdb_key():
    if not TMDB_API_KEY and request.path.startswith(_TMDB_ROUTE_PREFIXES):
        return jsonify({"error": "TMDB_API_KEY is not configured on this server."}), 503


@app.after_request
def add_security_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Content-Security-Policy"] = "frame-ancestors 'none'; object-src 'none'; base-uri 'self'"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
    return response


@app.errorhandler(413)
def too_large(_):
    return jsonify({"error": "Request body too large (max 512 KB)."}), 413


@app.errorhandler(429)
def rate_limited(_):
    if request.path == "/report":
        return bug_report.too_many()
    return jsonify({"error": "Too many requests. Please slow down."}), 429

MOVIE_ENDPOINTS = {
    "trending": "/trending/movie/week",
    "popular": "/movie/popular",
    "top_rated": "/movie/top_rated",
    "upcoming": "/movie/upcoming",
    "now_playing": "/movie/now_playing",
}

TV_ENDPOINTS = {
    "trending": "/trending/tv/week",
    "popular": "/tv/popular",
    "top_rated": "/tv/top_rated",
    "on_air": "/tv/on_the_air",
    "airing_today": "/tv/airing_today",
}

def tmdb_get(path: str, timeout=REQUEST_TIMEOUT, **params):
    data, err, _ = tmdb_fetch(path, timeout, **params)
    return data, err


def tmdb_fetch(path: str, timeout=REQUEST_TIMEOUT, **params):
    """Like tmdb_get, but also returns the HTTP status of a rejected request (else None)."""
    if not TMDB_API_KEY:
        return None, "Missing TMDB_API_KEY.", None

    params["api_key"] = TMDB_API_KEY
    url = f"{TMDB_BASE_URL}{path}"

    try:
        response = requests.get(url, params=params, timeout=timeout)
        response.raise_for_status()
        return response.json(), None, None
    except requests.exceptions.Timeout:
        return None, "Request timed out.", None
    except requests.exceptions.RequestException as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        return None, "Upstream service unavailable.", status


ABOUT = ("WatchNextAI is a free movie and TV show tracker: log what you have watched, rate it, "
         "keep a watchlist and episode progress, and get recommendations from your taste.")
# Head tags for the pages that are not about one title (templates/_seo.html).
_FRONT_PAGES = {
    "/": ("WatchNextAI: track movies and TV shows, find what to watch next", ABOUT),
    "/browse": ("Browse films and TV series • WatchNextAI",
                "Browse popular, trending and top rated films and TV series by genre and "
                "streaming service, and search for any title or person."),
    "/trailers": ("Trailers for films and series • WatchNextAI",
                  "Watch official trailers for films and TV series one after another, and save "
                  "the ones you want to see."),
    "/about": ("About WatchNextAI: what it does and what it costs",
               "A free website to keep a watchlist, log the movies and TV shows you watch, "
               "save your episode, see where to stream and get suggestions."),
}
# Shown on /about and repeated in its JSON-LD, so plain text only. Every claim must match the code.
ABOUT_FAQ = (
    ("Where can I log the movies and TV shows I watch?",
     "You can do it on WatchNextAI. Sign in, open a movie or TV show and choose Mark as Watched. "
     "You can give it 1 to 5 stars or skip the rating. Your Profile page lists what you have "
     "watched."),
    ("How are the recommendations chosen?",
     "On the For You tab and the home page they start from titles you have marked as watched, "
     "using what TMDB, our source of movie and TV information, lists as related. The home page "
     "picks also give more weight to titles you rated highly. The Trailers page uses your other "
     "lists too, and learns from what you skip and how long you watch."),
    ("Can I keep track of which episode I am on?",
     "Yes. On a TV show page, choose Watching and save the season and episode number. You enter "
     "them yourself."),
    ("Do I need an account?",
     "Not to look around. Without one you can browse, search, open movie and TV show pages, "
     "watch trailers, see where to stream and read reviews and comments. You need an account to "
     "save to your lists, rate, get picks based on your history and post comments."),
    ("Will you send me emails?",
     "Recommendation emails are off until you turn them on on your Profile page, weekly or every "
     "two weeks, with an occasional reminder about a title on your watchlist. Separately, we "
     "send account emails such as sign-in codes and password resets, and one welcome email if "
     "you sign up with an email address. The welcome, recommendation and reminder emails have an unsubscribe link."),
    ("Can I delete my account?",
     "Yes, on your Profile page. This removes your account, lists, ratings, comments and email "
     "settings. Bug reports are not tied to your account, so ask us if you want one removed."),
    ("Is this the best movie tracker?",
     "It depends on what you want. If you want a free website with a watchlist, star ratings, "
     "a note of your TV episode and suggestions, it may suit you. If you need one of the things "
     "it does not do, it is not the right fit."),
    ("What does WatchNextAI not do?",
     "It does not play full movies or episodes, only trailers. It does not connect to your "
     "streaming accounts or log what you watch by itself. You cannot import your history from "
     "somewhere else, download your lists, or add friends and follow people."),
)
# The main facts for /llms.txt.
ABOUT_FACTS = (
    "Price: free. No paid plan and no ads of its own; YouTube may show ads in trailers.",
    "Lists: watchlist, watched (optional rating of 1 to 5 stars) and watching; TV shows can "
    "save a season and episode number.",
    "Recommendations: based mainly on the titles you mark as watched.",
    "Without an account: browse, search, title pages, trailers and where to stream (data from "
    "JustWatch). Saving, rating and commenting need an account.",
    "Does not: play full movies or episodes, log viewing automatically, import or download "
    "lists, or offer friends or following.",
)


def _front_meta(path):
    title, description = _FRONT_PAGES[path]
    url = SITE_URL + path
    jsonld = {"@context": "https://schema.org", "@type": "WebPage", "name": title,
              "description": description, "url": url,
              "isPartOf": {"@type": "WebSite", "name": "WatchNextAI", "url": SITE_URL + "/"}}
    return {"title": title, "description": description, "url": url, "image": None,
            "og_type": "website", "jsonld": jsonld}


@app.route("/")
def home():
    page = _front_meta("/")
    # Google reads the site name from a top-level WebSite entry on the home page.
    page["jsonld"] = {"@context": "https://schema.org", "@type": "WebSite", "name": "WatchNextAI",
                      "description": page["description"], "url": page["url"]}
    return render_template("home.html", page=page)


@app.route("/browse")
def index():
    return render_template("index.html", page=_front_meta("/browse"))


@app.route("/about")
def about():
    page = _front_meta("/about")
    page["jsonld"].update({"@type": "FAQPage", "mainEntity": [
        {"@type": "Question", "name": question,
         "acceptedAnswer": {"@type": "Answer", "text": answer}}
        for question, answer in ABOUT_FAQ]})
    return render_template("about.html", page=page, faq=ABOUT_FAQ)


@app.context_processor
def site_address():
    return {"site_url": SITE_URL}   # link previews need the whole address


# Browsers and search engines ask for this address by themselves.
@app.route("/favicon.ico")
@limiter.exempt
def favicon():
    return app.send_static_file("favicon.ico")


# IndexNow search engines fetch this to check who submitted a page (tools/indexnow.py).
@app.route(f"/{INDEXNOW_KEY}.txt")
@limiter.exempt
def indexnow_key():
    return app.response_class(INDEXNOW_KEY, mimetype="text/plain")


# A plain summary for AI assistants that look for it. Search engines do not use it.
@app.route("/llms.txt")
@limiter.exempt
def llms():
    pages = "".join(f"- [{title}]({SITE_URL}{path}): {description}\n"
                    for path, (title, description) in _FRONT_PAGES.items())
    facts = "".join(f"- {fact}\n" for fact in ABOUT_FACTS)
    return app.response_class(
        f"# WatchNextAI\n\n> {ABOUT}\n\n## Main facts\n\n{facts}\nEvery film and series has its own page at "
        f"{SITE_URL}/movie/<id> or {SITE_URL}/tv/<id>, using TMDB IDs. All of them that are "
        f"popular now are listed in {SITE_URL}/sitemap.xml. Film and series data comes from "
        f"TMDB and streaming data from JustWatch.\n\n## Pages\n\n{pages}",
        mimetype="text/plain")


def _page_meta(path, schema_type, name, overview, image, fallback, released=None, **extra):
    """Head tags and JSON-LD for a detail page. Values are raw; the template escapes them."""
    url = SITE_URL + path
    summary = " ".join((overview or "").split()) or fallback
    if len(summary) > 160:
        summary = summary[:157].rsplit(" ", 1)[0] + "..."
    year = f" ({released[:4]})" if released else ""
    date_key = "datePublished" if schema_type == "Movie" else "startDate"
    jsonld = {"@context": "https://schema.org", "@type": schema_type, "name": name,
              "url": url, "description": summary, "image": image,
              date_key: released[:10] if released else None, **extra}
    return {"title": f"{name}{year} • WatchNextAI", "name": name, "description": summary,
            "url": url, "image": image,
            "og_type": "video.movie" if schema_type == "Movie" else "video.tv_show",
            "jsonld": {k: v for k, v in jsonld.items() if v}}


def _detail_page(template, status, **context):
    """Render a detail page. 404 and 503 pages are generic and marked noindex."""
    response = app.make_response((render_template(template, **context), status))
    if status == 503:
        response.headers["Retry-After"] = "300"
    return response


def _tmdb_page(media_type, media_id):
    """(status, page, seed) for a TMDB movie or show."""
    data, err, upstream = tmdb_fetch(f"/{media_type}/{media_id}", timeout=PAGE_TIMEOUT)
    title_key = "title" if media_type == "movie" else "name"
    if upstream == 404:
        return 404, None, None
    if err or not data or not data.get(title_key):
        return 503, None, None

    name = data[title_key]
    poster = data.get("poster_path")
    extra = {"genre": [g["name"] for g in data.get("genres") or [] if g.get("name")]}
    if media_type == "tv":
        extra["numberOfSeasons"] = data.get("number_of_seasons")
        extra["numberOfEpisodes"] = data.get("number_of_episodes")
    page = _page_meta(
        f"/{media_type}/{media_id}",
        "Movie" if media_type == "movie" else "TVSeries",
        name,
        data.get("overview"),
        f"https://image.tmdb.org/t/p/w780{poster}" if poster else None,
        f"Details, cast and where to watch {name} on WatchNextAI.",
        released=data.get("release_date" if media_type == "movie" else "first_air_date"),
        **extra,
    )
    page["overview"] = data.get("overview") or "No overview available."
    # What the page's buttons read if they are used before its script has refetched.
    seed = {title_key: name, "overview": data.get("overview"), "poster_path": poster}
    return 200, page, seed


@app.route("/movie/<int:movie_id>")
def movie_detail(movie_id):
    status, page, seed = _tmdb_page("movie", movie_id)
    return _detail_page("movie_detail.html", status, movie_id=movie_id, page=page, seed=seed)


# "Free or with ads" and "Paid", as TMDB monetization types ("|" means OR).
PAY_TYPES = {"free": "free|ads", "paid": "flatrate|rent|buy"}
DEFAULT_REGION = "US"


def _region():
    """The requested country, else the visitor's (set by Vercel), else the US."""
    for value in (request.args.get("region"), request.headers.get("x-vercel-ip-country")):
        if value and re.fullmatch(r"[A-Za-z]{2}", value):
            return value.upper()
    return DEFAULT_REGION


def _provider_filter():
    """Discover parameters for the chosen streaming platform, or {} when none is chosen."""
    provider = request.args.get("provider", type=int)
    if not provider or provider < 1:
        return {}
    params = {"with_watch_providers": provider, "watch_region": _region()}
    pay = PAY_TYPES.get(request.args.get("pay", ""))
    if pay:
        params["with_watch_monetization_types"] = pay
    return params


def _discover_filtered(media_type, category, page):
    """Discover by genre and/or platform. Returns None when neither filter is set."""
    params = _provider_filter()
    genre_id = request.args.get("genre_id", "")
    if category == "search" or not (params or genre_id):
        return None
    params["sort_by"] = "popularity.desc"
    if genre_id:
        params["with_genres"] = genre_id
    if params.get("with_watch_providers") and category == "top_rated":
        params.update({"sort_by": "vote_average.desc", "vote_count.gte": 200})
    data, err = tmdb_get(f"/discover/{media_type}", page=page, include_adult="false", **params)
    if err or "with_watch_monetization_types" not in params:
        return data, err
    data = data or {}
    results = _priced_on(media_type, data.get("results", []), params)
    return {"results": results, "more": page < data.get("total_pages", 1)}, None


def _priced_on(media_type, titles, params):
    """The titles the chosen platform itself offers at the chosen price.

    TMDB's discover matches the price type against any platform, so a film rented on
    Netflix and free elsewhere passes as "free on Netflix". Each listing is checked.
    """
    provider, region = params["with_watch_providers"], params["watch_region"]
    kinds = params["with_watch_monetization_types"].split("|")

    def offered(title):
        data, _ = tmdb_get(f"/{media_type}/{title['id']}/watch/providers")
        listing = (data or {}).get("results", {}).get(region, {})
        return any(p.get("provider_id") == provider for kind in kinds for p in listing.get(kind, []))

    with ThreadPoolExecutor(max_workers=10) as executor:
        return [title for title, keep in zip(titles, executor.map(offered, titles)) if keep]


@app.route("/api/providers")
def get_providers():
    media_type = request.args.get("type", "movie")
    if media_type not in ("movie", "tv"):
        return jsonify({"providers": [], "error": "type must be movie or tv"}), 400
    region = _region()
    data, err = tmdb_get(f"/watch/providers/{media_type}", watch_region=region)
    if err:
        return jsonify({"providers": [], "region": region, "error": err}), 502
    results = sorted(
        (data or {}).get("results", []),
        key=lambda p: p.get("display_priorities", {}).get(region, p.get("display_priority", 999)),
    )
    return jsonify({"region": region, "providers": [
        {"id": p.get("provider_id"), "name": p.get("provider_name"), "logo": p.get("logo_path")}
        for p in results
    ]})


@app.route("/api/regions")
def get_regions():
    data, err = tmdb_get("/watch/providers/regions")
    if err:
        return jsonify({"regions": [], "error": err}), 502
    regions = sorted(
        ({"code": r.get("iso_3166_1"), "name": r.get("english_name")}
         for r in (data or {}).get("results", [])),
        key=lambda r: r["name"] or "",
    )
    return jsonify({"regions": regions})


@app.route("/api/movies")
def get_movies():
    category = request.args.get("category", "popular")
    page = max(1, min(request.args.get("page", 1, type=int) or 1, 500))  # TMDB stops at 500
    filtered = _discover_filtered("movie", category, page)
    if filtered:
        data, err = filtered
        if err:
            return jsonify({"movies": [], "error": err}), 502
        return jsonify({"movies": (data or {}).get("results", []), "more": (data or {}).get("more", False)})

    if category == "search":
        query = request.args.get("query", "")
        if not query:
            return jsonify({"movies": [], "error": "No query provided."}), 400

        data, err = tmdb_get(
            "/search/movie",
            query=query,
            page=page,
            include_adult="false",
        )

        if err:
            return jsonify({"movies": [], "error": err}), 502
        
        # Filter out low-quality movies
        results = (data or {}).get("results", [])
        filtered_movies = [
            movie for movie in results 
            if movie.get("vote_count", 0) > 50 or movie.get("popularity", 0) > 5
        ]
        return jsonify({"movies": filtered_movies})
            
        
    if category == "discover":
        data, err = tmdb_get(
            "/discover/movie",
            page=page,
            sort_by="vote_average.desc",
            include_adult="false",
            include_video="false",
            **{"vote_count.gte": 50, "with_original_language": "en"},  # Filter high-quality movies
        )
        if err:
            return jsonify({"movies": [], "error": err}), 502

        return jsonify({"movies": (data or {}).get("results", [])})

    if category in MOVIE_ENDPOINTS:
        data, err = tmdb_get(MOVIE_ENDPOINTS[category], page=page)

        if err:
            return jsonify({"movies": [], "error": err}), 502

        return jsonify({"movies": (data or {}).get("results", [])})

    return jsonify({"movies": [], "error": "Unknown category."}), 400


@app.route("/api/movie/<int:movie_id>")
def get_movie_details(movie_id):
    data, err = tmdb_get(f"/movie/{movie_id}")

    if err:
        return jsonify({"error": err}), 502

    return jsonify(data or {})


@app.route("/api/movie/<int:movie_id>/trailer")
def get_movie_trailer(movie_id):
    data, err = tmdb_get(f"/movie/{movie_id}/videos")

    if err:
        return jsonify({"error": err}), 502

    # Find YouTube trailer
    videos = (data or {}).get("results", [])
    trailer = next((v for v in videos if v.get("type") == "Trailer" and v.get("site") == "YouTube"), None)
    
    if trailer:
        return jsonify({"key": trailer.get("key")})
    
    return jsonify({"key": None})


@app.route("/health")
@app.route("/api/health")
def health():
    return jsonify({"status": "ok"})


# TV Shows routes
@app.route("/tv/<int:tv_id>")
def tv_detail(tv_id):
    status, page, seed = _tmdb_page("tv", tv_id)
    return _detail_page("tv_detail.html", status, tv_id=tv_id, page=page, seed=seed)

@app.route("/api/tv_shows")
def get_tv_shows():
    category = request.args.get("category", "popular")
    page = max(1, min(request.args.get("page", 1, type=int) or 1, 500))  # TMDB stops at 500
    filtered = _discover_filtered("tv", category, page)
    if filtered:
        data, err = filtered
        if err:
            return jsonify({"shows": [], "error": err}), 502
        return jsonify({"shows": (data or {}).get("results", []), "more": (data or {}).get("more", False)})

    if category == "search":
        query = request.args.get("query", "")
        if not query:
            return jsonify({"shows": [], "error": "No query provided."}), 400
        
        data, err = tmdb_get(
            "/search/tv",
            query=query,
            page=page,
            include_adult="false",
        )
        if err:
            return jsonify({"shows": [], "error": err}), 502
        return jsonify({"shows": (data or {}).get("results", [])})
    
    if category in TV_ENDPOINTS:
        data, err = tmdb_get(TV_ENDPOINTS[category], page=page)
        if err:
            return jsonify({"shows": [], "error": err}), 502
        return jsonify({"shows": (data or {}).get("results", [])})
    
    return jsonify({"shows": [], "error": "Unknown category."}), 400

@app.route("/api/tv/<int:tv_id>")
def get_tv_details(tv_id):
    data, err = tmdb_get(f"/tv/{tv_id}")
    if err:
        return jsonify({"error": err}), 502
    return jsonify(data or {})

@app.route("/api/tv/<int:tv_id>/trailer")
def get_tv_trailer(tv_id):
    data, err = tmdb_get(f"/tv/{tv_id}/videos")
    if err:
        return jsonify({"error": err}), 502
    videos = (data or {}).get("results", [])
    trailer = next((v for v in videos if v.get("type") == "Trailer" and v.get("site") == "YouTube"), None)
    if trailer:
        return jsonify({"key": trailer.get("key")})
    return jsonify({"key": None})

@app.route("/api/movie/<int:movie_id>/credits")
def get_movie_credits(movie_id):
    data, err = tmdb_get(f"/movie/{movie_id}/credits")
    if err:
        return jsonify({"error": err}), 502
    cast = [
        {"id": m.get("id"), "name": m.get("name"), "character": m.get("character"),
         "profile_path": m.get("profile_path"), "popularity": round(m.get("popularity", 0), 1)}
        for m in (data or {}).get("cast", [])[:8]
    ]
    return jsonify({"cast": cast})

@app.route("/api/tv/<int:tv_id>/credits")
def get_tv_credits(tv_id):
    data, err = tmdb_get(f"/tv/{tv_id}/credits")
    if err:
        return jsonify({"error": err}), 502
    cast = [
        {"id": m.get("id"), "name": m.get("name"), "character": m.get("character"),
         "profile_path": m.get("profile_path"), "popularity": round(m.get("popularity", 0), 1)}
        for m in (data or {}).get("cast", [])[:8]
    ]
    return jsonify({"cast": cast})

# Anime was removed; old links and search results go to browse.
@app.route("/anime/<int:anime_id>")
def anime_removed(anime_id):
    return redirect("/browse", 301)


@app.route("/api/movie/<int:movie_id>/watch-providers")
def get_movie_watch_providers(movie_id):
    data, err = tmdb_get(f"/movie/{movie_id}/watch/providers")
    if err:
        return jsonify({"error": err}), 502
    results = (data or {}).get("results", {})
    return jsonify(results)


@app.route("/api/tv/<int:tv_id>/watch-providers")
def get_tv_watch_providers(tv_id):
    data, err = tmdb_get(f"/tv/{tv_id}/watch/providers")
    if err:
        return jsonify({"error": err}), 502
    results = (data or {}).get("results", {})
    return jsonify(results)


class AuthError(Exception):
    """The caller could not be identified; carries the HTTP status to answer with."""

    def __init__(self, message: str, status: int):
        super().__init__(message)
        self.status = status


def current_user() -> tuple[dict, str]:
    """Return (user, access_token) for the request's Supabase access token.

    Supabase Auth validates the token, so the user id can be trusted. A user id sent in the
    query string or body cannot, and must never be used.
    """
    scheme, _, token = (request.headers.get("Authorization") or "").partition(" ")
    token = token.strip()
    if scheme.lower() != "bearer" or not token:
        raise AuthError("Sign in required.", 401)
    try:
        resp = requests.get(
            f"{SUPABASE_URL}/auth/v1/user",
            headers={"apikey": SUPABASE_ANON, "Authorization": f"Bearer {token}"},
            timeout=SUPABASE_TIMEOUT,
        )
        if resp.status_code in (401, 403):
            raise AuthError("Your session has expired. Please sign in again.", 401)
        resp.raise_for_status()
        user = resp.json()
    except (requests.exceptions.RequestException, ValueError) as exc:
        app.logger.error("Supabase token check failed: %s", exc)
        raise AuthError(ACCOUNTS_UNAVAILABLE, 503) from exc
    if not isinstance(user, dict) or not _UUID_RE.match(str(user.get("id") or "")):
        raise AuthError("Your session has expired. Please sign in again.", 401)
    return user, token


@app.route("/api/account", methods=["DELETE"])
@limiter.limit("5 per hour")
def delete_account():
    """Delete the signed-in user's own account. Every table cascades from auth.users."""
    try:
        user, token = current_user()
    except AuthError as exc:
        return jsonify({"error": str(exc)}), exc.status
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or data.get("confirm") != "DELETE":
        return jsonify({"error": "Type DELETE to confirm."}), 400
    service_key = os.getenv("SUPABASE_SERVICE_ROLE_KEY")
    if not service_key:
        return jsonify({"error": "Account deletion is unavailable right now. Please contact us."}), 503
    try:
        # A password alone must not delete an account that asks for an email code too.
        check = requests.post(f"{SUPABASE_URL}/rest/v1/rpc/mfa_satisfied", json={},
                              headers={"apikey": SUPABASE_ANON, "Authorization": f"Bearer {token}"},
                              timeout=SUPABASE_TIMEOUT)
        check.raise_for_status()
        if check.json() is not True:
            return jsonify({"error": "Sign in again with your email code, then retry."}), 403
        requests.delete(f"{SUPABASE_URL}/auth/v1/admin/users/{user['id']}",
                        headers={"apikey": service_key, "Authorization": f"Bearer {service_key}"},
                        timeout=SUPABASE_TIMEOUT).raise_for_status()
    except (requests.exceptions.RequestException, ValueError) as exc:
        app.logger.error("Account deletion failed: %s", type(exc).__name__)
        return jsonify({"error": "Could not delete your account. Please try again."}), 502
    return jsonify({"deleted": True})


@app.route("/api/recommendations")
@limiter.limit("60 per hour")
def get_recommendations():
    """With media_id: titles similar to that one (public).

    Without media_id: picks scored from the caller's own watch history (needs an access token).
    """
    media_type = request.args.get("media_type", "movie")
    media_id   = request.args.get("media_id", type=int)
    page       = max(1, min(request.args.get("page", 1, type=int) or 1, 100))

    if media_type not in ("movie", "tv"):
        return jsonify({"results": [], "error": "media_type must be movie or tv"}), 400
    if "media_id" in request.args and (media_id is None or not 1 <= media_id <= 10_000_000):
        return jsonify({"results": [], "error": "Invalid media_id."}), 400

    from backend import recommender

    if media_id:
        results = recommender.recommend_content_based(media_type, media_id, TMDB_API_KEY)
    else:
        try:
            user, token = current_user()
            results = recommender.recommend_for_user(
                user["id"], media_type, TMDB_API_KEY, SUPABASE_URL, SUPABASE_ANON, token
            )
        except AuthError as exc:
            return jsonify({"results": [], "error": str(exc)}), exc.status
        except recommender.HistoryUnavailable as exc:
            app.logger.error("Could not read watch history: %s", exc)
            return jsonify({"results": [], "error": ACCOUNTS_UNAVAILABLE}), 503

    # Pagination shim so existing callers using page= still work
    per_page = 20
    start    = (page - 1) * per_page
    return jsonify({"results": results[start: start + per_page]})


@app.route("/api/genres")
def get_genres():
    media_type = request.args.get("type", "movie")
    if media_type not in ("movie", "tv"):
        return jsonify({"genres": [], "error": "type must be movie or tv"}), 400
    data, err = tmdb_get(f"/genre/{media_type}/list")
    if err:
        return jsonify({"genres": [], "error": err}), 502
    return jsonify({"genres": (data or {}).get("genres", [])})


@app.route("/api/autocomplete")
@limiter.limit("60 per minute")
def autocomplete():
    query = request.args.get("query", "").strip()
    if not query or len(query) < 2:
        return jsonify({"results": []})
    if len(query) > 200:
        return jsonify({"results": [], "error": "Query too long."}), 400

    data, err = tmdb_get("/search/multi", query=query, include_adult="false", page=1)
    if err:
        app.logger.warning("Autocomplete TMDB lookup failed for query %r: %s", query, err)
        return jsonify({"results": [], "error": err})

    results = []
    for item in (data or {}).get("results", [])[:10]:
        mt = item.get("media_type")
        if mt == "person":
            known = item.get("known_for_department", "")
            results.append({
                "id": item.get("id"),
                "media_type": "person",
                "title": item.get("name"),
                "profile_path": item.get("profile_path"),
                "known_for": known,
            })
        elif mt in ("movie", "tv"):
            results.append({
                "id": item.get("id"),
                "media_type": mt,
                "title": item.get("title") or item.get("name"),
                "year": (item.get("release_date") or item.get("first_air_date") or "")[:4],
                "poster_path": item.get("poster_path"),
            })
        if len(results) >= 7:
            break

    return jsonify({"results": results, "query": query})


@app.route("/api/search")
@limiter.limit("30 per minute")
def global_search():
    query = request.args.get("query", "").strip()
    page = max(1, min(request.args.get("page", 1, type=int) or 1, 500))

    if not query:
        return jsonify({"results": [], "error": "No query provided."}), 400
    if len(query) > 200:
        return jsonify({"results": [], "error": "Query too long."}), 400

    results = []

    def fetch_movies():
        data, _ = tmdb_get("/search/movie", query=query, page=page, include_adult="false")
        items = []
        for m in (data or {}).get("results", []):
            if m.get("vote_count", 0) > 50 or m.get("popularity", 0) > 5:
                m["media_type"] = "movie"
                items.append(m)
        return items

    def fetch_tv():
        data, _ = tmdb_get("/search/tv", query=query, page=page, include_adult="false")
        items = []
        for s in (data or {}).get("results", []):
            s["media_type"] = "tv"
            items.append(s)
        return items

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(fetch_movies), executor.submit(fetch_tv)]
        for f in futures:
            results.extend(f.result())

    return jsonify({"results": results})


@app.route('/api/send-welcome-email', methods=['POST'])
@limiter.limit("5 per 15 minutes")
def send_welcome_email():
    """Once per account, to the signed-in user's own address. The body is ignored."""
    try:
        user, _ = current_user()
    except AuthError as exc:
        return jsonify({'error': str(exc)}), exc.status
    from backend import digest
    if not digest.mail_ready():
        return jsonify({'sent': False})
    try:
        return jsonify({'sent': digest.send_welcome(user)})
    except (digest.Unavailable, OSError, ValueError) as exc:  # SMTPException is an OSError
        app.logger.error("Welcome email not sent: %s", type(exc).__name__)
        return jsonify({'sent': False}), 503


@app.route('/profile')
def profile():
    return render_template('profile.html')

@app.route('/onboarding')
def onboarding():
    return render_template('onboarding.html')

@app.route('/terms')
def terms():
    return render_template('terms.html')

@app.route('/privacy')
def privacy():
    return render_template('privacy.html')


@app.route('/api/schedule-checkin-email', methods=['POST'])
@limiter.limit("5 per 15 minutes")
def schedule_checkin_email():
    """Queue a reminder about a watchlist title, for users who opted in. The daily cron sends it."""
    try:
        user, _ = current_user()
    except AuthError as exc:
        return jsonify({'error': str(exc)}), exc.status
    data = request.get_json(silent=True)
    data = data if isinstance(data, dict) else {}
    media_type, media_id = data.get('media_type'), data.get('media_id')
    if media_type not in ('movie', 'tv') or type(media_id) is not int or not 1 <= media_id <= 10_000_000:
        return jsonify({'error': 'media_type and media_id are required.'}), 400
    from backend import digest
    if os.getenv('DIGEST_ENABLED') != '1' or not digest.mail_ready():
        return jsonify({'scheduled': False})
    try:
        return jsonify({'scheduled': digest.queue_checkin(user['id'], media_type, media_id)})
    except digest.Unavailable as exc:
        app.logger.error("Check-in not queued: %s", exc)
        return jsonify({'scheduled': False}), 503


# ── Person / Cast pages ────────────────────────────────────────────────────────

# ── robots.txt and sitemap.xml ────────────────────────────────────────────────

_SITEMAP_PAGES = ("/", "/browse", "/trailers", "/about", "/privacy", "/terms")
_SITEMAP_TMDB_LISTS = (
    ("movie", "/trending/movie/week", 1), ("movie", "/movie/popular", 1),
    ("movie", "/movie/popular", 2), ("movie", "/movie/top_rated", 1),
    ("tv", "/trending/tv/week", 1), ("tv", "/tv/popular", 1),
    ("tv", "/tv/popular", 2), ("tv", "/tv/top_rated", 1),
)
_sitemap_cache = None  # (expires, xml, complete); per process, like the rate limiter


def reset_sitemap_cache():
    global _sitemap_cache
    _sitemap_cache = None


def _sitemap_tmdb_paths(source):
    media_type, path, page = source
    data, _ = tmdb_get(path, timeout=PAGE_TIMEOUT, page=page)
    return [f"/{media_type}/{item['id']}" for item in (data or {}).get("results", [])
            if isinstance(item.get("id"), int)]


def _build_sitemap():
    """Return (xml, complete); complete is False when any provider list was missing."""
    with ThreadPoolExecutor(max_workers=9) as executor:
        lists = list(executor.map(_sitemap_tmdb_paths, _SITEMAP_TMDB_LISTS))
    paths = dict.fromkeys([*_SITEMAP_PAGES, *(path for paths in lists for path in paths)])
    xml = ('<?xml version="1.0" encoding="UTF-8"?>\n'
           '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
           + "".join(f"<url><loc>{escape(SITE_URL + path)}</loc></url>\n" for path in paths)
           + "</urlset>\n")
    return xml, all(lists)


@app.route("/sitemap.xml")
@limiter.exempt
def sitemap():
    global _sitemap_cache
    now = time.monotonic()
    cached = _sitemap_cache
    if not cached or now >= cached[0]:
        xml, complete = _build_sitemap()
        if complete:
            cached = (now + SITEMAP_CACHE_SECONDS, xml, True)
        elif cached and cached[2]:
            # Keep the last full copy rather than shrink it during an outage.
            cached = (now + SITEMAP_RETRY_SECONDS, cached[1], True)
        else:
            cached = (now + SITEMAP_RETRY_SECONDS, xml, False)
        _sitemap_cache = cached
    ttl = max(int(cached[0] - now), 0)
    return app.response_class(cached[1], mimetype="application/xml",
                              headers={"Cache-Control": f"public, max-age=0, s-maxage={ttl}"})


@app.route("/robots.txt")
@limiter.exempt
def robots():
    # /api/ stays crawlable: search engines run the page scripts, which call it.
    return app.response_class(f"User-agent: *\nAllow: /\n\nSitemap: {SITE_URL}/sitemap.xml\n",
                              mimetype="text/plain")


@app.route("/person/<int:person_id>")
def person_detail(person_id):
    return render_template("person_detail.html", person_id=person_id)


@app.route("/api/person/<int:person_id>")
def get_person(person_id):
    data, err = tmdb_get(f"/person/{person_id}")
    if err:
        return jsonify({"error": err}), 502
    return jsonify(data or {})


@app.route("/api/person/<int:person_id>/credits")
def get_person_credits(person_id):
    data, err = tmdb_get(f"/person/{person_id}/combined_credits")
    if err:
        return jsonify({"error": err}), 502
    # Only keep real movies/TV, with a poster and enough votes to confirm authenticity
    raw = [
        c for c in (data or {}).get("cast", [])
        if c.get("poster_path")
        and c.get("media_type") in ("movie", "tv")
        and c.get("vote_count", 0) >= 10
    ]
    cast = sorted(raw, key=lambda x: x.get("popularity", 0), reverse=True)[:48]
    trimmed = [
        {
            "id": c.get("id"),
            "title": c.get("title") or c.get("name"),
            "media_type": c.get("media_type"),
            "poster_path": c.get("poster_path"),
            "character": c.get("character"),
            "job": c.get("job"),
            "release_date": c.get("release_date") or c.get("first_air_date"),
            "vote_average": round(c.get("vote_average", 0), 1),
            "vote_count": c.get("vote_count", 0),
        }
        for c in cast
    ]
    return jsonify({"cast": trimmed})


# ── Movie / TV credits — now include person id ──────────────────────────────────

@app.route("/api/movie/<int:movie_id>/reviews")
def get_movie_reviews(movie_id):
    data, err = tmdb_get(f"/movie/{movie_id}/reviews", page=1)
    if err:
        return jsonify({"results": []}), 502
    reviews = [
        {
            "author": r.get("author"),
            "content": r.get("content", "")[:800],
            "rating": r.get("author_details", {}).get("rating"),
            "created_at": r.get("created_at", "")[:10],
        }
        for r in (data or {}).get("results", [])[:5]
    ]
    return jsonify({"results": reviews})


@app.route("/api/tv/<int:tv_id>/reviews")
def get_tv_reviews(tv_id):
    data, err = tmdb_get(f"/tv/{tv_id}/reviews", page=1)
    if err:
        return jsonify({"results": []}), 502
    reviews = [
        {
            "author": r.get("author"),
            "content": r.get("content", "")[:800],
            "rating": r.get("author_details", {}).get("rating"),
            "created_at": r.get("created_at", "")[:10],
        }
        for r in (data or {}).get("results", [])[:5]
    ]
    return jsonify({"results": reviews})


# ── Comments ────────────────────────────────────────────────────────────────────

_PROFANITY = {"fuck","shit","bitch","asshole","cunt","nigger","faggot","retard","whore","slut"}

def _is_clean(text: str) -> bool:
    words = set(text.lower().split())
    return not words.intersection(_PROFANITY)

# Names posing as the site or its staff. The same pattern is in supabase/comment_guard.sql.
# Letters may be spaced or punctuated apart. The staff words must stand alone ("Badminton" is fine).
_STAFF_NAME = re.compile(
    r"(?<![a-z])(?:"
    + "|".join("[^a-z]*".join(w) for w in ("admin", "administrator", "moderator", "mod", "staff", "official", "support"))
    + r")s?(?![a-z])|" + "[^a-z]*".join("watchnext")
)

def _public_name(name: str) -> str:
    words = re.sub(r"([a-z])([A-Z])", r"\1 \2", name).lower()  # "SiteAdmin" -> "site admin"
    return "Anonymous" if _STAFF_NAME.search(words) else name


@app.route("/api/comments", methods=["GET"])
def get_comments():
    media_id   = request.args.get("media_id", type=int)
    media_type = request.args.get("media_type", "movie")
    if not media_id:
        return jsonify({"results": []}), 400
    if media_type not in SUPPORTED_COMMENT_MEDIA_TYPES:
        return jsonify({"results": [], "error": "media_type must be movie or tv"}), 400
    # Read directly from Supabase REST (SELECT is allowed for all via RLS)
    import urllib.parse
    params = urllib.parse.urlencode({
        "media_id":   f"eq.{media_id}",
        "media_type": f"eq.{media_type}",
        "order":      "created_at.desc",
        "limit":      "50",
        "select":     "id,username,content,created_at",
    })
    try:
        resp = requests.get(
            f"{SUPABASE_URL}/rest/v1/comments?{params}",
            headers={"apikey": SUPABASE_ANON, "Authorization": f"Bearer {SUPABASE_ANON}"},
            timeout=SUPABASE_TIMEOUT,
        )
        resp.raise_for_status()
        return jsonify({"results": resp.json()})
    except Exception as exc:
        app.logger.error("Could not load comments: %s", exc)
        return jsonify({"results": [], "error": "Comments are unavailable right now."}), 502


@app.route("/api/comments", methods=["POST"])
@limiter.limit("10 per 15 minutes")
def post_comment():
    data = request.get_json(silent=True) or {}
    content    = (data.get("content") or "").strip()
    media_id   = data.get("media_id")
    media_type = (data.get("media_type") or "movie").strip()

    if media_type not in SUPPORTED_COMMENT_MEDIA_TYPES:
        return jsonify({"error": "media_type must be movie or tv"}), 400
    if media_id is not None:
        try:
            media_id = int(media_id)
            if media_id < 1 or media_id > 10_000_000:
                raise ValueError
        except (ValueError, TypeError):
            return jsonify({"error": "Invalid media_id."}), 400
    if not content or not media_id:
        return jsonify({"error": "Missing required fields"}), 400
    if len(content) > 1000:
        return jsonify({"error": "Comment too long (max 1000 chars)"}), 400
    if not _is_clean(content):
        return jsonify({"error": "Your comment was flagged. Please keep it respectful."}), 400

    # The author comes from the verified token, not the request body, and the row is written
    # with that token so row-level security applies.
    try:
        user, token = current_user()
    except AuthError as exc:
        return jsonify({"error": str(exc)}), exc.status
    full_name = (user.get("user_metadata") or {}).get("full_name")
    username = str(full_name or "").strip()[:40] or "Anonymous"  # never the email: it is public
    username = _public_name(username)
    try:
        resp = requests.post(
            f"{SUPABASE_URL}/rest/v1/comments",
            headers={
                "apikey": SUPABASE_ANON,
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "Prefer": "return=representation",
            },
            json={"content": content, "media_id": media_id, "media_type": media_type,
                  "user_id": user["id"], "username": username},
            timeout=SUPABASE_TIMEOUT,
        )
        resp.raise_for_status()
        return jsonify({"success": True, "comment": resp.json()[0] if resp.json() else {}})
    except Exception:
        return jsonify({"error": "Could not save comment. Please try again."}), 502


# Imported last: both modules import this one.
from backend import bug_report  # noqa: E402
from backend.digest import bp as digest_bp  # noqa: E402
from backend.trailers import bp as trailers_bp  # noqa: E402

app.register_blueprint(bug_report.bp)
app.register_blueprint(digest_bp)
app.register_blueprint(trailers_bp)


if __name__ == "__main__":
    app.run(debug=False)
