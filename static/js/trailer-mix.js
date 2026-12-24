// What the trailers page plays next. Taste is a score per genre, learned from what you save,
// skip and actually watch. Most picks follow it; every EXPLORE_EVERY-th one steps outside.
// Uses feed.js for the item keys.

const MIX_WEIGHTS = { watchlist: 3, watching: 3, watched: 1.5, skip: -2 };
const EXPLORE_EVERY = 5;
const TASTE_LIMIT = 6;   // so one genre cannot take over, and a change of mind still counts

// How much watching a trailer says. Leaving at once counts a little against, staying counts for.
function watchWeight({ seconds, ended, unmuted }) {
    if (ended || seconds >= 45) return 1;
    if (seconds >= 15) return unmuted ? 1 : 0.5;
    if (seconds < 3) return -0.5;
    return 0;
}

// `source` is 'foryou' (recommended because of your lists or likes) or 'explore' (popular,
// trending and top rated). Nothing is played in list order: each pick is chosen when asked for.
function createMix({ taste = {}, isSeen = () => false, random = Math.random } = {}) {
    const known = new Set();   // never offer a title twice
    let pool = [];
    let recent = [];           // the last two picks
    let sinceOutside = 0;      // picks since one from outside your taste

    const score = (item) => {
        const genres = genresOf(item);
        if (!genres.length) return 0;
        return genres.reduce((sum, g) => sum + (taste[g] || 0), 0) / Math.sqrt(genres.length);
    };

    // Best first: taste, a head start for recommendations, a little chance, less of the same.
    const rank = (item) => {
        const sameGenre = recent.length && genresOf(item)[0] === genresOf(recent.at(-1))[0];
        return score(item) + item._boost + random() * 1.5 - (sameGenre ? 1 : 0);
    };

    const best = (items) => items.map((item) => [rank(item), item])
        .sort((a, b) => b[0] - a[0])[0][1];

    return {
        taste,
        score,
        size(source, kind) {
            return pool.filter((i) => (!source || i._source === source) && (!kind || i._cat === kind)).length;
        },
        add(items, source, boost = 0) {
            for (const item of items) {
                const key = itemKey(item);
                if (known.has(key) || isSeen(key)) continue;
                known.add(key);
                pool.push({ ...item, _source: source, _boost: boost });
            }
        },
        learn(item, weight) {
            for (const g of genresOf(item)) {
                taste[g] = Math.max(-TASTE_LIMIT, Math.min(TASTE_LIMIT, (taste[g] || 0) + weight));
            }
        },
        // Some picks turn out to have no trailer, so count again from what was really shown.
        settle(shown) {
            recent = shown.slice(-2);
            sinceOutside = shown.length - 1 - shown.map((i) => Boolean(i._outside)).lastIndexOf(true);
        },
        // `kind` ('movies' or 'tv') asks for that one, while there is any.
        next(kind) {
            pool = pool.filter((i) => !isSeen(itemKey(i)));
            if (!pool.length) return undefined;
            const wanted = pool.filter((i) => i._cat === kind);
            let choices = wanted.length ? wanted : pool;
            // No more than two films, or two series, in a row while there is a choice.
            if (!wanted.length && recent.length === 2 && recent[0]._cat === recent[1]._cat) {
                const other = pool.filter((i) => i._cat !== recent[0]._cat);
                if (other.length) choices = other;
            }
            let item;
            const outside = choices.filter((i) => i._source === 'explore');
            const stepOut = sinceOutside >= EXPLORE_EVERY - 1 && outside.length > 0;
            if (stepOut) {
                // Any of them, not the best match, but not what has clearly been turned down.
                const open = outside.filter((i) => score(i) > -1);
                const from = open.length ? open : outside;
                item = from[Math.floor(random() * from.length)];
            } else {
                item = best(choices);
            }
            pool.splice(pool.indexOf(item), 1);
            item._outside = stepOut;
            sinceOutside = stepOut ? 0 : sinceOutside + 1;
            recent = [...recent, item].slice(-2);
            return item;
        },
    };
}
