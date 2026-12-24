import json
import unittest

from tests import test_frontend as frontend


@unittest.skipUnless(frontend.NODE, "Node.js is not installed")
class MoreLikeThisTests(unittest.TestCase):
    def ask(self, watched):
        return frontend.FrontendTests.run_js(self, frontend.static_js("util.js"), f"""
            const asked = [];
            global.fetch = async (url) => {{
                const page = Number(url.split('page=')[1]);
                asked.push(page);
                const results = Array.from({{ length: 20 }}, (_, i) => ({{ id: (page - 1) * 20 + i + 1 }}));
                return {{ ok: true, json: async () => ({{ results }}) }};
            }};
            const getWatched = async () => ({watched});
            moreLikeThis('movie', 7).then((r) => console.log(JSON.stringify([r.map((i) => i.id), asked])));""")

    def test_watched_titles_are_left_out_and_the_row_is_refilled(self):
        rows = [{"media_id": n, "media_type": "movie"} for n in range(1, 16)]
        rows.append({"media_id": 16, "media_type": "tv"})   # a series does not hide a film
        ids, asked = self.ask(json.dumps({"success": True, "data": rows}))
        self.assertEqual(ids, list(range(16, 28)))
        self.assertEqual(asked, [1, 2])

    def test_signed_out_sees_everything(self):
        ids, asked = self.ask('{"success": false}')
        self.assertEqual((ids, asked), (list(range(1, 13)), [1]))


if __name__ == "__main__":
    unittest.main()
