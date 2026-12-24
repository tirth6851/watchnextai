import re
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.app import _PROFANITY, _STAFF_NAME, _public_name, app, limiter


class SecurityTests(unittest.TestCase):
    def setUp(self):
        limiter.reset()
        self.client = app.test_client()

    def test_page_numbers_are_kept_in_range(self):
        for path in ("/api/movies", "/api/tv_shows"):
            for given, used in (("-1", 1), ("999999999", 500), ("abc", 1)):
                with patch("backend.app.TMDB_API_KEY", "test"), \
                        patch("backend.app.tmdb_get", return_value=({"results": []}, None)) as tmdb:
                    self.client.get(f"{path}?category=popular&page={given}")
                self.assertEqual(tmdb.call_args.kwargs["page"], used, (path, given))

    def test_pages_cannot_be_framed(self):
        headers = self.client.get("/terms").headers
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])

    def test_comment_name_never_comes_from_the_email_address(self):
        user = {"id": "u1", "email": "jane.doe@example.com", "user_metadata": {}}
        with patch("backend.app.current_user", return_value=(user, "token")), \
                patch("backend.app.requests.post") as post:
            post.return_value.json.return_value = [{}]
            self.client.post("/api/comments", json={"content": "Good film", "media_id": 1, "media_type": "movie"})
        self.assertEqual(post.call_args.kwargs["json"]["username"], "Anonymous")

    def test_names_posing_as_the_site_or_staff_are_replaced(self):
        for name in ("WatchNextAI Admin", "watch next", "W.a.t.c.h N.e.x.t", "ADMIN", "a d m i n",
                     "admin_1", "SiteAdmin", "Administrator", "Moderators", "Official", "Tech Support"):
            self.assertEqual(_public_name(name), "Anonymous", name)

    def test_ordinary_names_are_kept(self):
        for name in ("Brad Minton", "Chad Miner", "Badminton Fan", "Supporter", "Unofficial Fan",
                     "Officially Tom", "Mona Deraton", "Jane Doe", "Anonymous"):
            self.assertEqual(_public_name(name), name, name)

    def test_comment_is_posted_without_a_staff_name(self):
        user = {"id": "u1", "user_metadata": {"full_name": "WatchNextAI Admin"}}
        with patch("backend.app.current_user", return_value=(user, "token")), \
                patch("backend.app.requests.post") as post:
            post.return_value.json.return_value = [{}]
            self.client.post("/api/comments", json={"content": "Good film", "media_id": 1, "media_type": "movie"})
        self.assertEqual(post.call_args.kwargs["json"]["username"], "Anonymous")

    def test_database_guard_uses_the_server_rules(self):
        sql = (Path(__file__).parents[1] / "supabase" / "comment_guard.sql").read_text(encoding="utf-8")
        words = re.search(r"&& ARRAY\[(.*?)\]", sql).group(1)
        self.assertEqual(set(re.findall(r"'(\w+)'", words)), _PROFANITY)
        self.assertIn(f"~ '{_STAFF_NAME.pattern}'", sql)

    def test_account_deletion_needs_sign_in_and_confirmation(self):
        self.assertEqual(self.client.delete("/api/account").status_code, 401)
        user = ({"id": "u1"}, "token")
        with patch("backend.app.current_user", return_value=user), \
                patch("backend.app.requests.delete") as delete:
            self.assertEqual(self.client.delete("/api/account", json={"confirm": "yes"}).status_code, 400)
        delete.assert_not_called()

    def test_account_deletion_only_removes_the_signed_in_account(self):
        for second_step, status, calls in ((False, 403, 0), (True, 200, 1)):
            limiter.reset()
            with patch.dict("os.environ", {"SUPABASE_SERVICE_ROLE_KEY": "test"}), \
                    patch("backend.app.current_user", return_value=({"id": "u1"}, "token")), \
                    patch("backend.app.requests.post") as post, \
                    patch("backend.app.requests.delete") as delete:
                post.return_value.json.return_value = second_step
                response = self.client.delete("/api/account", json={"confirm": "DELETE", "id": "other"})
            self.assertEqual((response.status_code, delete.call_count), (status, calls))
        self.assertTrue(delete.call_args.args[0].endswith("/auth/v1/admin/users/u1"))


if __name__ == "__main__":
    unittest.main()
