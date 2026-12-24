import os
import unittest
from unittest.mock import patch

import requests

from backend.app import app, limiter
from backend import bug_report  # after app, which imports it back

if bug_report.bp.name not in app.blueprints:
    app.register_blueprint(bug_report.bp)

GOOD = {"message": "The trailer page stays blank.", "page": "/trailers", "email": ""}


class BugReportTests(unittest.TestCase):
    def setUp(self):
        limiter.reset()
        self.client = app.test_client()

    def send(self, data, fail=False, headers=None):
        with patch.dict(os.environ, {"SUPABASE_SERVICE_ROLE_KEY": "service"}), \
                patch.object(bug_report.requests, "post") as post:
            if fail:
                post.side_effect = requests.exceptions.ConnectionError()
            return self.client.post("/report", data=data, headers=headers or {}), post

    def test_a_report_is_stored_with_the_browser(self):
        response, post = self.send(GOOD, headers={"User-Agent": "Phone"})
        self.assertIn("Your bug report was sent.", response.get_data(as_text=True))
        self.assertEqual(post.call_args.kwargs["json"],
                         {**GOOD, "email": None, "browser": "Phone"})

    def test_bad_input_is_not_stored_and_is_not_lost(self):
        for bad in ({"message": "short"}, {**GOOD, "email": "nope"}, {**GOOD, "page": "x" * 201}):
            with self.subTest(bad=bad):
                response, post = self.send(bad)
                self.assertEqual(response.status_code, 400)
                self.assertIn(bad["message"], response.get_data(as_text=True))
                post.assert_not_called()

    def test_a_bot_is_ignored(self):
        response, post = self.send({**GOOD, "website": "http://spam.example"})
        self.assertEqual(response.status_code, 200)
        post.assert_not_called()

    def test_an_outage_keeps_the_text_and_says_so(self):
        response, _ = self.send(GOOD, fail=True)
        self.assertEqual(response.status_code, 503)
        self.assertIn(GOOD["message"], response.get_data(as_text=True))

    def test_what_was_typed_is_escaped(self):
        response, _ = self.send({"message": "</textarea><script>x</script>", "email": "no"})
        self.assertNotIn("<script>x", response.get_data(as_text=True))

    def test_the_page_it_came_from_is_filled_in_without_its_query(self):
        html = self.client.get("/report", headers={"Referer": "http://localhost/movie/5?x=1"})
        self.assertIn('value="/movie/5"', html.get_data(as_text=True))
        html = self.client.get("/report", headers={"Referer": "https://other.example/secret"})
        self.assertNotIn("secret", html.get_data(as_text=True))

    def test_line_breaks_count_once_as_they_do_in_the_browser(self):
        response, post = self.send({**GOOD, "message": "a\r\n" * 1000})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("\r", post.call_args.kwargs["json"]["message"])

    def test_refused_attempts_do_not_use_up_the_limit(self):
        for _ in range(12):
            self.send({"message": "short"})
        self.assertEqual(self.send(GOOD)[0].status_code, 200)

    def test_each_visitor_has_their_own_limit(self):
        first = {"x-vercel-forwarded-for": "203.0.113.1"}
        for _ in range(10):
            self.send(GOOD, headers=first)
        blocked = self.send(GOOD, headers=first)[0]
        self.assertEqual(blocked.status_code, 429)
        self.assertIn(GOOD["message"], blocked.get_data(as_text=True))
        other = {"x-vercel-forwarded-for": "203.0.113.2"}
        self.assertEqual(self.send(GOOD, headers=other)[0].status_code, 200)


if __name__ == "__main__":
    unittest.main()
