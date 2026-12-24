import unittest
from unittest.mock import MagicMock, patch

import requests

from backend import app as app_module
from backend import recommender
from backend.app import app, limiter

ALICE = "11111111-1111-4111-8111-111111111111"
BOB = "22222222-2222-4222-8222-222222222222"
TOKEN = {"Authorization": "Bearer alice-token"}


def reply(status, body):
    response = MagicMock(status_code=status)
    response.json.return_value = body
    response.raise_for_status.side_effect = (
        requests.exceptions.HTTPError(str(status)) if status >= 400 else None
    )
    return response


class FakeSupabase:
    """Stands in for requests.get/post. Only alice-token is valid, and like row-level
    security it only returns history to its owner's token."""

    def __init__(self, history=(), down=()):
        self.history, self.down, self.gets, self.posts = list(history), down, [], []

    def get(self, url, headers=None, params=None, timeout=None):
        self.gets.append((url, headers or {}, params or {}))
        if any(part in url for part in self.down):
            raise requests.exceptions.ConnectionError("host not found")
        token = (headers or {}).get("Authorization")
        if url.endswith("/auth/v1/user"):
            if token == "Bearer alice-token":
                return reply(200, {"id": ALICE, "email": "alice@example.com", "user_metadata": {}})
            return reply(401, {"msg": "invalid JWT"})
        if "/rest/v1/watched" in url:
            owner = token == "Bearer alice-token" and params["user_id"] == f"eq.{ALICE}"
            return reply(200, self.history if owner else [])
        raise AssertionError(f"unexpected request: {url}")

    def post(self, url, headers=None, json=None, timeout=None, params=None):
        self.posts.append((url, headers, json))
        return reply(201, [json])


def fake_tmdb(path, api_key, **params):
    """Title N recommends N+1, N+2 and is similar to N+3."""
    parts = path.strip("/").split("/")
    seed = int(parts[1])
    if len(parts) == 2:
        return {"genres": [{"id": 18}]}
    ids = [seed + 1, seed + 2] if parts[2] == "recommendations" else [seed + 3]
    return {"results": [{"id": i, "title": f"T{i}", "vote_average": 7, "vote_count": 500,
                         "genre_ids": [18]} for i in ids]}


class Base(unittest.TestCase):
    def setUp(self):
        limiter.reset()
        self.client = app.test_client()
        for target in (patch.object(app_module, "TMDB_API_KEY", "tmdb-test"),
                       patch.object(recommender, "_tmdb", side_effect=fake_tmdb)):
            target.start()
            self.addCleanup(target.stop)

    def use(self, supabase):
        for target in (patch("requests.get", supabase.get), patch("requests.post", supabase.post)):
            target.start()
            self.addCleanup(target.stop)
        return supabase

    def ids(self, response):
        self.assertEqual(response.status_code, 200, response.get_json())
        return {r["id"] for r in response.get_json()["results"]}


class RecommendationTests(Base):
    def test_media_id_gives_titles_for_that_item_even_when_signed_in(self):
        supabase = self.use(FakeSupabase([{"media_id": 900, "media_type": "movie", "rating": 5}]))
        url = "/api/recommendations?media_type=movie&media_id={}"
        self.assertEqual(self.ids(self.client.get(url.format(100), headers=TOKEN)), {101, 102, 103})
        self.assertEqual(self.ids(self.client.get(url.format(200), headers=TOKEN)), {201, 202, 203})
        self.assertEqual(supabase.gets, [])  # similar titles never touch user data

    def test_personal_picks_use_the_callers_token_and_skip_watched(self):
        supabase = self.use(FakeSupabase([
            {"media_id": 100, "media_type": "movie", "rating": 5},
            {"media_id": 101, "media_type": "movie", "rating": None},
            {"media_id": 500, "media_type": "tv", "rating": 5},
        ]))
        with patch.dict("os.environ", {"SUPABASE_SERVICE_KEY": "service-secret"}):
            response = self.client.get("/api/recommendations?media_type=movie", headers=TOKEN)

        self.assertEqual(self.ids(response), {102, 103, 104})
        self.assertEqual([h["Authorization"] for _, h, _ in supabase.gets], ["Bearer alice-token"] * 2)

    def test_scoring_ranks_titles_shared_by_several_seeds_first(self):
        self.use(FakeSupabase([{"media_id": 100, "media_type": "movie", "rating": 5},
                               {"media_id": 101, "media_type": "movie", "rating": 5}]))
        response = self.client.get("/api/recommendations?media_type=movie", headers=TOKEN)
        order = [r["id"] for r in response.get_json()["results"]]
        self.assertEqual(set(order[:2]), {102, 103})
        self.assertEqual(order[2], 104)

    def test_invalid_input(self):
        for query in ("media_type=anime&media_id=1", "media_type=movie&media_id=0", "media_type=movie&media_id=x"):
            with self.subTest(query=query):
                self.assertEqual(self.client.get(f"/api/recommendations?{query}").status_code, 400)


class AuthTests(Base):
    def test_supplied_user_id_is_not_trusted(self):
        supabase = self.use(FakeSupabase([{"media_id": 100, "media_type": "movie", "rating": 5}]))
        response = self.client.get(f"/api/recommendations?media_type=movie&user_id={ALICE}")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(supabase.gets, [])

        # A valid token plus somebody else's id still means the token's owner.
        self.client.get(f"/api/recommendations?media_type=movie&user_id={BOB}", headers=TOKEN)
        self.assertEqual(supabase.gets[-1][2]["user_id"], f"eq.{ALICE}")

    def test_bad_token_is_rejected(self):
        self.use(FakeSupabase())
        for header in ("Bearer forged", "Bearer ", "Basic abc"):
            with self.subTest(header=header):
                response = self.client.get("/api/recommendations?media_type=movie",
                                           headers={"Authorization": header})
                self.assertEqual(response.status_code, 401)

    def test_supabase_outage_is_not_reported_as_empty_history(self):
        for down in ("/auth/v1/", "/rest/v1/"):
            with self.subTest(down=down), self.assertLogs(app.logger, level="ERROR"):
                self.use(FakeSupabase(down=(down,)))
                response = self.client.get("/api/recommendations?media_type=movie", headers=TOKEN)
                self.assertEqual(response.status_code, 503)
                self.assertEqual(response.get_json()["error"], app_module.ACCOUNTS_UNAVAILABLE)

    def test_comment_author_comes_from_the_token(self):
        supabase = self.use(FakeSupabase())
        body = {"content": "Great", "media_id": 1, "media_type": "movie", "user_id": BOB, "username": "Bob"}
        with patch.dict("os.environ", {"SUPABASE_SERVICE_KEY": "service-secret"}):
            self.assertEqual(self.client.post("/api/comments", json=body).status_code, 401)
            self.assertEqual(supabase.posts, [])
            self.assertEqual(self.client.post("/api/comments", json=body, headers=TOKEN).status_code, 200)

        _, headers, row = supabase.posts[0]
        self.assertEqual(headers["Authorization"], "Bearer alice-token")
        self.assertEqual((row["user_id"], row["username"]), (ALICE, "Anonymous"))


if __name__ == "__main__":
    unittest.main()
