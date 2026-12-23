import unittest
from unittest.mock import MagicMock, patch

import requests

from backend import app as app_module
from backend.app import app, limiter, reset_jikan_state


def reply(data, status=200):
    response = MagicMock(status_code=status)
    response.json.return_value = {"data": data}
    if status >= 400:
        response.raise_for_status.side_effect = requests.exceptions.HTTPError(str(status), response=response)
    return response


class AnimeOutageTests(unittest.TestCase):
    def setUp(self):
        limiter.reset()
        reset_jikan_state()
        self.addCleanup(reset_jikan_state)
        self.client = app.test_client()

    def test_outage_is_quick_and_only_tried_once_per_cooldown(self):
        down = requests.exceptions.ConnectTimeout("jikan down")
        with patch("requests.get", side_effect=down) as get:
            responses = [self.client.get(u) for u in ("/api/anime", "/api/anime?page=2", "/api/anime/5")]

        self.assertEqual([r.status_code for r in responses], [502] * 3)
        self.assertEqual(responses[0].get_json(), {"anime": [], "error": app_module.ANIME_UNAVAILABLE})
        self.assertEqual(get.call_count, 1)
        self.assertLessEqual(sum(get.call_args.kwargs["timeout"]), 8)

    def test_answers_are_cached_then_served_stale_during_an_outage(self):
        with patch("requests.get", return_value=reply([{"mal_id": 1}])) as get:
            self.client.get("/api/anime")
            self.client.get("/api/anime")
        self.assertEqual(get.call_count, 1)

        with patch.object(app_module, "JIKAN_CACHE_SECONDS", 0), \
                patch("requests.get", side_effect=requests.exceptions.ReadTimeout()) as get:
            response = self.client.get("/api/anime")
        self.assertEqual(get.call_count, 1)
        self.assertEqual((response.status_code, response.get_json()), (200, {"anime": [{"mal_id": 1}]}))

    def test_rejected_request_does_not_pause_other_requests(self):
        for status, calls in ((400, 2), (429, 2), (503, 1)):
            with self.subTest(status=status), patch("requests.get", return_value=reply(None, status)) as get:
                reset_jikan_state()
                self.assertEqual(self.client.get("/api/anime?page=99999999").status_code, 502)
                self.client.get("/api/anime")
                self.assertEqual(get.call_count, calls)

    def test_missing_title_is_404_and_does_not_block_others(self):
        with patch("requests.get", return_value=reply(None, 404)):
            self.assertEqual(self.client.get("/api/anime/999").status_code, 404)
        with patch("requests.get", return_value=reply({"mal_id": 1})):
            self.assertEqual(self.client.get("/api/anime/1").get_json(), {"mal_id": 1})


class CommentOutageTests(unittest.TestCase):
    def test_unreachable_supabase_is_an_error_not_an_empty_list(self):
        with patch("requests.get", side_effect=requests.exceptions.ConnectionError("no such host")), \
                self.assertLogs(app.logger, level="ERROR"):
            response = app.test_client().get("/api/comments?media_id=1&media_type=movie")
        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.get_json()["error"], "Comments are unavailable right now.")


if __name__ == "__main__":
    unittest.main()
