// The onboarding feed: what comes next depends on what you picked and skipped.
// Items carry _cat: 'movies', 'tv' or 'anime'.

const FEED_WEIGHTS = { watchlist: 2, watching: 2, watched: 1, skip: -1 };
const FEED_VISIBLE = 3;  // cards on screen, which must not change under the finger
const FEED_EXPLORE = 5;  // every 5th card is outside your taste, so it can keep learning

function feedKey(cat, id) { return `${cat === 'movies' ? 'movie' : cat}:${id}`; }
function itemKey(item) { return feedKey(item._cat, item.mal_id || item.id); }
function genresOf(item) {
    const ids = item.genre_ids || (item.genres || []).map((g) => g.mal_id);
    return ids.map((id) => `${item._cat}:${id}`);
}

function createFeed() {
    const seen = new Set();  // never show a title twice
    const taste = {};        // genre -> score
    let queue = [];

    const score = (item) => {
        const genres = genresOf(item);
        if (!genres.length) return 0;
        return genres.reduce((sum, g) => sum + (taste[g] || 0), 0) / Math.sqrt(genres.length);
    };

    return {
        get queue() { return queue; },
        score,
        markSeen(key) { seen.add(key); },
        // `boost` marks titles recommended because of something you picked.
        add(items, boost = 0) {
            for (const item of items) {
                if (seen.has(itemKey(item))) continue;
                seen.add(itemKey(item));
                item._boost = boost;
                queue.push(item);
            }
        },
        learn(item, action) {
            for (const g of genresOf(item)) taste[g] = (taste[g] || 0) + (FEED_WEIGHTS[action] || 0);
        },
        rank() {
            const total = (item) => score(item) + item._boost;
            const rest = queue.slice(FEED_VISIBLE).sort((a, b) => total(b) - total(a));
            const ranked = [];
            while (rest.length) {
                ranked.push((ranked.length + 1) % FEED_EXPLORE === 0 ? rest.pop() : rest.shift());
            }
            queue = queue.slice(0, FEED_VISIBLE).concat(ranked);
        },
        next() { return queue.shift(); },
        clear() {
            // Unshown titles can come back when you return to this tab.
            queue.forEach((item) => seen.delete(itemKey(item)));
            queue = [];
        },
    };
}
