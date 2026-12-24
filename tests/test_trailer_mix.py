import unittest

from tests import test_frontend as frontend

SETUP = """
    const film = (id, g = 1) => ({ id, _cat: 'movies', genre_ids: [g] });
    const show = (id, g = 2) => ({ id, _cat: 'tv', genre_ids: [g] });
    const many = (make, from, count, g) => Array.from({ length: count }, (_, i) => make(from + i, g));
    const take = (mix, n) => Array.from({ length: n }, () => mix.next()).filter(Boolean);
    let n = 0;
    const random = () => ((n = (n + 37) % 101) / 101);
"""


@unittest.skipUnless(frontend.NODE, "Node.js is not installed")
class TrailerMixTests(unittest.TestCase):
    def run_mix(self, script):
        return frontend.FrontendTests.run_js(
            self, frontend.static_js("feed.js"), frontend.static_js("trailer-mix.js"), SETUP, script)

    def test_every_fifth_pick_explores_while_recommendations_remain(self):
        out = self.run_mix("""
            const mix = createMix({ random });
            mix.add(many(film, 1, 40, 1), 'foryou', 2);
            mix.add(many(film, 100, 10, 9), 'explore');
            const picks = [];
            for (let i = 0; i < 20; i++) {
                const item = mix.next();
                mix.learn(item, item._source === 'foryou' ? 1 : 0);   // taste moves between picks
                picks.push(item._source);
            }
            console.log(JSON.stringify(picks.map((s, i) => s === 'explore' ? i + 1 : 0).filter(Boolean)));""")
        self.assertEqual(out, [5, 10, 15, 20])

    def test_what_you_like_comes_first_and_a_change_shows_at_once(self):
        out = self.run_mix("""
            const mix = createMix({ random });
            mix.add([...many(film, 1, 5, 7), ...many(film, 10, 5, 8)], 'explore');
            mix.learn(film(0, 8), 3);
            const first = mix.next().genre_ids[0];
            mix.learn(film(0, 8), -12);
            mix.learn(film(0, 7), 3);
            console.log(JSON.stringify([first, mix.next().genre_ids[0], mix.taste]));""")
        self.assertEqual(out, [8, 7, {"movies:8": -6, "movies:7": 3}])

    def test_no_title_twice_and_nothing_seen(self):
        out = self.run_mix("""
            const seen = new Set(['movie:2']);
            const mix = createMix({ random, isSeen: (key) => seen.has(key) });
            mix.add([film(1), film(1), film(2), film(3)], 'explore');
            const first = take(mix, 1).map(itemKey);
            mix.add([film(1), film(3)], 'foryou', 2);
            seen.add('movie:3');
            console.log(JSON.stringify([first.length, take(mix, 5).length, mix.size()]));""")
        self.assertEqual(out[0], 1)
        self.assertLessEqual(out[1], 1)
        self.assertEqual(out[2], 0)

    def test_films_and_series_stay_mixed(self):
        out = self.run_mix("""
            const mix = createMix({ random });
            mix.add(many(film, 1, 20, 1), 'foryou', 5);
            mix.add(many(show, 1, 20, 2), 'explore');
            console.log(JSON.stringify(take(mix, 18).map((i) => i._cat)));""")
        for i in range(len(out) - 2):
            self.assertGreater(len(set(out[i:i + 3])), 1, out)

    def test_one_account_never_learns_from_another(self):
        out = self.run_mix("""
            const a = createMix({ taste: {} }), b = createMix({ taste: {} });
            a.learn(film(1, 5), 3);
            console.log(JSON.stringify(b.taste));""")
        self.assertEqual(out, {})

    def test_watch_time(self):
        out = self.run_mix("""
            console.log(JSON.stringify([
                watchWeight({ seconds: 1 }), watchWeight({ seconds: 8 }), watchWeight({ seconds: 20 }),
                watchWeight({ seconds: 20, unmuted: true }), watchWeight({ seconds: 60 }),
                watchWeight({ seconds: 8, ended: true })]));""")
        self.assertEqual(out, [-0.5, 0, 0.5, 1, 1, 1])


if __name__ == "__main__":
    unittest.main()
