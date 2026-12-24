import unittest
from unittest.mock import patch

from backend.app import app, limiter


class AppSmokeTests(unittest.TestCase):
    def setUp(self):
        limiter.reset()
        self.client = app.test_client()

    def test_page_routes_render(self):
        for path in [
            "/",
            "/browse",
            "/profile",
            "/privacy",
            "/terms",
            "/onboarding",
            "/movie/1",
            "/tv/1",
            "/person/1",
        ]:
            with self.subTest(path=path), \
                    patch("backend.app.tmdb_fetch", return_value=({"title": "T", "name": "T"}, None, None)):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)

    def test_placeholders_are_local(self):
        for name in ("poster", "person"):
            with self.client.get(f"/static/images/{name}-placeholder.svg") as response:
                self.assertEqual(response.status_code, 200)
                self.assertIn("image/svg+xml", response.content_type)
        for path in ("/", "/browse", "/movie/1", "/tv/1", "/person/1", "/profile", "/onboarding"):
            with patch("backend.app.tmdb_fetch", return_value=({"title": "T", "name": "T"}, None, None)):
                body = self.client.get(path).get_data(as_text=True)
            self.assertNotIn("via.placeholder.com", body)

    def test_recommendations_reject_missing_tmdb_key(self):
        with patch("backend.app.TMDB_API_KEY", None):
            response = self.client.get("/api/recommendations?media_type=movie&media_id=1")

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.get_json()["error"], "TMDB_API_KEY is not configured on this server.")

    def test_recommendations_uses_backend_recommender_module(self):
        fake_results = [{"id": 42, "title": "Example", "media_type": "movie"}]
        with patch("backend.app.TMDB_API_KEY", "tmdb-test"):
            with patch("backend.recommender.recommend_content_based", return_value=fake_results) as mock_recommend:
                response = self.client.get("/api/recommendations?media_type=movie&media_id=1")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["results"], fake_results)
        mock_recommend.assert_called_once_with("movie", 1, "tmdb-test")

    def test_comments_post_rejects_invalid_media_type(self):
        response = self.client.post(
            "/api/comments",
            json={"content": "hello", "media_id": 1, "media_type": "game", "user_id": "u1"},
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"], "media_type must be movie or tv")

    def test_comments_get_rejects_invalid_media_type(self):
        response = self.client.get("/api/comments?media_id=1&media_type=game")

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"], "media_type must be movie or tv")

    def test_chat_rejects_non_object_json(self):
        with patch("backend.app.groq_client", object()):
            response = self.client.post("/api/chat", data="[1]", content_type="application/json")

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"], "Invalid JSON body.")

    def test_autocomplete_surfaces_tmdb_failures(self):
        with patch("backend.app.TMDB_API_KEY", "tmdb-test"):
            with patch("backend.app.tmdb_get", return_value=(None, "Missing TMDB_API_KEY.")):
                response = self.client.get("/api/autocomplete?query=batman")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.get_json(),
            {"results": [], "error": "Missing TMDB_API_KEY."},
        )

    def test_old_anime_links_go_to_browse(self):
        response = self.client.get("/anime/7")
        self.assertEqual((response.status_code, response.headers["Location"]), (301, "/browse"))


if __name__ == "__main__":
    unittest.main()
