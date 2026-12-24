import unittest

from tests import test_frontend as frontend

# Just enough of a page to run trailers.js and scroll through it.
PAGE = """
const element = () => ({ children: [], style: {}, dataset: {}, listeners: {}, offsetTop: 0,
    classList: { contains: () => false }, append(...c) { this.children.push(...c); },
    addEventListener(t, f) { this.listeners[t] = f; }, setAttribute() {}, scrollTo() {},
    querySelectorAll: () => [], replaceChildren() {}, remove() {} });
const els = {}, saved = {};
let watcher;
global.document = { hidden: false, head: element(), createElement: element, addEventListener() {},
    documentElement: { setAttribute() {}, getAttribute: () => null },
    getElementById: (id) => (els[id] ||= element()) };
global.YT = { PlayerState: { ENDED: 0, PLAYING: 1, PAUSED: 2 }, Player: class {
    mute() {} isMuted() { return true; } playVideo() {} pauseVideo() {} destroy() {}
    getPlayerState() { return -1; } } };
global.window = { YT, location: { origin: '' } };
global.localStorage = { getItem: (k) => saved[k] || null, setItem: (k, v) => { saved[k] = v; } };
global.IntersectionObserver = class { constructor(f) { watcher = f; } observe() {} unobserve() {} };
global.MutationObserver = class { observe() {} };
global.checkAuth = async () => null;
global.POSTER_PLACEHOLDER = '';
global.updateAuthUI = () => {};
let next = 1;
const listed = () => Array.from({ length: 20 }, () => ({ id: next++, genre_ids: [1] }));
global.fetch = async (url) => ({ ok: true, json: async () => {
    if (url.startsWith('/api/movies')) return { movies: listed() };
    if (url.startsWith('/api/tv_shows')) return { shows: listed() };
    let shows = 0;   // most series have no trailer here, as happens with the real ones
    return { results: url.split('ids=')[1].split(',')
        .filter((pair) => !pair.startsWith('tv:') || !global.dropSeries || shows++ % 3 === 2)
        .map((pair) => {
        const [media_type, id] = pair.split(':');
        return { media_type, id: Number(id), title: pair, genres: [], genre_ids: [1], video_key: 'abcdefghijk' };
    }) };
} });
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
"""


@unittest.skipUnless(frontend.NODE, "Node.js is not installed")
class TrailerFeedTests(unittest.TestCase):
    def test_the_feed_keeps_loading_as_you_scroll(self):
        out = frontend.FrontendTests.run_js(
            self, PAGE, frontend.static_js("feed.js"), frontend.static_js("trailer-mix.js"),
            frontend.static_js("trailers.js"), """
            (async () => {
                els.trStartBtn.listeners.click();
                await wait(30);
                const slides = () => els.trFeed.children;
                const show = (i, ratio) => watcher([{ target: slides()[i].children[0].children[0],
                                                      intersectionRatio: ratio }]);
                let at = 0;
                for (; at < 30 && at + 1 < slides().length; at++) {
                    show(at, 1);               // the slide on screen: this asks for more
                    await wait(10);
                    els.trNext.listeners.click();
                    await wait(10);
                    show(at, 0);
                }
                console.log(JSON.stringify([at, slides().length]));
                process.exit(0);
            })();""")
        self.assertEqual(out[0], 30, out)

    def test_titles_without_a_trailer_do_not_leave_a_long_run_of_one_kind(self):
        out = frontend.FrontendTests.run_js(
            self, PAGE, frontend.static_js("feed.js"), frontend.static_js("trailer-mix.js"),
            frontend.static_js("trailers.js"), """
            global.dropSeries = true;
            (async () => {
                els.trStartBtn.listeners.click();
                await wait(30);
                const slides = () => els.trFeed.children;
                const show = (i, ratio) => watcher([{ target: slides()[i].children[0].children[0],
                                                      intersectionRatio: ratio }]);
                for (let at = 0; at < 20 && at + 1 < slides().length; at++) {
                    show(at, 1);
                    await wait(10);
                    els.trNext.listeners.click();
                    await wait(10);
                    show(at, 0);
                }
                const meta = (el) => el.children[1].children[2].children.map((c) => c.textContent);
                console.log(JSON.stringify(slides().map((el) => meta(el).includes('Film') ? 'F' : 'S')));
                process.exit(0);
            })();""")
        self.assertGreater(len(out), 20, out)
        longest = max(len(run) for run in "".join(out).replace("FS", "F S").replace("SF", "S F").split())
        self.assertLessEqual(longest, 2, "".join(out))

    def test_watched_and_watching_move_on_but_want_to_watch_stays(self):
        out = frontend.FrontendTests.run_js(
            self, PAGE, frontend.static_js("feed.js"), frontend.static_js("trailer-mix.js"),
            frontend.static_js("trailers.js"), """
            global.getWatchlist = global.getWatching = global.getWatched = async () => ({ success: true, data: [] });
            global.addToWatchlist = global.markAsWatching = global.markAsWatched = async () => ({ success: true });
            global.removeFromWatchlist = global.removeFromWatching = global.removeFromWatched = async () => ({});
            (async () => {
                els.trStartBtn.listeners.click();
                await wait(30);
                let moves = 0;
                els.trFeed.scrollTo = () => { moves++; };
                const buttons = els.trFeed.children[0].children[0].children[1].children;
                const moved = [];
                for (const button of [buttons[0], buttons[2]]) {   // Want to watch, then Watched
                    button.listeners.click();
                    await wait(20);
                    moved.push(moves);
                }
                console.log(JSON.stringify(moved));
                process.exit(0);
            })();""")
        self.assertEqual(out, [0, 1])


if __name__ == "__main__":
    unittest.main()
