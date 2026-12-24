import json
import unittest
from unittest.mock import Mock, patch

import requests

from backend.app import app, limiter
from backend.indexnow_key import INDEXNOW_KEY
from tools import indexnow

SITE = indexnow.SITE
SITEMAP = ('<?xml version="1.0" encoding="UTF-8"?>\n'
           '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
           f"<url><loc>{SITE}/</loc></url>\n"
           f"<url><loc>{SITE}/movie/1</loc></url>\n"
           f"<url><loc>{SITE}/movie/1</loc></url>\n"
           "<url><loc>https://example.com/movie/2</loc></url>\n"
           "</urlset>\n")


def answer(status=200, text=""):
    response = requests.Response()
    response.status_code = status
    response._content = text.encode()
    response.encoding = "utf-8"
    return response


class KeyFileTests(unittest.TestCase):
    def setUp(self):
        limiter.reset()
        self.addCleanup(limiter.reset)
        self.client = app.test_client()

    def test_serves_the_key_as_text(self):
        response = self.client.get(f"/{INDEXNOW_KEY}.txt")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "text/plain")
        self.assertEqual(response.get_data(as_text=True), INDEXNOW_KEY)

    def test_is_not_rate_limited(self):
        statuses = {self.client.get(f"/{INDEXNOW_KEY}.txt").status_code for _ in range(301)}
        self.assertEqual(statuses, {200})

    def test_key_has_the_allowed_form(self):
        self.assertRegex(INDEXNOW_KEY, r"^[A-Za-z0-9-]{8,128}$")


class SubmitTests(unittest.TestCase):
    def run_script(self, gets, posted=200):
        with patch.object(indexnow.requests, "get", Mock(side_effect=gets)) as get, \
             patch.object(indexnow.requests, "post", Mock(return_value=answer(posted))) as post, \
             patch("builtins.print") as printed:
            code = indexnow.main()
        output = "\n".join(str(call.args[0]) for call in printed.call_args_list)
        return code, get, post, output

    def test_submits_the_sitemap_after_checking_the_key_file(self):
        code, get, post, output = self.run_script([answer(text=INDEXNOW_KEY), answer(text=SITEMAP)])
        self.assertEqual(code, 0)
        self.assertEqual([call.args[0] for call in get.call_args_list],
                         [f"{SITE}/{INDEXNOW_KEY}.txt", f"{SITE}/sitemap.xml"])
        post.assert_called_once()
        self.assertEqual(post.call_args.args[0], "https://api.indexnow.org/indexnow")
        self.assertEqual(post.call_args.kwargs["headers"]["Content-Type"],
                         "application/json; charset=utf-8")
        self.assertEqual(json.loads(post.call_args.kwargs["data"]),
                         {"host": "watchnextai-orpin.vercel.app", "key": INDEXNOW_KEY,
                          "urlList": [f"{SITE}/", f"{SITE}/movie/1"]})
        self.assertIn("Submitted 2 URLs: 200", output)

    def test_splits_large_lists(self):
        with patch.object(indexnow, "BATCH_SIZE", 1):
            code, _, post, _ = self.run_script([answer(text=INDEXNOW_KEY), answer(text=SITEMAP)])
        self.assertEqual(code, 0)
        self.assertEqual(post.call_count, 2)

    def test_nothing_is_sent_without_the_right_key_file(self):
        for key_file in (answer(404), answer(text="<html>another page</html>")):
            with self.subTest(status=key_file.status_code):
                code, get, post, _ = self.run_script([key_file])
                self.assertEqual(code, 1)
                self.assertEqual(get.call_count, 1)
                post.assert_not_called()

    def test_nothing_is_sent_when_the_sitemap_is_unusable(self):
        empty = '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"></urlset>'
        for sitemap in (answer(500), answer(text="not xml"), answer(text=empty),
                        requests.Timeout("too slow")):
            with self.subTest(sitemap=sitemap):
                code, _, post, _ = self.run_script([answer(text=INDEXNOW_KEY), sitemap])
                self.assertEqual(code, 1)
                post.assert_not_called()

    def test_reports_what_indexnow_answered(self):
        for status, expected in ((202, 0), (403, 1), (429, 1)):
            with self.subTest(status=status):
                code, _, _, output = self.run_script(
                    [answer(text=INDEXNOW_KEY), answer(text=SITEMAP)], posted=status)
                self.assertEqual(code, expected)
                self.assertIn(str(status), output)


if __name__ == "__main__":
    unittest.main()
