import html
import json
import re
import unittest
from unittest.mock import patch

import requests

from backend.app import ABOUT_FACTS, ABOUT_FAQ, SITE_URL, app, limiter, reset_sitemap_cache


class AboutPageTests(unittest.TestCase):
    def setUp(self):
        limiter.reset()
        reset_sitemap_cache()
        self.addCleanup(reset_sitemap_cache)
        self.client = app.test_client()

    def text(self, path):
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200)
        return response.get_data(as_text=True)

    def test_page_and_its_head_tags(self):
        page = self.text("/about")
        self.assertIn(f'<link rel="canonical" href="{SITE_URL}/about" />', page)
        self.assertIn('<meta name="description"', page)
        self.assertNotIn("noindex", page)
        self.assertIn("img/icon.svg", page)
        self.assertEqual(page.count('property="og:title"'), 1)

    def test_home_page_names_the_site_for_google(self):
        page = self.text("/")
        data = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', page, re.S).group(1))
        self.assertEqual((data["@type"], data["name"]), ("WebSite", "WatchNextAI"))
        self.assertTrue(data["url"].endswith("/"))

    def test_jsonld_matches_the_visible_answers(self):
        page = self.text("/about")
        blocks = re.findall(r'ld\+json">(.*?)</script>', page, re.S)
        self.assertEqual(len(blocks), 1)
        data = json.loads(blocks[0])
        self.assertEqual(data["@type"], "FAQPage")
        pairs = [(q["name"], q["acceptedAnswer"]["text"]) for q in data["mainEntity"]]
        self.assertEqual(pairs, list(ABOUT_FAQ))
        visible = html.unescape(re.sub(r"<script.*?</script>", "", page, flags=re.S))
        for question, answer in pairs:
            self.assertIn(f"<h3>{question}</h3>", visible)
            self.assertIn(f"<p>{answer}</p>", visible)

    def test_listed_in_sitemap_llms_and_footer(self):
        with patch("requests.get", side_effect=requests.exceptions.ConnectionError("down")):
            self.assertIn(f"<loc>{SITE_URL}/about</loc>", self.text("/sitemap.xml"))
        llms = self.text("/llms.txt")
        self.assertIn(f"{SITE_URL}/about", llms)
        for fact in ABOUT_FACTS:
            self.assertIn(f"- {fact}\n", llms)
        self.assertIn('href="/about"', self.text("/terms"))


if __name__ == "__main__":
    unittest.main()
