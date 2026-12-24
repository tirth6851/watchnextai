"""
Email. Nothing is sent unless everything in REQUIRED_ENV is set. Opt-in recommendation emails
and check-in reminders also need DIGEST_ENABLED=1; the welcome email goes once per account.

The job reads Supabase with the service role key, which bypasses row-level security. Every
per-user read and write therefore goes through _user_rows(), which always filters by user_id.
The only queries across users are the two lists of who is due.

A send is recorded before the email goes out, so a retry can lose an email but never repeat one.
"""

import hashlib
import hmac
import os
import re
import smtplib
import ssl
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.policy import SMTP as SMTP_POLICY
from email.utils import formataddr, formatdate, make_msgid
from html import escape

import requests
from flask import Blueprint, jsonify, request

# Defined before the import below, because app.py imports this module back to register it.
bp = Blueprint("digest", __name__)

from backend import app as core  # noqa: E402

REQUIRED_ENV = (
    "SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASS", "SUPABASE_SERVICE_ROLE_KEY",
    "MAIL_POSTAL_ADDRESS", "DIGEST_UNSUBSCRIBE_SECRET",
)
PERIOD_DAYS = {"weekly": 7, "biweekly": 14}
PICKS_PER_EMAIL = 3
MAX_SEEDS = 4
_PAGE = 1000
_TMDB_TIMEOUT = (2, 4)
_POSTER_RE = re.compile(r"^/[A-Za-z0-9_.-]+$")


class Unavailable(Exception):
    """Supabase or TMDB could not be read, which is not the same as having no data."""


# ── Supabase (service role) ──────────────────────────────────────────────────

def _supabase(method, path, params=None, body=None, prefer=None):
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY")
    headers = {"apikey": key, "Authorization": f"Bearer {key}"}
    if prefer:
        headers["Prefer"] = prefer
    try:
        response = requests.request(method, f"{core.SUPABASE_URL}{path}", headers=headers,
                                    params=params, json=body, timeout=core.SUPABASE_TIMEOUT)
        if response.status_code == 409:
            return 409, None
        response.raise_for_status()
        return response.status_code, response.json() if response.content else None
    except (requests.exceptions.RequestException, ValueError) as exc:
        # Status only: the exception text carries the URL, which names the user.
        status = getattr(getattr(exc, "response", None), "status_code", None)
        raise Unavailable(f"{method} {path.rsplit('/', 1)[0]}: {status or type(exc).__name__}") from exc


def _user_rows(table, user_id, method="GET", body=None, prefer=None, **params):
    """Read or change one user's rows. Never call PostgREST for user data any other way."""
    if not core._UUID_RE.match(str(user_id or "")):
        raise ValueError("Not a user id.")
    if method == "POST":
        body = {**body, "user_id": user_id}
    else:
        params["user_id"] = f"eq.{user_id}"
    return _supabase(method, f"/rest/v1/{table}", params or None, body, prefer)


def _all_rows(table, user_id, select):
    rows, offset = [], 0
    while True:
        _, page = _user_rows(table, user_id, select=select, order="media_id.asc,media_type.asc",
                             limit=str(_PAGE), offset=str(offset))
        rows += page or []
        if len(page or []) < _PAGE:
            return rows
        offset += _PAGE


def _confirmed_email(user_id):
    if not core._UUID_RE.match(str(user_id or "")):
        raise ValueError("Not a user id.")
    _, user = _supabase("GET", f"/auth/v1/admin/users/{user_id}")
    email = (user or {}).get("email") or ""
    if not (user or {}).get("email_confirmed_at") or not core._EMAIL_RE.match(email):
        return None
    return email


def _set_next_due(user_id, when):
    """False when the row is gone, meaning the user unsubscribed."""
    _, rows = _user_rows("digest_prefs", user_id, "PATCH", {"next_due_at": when.isoformat()},
                         "return=representation")
    return bool(rows)


# ── picking titles ───────────────────────────────────────────────────────────

def _key(row):
    return row.get("media_type"), row.get("media_id")


def _pick(media_type, media_id, data, reason):
    """A title ready for the email, or None if it should not be recommended."""
    title = data.get("title" if media_type == "movie" else "name")
    released = data.get("release_date" if media_type == "movie" else "first_air_date") or ""
    if not title or data.get("adult") or not released or released > _now().date().isoformat():
        return None
    return {"media_type": media_type, "media_id": media_id, "title": title, "year": released[:4],
            "reason": reason, "poster_path": data.get("poster_path")}


def _mixed(rows):
    """Alternate films and series, keeping each group's order."""
    groups = [[r for r in rows if r["media_type"] == t] for t in ("movie", "tv")]
    if rows and rows[0]["media_type"] == "tv":
        groups.reverse()
    out = []
    for i in range(max(map(len, groups), default=0)):
        out += [g[i] for g in groups if i < len(g)]
    return out


def pick_titles(user_id, recent):
    """Up to three picks from this user's own lists. `recent` holds keys emailed lately."""
    _, saved = _user_rows("watchlist", user_id, select="media_id,media_type,title",
                          order="created_at.desc", limit="50")
    watched = _all_rows("watched", user_id, "media_id,media_type,title,rating")
    watching = _all_rows("watching", user_id, "media_id,media_type")
    seen = {_key(r) for r in watched + watching}
    exclude = seen | recent
    failed = []

    def fetch(path):
        data, err = core.tmdb_get(path, timeout=_TMDB_TIMEOUT)
        if err:
            failed.append(path)
        return data or {}

    # Ratings are 1-5: disliked titles do not seed anything.
    seeds = [w for w in watched if w.get("media_type") in ("movie", "tv") and w.get("title")
             and (w.get("rating") is None or w["rating"] > 2)]
    seeds = _mixed(sorted(seeds, key=lambda w: w.get("rating") or 0, reverse=True))[:MAX_SEEDS]
    unwatched = _mixed([r for r in saved or []
                        if r.get("media_type") in ("movie", "tv") and _key(r) not in exclude])[:5]

    with ThreadPoolExecutor(max_workers=4) as pool:
        details = list(pool.map(lambda r: fetch(f"/{r['media_type']}/{r['media_id']}"), unwatched))
        similar = list(pool.map(
            lambda s: fetch(f"/{s['media_type']}/{s['media_id']}/recommendations"), seeds))

    from_list = [_pick(r["media_type"], r["media_id"], d, "It is on your watchlist")
                 for r, d in zip(unwatched, details)]
    from_list = [p for p in from_list if p]

    # One recommendation per seed in turn, so the reasons differ.
    queues = []
    for seed, data in zip(seeds, similar):
        reason = f"Because you watched {seed['title'][:100]}"
        queues.append([p for p in (_pick(seed["media_type"], item.get("id"), item, reason)
                                   for item in data.get("results", [])[:10] if item.get("id")) if p])
    recommended = [q[i] for i in range(10) for q in queues if i < len(q)]

    picks, chosen = [], set(exclude)

    def take(candidates, upto):
        for pick in candidates:
            if len(picks) < upto and _key(pick) not in chosen:
                chosen.add(_key(pick))
                picks.append(pick)

    take(from_list, 2)
    # Prefer the kind the watchlist picks are missing.
    have = {p["media_type"] for p in picks}
    take([p for p in recommended if p["media_type"] not in have], min(len(picks) + 1, 3))
    take(recommended, PICKS_PER_EMAIL)
    take(from_list, PICKS_PER_EMAIL)
    if not picks and failed:
        raise Unavailable("TMDB could not be read.")
    return picks


# ── the email ────────────────────────────────────────────────────────────────

def _signature(user_id):
    secret = os.getenv("DIGEST_UNSUBSCRIBE_SECRET", "")
    return hmac.new(secret.encode(), f"unsubscribe:{user_id}".encode(), hashlib.sha256).hexdigest()


def _unsubscribe_url(user_id):
    return f"{core.SITE_URL}/digest/unsubscribe?u={user_id}&t={_signature(user_id)}"


def _url(pick):
    return f"{core.SITE_URL}/{pick['media_type']}/{int(pick['media_id'])}"


def _one_line(value):
    return " ".join(str(value).split())


_FONT = "font-family:Arial,Helvetica,sans-serif;"


def _html(picks, unsubscribe, address):
    posters = os.getenv("EMAIL_POSTERS") == "1"
    rows = []
    for number, pick in enumerate(picks, 1):
        poster = pick.get("poster_path") or ""
        if posters and _POSTER_RE.match(poster):
            left = (f'<img src="https://image.tmdb.org/t/p/w185{poster}" width="72" alt="" '
                    'style="display:block;border:0;width:72px;">')
        else:
            left = (f'<div style="{_FONT}font-size:30px;line-height:34px;font-weight:900;'
                    f'color:#B3261E;">{number}</div>')
        kind = "Film" if pick["media_type"] == "movie" else "Series"
        rows.append(f"""<tr>
<td width="72" valign="top" style="width:72px;padding:18px 0;border-bottom:1px solid #C3CAC8;">{left}</td>
<td valign="top" style="padding:18px 0 18px 16px;border-bottom:1px solid #C3CAC8;{_FONT}">
<div style="font-size:18px;line-height:23px;font-weight:bold;color:#15181A;">{escape(pick['title'])}</div>
<div style="font-size:13px;line-height:20px;color:#4C5357;">{kind} &middot; {escape(pick['year'])}</div>
<div style="font-size:14px;line-height:21px;color:#15181A;padding:4px 0 8px;">{escape(pick['reason'])}</div>
<a href="{escape(_url(pick))}" style="font-size:14px;font-weight:bold;color:#B3261E;">View on WatchNextAI</a>
</td>
</tr>""")
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head>
<body style="margin:0;padding:0;background:#EEF1F0;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" bgcolor="#EEF1F0"><tr>
<td align="center" style="padding:24px 12px;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="max-width:520px;background:#FFFFFF;">
<tr><td style="padding:22px 24px 14px;border-bottom:6px solid #15181A;{_FONT}font-size:24px;font-weight:900;color:#15181A;">WatchNextAI</td></tr>
<tr><td bgcolor="#B3261E" style="background:#B3261E;padding:10px 24px;{_FONT}font-size:15px;font-weight:bold;color:#FFFFFF;">Picked from your lists</td></tr>
<tr><td style="padding:6px 24px 18px;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">
{''.join(rows)}
</table>
</td></tr>
</table>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="max-width:520px;"><tr>
<td style="padding:18px 24px;{_FONT}font-size:12px;line-height:19px;color:#4C5357;">
You get this because you turned on recommendation emails on your WatchNextAI profile.<br>
<a href="{escape(unsubscribe)}" style="color:#4C5357;">Unsubscribe</a><br>
{escape(address)}<br>
This product uses the TMDB API but is not endorsed or certified by TMDB.
</td></tr></table>
</td></tr></table>
</body></html>"""


def _message(user_id, to_email, subject, text, html):
    """An email with the one-click unsubscribe headers."""
    unsubscribe = _unsubscribe_url(user_id)
    sender = os.getenv("SMTP_FROM") or os.getenv("SMTP_USER")
    # A long line limit keeps the unsubscribe URL from being folded into an encoded word.
    message = EmailMessage(policy=SMTP_POLICY.clone(max_line_length=998))
    message["Subject"] = _one_line(subject)
    message["From"] = formataddr(("WatchNextAI", sender))
    message["To"] = to_email
    message["Date"] = formatdate()
    message["Message-ID"] = make_msgid()
    message["List-Unsubscribe"] = f"<{unsubscribe}>"
    message["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
    message.set_content(text)
    message.add_alternative(html, subtype="html")
    return message


_ATTRIBUTION = "This product uses the TMDB API but is not endorsed or certified by TMDB."


def build_message(user_id, to_email, picks):
    unsubscribe = _unsubscribe_url(user_id)
    address = os.getenv("MAIL_POSTAL_ADDRESS", "")
    listing = "\n\n".join(
        f"{_one_line(p['title'])} ({p['year']})\n{_one_line(p['reason'])}\n{_url(p)}" for p in picks)
    text = (f"Picked from your WatchNextAI lists\n\n{listing}\n\n"
            "You get this because you turned on recommendation emails on your profile.\n"
            f"Unsubscribe: {unsubscribe}\n{address}\n{_ATTRIBUTION}\n")
    return _message(user_id, to_email, f"Your next watch: {picks[0]['title']}", text,
                    _html(picks, unsubscribe, address))


def _note(user_id, to_email, subject, paragraphs, link_label, url, reason):
    """A short plain email: welcome and check-in. Takes plain text and escapes it here."""
    unsubscribe = _unsubscribe_url(user_id)
    address = os.getenv("MAIL_POSTAL_ADDRESS", "")
    body = "\n\n".join(paragraphs)
    text = (f"{body}\n\n{link_label}: {url}\n\n{reason}\n"
            f"Unsubscribe: {unsubscribe}\n{address}\n{_ATTRIBUTION}\n")
    lines = "".join(f'<p style="margin:0 0 14px;">{escape(p)}</p>' for p in paragraphs)
    html = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head>
<body style="margin:0;padding:24px 12px;background:#EEF1F0;{_FONT}color:#15181A;">
<div style="max-width:520px;margin:0 auto;background:#FFFFFF;border-top:6px solid #15181A;padding:24px;font-size:15px;line-height:23px;">
<div style="font-size:24px;font-weight:900;margin-bottom:16px;">WatchNextAI</div>
{lines}<a href="{escape(url)}" style="font-weight:bold;color:#B3261E;">{escape(link_label)}</a>
</div>
<p style="max-width:520px;margin:14px auto;font-size:12px;line-height:19px;color:#4C5357;">{escape(reason)}<br>
<a href="{escape(unsubscribe)}" style="color:#4C5357;">Unsubscribe</a><br>{escape(address)}<br>{_ATTRIBUTION}</p>
</body></html>"""
    return _message(user_id, to_email, subject, text, html)


def _smtp():
    server = smtplib.SMTP(os.getenv("SMTP_HOST"), int(os.getenv("SMTP_PORT")), timeout=10)
    server.starttls(context=ssl.create_default_context())
    server.login(os.getenv("SMTP_USER"), os.getenv("SMTP_PASS"))
    return server


def _quit(server):
    try:
        server.quit()
    except OSError:
        pass


def mail_ready():
    return all(os.getenv(name) for name in REQUIRED_ENV)


# ── welcome and check-in ─────────────────────────────────────────────────────

def _when(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def send_welcome(user):
    """Welcome a newly confirmed email sign-up, once. `user` comes from the verified token.

    A welcome_log row means "never send this account a welcome": it was sent, or the person
    unsubscribed.
    """
    user_id, email = user["id"], user.get("email") or ""
    confirmed = user.get("email_confirmed_at")
    if not confirmed or not core._EMAIL_RE.match(email) \
            or (user.get("app_metadata") or {}).get("provider") != "email" \
            or _now() - _when(confirmed) > timedelta(days=1):  # not for older accounts
        return False
    name = _one_line((user.get("user_metadata") or {}).get("full_name") or "")[:60]
    message = _note(
        user_id, email, "Welcome to WatchNextAI",
        [f"Hi {name}," if name else "Hi,",
         "Your account is ready. Save titles to your watchlist, mark what you have watched, "
         "and get picks based on your own lists.",
         f"Terms: {core.SITE_URL}/terms and privacy: {core.SITE_URL}/privacy"],
        "Start browsing", f"{core.SITE_URL}/browse",
        "You get this because this address was used to create a WatchNextAI account.")
    server = _smtp()
    try:
        status, _ = _user_rows("welcome_log", user_id, "POST", {}, "return=minimal")
        if status == 409:
            return False
        server.send_message(message)
    finally:
        _quit(server)
    return True


def queue_checkin(user_id, media_type, media_id):
    """One pending reminder per opted-in user, at most one per chosen period.

    The row depends on digest_prefs, so turning emails off deletes it.
    """
    _, prefs = _user_rows("digest_prefs", user_id, select="frequency")
    if not prefs:
        return False
    _, rows = _user_rows("checkin_queue", user_id, select="status,send_after")
    if rows:
        period = timedelta(days=PERIOD_DAYS.get(prefs[0].get("frequency"), 7))
        if rows[0]["status"] == "queued" or _now() - _when(rows[0]["send_after"]) < period:
            return False
        _user_rows("checkin_queue", user_id, "DELETE")
    status, _ = _user_rows(
        "checkin_queue", user_id, "POST",
        {"media_type": media_type, "media_id": media_id,
         "send_after": (_now() + timedelta(days=1)).isoformat()}, "return=minimal")
    return status != 409


def _drop_checkin(user_id):
    """Claim the queued reminder. False when another run has it or the user opted out."""
    _, rows = _user_rows("checkin_queue", user_id, "PATCH", {"status": "done"},
                         "return=representation", status="eq.queued")
    return bool(rows)


def _send_checkin(row, server):
    """'sent' or 'skipped'. Claimed before sending, so it is never sent twice."""
    user_id, media_type, media_id = row["user_id"], row["media_type"], int(row["media_id"])
    _, prefs = _user_rows("digest_prefs", user_id, select="frequency")
    _, saved = _user_rows("watchlist", user_id, select="title",
                          media_type=f"eq.{media_type}", media_id=f"eq.{media_id}")
    email = _confirmed_email(user_id) if prefs and saved else None
    if not _drop_checkin(user_id) or not email:
        return "skipped"
    title = _one_line(saved[0].get("title") or "a title")[:150]
    server.send_message(_note(
        user_id, email, f"Still on your watchlist: {title}",
        ["Hi,", f"You saved {title} to your watchlist. It is still there when you want it."],
        "View on WatchNextAI", _url(row),
        "You get this because you turned on recommendation emails and reminders on your profile."))
    return "sent"


# ── the job ──────────────────────────────────────────────────────────────────

def _now():
    return datetime.now(timezone.utc)


def _next_due(days, since=None):
    # A little short of the full period, so a cron that fires early does not slip a day.
    return (since or _now()) + timedelta(days=days, hours=-2)


def _send_one(row, server):
    """'sent' or 'skipped'. Raises on failure."""
    user_id = row["user_id"]
    days = PERIOD_DAYS.get(row.get("frequency"), 7)
    _, sends = _user_rows("digest_sends", user_id, select="items,created_at",
                          order="created_at.desc", limit="12")
    sends = sends or []
    if sends:
        last = datetime.fromisoformat(sends[0]["created_at"].replace("Z", "+00:00"))
        if _now() - last < timedelta(days=days - 1):  # e.g. opted in again, or changed how often
            _set_next_due(user_id, _next_due(days, last))
            return "skipped"

    email = _confirmed_email(user_id)
    recent = {(i.get("media_type"), i.get("media_id")) for s in sends for i in s.get("items") or []}
    picks = pick_titles(user_id, recent) if email else []
    if not picks:
        _set_next_due(user_id, _next_due(days))
        return "skipped"
    message = build_message(user_id, email, picks)

    slot = row["next_due_at"]
    status, _ = _user_rows(
        "digest_sends", user_id, "POST",
        {"slot": slot, "items": [{"media_type": p["media_type"], "media_id": p["media_id"]}
                                 for p in picks]},
        "return=minimal")
    if status == 409 or not _set_next_due(user_id, _next_due(days)):
        if status == 409:
            _set_next_due(user_id, _next_due(days))
        return "skipped"

    outcome = "failed"
    try:
        server.send_message(message)
        outcome = "sent"
    finally:
        try:
            _user_rows("digest_sends", user_id, "PATCH", {"status": outcome}, slot=f"eq.{slot}")
        except Unavailable as exc:
            core.app.logger.error("Digest send not marked %s: %s", outcome, exc)
    return "sent"


def _postpone(user_id):
    _set_next_due(user_id, _next_due(1))


def _number(name, default):
    try:
        return max(1, int(os.getenv(name) or default))
    except ValueError:
        return default


@bp.route("/api/cron/digest", methods=["GET", "POST"])  # Vercel Cron calls with GET
def run_digest():
    secret = os.getenv("CRON_SECRET", "")
    given = request.headers.get("Authorization", "")
    if not secret or not hmac.compare_digest(given.encode(), f"Bearer {secret}".encode()):
        return jsonify({"error": "Not authorised."}), 401
    if os.getenv("DIGEST_ENABLED") != "1":
        return jsonify({"error": "Digest is switched off."}), 503
    missing = [name for name in REQUIRED_ENV if not os.getenv(name)]
    if not core.TMDB_API_KEY:
        missing.append("TMDB_API_KEY")
    if missing:
        return jsonify({"error": "Digest is not configured.", "missing": missing}), 503

    started = time.monotonic()
    # Vercel stops long requests, so do a few per run. Whoever is left is still due next time.
    batch, budget = _number("DIGEST_BATCH_SIZE", 5), _number("DIGEST_TIME_BUDGET", 7)
    counts = {"sent": 0, "skipped": 0, "errors": 0}
    try:
        _, due = _supabase("GET", "/rest/v1/digest_prefs", {
            "select": "user_id,frequency,next_due_at", "next_due_at": f"lte.{_now().isoformat()}",
            "order": "next_due_at.asc", "limit": str(batch)})
    except Unavailable as exc:
        core.app.logger.error("Digest could not list who is due: %s", exc)
        return jsonify({"error": "Database unavailable."}), 503
    try:
        _, checkins = _supabase("GET", "/rest/v1/checkin_queue", {
            "select": "user_id,media_type,media_id", "status": "eq.queued",
            "send_after": f"lte.{_now().isoformat()}", "order": "send_after.asc",
            "limit": str(batch)})
    except Unavailable as exc:  # the digest still goes out
        core.app.logger.error("Could not list check-ins: %s", exc)
        checkins = []
    # (how to send, the row, what to do if it fails so it cannot block the queue)
    jobs = [(_send_one, row, _postpone) for row in due or []] \
        + [(_send_checkin, row, _drop_checkin) for row in checkins or []]
    if not jobs:
        return jsonify(counts)

    try:
        server = _smtp()
    except (OSError, ValueError) as exc:  # SMTPException is an OSError
        core.app.logger.error("Digest could not sign in to SMTP: %s", type(exc).__name__)
        return jsonify({"error": "Mail server unavailable."}), 502

    try:
        for send, row, give_up in jobs:
            if time.monotonic() - started > budget:
                break
            try:
                counts[send(row, server)] += 1
            except Exception as exc:  # one account must not stop the rest
                counts["errors"] += 1
                core.app.logger.error("Digest failed for one account: %s", type(exc).__name__)
                try:
                    give_up(row["user_id"])
                except (Unavailable, ValueError):
                    pass
                # Unless only this address was refused, the mail server would refuse the rest too.
                # They are not claimed yet, so they stay due.
                if isinstance(exc, OSError) and not isinstance(
                        exc, (smtplib.SMTPRecipientsRefused, smtplib.SMTPNotSupportedError)):
                    break
    finally:
        _quit(server)
    return jsonify(counts)


# ── unsubscribe ──────────────────────────────────────────────────────────────

def _page(heading, body, status=200):
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex"><title>{heading} • WatchNextAI</title></head>
<body style="margin:0;padding:24px;background:#EEF1F0;color:#15181A;font-family:Arial,Helvetica,sans-serif;">
<main style="max-width:440px;margin:40px auto;background:#fff;border-top:6px solid #15181A;padding:24px;">
<h1 style="margin:0 0 12px;font-size:22px;">{heading}</h1>{body}
</main></body></html>""", status


@bp.route("/digest/unsubscribe", methods=["GET", "POST"])
def unsubscribe():
    """Works signed out, and with the digest switched off. Only POST changes anything, because
    mail scanners open links."""
    user_id = request.args.get("u", "")
    token = request.args.get("t", "")
    if not os.getenv("DIGEST_UNSUBSCRIBE_SECRET") or not os.getenv("SUPABASE_SERVICE_ROLE_KEY"):
        return _page("Please try later", "<p>Unsubscribing is unavailable right now.</p>", 503)
    if not core._UUID_RE.match(user_id) or \
            not hmac.compare_digest(token.encode(), _signature(user_id).encode()):
        return _page("Link not recognised",
                     "<p>You can turn these emails off on your Profile page.</p>", 400)
    if request.method == "GET":
        return _page("Stop WatchNextAI emails?",
                     f'<form method="post" action="?u={user_id}&amp;t={token}">'
                     '<button type="submit" style="background:#B3261E;color:#fff;border:0;'
                     'padding:12px 20px;font-size:15px;font-weight:bold;cursor:pointer;">'
                     "Unsubscribe</button></form>")
    try:
        _user_rows("digest_prefs", user_id, "DELETE")  # also removes any queued check-in
        _user_rows("welcome_log", user_id, "POST", {}, "return=minimal")  # 409 if already there
    except Unavailable as exc:
        core.app.logger.error("Unsubscribe failed: %s", exc)
        return _page("Please try later", "<p>We could not unsubscribe you just now.</p>", 503)
    return _page("You are unsubscribed", "<p>No more recommendations, reminders or welcome email will be sent.</p>")
