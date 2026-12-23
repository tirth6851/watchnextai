import json
import re
import unittest
import xml.etree.ElementTree as ET
from unittest.mock import MagicMock, patch

import requests

from backend import app as app_module
from backend.app import SITE_URL, app, limiter, reset_jikan_state, reset_sitemap_cache

ATTACK = '</script><script>alert("x")</script>'


def reply(body, status=200):
    response = MagicMock(status_code=status)
    response.json.return_value = body
    if status >= 400:
        response.raise_for_status.side_effect = requests.exceptions.HTTPError(str(status), response=response)
    return response


def fake_get(url, **kwargs):
    """Answers like TMDB and Jikan."""
    if "jikan" in url:
        item = {"mal_id": 7, "title": ATTACK, "synopsis": ATTACK, "type": "TV"}
        return reply({"data": [item] if url.endswith("/top/anime") else item})
    item = {"id": 5, "title": ATTACK, "name": ATTACK, "overview": ATTACK,
            "release_date": "2020-05-01", "first_air_date": "2019-01-01", "poster_path": "/p.jpg"}
    return reply({"results": [item]} if re.search(r"(popular|top_rated|week)$", url) else item)


class SearchPageTests(unittest.TestCase):
    def setUp(self):
        limiter.reset()
        reset_jikan_state()
        reset_sitemap_cache()
        self.addCleanup(reset_jikan_state)
        self.addCleanup(reset_sitemap_cache)
        key = patch.object(app_module, "TMDB_API_KEY", "tmdb-test")
        key.start()
        self.addCleanup(key.stop)
        self.client = app.test_client()

    def test_detail_pages_are_rendered_and_escaped(self):
        cases = (("/movie/5", "Movie", "movieContent"), ("/tv/5", "TVSeries", "showContent"),
                 ("/anime/7", "TVSeries", "animeContent"))
        for path, schema_type, container in cases:
            with self.subTest(path=path), patch("requests.get", side_effect=fake_get) as get:
                response = self.client.get(path, headers={"Host": "evil.example"})
                html = response.get_data(as_text=True)
                self.assertEqual(response.status_code, 200)
                self.assertNotIn(ATTACK, html)
                self.assertNotIn("<script>alert", html)
                self.assertNotIn("noindex", html)
                self.assertNotIn("evil.example", html)
                self.assertIn(f'<link rel="canonical" href="{SITE_URL}{path}" />', html)
                self.assertIn('<meta property="og:title" content="&lt;/script&gt;', html)
                self.assertIn(f'<div id="{container}" style="display:block;">', html)
                self.assertRegex(html, r'class="detail-title">&lt;/script&gt;')
                self.assertRegex(html, r'class="detail-overview">&lt;/script&gt;')
                data = json.loads(re.search(r'ld\+json">(.*?)</script>', html, re.S).group(1))
                self.assertEqual((data["@type"], data["name"], data["description"]),
                                 (schema_type, ATTACK, ATTACK))
                self.assertLessEqual(sum(get.call_args.kwargs["timeout"]), 7)
                self.assertNotIn("timeout", get.call_args.kwargs.get("params", {}))

    def test_missing_and_unavailable_titles_are_not_indexed(self):
        cases = ((404, {"return_value": reply({}, 404)}),
                 (503, {"side_effect": requests.exceptions.ConnectTimeout()}),
                 (503, {"return_value": reply({}, 500)}))
        for path in ("/movie/5", "/tv/5", "/anime/7"):
            for status, provider in cases:
                with self.subTest(path=path, status=status), patch("requests.get", **provider):
                    reset_jikan_state()
                    response = self.client.get(path)
                    html = response.get_data(as_text=True)
                    self.assertEqual(response.status_code, status)
                    self.assertIn('<meta name="robots" content="noindex" />', html)
                    self.assertNotIn("canonical", html)
                    self.assertNotIn("ld+json", html)
                    self.assertIn("Details • WatchNextAI</title>", html)
                    self.assertEqual("Retry-After" in response.headers, status == 503)

    def locations(self):
        response = self.client.get("/sitemap.xml")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "application/xml")
        self.assertIn("s-maxage=", response.headers["Cache-Control"])
        root = ET.fromstring(response.get_data())
        return [el.text for el in root.iter("{http://www.sitemaps.org/schemas/sitemap/0.9}loc")]

    def test_sitemap_lists_titles_and_is_cached(self):
        with patch("requests.get", side_effect=fake_get) as get:
            urls = self.locations()
            calls = get.call_count
            self.assertEqual(self.locations(), urls)
            self.assertEqual(get.call_count, calls)
        self.assertEqual(urls, [SITE_URL + p for p in
                                ("/", "/browse", "/privacy", "/terms", "/movie/5", "/tv/5", "/anime/7")])

    def test_sitemap_survives_outages_and_keeps_the_last_full_copy(self):
        down = requests.exceptions.ConnectionError("down")
        with patch("requests.get", side_effect=down):
            self.assertEqual(len(self.locations()), 4)
        with patch.object(app_module, "SITEMAP_RETRY_SECONDS", 0), \
                patch.object(app_module, "SITEMAP_CACHE_SECONDS", 0):
            reset_sitemap_cache()
            reset_jikan_state()
            with patch("requests.get", side_effect=down):
                self.assertEqual(len(self.locations()), 4)
            reset_jikan_state()
            with patch("requests.get", side_effect=fake_get):
                full = self.locations()
            self.assertEqual(len(full), 7)
            reset_jikan_state()
            with patch("requests.get", side_effect=down):
                self.assertEqual(self.locations(), full)

    def test_robots(self):
        response = self.client.get("/robots.txt")
        self.assertEqual(response.mimetype, "text/plain")
        text = response.get_data(as_text=True)
        self.assertIn(f"Sitemap: {SITE_URL}/sitemap.xml", text)
        self.assertNotIn("Disallow", text)


if __name__ == "__main__":
    unittest.main()
