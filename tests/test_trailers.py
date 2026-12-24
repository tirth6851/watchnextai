import unittest
from unittest.mock import patch

from backend import app as core
from backend import trailers
from backend.app import app, limiter

if trailers.bp.name not in app.blueprints:
    app.register_blueprint(trailers.bp)


def video(key="abcdefghijk", **changes):
    return {"site": "YouTube", "type": "Trailer", "official": True, "key": key, **changes}


def detail(videos, **changes):
    return {"title": "Film", "release_date": "2024-05-01", "vote_average": 7.5,
            "genres": [{"id": 18, "name": "Drama"}], "overview": "Plot.", "poster_path": "/p.jpg",
            "videos": {"results": videos}, **changes}


class TrailerTests(unittest.TestCase):
    def setUp(self):
        limiter.reset()
        self.client = app.test_client()

    def ask(self, ids, answers):
        def fake(path, timeout=None, **params):
            self.assertEqual(params, {"append_to_response": "videos"})
            return (answers[path], None) if path in answers else (None, "down")

        with patch.object(core, "tmdb_get", side_effect=fake):
            return self.client.get(f"/api/trailers?ids={ids}")

    def test_films_and_series_in_the_order_asked(self):
        show = detail([video("seriesKey12")], title=None, name="Show", first_air_date="2023-01-01",
                      release_date=None)
        response = self.ask("tv:2,movie:1", {"/tv/2": show, "/movie/1": detail([video()])})
        first, second = response.get_json()["results"]
        self.assertEqual((first["title"], first["year"], first["media_type"], first["video_key"]),
                         ("Show", "2023", "tv", "seriesKey12"))
        self.assertEqual((second["genres"], second["genre_ids"]), (["Drama"], [18]))

    def test_only_official_youtube_trailers(self):
        for bad in (video(site="Vimeo"), video(type="Teaser"), video(official=False), video(key='"><x')):
            with self.subTest(bad=bad):
                response = self.ask("movie:1", {"/movie/1": detail([bad])})
                self.assertEqual((response.status_code, response.get_json()["results"]), (200, []))

    def test_adult_titles_are_left_out(self):
        response = self.ask("movie:1", {"/movie/1": detail([video()], adult=True)})
        self.assertEqual(response.get_json()["results"], [])

    def test_one_failure_is_skipped_but_an_outage_is_reported(self):
        response = self.ask("movie:1,movie:9", {"/movie/1": detail([video()])})
        self.assertEqual(len(response.get_json()["results"]), 1)
        self.assertEqual(self.ask("movie:9", {}).status_code, 502)

    def test_bad_ids_never_reach_tmdb(self):
        too_many = ",".join(f"movie:{n}" for n in range(1, 10))
        for ids in ("", "movie:0", "person:1", "movie:1/../x", "movie:1,", too_many):
            with self.subTest(ids=ids), patch.object(core, "tmdb_get") as tmdb:
                self.assertEqual(self.client.get(f"/api/trailers?ids={ids}").status_code, 400)
                tmdb.assert_not_called()

    def test_page_loads_nothing_from_youtube_before_start(self):
        html = self.client.get("/trailers").get_data(as_text=True)
        self.assertIn('href="https://www.youtube.com/t/terms"', html)
        self.assertIn('href="https://policies.google.com/privacy"', html)
        for loaded in ("iframe_api", "<iframe", "ytimg", "noreferrer"):
            self.assertNotIn(loaded, html)


if __name__ == "__main__":
    unittest.main()
