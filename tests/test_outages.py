import unittest
from unittest.mock import patch

import requests

from backend.app import app


class CommentOutageTests(unittest.TestCase):
    def test_unreachable_supabase_is_an_error_not_an_empty_list(self):
        with patch("requests.get", side_effect=requests.exceptions.ConnectionError("no such host")), \
                self.assertLogs(app.logger, level="ERROR"):
            response = app.test_client().get("/api/comments?media_id=1&media_type=movie")
        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.get_json()["error"], "Comments are unavailable right now.")


if __name__ == "__main__":
    unittest.main()
