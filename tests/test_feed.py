import unittest

from tests import test_frontend as frontend


@unittest.skipUnless(frontend.NODE, "Node.js is not installed")
class FeedTests(unittest.TestCase):
    def run_feed(self, script):
        return frontend.FrontendTests.run_js(self, frontend.static_js("feed.js"), script)

    def test_a_title_is_never_shown_twice(self):
        out = self.run_feed("""
            const feed = createFeed(), film = (id) => ({ id, _cat: 'movies', genre_ids: [1] });
            feed.markSeen(feedKey('movie', 1));          // already saved
            feed.add([film(1), film(2), film(2)]);
            feed.next();
            feed.add([film(2)], 2);                      // recommended again after being rated
            feed.add([{ id: 2, _cat: 'tv' }]);           // a series with the same number is different
            console.log(JSON.stringify(feed.queue.map(itemKey)));""")
        self.assertEqual(out, ["tv:2"])

    def test_picks_and_skips_change_what_comes_next(self):
        out = self.run_feed("""
            const feed = createFeed(), film = (id, g) => ({ id, _cat: 'movies', genre_ids: [g] });
            feed.add([film(1, 9), film(2, 9), film(3, 9), film(4, 7), film(5, 8)]);
            feed.learn(film(0, 8), 'watchlist');
            feed.learn(film(0, 7), 'skip');
            feed.rank();
            console.log(JSON.stringify(feed.queue.map((f) => f.id)));""")
        self.assertEqual(out, [1, 2, 3, 5, 4])


if __name__ == "__main__":
    unittest.main()
