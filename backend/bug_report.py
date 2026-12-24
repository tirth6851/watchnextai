"""The "Report a bug" page. A report is stored in Supabase with the service role key; visitors
cannot read or write the table themselves (supabase/bug_reports.sql). Read them in the
Supabase Table Editor.
"""

import os
from urllib.parse import urlsplit

import requests
from flask import Blueprint, render_template, request

# Defined before the import below, because app.py imports this module back to register it.
bp = Blueprint("bug_report", __name__)

from backend import app as core  # noqa: E402

LIMITS = {"message": 2000, "page": 200, "email": 254}


def _save(row):
    """True when the report was stored."""
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY")
    if not key:
        core.app.logger.error("Bug report not saved: no service role key.")
        return False
    try:
        requests.post(
            f"{core.SUPABASE_URL}/rest/v1/bug_reports", json=row, timeout=core.SUPABASE_TIMEOUT,
            headers={"apikey": key, "Authorization": f"Bearer {key}", "Prefer": "return=minimal"},
        ).raise_for_status()
    except requests.exceptions.RequestException as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        core.app.logger.error("Bug report not saved: %s", status or type(exc).__name__)
        return False
    return True


def _page(form, error="", sent=False, status=200):
    return render_template("report.html", form=form, error=error, sent=sent, limits=LIMITS), status


@bp.route("/report", methods=["GET"])
def report_page():
    # Which page they came from, as a starting point. Only the path, never the query string.
    # Hosts are compared, not whole addresses: behind a proxy the scheme can differ.
    came_from = urlsplit(request.referrer or "")
    page = came_from.path if came_from.netloc == request.host else ""
    return _page({"page": "" if page == "/report" else page[:LIMITS["page"]]})


def _typed():
    # Browsers send line breaks as two characters but count them as one.
    return {name: request.form.get(name, "").replace("\r\n", "\n").replace("\x00", "").strip()
            for name in LIMITS}


def too_many():
    """The page for someone over the limit, with their text still in it."""
    return _page(_typed(), "You have sent several reports. Please try again in an hour.",
                 status=429)


@bp.route("/report", methods=["POST"])
@core.limiter.limit("10 per hour", deduct_when=lambda response: response.status_code == 200)
def send_report():
    form = _typed()
    if request.form.get("website"):   # hidden from people; only a bot fills it in
        return _page({}, sent=True)
    if len(form["message"]) < 10:
        return _page(form, "Please describe the problem in at least 10 characters.", status=400)
    if any(len(form[name]) > limit for name, limit in LIMITS.items()):
        return _page(form, "That is too long. Please shorten it.", status=400)
    if form["email"] and not core._EMAIL_RE.match(form["email"]):
        return _page(form, "That email address does not look right. Fix it or leave it empty.",
                     status=400)
    row = {**form, "email": form["email"] or None,
           "browser": request.headers.get("User-Agent", "")[:300]}
    if not _save(row):
        return _page(form, "We could not send your report just now. Please try again in a moment.",
                     status=503)
    return _page({}, sent=True)
