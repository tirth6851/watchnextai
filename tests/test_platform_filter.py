import unittest
from unittest.mock import patch

from backend.app import app, limiter


class PlatformFilterTests(unittest.TestCase):
    def setUp(self):
        limiter.reset()
        self.client = app.test_client()
        self.calls = []
        key = patch("backend.app.TMDB_API_KEY", "test")
        key.start()
        self.addCleanup(key.stop)

    def get(self, url, data=None, **kwargs):
        def fake(path, **params):
            self.calls.append((path, params))
            return data or {"results": []}, None

        with patch("backend.app.tmdb_get", side_effect=fake):
            return self.client.get(url, **kwargs)

    def test_platform_and_price_go_to_discover(self):
        for url, path in (("/api/movies", "/discover/movie"), ("/api/tv_shows", "/discover/tv")):
            self.get(f"{url}?category=trending&provider=8&region=ca&pay=free&genre_id=35")
            called, params = self.calls[-1]
            self.assertEqual(called, path)
            self.assertEqual(params["with_watch_providers"], 8)
            self.assertEqual(params["watch_region"], "CA")
            self.assertEqual(params["with_watch_monetization_types"], "free|ads")
            self.assertEqual(params["with_genres"], "35")

    def test_price_is_checked_against_the_chosen_platform(self):
        def fake(path, **params):
            if path == "/discover/movie":
                return {"results": [{"id": 1}, {"id": 2}], "total_pages": 3}, None
            free_on = 8 if path == "/movie/2/watch/providers" else 99
            return {"results": {"US": {"flatrate": [{"provider_id": 8}],
                                       "ads": [{"provider_id": free_on}]}}}, None

        with patch("backend.app.tmdb_get", side_effect=fake):
            body = self.client.get("/api/movies?provider=8&region=US&pay=free").get_json()
        self.assertEqual(body, {"movies": [{"id": 2}], "more": True})

    def test_region_defaults_to_visitor_country_then_us(self):
        self.get("/api/movies?provider=8", headers={"x-vercel-ip-country": "IN"})
        self.assertEqual(self.calls[-1][1]["watch_region"], "IN")
        self.get("/api/movies?provider=8&region=nonsense")
        self.assertEqual(self.calls[-1][1]["watch_region"], "US")

    def test_bad_values_are_ignored(self):
        self.get("/api/movies?category=popular&provider=abc&pay=free")
        self.assertEqual(self.calls[-1][0], "/movie/popular")
        self.get("/api/movies?provider=8&pay=everything")
        self.assertNotIn("with_watch_monetization_types", self.calls[-1][1])

    def test_top_rated_sorts_by_rating(self):
        self.get("/api/movies?category=top_rated&provider=8")
        self.assertEqual(self.calls[-1][1]["sort_by"], "vote_average.desc")

    def test_search_is_not_filtered(self):
        self.get("/api/movies?category=search&query=x&provider=8")
        self.assertEqual(self.calls[-1][0], "/search/movie")

    def test_providers_are_ordered_for_the_country(self):
        data = {"results": [
            {"provider_id": 1, "provider_name": "B", "display_priority": 0, "display_priorities": {"CA": 5}},
            {"provider_id": 2, "provider_name": "A", "display_priority": 9, "display_priorities": {"CA": 1}},
        ]}
        body = self.get("/api/providers?type=tv&region=CA", data).get_json()
        self.assertEqual(body["region"], "CA")
        self.assertEqual([p["id"] for p in body["providers"]], [2, 1])
        self.assertEqual(self.calls[-1], ("/watch/providers/tv", {"watch_region": "CA"}))


if __name__ == "__main__":
    unittest.main()
