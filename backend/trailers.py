"""The /trailers page and the lookup for each title's official YouTube trailer.

Candidates come from the existing list and recommendation endpoints; this only adds details
and the video key, which is passed to the browser and never stored.
"""

import re
from concurrent.futures import ThreadPoolExecutor

from flask import Blueprint, jsonify, render_template, request

# Defined before the import below, because app.py imports this module back to register it.
bp = Blueprint("trailers", __name__)

from backend import app as core  # noqa: E402

MAX_IDS = 8
_ID_RE = re.compile(r"^(movie|tv):([1-9][0-9]{0,7})$")
_KEY_RE = re.compile(r"^[A-Za-z0-9_-]{6,20}$")


def official_trailer(videos):
    """The key of the newest official YouTube trailer, or None."""
    found = [
        v for v in videos or []
        if v.get("site") == "YouTube" and v.get("type") == "Trailer"
        and v.get("official") is True and _KEY_RE.match(str(v.get("key") or ""))
    ]
    if not found:
        return None
    return max(found, key=lambda v: str(v.get("published_at") or ""))["key"]


def _lookup(wanted):
    """(failed, title). title is None when the lookup failed or there is nothing to show."""
    media_type, media_id = wanted
    data, err = core.tmdb_get(f"/{media_type}/{media_id}", append_to_response="videos")
    if err or not data:
        return True, None
    key = official_trailer((data.get("videos") or {}).get("results"))
    if not key or data.get("adult"):
        return False, None
    genres = data.get("genres") or []
    return False, {
        "id": media_id,
        "media_type": media_type,
        "title": data.get("title") or data.get("name") or "Untitled",
        "year": (data.get("release_date") or data.get("first_air_date") or "")[:4],
        "rating": data.get("vote_average") or 0,
        "genres": [g["name"] for g in genres if g.get("name")],
        "genre_ids": [g["id"] for g in genres if g.get("id")],
        "overview": data.get("overview") or "",
        "poster_path": data.get("poster_path"),
        "video_key": key,
    }


@bp.route("/trailers")
def trailers_page():
    return render_template("trailers.html", page=core._front_meta("/trailers"))


@bp.route("/api/trailers")
@core.limiter.limit("600 per hour")
def trailer_batch():
    """?ids=movie:1,tv:2 -> the ones that have an official trailer, in the order asked."""
    matches = [_ID_RE.match(part) for part in request.args.get("ids", "").split(",")]
    if not all(matches) or len(matches) > MAX_IDS:
        return jsonify({"results": [], "error": f"ids must be 1 to {MAX_IDS} of movie:N or tv:N."}), 400
    wanted = list(dict.fromkeys((m.group(1), int(m.group(2))) for m in matches))

    with ThreadPoolExecutor(max_workers=4) as executor:
        looked_up = list(executor.map(_lookup, wanted))

    if all(failed for failed, _ in looked_up):
        return jsonify({"results": [], "error": "Trailers are unavailable right now."}), 502
    return jsonify({"results": [title for _, title in looked_up if title]})
