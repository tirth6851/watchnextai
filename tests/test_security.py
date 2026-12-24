import unittest
from unittest.mock import patch

from backend.app import app, limiter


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


if __name__ == "__main__":
    unittest.main()
