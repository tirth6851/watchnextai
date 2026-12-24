import unittest
from pathlib import Path

from backend.app import SITE_URL, app, limiter

ROOT = Path(__file__).resolve().parents[1]


class IconAndPreviewTests(unittest.TestCase):
    def setUp(self):
        limiter.reset()
        self.client = app.test_client()

    def test_every_page_has_the_tab_icon(self):
        for template in (ROOT / "templates").glob("*.html"):
            text = template.read_text(encoding="utf-8")
            if "<head" in text:
                with self.subTest(page=template.name):
                    self.assertIn('{% include "_icons.html" %}', text)

    def test_the_icons_and_picture_are_served(self):
        for path in ("/favicon.ico", "/static/img/icon.svg", "/static/img/icon-192.png",
                     "/static/img/apple-touch-icon.png", "/static/img/social-card.png"):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                response.close()

    def test_a_shared_link_shows_the_picture(self):
        picture = f'<meta property="og:image" content="{SITE_URL}/static/img/social-card.png" />'
        for path in ("/", "/browse", "/trailers", "/privacy", "/report"):
            with self.subTest(path=path):
                html = self.client.get(path).get_data(as_text=True)
                self.assertEqual(html.count('property="og:image" content'), 1)
                self.assertIn(picture, html)


if __name__ == "__main__":
    unittest.main()
