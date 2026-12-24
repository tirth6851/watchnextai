from flask import Flask, render_template, request, jsonify
import base64
import json
import os
import re
import smtplib
import threading
import time
import random
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr
from pathlib import Path
from xml.sax.saxutils import escape
import requests
from concurrent.futures import ThreadPoolExecutor
from dotenv import load_dotenv
from groq import Groq
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address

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

# Rate limiter — in-memory per process (adequate for single-instance / Vercel)
limiter = Limiter(
    get_remote_address,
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
# Jikan (anime) is often slow or unreachable, so pages must not wait the full REQUEST_TIMEOUT
# for it, least of all the combined /api/search. (connect, read) seconds.
JIKAN_TIMEOUT = (3, 5)
JIKAN_SEARCH_TIMEOUT = (3, 4)
JIKAN_CACHE_SECONDS = 600      # how long a good answer is reused
JIKAN_COOLDOWN_SECONDS = 60    # after an outage, how long to answer without calling Jikan
JIKAN_CACHE_MAX = 256
ANIME_UNAVAILABLE = "Anime listings are unavailable right now. Please try again in a few minutes."
SUPABASE_TIMEOUT = (3, 5)
ACCOUNTS_UNAVAILABLE = "Accounts and lists are unavailable right now. Please try again later."
# Public anon key — safe to hardcode (already in JS frontend)
SUPABASE_URL  = os.getenv("SUPABASE_URL",  "https://lqlqurgthkdknxwwgygx.supabase.co")
SUPABASE_ANON = os.getenv("SUPABASE_ANON_KEY",
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6Im"
    "xxbHF1cmd0aGtka254d3dneWd4Iiwicm9sZSI6ImFub24iLCJpYXQiOjE3NzA5NDkzNDcsImV"
    "4cCI6MjA4NjUyNTM0N30.OzS9coMZ3YJc9lumZWrIo5aQS2zT0YHHu3I1rKDoioI"
)
GROQ_API_KEY = os.getenv("GROQ_API_KEY")
# Groq retires models regularly, so the model can be changed without a code change.
GROQ_MODEL = os.getenv("GROQ_MODEL") or "openai/gpt-oss-120b"
CHAT_UNAVAILABLE = "Chat is unavailable right now. Please try again later."
SUPPORTED_COMMENT_MEDIA_TYPES = {"movie", "tv", "anime"}

# Initialize Groq client
if GROQ_API_KEY:
    groq_client = Groq(api_key=GROQ_API_KEY, timeout=25.0, max_retries=1)
else:
    groq_client = None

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
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
    return response


@app.errorhandler(413)
def too_large(_):
    return jsonify({"error": "Request body too large (max 512 KB)."}), 413


@app.errorhandler(429)
def rate_limited(_):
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

# Jikan API (MyAnimeList) for anime
JIKAN_BASE_URL = "https://api.jikan.moe/v4"


class JikanError(Exception):
    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


# Per process, like the rate limiter: each Vercel instance keeps its own copy.
_jikan_lock = threading.Lock()
_jikan_cache: dict = {}
_jikan_down_until = 0.0


def reset_jikan_state():
    global _jikan_down_until
    with _jikan_lock:
        _jikan_cache.clear()
        _jikan_down_until = 0.0


def jikan_get(path: str, timeout=JIKAN_TIMEOUT, **params):
    """Return the "data" part of a Jikan response, or raise JikanError.

    Good answers are cached briefly. After an outage, calls are skipped for a short cooldown
    so that one slow request does not become one per visitor; an expired answer is better
    than none and is served meanwhile.
    """
    global _jikan_down_until
    key = (path, tuple(sorted(params.items())))
    now = time.monotonic()
    with _jikan_lock:
        cached = _jikan_cache.get(key)
        down = now < _jikan_down_until
    if cached and (down or now - cached[0] < JIKAN_CACHE_SECONDS):
        return cached[1]
    if down:
        raise JikanError(ANIME_UNAVAILABLE)

    try:
        response = requests.get(f"{JIKAN_BASE_URL}{path}", params=params, timeout=timeout)
        if response.status_code == 404:
            raise JikanError("Anime not found.", 404)
        response.raise_for_status()
        data = response.json().get("data")
    except (requests.exceptions.RequestException, ValueError) as exc:
        app.logger.warning("Jikan request failed for %s: %s", path, exc)
        # Only an outage pauses all calls. A rejected request (400, 429…) says nothing
        # about the next one, and visitors control parts of the request.
        if isinstance(exc, (requests.exceptions.Timeout, requests.exceptions.ConnectionError)) \
                or getattr(getattr(exc, "response", None), "status_code", None) in (502, 503, 504):
            with _jikan_lock:
                _jikan_down_until = time.monotonic() + JIKAN_COOLDOWN_SECONDS
        if cached:
            return cached[1]
        raise JikanError(ANIME_UNAVAILABLE) from exc

    with _jikan_lock:
        if len(_jikan_cache) >= JIKAN_CACHE_MAX:
            _jikan_cache.pop(next(iter(_jikan_cache)))
        _jikan_cache[key] = (time.monotonic(), data)
    return data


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


@app.route("/")
def home():
    return render_template("home.html")


@app.route("/browse")
def index():
    return render_template("index.html")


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
    # What the page's buttons and chat read if they are used before its script has refetched.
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
    return tmdb_get(f"/discover/{media_type}", page=page, include_adult="false", **params)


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
    page = request.args.get("page", 1, type=int)
    filtered = _discover_filtered("movie", category, page)
    if filtered:
        data, err = filtered
        if err:
            return jsonify({"movies": [], "error": err}), 502
        return jsonify({"movies": (data or {}).get("results", [])})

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


@app.route("/api/chat", methods=["POST"])
@limiter.limit("20 per hour")
def chat():
    if not groq_client:
        app.logger.error("Chat requested but GROQ_API_KEY is not configured.")
        return jsonify({"error": CHAT_UNAVAILABLE}), 503

    try:
        data = request.get_json(silent=True) or {}
        if not isinstance(data, dict):
            return jsonify({"error": "Invalid JSON body."}), 400
        movie_title    = str(data.get("movie_title", ""))[:200]
        movie_overview = str(data.get("movie_overview", ""))[:1000]
        user_message   = str(data.get("message", "")).strip()

        if not user_message:
            return jsonify({"error": "No message provided."}), 400
        if len(user_message) > 500:
            return jsonify({"error": "Message too long (max 500 characters)."}), 400
        
        # Create context-aware prompt
        system_prompt = f"""You are a friendly movie discussion assistant. You're currently discussing the movie '{movie_title}'. 
        
Movie Overview: {movie_overview}
        
Help users by:
- Answering questions about the movie
- Discussing themes, characters, and plot points
- Providing insights and analysis
- Recommending similar movies
- Being conversational and engaging

Keep responses concise (2-3 paragraphs max) and friendly."""
        
        # gpt-oss models reason before answering and those tokens count towards the limit, so
        # keep the effort low and leave room for the reply. groq 0.18 has no named arguments
        # for these options, hence extra_body. Other models reject them.
        options = {}
        if GROQ_MODEL.startswith("openai/gpt-oss"):
            options["extra_body"] = {"reasoning_effort": "low", "include_reasoning": False}

        # Call Groq API
        chat_completion = groq_client.chat.completions.create(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_message}
            ],
            model=GROQ_MODEL,
            temperature=0.7,
            max_completion_tokens=1500,
            **options,
        )
        
        choice = chat_completion.choices[0]
        response_text = (choice.message.content or "").strip()
        if not response_text:
            app.logger.error(
                "Groq returned an empty reply (model=%s, finish_reason=%s)",
                GROQ_MODEL, choice.finish_reason,
            )
            return jsonify({"error": CHAT_UNAVAILABLE}), 502

        return jsonify({"response": response_text})

    except Exception as exc:
        # The user gets a generic message; the cause (e.g. a retired model) goes to the log.
        app.logger.error(
            "Groq chat failed (model=%s, status=%s): %s: %s",
            GROQ_MODEL, getattr(exc, "status_code", None), type(exc).__name__, exc,
        )
        return jsonify({"error": CHAT_UNAVAILABLE}), 502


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
    page = request.args.get("page", 1, type=int)
    filtered = _discover_filtered("tv", category, page)
    if filtered:
        data, err = filtered
        if err:
            return jsonify({"shows": [], "error": err}), 502
        return jsonify({"shows": (data or {}).get("results", [])})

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

# Anime routes
@app.route("/anime/<int:anime_id>")
def anime_detail(anime_id):
    status, page, seed = 503, None, None
    try:
        data = jikan_get(f"/anime/{anime_id}/full", timeout=PAGE_TIMEOUT)
    except JikanError as exc:
        data, status = None, 404 if exc.status == 404 else 503
    if data and data.get("title"):
        name = data["title"]
        jpg = (data.get("images") or {}).get("jpg") or {}
        image = jpg.get("large_image_url") or jpg.get("image_url")
        english = data.get("title_english")
        page = _page_meta(
            f"/anime/{anime_id}",
            "Movie" if data.get("type") == "Movie" else "TVSeries",
            name,
            data.get("synopsis"),
            image,
            f"Details about the anime {name} on WatchNextAI.",
            released=(data.get("aired") or {}).get("from"),
            genre=[g["name"] for g in data.get("genres") or [] if g.get("name")],
            alternateName=english if english != name else None,
        )
        page["overview"] = data.get("synopsis") or "No synopsis available."
        seed = {"title": name, "synopsis": data.get("synopsis"),
                "images": {"jpg": {"image_url": jpg.get("image_url"), "large_image_url": image}}}
        status = 200
    return _detail_page("anime_detail.html", status, anime_id=anime_id, page=page, seed=seed)

@app.route("/api/anime")
def get_anime():
    category = request.args.get("category", "top")
    page = max(1, request.args.get("page", 1, type=int) or 1)

    try:
        if category == "search":
            query = request.args.get("query", "").strip()
            if not query:
                return jsonify({"anime": [], "error": "No query provided."}), 400
            if len(query) > 200:
                return jsonify({"anime": [], "error": "Query too long."}), 400
            return jsonify({"anime": jikan_get("/anime", q=query, page=page) or []})

        # Default: top anime
        return jsonify({"anime": jikan_get("/top/anime", page=page) or []})
    except JikanError as exc:
        return jsonify({"anime": [], "error": str(exc)}), exc.status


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


@app.route("/api/anime/<int:anime_id>")
def get_anime_details(anime_id):
    try:
        return jsonify(jikan_get(f"/anime/{anime_id}/full") or {})
    except JikanError as exc:
        return jsonify({"error": str(exc)}), exc.status

@app.route("/api/anime/<int:anime_id>/recommendations")
def get_anime_recommendations(anime_id):
    try:
        data = jikan_get(f"/anime/{anime_id}/recommendations") or []
    except JikanError as exc:
        return jsonify({"results": [], "error": str(exc)}), exc.status
    recs = [
        {"mal_id": i["entry"]["mal_id"], "title": i["entry"]["title"], "images": i["entry"]["images"]}
        for i in data[:12]
        if i.get("entry")
    ]
    return jsonify({"results": recs})


class AuthError(Exception):
    """The caller could not be identified; carries the HTTP status to answer with."""

    def __init__(self, message: str, status: int):
        super().__init__(message)
        self.status = status


def _token_claims(token: str) -> dict:
    """Claims of a token Supabase has already validated; {} if unreadable."""
    try:
        payload = token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (IndexError, ValueError):
        return {}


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
    if any(f.get("status") == "verified" for f in user.get("factors") or []) \
            and _token_claims(token).get("aal") != "aal2":
        raise AuthError("Enter your 2FA code to finish signing in.", 401)
    return user, token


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

    def fetch_anime():
        try:
            data = jikan_get("/anime", timeout=JIKAN_SEARCH_TIMEOUT, q=query, page=page) or []
        except JikanError:
            return []  # movies and TV still show
        # Copy: the cached dicts are shared between requests.
        return [{**a, "media_type": "anime"} for a in data]

    with ThreadPoolExecutor(max_workers=3) as executor:
        futures = [executor.submit(fetch_movies), executor.submit(fetch_tv), executor.submit(fetch_anime)]
        for f in futures:
            results.extend(f.result())

    return jsonify({"results": results})


@app.route('/api/send-welcome-email', methods=['POST'])
@limiter.limit("5 per 15 minutes")
def send_welcome_email():
    smtp_host = os.getenv('SMTP_HOST', 'smtp.gmail.com')
    smtp_port = int(os.getenv('SMTP_PORT', '587'))
    smtp_user = os.getenv('SMTP_USER')
    smtp_pass = os.getenv('SMTP_PASS')

    if not smtp_user or not smtp_pass:
        # Email service not configured — skip silently
        return jsonify({'success': True, 'note': 'Email service not configured'})

    data = request.get_json(silent=True) or {}
    to_email = data.get('email', '').strip()[:254]
    if not to_email or not _EMAIL_RE.match(to_email):
        return jsonify({'error': 'Invalid email address'}), 400

    from datetime import datetime, timezone
    agreed_at = data.get('agreed_at') or datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')

    html_body = f"""<!DOCTYPE html>
<html><head><style>
  body{{margin:0;padding:0;background:#0b0f18;font-family:'Segoe UI',Arial,sans-serif;}}
  .wrap{{max-width:560px;margin:40px auto;background:rgba(255,255,255,0.06);
         border:1px solid rgba(148,163,184,0.2);border-radius:18px;padding:40px;}}
  h1{{color:#7c3aed;margin:0 0 16px;font-size:1.6rem;}}
  p{{color:#cbd5e1;line-height:1.65;margin:0 0 12px;}}
  ul{{color:#cbd5e1;line-height:2.2;padding-left:1.5rem;margin:0 0 20px;}}
  .cta{{display:inline-block;margin-top:8px;padding:14px 28px;
        background:#7c3aed;color:#fff;border-radius:999px;
        text-decoration:none;font-weight:700;font-size:0.95rem;}}
  .tc-box{{margin-top:28px;padding:16px 20px;background:rgba(124,58,237,0.12);
           border:1px solid rgba(124,58,237,0.35);border-radius:12px;}}
  .tc-box h3{{color:#a78bfa;margin:0 0 8px;font-size:.95rem;}}
  .tc-box p{{color:#94a3b8;font-size:.82rem;margin:0;}}
  .footer{{margin-top:32px;padding-top:16px;
           border-top:1px solid rgba(148,163,184,0.2);
           color:rgba(203,213,225,0.5);font-size:12px;}}
</style></head><body>
<div class="wrap">
  <h1>🎬 Welcome to WatchNextAI!</h1>
  <p>Hey! We're so glad you joined the family. 🎉</p>
  <p>Here's what's waiting for you:</p>
  <ul>
    <li>🎬 Thousands of Movies, TV Shows &amp; Anime</li>
    <li>🤖 AI chat to geek out about your favourites</li>
    <li>📋 Your personal Watchlist</li>
    <li>✓ Track everything you've watched</li>
  </ul>
  <p>Jump in and find your next obsession.</p>
  <a class="cta" href="https://watchnextai.vercel.app">Start Discovering →</a>
  <div class="tc-box">
    <h3>📋 Terms &amp; Conditions Agreement</h3>
    <p>By creating your account, you confirmed that you have read and agreed to WatchNextAI's
       <a href="https://watchnextai.vercel.app/terms" style="color:#a78bfa;">Terms &amp; Conditions</a>
       and <a href="https://watchnextai.vercel.app/privacy" style="color:#a78bfa;">Privacy Policy</a>.<br>
       Agreement recorded on: <strong style="color:#cbd5e1;">{agreed_at}</strong></p>
  </div>
  <div class="footer">
    WatchNextAI &nbsp;·&nbsp; {to_email}<br>
    If you didn't sign up, you can safely ignore this email.
  </div>
</div>
</body></html>"""

    try:
        msg = MIMEMultipart('alternative')
        msg['Subject'] = '🎬 Welcome to WatchNextAI!'
        msg['From']    = formataddr(('WatchNextAI', smtp_user))
        msg['To']      = to_email
        msg.attach(MIMEText(html_body, 'html'))

        with smtplib.SMTP(smtp_host, smtp_port) as server:
            server.starttls()
            server.login(smtp_user, smtp_pass)
            server.sendmail(smtp_user, to_email, msg.as_string())

        return jsonify({'success': True})
    except Exception:
        return jsonify({'success': False, 'error': 'Failed to send email. Please try again.'}), 500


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


def _send_checkin_email(to_email, title, media_type, user_name):
    smtp_host = os.getenv('SMTP_HOST', 'smtp.gmail.com')
    smtp_port = int(os.getenv('SMTP_PORT', '587'))
    smtp_user = os.getenv('SMTP_USER')
    smtp_pass = os.getenv('SMTP_PASS')
    if not smtp_user or not smtp_pass:
        return

    greeting = f"Hey {user_name}!" if user_name else "Hey!"
    type_label = {'movie': 'movie', 'tv': 'TV show', 'anime': 'anime'}.get(media_type, 'title')

    html_body = f"""<!DOCTYPE html>
<html><head><style>
  body{{margin:0;padding:0;background:#0b0f18;font-family:'Segoe UI',Arial,sans-serif;}}
  .wrap{{max-width:520px;margin:40px auto;background:rgba(255,255,255,0.06);
         border:1px solid rgba(148,163,184,0.2);border-radius:18px;padding:36px;}}
  h2{{color:#7c3aed;margin:0 0 14px;font-size:1.35rem;}}
  p{{color:#cbd5e1;line-height:1.65;margin:0 0 12px;}}
  .title{{color:#fff;font-weight:700;}}
  .cta{{display:inline-block;margin-top:10px;padding:12px 26px;
        background:#7c3aed;color:#fff;border-radius:999px;
        text-decoration:none;font-weight:700;font-size:.92rem;}}
  .footer{{margin-top:28px;padding-top:14px;
           border-top:1px solid rgba(148,163,184,0.2);
           color:rgba(203,213,225,0.45);font-size:11px;}}
</style></head><body>
<div class="wrap">
  <h2>📺 WatchNextAI Check-in</h2>
  <p>{greeting} Just checking in on you.</p>
  <p>You recently added <span class="title">{title}</span> to your list.
     How are you getting on with it? Have you started watching yet?</p>
  <p>Whatever stage you're at — we've got plenty more {type_label}s lined up for you
     when you're ready for your next pick.</p>
  <a class="cta" href="https://watchnextai.vercel.app/profile">Check my list →</a>
  <div class="footer">
    WatchNextAI &nbsp;·&nbsp; {to_email}<br>
    You received this because you added content to your list. To stop these, remove items from your list.
  </div>
</div>
</body></html>"""

    try:
        msg = MIMEMultipart('alternative')
        msg['Subject'] = f'📺 Still thinking about {title}?'
        msg['From']    = formataddr(('WatchNextAI', smtp_user))
        msg['To']      = to_email
        msg.attach(MIMEText(html_body, 'html'))
        with smtplib.SMTP(smtp_host, smtp_port) as server:
            server.starttls()
            server.login(smtp_user, smtp_pass)
            server.sendmail(smtp_user, to_email, msg.as_string())
    except Exception:
        pass  # best-effort; never surface email errors to users


@app.route('/api/schedule-checkin-email', methods=['POST'])
@limiter.limit("5 per 15 minutes")
def schedule_checkin_email():
    smtp_user = os.getenv('SMTP_USER')
    smtp_pass = os.getenv('SMTP_PASS')
    if not smtp_user or not smtp_pass:
        return jsonify({'success': True, 'note': 'Email service not configured'})

    data = request.get_json(silent=True) or {}
    to_email   = data.get('email', '').strip()[:254]
    title      = str(data.get('title', 'your title')).strip()[:200]
    media_type = str(data.get('media_type', 'movie')).strip()
    user_name  = str(data.get('user_name', '')).strip()[:100]

    if not to_email or not _EMAIL_RE.match(to_email):
        return jsonify({'error': 'Invalid email address'}), 400
    if media_type not in SUPPORTED_COMMENT_MEDIA_TYPES:
        media_type = 'movie'

    # Schedule send 1–5 hours from now (in seconds)
    delay_seconds = random.randint(3600, 18000)
    t = threading.Timer(delay_seconds, _send_checkin_email, args=[to_email, title, media_type, user_name])
    t.daemon = True
    t.start()

    return jsonify({'success': True, 'scheduled_in_seconds': delay_seconds})


# ── Person / Cast pages ────────────────────────────────────────────────────────

# ── robots.txt and sitemap.xml ────────────────────────────────────────────────

_SITEMAP_PAGES = ("/", "/browse", "/privacy", "/terms")
_SITEMAP_TMDB_LISTS = (
    ("movie", "/trending/movie/week", 1), ("movie", "/movie/popular", 1),
    ("movie", "/movie/popular", 2), ("movie", "/movie/top_rated", 1),
    ("tv", "/trending/tv/week", 1), ("tv", "/tv/popular", 1),
    ("tv", "/tv/popular", 2), ("tv", "/tv/top_rated", 1),
)
_sitemap_cache = None  # (expires, xml, complete); per process, like the Jikan cache


def reset_sitemap_cache():
    global _sitemap_cache
    _sitemap_cache = None


def _sitemap_tmdb_paths(source):
    media_type, path, page = source
    data, _ = tmdb_get(path, timeout=PAGE_TIMEOUT, page=page)
    return [f"/{media_type}/{item['id']}" for item in (data or {}).get("results", [])
            if isinstance(item.get("id"), int)]


def _sitemap_anime_paths():
    try:
        data = jikan_get("/top/anime", timeout=PAGE_TIMEOUT, page=1) or []
    except JikanError:
        return []
    return [f"/anime/{item['mal_id']}" for item in data if isinstance(item.get("mal_id"), int)]


def _build_sitemap():
    """Return (xml, complete); complete is False when any provider list was missing."""
    with ThreadPoolExecutor(max_workers=9) as executor:
        anime = executor.submit(_sitemap_anime_paths)
        lists = list(executor.map(_sitemap_tmdb_paths, _SITEMAP_TMDB_LISTS))
        lists.append(anime.result())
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


@app.route("/api/comments", methods=["GET"])
def get_comments():
    media_id   = request.args.get("media_id", type=int)
    media_type = request.args.get("media_type", "movie")
    if not media_id:
        return jsonify({"results": []}), 400
    if media_type not in SUPPORTED_COMMENT_MEDIA_TYPES:
        return jsonify({"results": [], "error": "media_type must be movie, tv, or anime"}), 400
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
        return jsonify({"error": "media_type must be movie, tv, or anime"}), 400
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
    username = str(full_name or (user.get("email") or "").split("@")[0] or "Anonymous").strip()[:40]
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


if __name__ == "__main__":
    app.run(debug=False)
