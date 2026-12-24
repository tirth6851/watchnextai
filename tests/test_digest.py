"""Emails: the gate, per-user filtering, no double sends, unsubscribe, welcome and check-in.

Supabase, TMDB and SMTP are all faked: nothing leaves the machine.
"""

import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import requests
from flask import Flask

from backend import app as core
from backend import digest

ALICE = "11111111-1111-1111-1111-111111111111"
BOB = "22222222-2222-2222-2222-222222222222"
SERVICE_KEY = "service-key"
AUTH = {"Authorization": "Bearer cron-secret"}
ENV = {
    "CRON_SECRET": "cron-secret", "DIGEST_ENABLED": "1", "SMTP_HOST": "smtp.invalid",
    "SMTP_PORT": "587", "SMTP_USER": "mail@example.com", "SMTP_PASS": "pass",
    "SMTP_FROM": "", "SUPABASE_SERVICE_ROLE_KEY": SERVICE_KEY, "EMAIL_POSTERS": "",
    "MAIL_POSTAL_ADDRESS": "1 Test Street", "DIGEST_UNSUBSCRIBE_SECRET": "unsub-secret",
    "DIGEST_BATCH_SIZE": "", "DIGEST_TIME_BUDGET": "",
}


class Response:
    def __init__(self, status, data=None):
        self.status_code = status
        self.data = data
        self.content = b"" if data is None else b"x"

    def json(self):
        return json.loads(json.dumps(self.data))

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.exceptions.HTTPError(response=self)


class FakeSupabase:
    """Enough of PostgREST to notice a missing filter: it returns whatever is not filtered out."""

    def __init__(self):
        past = "2020-01-01T00:00:00+00:00"
        self.tables = {
            "digest_prefs": [
                {"user_id": ALICE, "frequency": "weekly", "next_due_at": past},
                {"user_id": BOB, "frequency": "biweekly", "next_due_at": "2020-01-02T00:00:00+00:00"},
            ],
            "digest_sends": [],
            "watchlist": [
                {"user_id": ALICE, "media_id": 1, "media_type": "movie", "title": "x"},
                {"user_id": ALICE, "media_id": 3, "media_type": "movie", "title": "x"},
                {"user_id": BOB, "media_id": 2, "media_type": "tv", "title": "x"},
            ],
            "watched": [
                {"user_id": ALICE, "media_id": 3, "media_type": "movie", "title": "Alice Seed",
                 "rating": 5},
                {"user_id": BOB, "media_id": 40, "media_type": "tv", "title": "Bob Seed",
                 "rating": None},
            ],
            "watching": [],
            "welcome_log": [],
            "checkin_queue": [],
        }
        self.users = {
            ALICE: {"email": "alice@example.com", "email_confirmed_at": "2025-01-01T00:00:00Z"},
            BOB: {"email": "bob@example.com", "email_confirmed_at": "2025-01-01T00:00:00Z"},
        }
        self.calls = []

    def request(self, method, url, headers, params=None, json=None, timeout=None):
        assert headers["apikey"] == SERVICE_KEY
        params = dict(params or {})
        path = url.replace(core.SUPABASE_URL, "")
        self.calls.append((method, path, params))
        if path.startswith("/auth/v1/admin/users/"):
            return Response(200, self.users[path.rsplit("/", 1)[1]])
        table = path.rsplit("/", 1)[1]
        rows = self.tables[table]
        if method == "POST":
            keys = ("user_id", "slot") if table == "digest_sends" else ("user_id",)
            if any(all(r[k] == json[k] for k in keys) for r in rows):
                return Response(409, {})
            rows.append({"status": "queued" if table == "checkin_queue" else "claimed",
                         "created_at": datetime.now(timezone.utc).isoformat(), **json})
            return Response(201)

        def matches(row):
            for column, value in params.items():
                if column in ("select", "order", "limit", "offset"):
                    continue
                operator, _, wanted = value.partition(".")
                if operator == "eq" and str(row.get(column)) != wanted:
                    return False
                if operator == "lte" and not (datetime.fromisoformat(row[column])
                                              <= datetime.fromisoformat(wanted)):
                    return False
            return True

        found = [r for r in rows if matches(r)]
        if method == "PATCH":
            for row in found:
                row.update(json)
            return Response(200, found)
        if method == "DELETE":
            if table == "digest_prefs":  # ON DELETE CASCADE
                gone = {r["user_id"] for r in found}
                queue = self.tables["checkin_queue"]
                queue[:] = [r for r in queue if r["user_id"] not in gone]
            rows[:] = [r for r in rows if not matches(r)]
            return Response(204)
        start = int(params.get("offset", 0))
        return Response(200, found[start:start + int(params.get("limit", 1000))])


def fake_tmdb(path, timeout=None, **params):
    parts = path.strip("/").split("/")
    kind, media_id = parts[0], int(parts[1])
    title, date = ("title", "release_date") if kind == "movie" else ("name", "first_air_date")
    if len(parts) == 3:  # recommendations
        return {"results": [{"id": media_id + i, title: f"Rec {media_id + i} <b>", date: "2001-01-01",
                             "poster_path": "/p.jpg"} for i in range(100, 104)]}, None
    return {title: f"Saved {media_id}", date: "1999-05-05", "poster_path": "/s.jpg"}, None


class DigestTest(unittest.TestCase):
    def setUp(self):
        self.db = FakeSupabase()
        # Always patched: the real environment may hold working SMTP and database credentials.
        for patcher in (
            patch.dict("os.environ", ENV),
            patch.object(digest.requests, "request", side_effect=self.db.request),
            patch.object(core, "tmdb_get", side_effect=fake_tmdb),
            patch.object(core, "TMDB_API_KEY", "tmdb-key"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        smtp = patch.object(digest.smtplib, "SMTP")
        self.smtp = smtp.start()
        self.addCleanup(smtp.stop)
        app = Flask(__name__)
        app.register_blueprint(digest.bp)
        self.client = app.test_client()

    def run_job(self, headers=AUTH):
        return self.client.get("/api/cron/digest", headers=headers)

    def sent(self):
        return {m.args[0]["To"]: m.args[0] for m in self.smtp.return_value.send_message.call_args_list}

    def test_refuses_without_the_cron_secret(self):
        for headers in ({}, {"Authorization": "Bearer wrong"}, {"Authorization": "cron-secret"}):
            self.assertEqual(self.run_job(headers).status_code, 401)
        with patch.dict("os.environ", {"CRON_SECRET": ""}):
            self.assertEqual(self.run_job({"Authorization": "Bearer "}).status_code, 401)
        self.smtp.assert_not_called()
        self.assertEqual(self.db.calls, [])

    def test_refuses_unless_switched_on_and_configured(self):
        for name in ("DIGEST_ENABLED", *digest.REQUIRED_ENV):
            with self.subTest(name=name), patch.dict("os.environ", {name: ""}):
                self.assertEqual(self.run_job().status_code, 503)
        with patch.dict("os.environ", {"DIGEST_ENABLED": "true"}):
            self.assertEqual(self.run_job().status_code, 503)
        self.smtp.assert_not_called()
        self.assertEqual(self.db.calls, [])

    def test_each_email_holds_only_that_users_titles(self):
        self.assertEqual(self.run_job().get_json(), {"sent": 2, "skipped": 0, "errors": 0})
        alice = self.sent()["alice@example.com"].get_body(("plain",)).get_content()
        bob = self.sent()["bob@example.com"].get_body(("plain",)).get_content()
        self.assertIn("Saved 1 (1999)", alice)
        self.assertIn("Because you watched Alice Seed", alice)
        self.assertIn(f"{core.SITE_URL}/movie/1", alice)
        self.assertNotIn("Saved 3 ", alice)  # on the watchlist, but already watched
        self.assertNotIn("Bob", alice)
        self.assertNotIn("Saved 2", alice)
        self.assertIn("Saved 2", bob)
        self.assertIn("Because you watched Bob Seed", bob)
        self.assertNotIn("Alice", bob)
        self.assertNotIn("Saved 1", bob)
        self.assertEqual(alice.count("/movie/") + alice.count("/tv/"), 3)

    def test_every_query_but_the_due_list_is_filtered_by_user(self):
        self.run_job()
        for method, path, params in self.db.calls:
            if path.startswith("/auth/") or method == "POST":
                continue
            if method == "GET" and path == "/rest/v1/digest_prefs" and "next_due_at" in params:
                continue
            if method == "GET" and path == "/rest/v1/checkin_queue" and "send_after" in params:
                continue
            self.assertRegex(params.get("user_id", ""), r"^eq\.[0-9a-f-]{36}$", (method, path))

    def test_user_rows_rejects_anything_but_a_user_id(self):
        for bad in (None, "", "*", "not-a-uuid"):
            with self.assertRaises(ValueError):
                digest._user_rows("digest_prefs", bad, "DELETE")
        self.assertEqual(self.db.calls, [])

    def test_a_second_run_sends_nothing(self):
        self.run_job()
        self.assertEqual(self.run_job().get_json()["sent"], 0)
        self.assertEqual(len(self.sent()), 2)
        self.assertEqual([s["status"] for s in self.db.tables["digest_sends"]], ["sent", "sent"])

    def test_a_retry_of_the_same_slot_cannot_send_twice(self):
        row = dict(self.db.tables["digest_prefs"][0])
        self.db.tables["digest_sends"].append(
            {"user_id": ALICE, "slot": row["next_due_at"], "status": "claimed",
             "items": [], "created_at": "2020-01-01T00:00:00+00:00"})
        self.run_job()
        self.assertEqual(list(self.sent()), ["bob@example.com"])

    def test_opting_in_again_does_not_send_again_early(self):
        self.run_job()
        for row in self.db.tables["digest_prefs"]:
            row["next_due_at"] = "2021-01-01T00:00:00+00:00"
        self.assertEqual(self.run_job().get_json(), {"sent": 0, "skipped": 2, "errors": 0})
        # Due again a period after the last send, not a period after this run.
        for prefs, send in zip(self.db.tables["digest_prefs"], self.db.tables["digest_sends"]):
            self.assertEqual(
                datetime.fromisoformat(prefs["next_due_at"]),
                datetime.fromisoformat(send["created_at"])
                + timedelta(days=digest.PERIOD_DAYS[prefs["frequency"]], hours=-2))

    def test_unconfirmed_address_is_never_emailed(self):
        self.db.users[ALICE]["email_confirmed_at"] = None
        self.run_job()
        self.assertEqual(list(self.sent()), ["bob@example.com"])

    def test_a_refused_send_is_not_retried(self):
        self.smtp.return_value.send_message.side_effect = digest.smtplib.SMTPRecipientsRefused({})
        self.assertEqual(self.run_job().get_json()["errors"], 2)
        self.assertEqual([s["status"] for s in self.db.tables["digest_sends"]], ["failed", "failed"])
        self.smtp.return_value.send_message.reset_mock()
        self.run_job()
        self.smtp.return_value.send_message.assert_not_called()

    def test_a_mail_server_refusal_stops_the_run(self):
        self.smtp.return_value.send_message.side_effect = digest.smtplib.SMTPSenderRefused(
            550, b"quota", "mail@example.com")
        self.assertEqual(self.run_job().get_json()["errors"], 1)
        self.assertEqual([s["user_id"] for s in self.db.tables["digest_sends"]], [ALICE])
        self.assertEqual(self.db.tables["digest_prefs"][1]["next_due_at"], "2020-01-02T00:00:00+00:00")

    def test_batch_size_limits_one_run(self):
        with patch.dict("os.environ", {"DIGEST_BATCH_SIZE": "1"}):
            self.assertEqual(self.run_job().get_json()["sent"], 1)
            self.assertEqual(self.run_job().get_json()["sent"], 1)
        self.assertEqual(len(self.sent()), 2)

    def test_tmdb_outage_skips_the_send_and_retries_soon(self):
        core.tmdb_get.side_effect = lambda *a, **k: (None, "down")
        self.assertEqual(self.run_job().get_json()["errors"], 2)
        self.assertEqual(self.sent(), {})
        self.assertEqual(self.db.tables["digest_sends"], [])

    def test_message_headers_escaping_and_posters(self):
        self.run_job()
        message = self.sent()["alice@example.com"]
        url = digest._unsubscribe_url(ALICE)
        wire = message.as_bytes().decode()
        self.assertIn(f"List-Unsubscribe: <{url}>\r\n", wire)
        self.assertIn("List-Unsubscribe-Post: List-Unsubscribe=One-Click\r\n", wire)
        html = message.get_body(("html",)).get_content()
        self.assertIn("&lt;b&gt;", html)
        self.assertNotIn("<b>", html)
        self.assertIn("1 Test Street", html)
        self.assertNotIn("<img", html)
        picks = [{"media_type": "movie", "media_id": 5, "title": "A\r\nBcc: x@y.com", "year": "2000",
                  "reason": "r", "poster_path": "/p.jpg"}]
        with patch.dict("os.environ", {"EMAIL_POSTERS": "1"}):
            message = digest.build_message(ALICE, "alice@example.com", picks)
        self.assertIn("image.tmdb.org/t/p/w185/p.jpg", message.get_body(("html",)).get_content())
        self.assertIsNone(message["Bcc"])

    def test_unsubscribe_works_signed_out_and_only_for_that_user(self):
        link = digest._unsubscribe_url(ALICE).replace(core.SITE_URL, "")
        with patch.dict("os.environ", {"DIGEST_ENABLED": ""}):
            self.assertIn('method="post"', self.client.get(link).get_data(as_text=True))
            self.assertEqual(len(self.db.tables["digest_prefs"]), 2)  # GET changes nothing
            response = self.client.post(link, data={"List-Unsubscribe": "One-Click"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual([r["user_id"] for r in self.db.tables["digest_prefs"]], [BOB])

    def test_unsubscribe_rejects_a_forged_link(self):
        token = digest._signature(ALICE)
        for query in (f"u={BOB}&t={token}", f"u={ALICE}&t=nope", f"u={ALICE}", "t=x&u=*", "t=%C3%A9"):
            with self.subTest(query=query):
                self.assertEqual(self.client.post(f"/digest/unsubscribe?{query}").status_code, 400)
        self.assertEqual(len(self.db.tables["digest_prefs"]), 2)

    def test_auth_templates_keep_the_code_and_expiry(self):
        folder = Path(__file__).resolve().parents[1] / "supabase" / "email-templates"
        for name in ("confirm-signup", "magic-link", "reset-password"):
            html = (folder / f"{name}.html").read_text(encoding="utf-8")
            self.assertIn("{{ .Token }}", html)
            self.assertIn("This code expires in 5 minutes.", html)

    # ── welcome and check-in ─────────────────────────────────────────────────

    def account(self, **changes):
        now = datetime.now(timezone.utc).isoformat()
        return {"id": ALICE, "email": "alice@example.com", "email_confirmed_at": now,
                "app_metadata": {"provider": "email"},
                "user_metadata": {"full_name": "<img src=x>"}, **changes}

    def post(self, path, user=None, body=None):
        core.limiter.reset()
        with patch.object(core, "current_user", return_value=(user or self.account(), "token")):
            return core.app.test_client().post(path, json=body or {})

    def welcome(self, user=None, body=None):
        return self.post("/api/send-welcome-email", user, body)

    def queue(self, media_id=1):
        return self.post("/api/schedule-checkin-email",
                         body={"media_type": "movie", "media_id": media_id})

    def make_checkin_due(self):
        for row in self.db.tables["digest_prefs"]:
            row["next_due_at"] = "2999-01-01T00:00:00+00:00"
        for row in self.db.tables["checkin_queue"]:
            row["send_after"] = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()

    def test_email_routes_require_a_signed_in_user(self):
        core.limiter.reset()
        client = core.app.test_client()
        for path in ("/api/send-welcome-email", "/api/schedule-checkin-email"):
            response = client.post(path, json={"email": "victim@example.com"})
            self.assertEqual(response.status_code, 401)
        self.smtp.assert_not_called()

    def test_welcome_goes_once_to_the_accounts_own_address(self):
        body = {"email": "victim@example.com"}
        self.assertTrue(self.welcome(body=body).get_json()["sent"])
        self.assertFalse(self.welcome(body=body).get_json()["sent"])
        self.assertEqual(list(self.sent()), ["alice@example.com"])
        self.assertEqual(self.smtp.return_value.send_message.call_count, 1)
        message = self.sent()["alice@example.com"]
        self.assertIn(digest._unsubscribe_url(ALICE), message["List-Unsubscribe"])
        html = message.get_body(("html",)).get_content()
        self.assertIn("&lt;img", html)
        self.assertNotIn("<img", html)
        self.assertIn(f"{core.SITE_URL}/terms", html)

    def test_welcome_is_refused(self):
        old = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
        for user in (self.account(email_confirmed_at=None), self.account(email_confirmed_at=old),
                     self.account(app_metadata={"provider": "google"})):
            self.assertFalse(self.welcome(user).get_json()["sent"])
        for name in digest.REQUIRED_ENV:
            with patch.dict("os.environ", {name: ""}):
                self.assertFalse(self.welcome().get_json()["sent"])
        del self.db.tables["welcome_log"]  # SQL not applied
        with patch.object(digest.requests, "request", return_value=Response(404, {})):
            self.assertEqual(self.welcome().status_code, 503)
        self.smtp.return_value.send_message.assert_not_called()

    def test_no_welcome_after_unsubscribing(self):
        link = digest._unsubscribe_url(ALICE).replace(core.SITE_URL, "")
        self.assertEqual(self.client.post(link).status_code, 200)
        self.assertEqual(self.client.post(link).status_code, 200)
        self.assertFalse(self.welcome().get_json()["sent"])
        self.smtp.return_value.send_message.assert_not_called()

    def test_checkin_is_opt_in(self):
        self.db.tables["digest_prefs"] = []
        self.assertFalse(self.queue().get_json()["scheduled"])
        self.assertEqual(self.db.tables["checkin_queue"], [])

    def test_checkin_is_sent_once_by_the_cron(self):
        self.assertTrue(self.queue().get_json()["scheduled"])
        self.assertFalse(self.queue(3).get_json()["scheduled"])  # one at a time
        self.smtp.assert_not_called()
        self.make_checkin_due()
        self.assertEqual(self.run_job().get_json(), {"sent": 1, "skipped": 0, "errors": 0})
        self.assertEqual(self.run_job().get_json()["sent"], 0)
        message = self.sent()["alice@example.com"]
        self.assertIn(f"{core.SITE_URL}/movie/1", message.get_body(("plain",)).get_content())
        self.assertIn("List-Unsubscribe", message)
        self.assertFalse(self.queue(3).get_json()["scheduled"])  # not again this week

    def test_checkin_is_dropped_on_opt_out_or_removal(self):
        self.queue()
        self.make_checkin_due()
        self.db.tables["watchlist"] = []
        self.assertEqual(self.run_job().get_json()["skipped"], 1)
        self.db.tables["checkin_queue"] = []
        self.queue()
        self.client.post(digest._unsubscribe_url(ALICE).replace(core.SITE_URL, ""))
        self.assertEqual(self.db.tables["checkin_queue"], [])
        self.smtp.return_value.send_message.assert_not_called()


if __name__ == "__main__":
    unittest.main()
