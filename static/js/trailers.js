// The trailers page: one YouTube player at a time, scroll to the next.
// Video keys are only held in memory. Uses feed.js to rank and auth.js for the lists.

(() => {
    const SEEN_KEY = 'wn_trailers_seen';
    const AHEAD = 3;          // slides kept ready below the one on screen
    const BATCH = 6;
    const MAX_ERRORS = 4;     // players failing in a row before giving up

    const $ = (id) => document.getElementById(id);
    const feedEl = $('trFeed');
    const feeds = { movies: createFeed(), tv: createFeed() };
    const slides = [];        // { item, el, stage, note, ratio, saved }
    // Keyed per account (or 'anon'), so a shared browser never carries one person's
    // history into another's session, and signing in or switching accounts swaps it in.
    let seen = new Set();

    let started = false;
    let session = null;
    let pos = 0;              // index of the slide on screen
    let turn = 'movies';      // films and series take turns
    let popularPage = 1;
    let pending = [];         // candidates whose lookup failed, to try again
    let filling = null;

    let player = null;
    let playing = null;       // the slide that owns the player
    let generation = 0;
    let paused = false;       // paused by this page, so this page may resume it
    let resuming = false;
    let ready = false;        // the player has loaded and been muted for its first play
    let retried = false;      // a blocked resume is retried muted only once
    let timer = null;
    let fatal = '';           // why nothing will play; loading more must not erase it
    let errors = 0;

    function seenKey() { return `${SEEN_KEY}:${session?.user?.id || 'anon'}`; }

    function readSeen(key) {
        try { return JSON.parse(localStorage.getItem(key)) || []; } catch { return []; }
    }

    // Reloads the seen set for whichever account is current, and tells the feeds about it.
    function loadSeenForSession() {
        seen = new Set(readSeen(seenKey()));
        for (const key of seen) {
            feeds.movies.markSeen(key);
            feeds.tv.markSeen(key);
        }
    }

    function remember(item) {
        seen.add(itemKey(item));
        try { localStorage.setItem(seenKey(), JSON.stringify([...seen].slice(-3000))); } catch { /* full or blocked */ }
    }

    function status(text) { $('trStatus').textContent = fatal || text; }

    // The sign-in popup would be centred over the player, so say it in the status line here.
    window.showSuccessPopup = (message) => status(message);

    const modalOpen = () => $('authModal').classList.contains('open');

    // ── Candidates ────────────────────────────────────────────────────────────
    function addItems(items, type, boost) {
        const cat = type === 'movie' ? 'movies' : 'tv';
        const fresh = (items || []).filter((i) => !seen.has(feedKey(cat, i.id)));
        feeds[cat].add(fresh.map((i) => ({ ...i, _cat: cat })), boost);
        feeds[cat].rank();
    }

    async function getJson(url, options) {
        const response = await fetch(url, options);
        const data = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(data.error || 'Request failed');
        return data;
    }

    // Signed-in picks: nothing already on a list, ranked from what is on them.
    async function loadPicks() {
        const [want, watching, watched] = await Promise.all([getWatchlist(), getWatching(), getWatched()]);
        const rows = [
            ...(watched.data || []).slice().sort((a, b) => (b.rating || 0) - (a.rating || 0)),
            ...(watching.data || []),
            ...(want.data || []),
        ].filter((r) => r.media_type === 'movie' || r.media_type === 'tv');
        for (const r of rows) {
            const cat = r.media_type === 'movie' ? 'movies' : 'tv';
            feeds[cat].markSeen(feedKey(cat, r.media_id));
            seen.add(feedKey(cat, r.media_id));
        }
        // One seed from each list first, so recent saves count as well as old ratings.
        const seeds = [...new Set([watching.data?.[0], want.data?.at(-1), ...rows])]
            .filter((r) => r && (r.media_type === 'movie' || r.media_type === 'tv'))
            .slice(0, 4);
        const auth = { headers: { Authorization: `Bearer ${session.access_token}` } };
        const requests = [
            ...['movie', 'tv'].map((type) => [type, 2, getJson(`/api/recommendations?media_type=${type}`, auth)]),
            ...seeds.map((r) => [r.media_type, 1,
                getJson(`/api/recommendations?media_type=${r.media_type}&media_id=${r.media_id}`)]),
        ];
        const answers = await Promise.allSettled(requests.map((r) => r[2]));
        answers.forEach((answer, i) => {
            if (answer.status === 'fulfilled') addItems(answer.value.results, requests[i][0], requests[i][1]);
        });
    }

    async function loadPopular() {
        const page = popularPage;
        const answers = await Promise.allSettled([
            getJson(`/api/movies?category=popular&page=${page}`),
            getJson(`/api/tv_shows?category=popular&page=${page}`),
        ]);
        if (answers.every((a) => a.status === 'rejected')) throw new Error('unavailable');
        popularPage++;
        const [movies, shows] = answers.map((a) => a.value || {});
        addItems(movies.movies, 'movie', 0);
        addItems(shows.shows, 'tv', 0);
    }

    function pickNext() {
        const other = turn === 'movies' ? 'tv' : 'movies';
        const cat = feeds[turn].queue.length ? turn : other;
        let item = feeds[cat].next();
        while (item && seen.has(itemKey(item))) item = feeds[cat].next();
        if (!item && feeds[cat === 'movies' ? 'tv' : 'movies'].queue.length) {
            turn = cat === 'movies' ? 'tv' : 'movies';
            return pickNext();
        }
        if (item) turn = cat === 'movies' ? 'tv' : 'movies';
        return item;
    }

    // ── Slides ────────────────────────────────────────────────────────────────
    function node(tag, className, text) {
        const el = document.createElement(tag);
        if (className) el.className = className;
        if (text) el.textContent = text;
        return el;
    }

    function addSlide(data) {
        const cat = data.media_type === 'movie' ? 'movies' : 'tv';
        const item = { ...data, _cat: cat };
        const el = node('article', 'tr-slide');
        const main = node('div', 'tr-main');
        const stage = node('div', 'tr-stage');
        const actions = node('div', 'tr-actions');
        const note = node('p', 'tr-note');
        note.setAttribute('role', 'status');
        const slide = { item, el, stage, note, ratio: 0, saved: null };

        for (const [action, label] of [['watchlist', 'Want to watch'], ['watching', 'Watching'],
            ['watched', 'Watched'], ['skip', 'Not for me']]) {
            const button = node('button', 'pill-btn', label);
            button.type = 'button';
            button.dataset.action = action;
            button.setAttribute('aria-pressed', 'false');
            button.addEventListener('click', () => act(slide, action));
            actions.append(button);
        }
        main.append(stage, actions, note);

        const info = node('aside', 'tr-info');
        const poster = node('img');
        poster.src = item.poster_path ? `https://image.tmdb.org/t/p/w342${item.poster_path}` : POSTER_PLACEHOLDER;
        poster.alt = `${item.title} poster`;
        poster.loading = 'lazy';
        const meta = node('p', 'meta');
        for (const text of [item.year, cat === 'movies' ? 'Film' : 'Series',
            item.rating ? `Rated ${Number(item.rating).toFixed(1)}` : '']) {
            if (text) meta.append(node('span', '', text));
        }
        const link = node('a', '', 'More details');
        link.href = `/${item.media_type}/${Number(item.id)}`;
        info.append(poster, node('h2', '', item.title), meta,
            node('p', '', item.genres.join(', ')), node('p', '', item.overview), link);

        el.append(main, info);
        feedEl.append(el);
        slides.push(slide);
        observer.observe(stage);
    }

    // Keep a few slides ready below the current one.
    function fill() {
        filling ??= (async () => {
            try {
                for (let tries = 0; tries < 8 && slides.length - pos - 1 < AHEAD; tries++) {
                    const batch = pending.splice(0);
                    while (batch.length < BATCH) {
                        const item = pickNext();
                        if (item) batch.push(item);
                        else if (popularPage > 100) break;
                        else {
                            try { await loadPopular(); } catch (e) {
                                if (!batch.length) throw e;
                                break;
                            }
                        }
                    }
                    if (!batch.length) break;
                    try {
                        const ids = batch.map((i) => `${i._cat === 'movies' ? 'movie' : 'tv'}:${i.id}`);
                        const data = await getJson(`/api/trailers?ids=${ids.join(',')}`);
                        data.results.forEach(addSlide);
                    } catch (e) {
                        pending = batch;
                        throw e;
                    }
                }
                status(slides.length ? '' : 'No trailers found. Try again with Next.');
            } catch {
                status('Could not load more trailers. Press Next to try again.');
            } finally {
                filling = null;
            }
        })();
        return filling;
    }

    async function go(index) {
        if (index >= slides.length) await fill();
        if (!slides.length) return;
        pos = Math.max(0, Math.min(index, slides.length - 1));
        feedEl.scrollTo({ top: slides[pos].el.offsetTop, behavior: 'smooth' });
        fill();
    }

    // ── The one player ────────────────────────────────────────────────────────
    const visible = (slide) => slide.ratio > 0.5 && !document.hidden;

    function destroyPlayer() {
        clearTimeout(timer);
        generation++;
        try { player?.destroy(); } catch { /* not ready yet */ }
        playing?.stage.replaceChildren();
        player = playing = null;
        ready = retried = resuming = false;
    }

    function pause() {
        // A trailer the viewer paused, or one that ended, stays stopped on return.
        const state = player?.getPlayerState?.();
        if (resuming || (state !== YT.PlayerState.PAUSED && state !== YT.PlayerState.ENDED)) paused = true;
        player?.pauseVideo?.();
    }

    // The player keeps the viewer's mute choice across a pause, so do not mute it again.
    function resume() {
        if (!ready) return;   // onReady starts it
        paused = false;
        resuming = true;   // until PLAYING, a PAUSED state is ours, not the viewer's
        player.playVideo();
    }

    function choose() {
        clearTimeout(timer);
        if (playing && !visible(playing)) pause();
        if (!started || modalOpen() || document.hidden || errors >= MAX_ERRORS) return;
        let best = null;
        for (const slide of slides) {
            if (slide.ratio > 0.5 && (!best || slide.ratio > best.ratio)) best = slide;
        }
        if (!best) return;
        pos = slides.indexOf(best);
        fill();
        if (best === playing) {
            if (paused) resume();
            return;
        }
        // Wait for the scroll to settle before building a player.
        timer = setTimeout(() => activate(best), 250);
    }

    function activate(slide) {
        if (!window.YT?.Player || modalOpen() || !visible(slide)) return;
        destroyPlayer();
        const current = generation;
        playing = slide;
        paused = true;
        remember(slide.item);
        const mount = node('div');
        slide.stage.append(mount);
        player = new YT.Player(mount, {
            host: 'https://www.youtube-nocookie.com',
            videoId: slide.item.video_key,
            width: '100%',
            height: '100%',
            playerVars: { playsinline: 1, rel: 0, origin: window.location.origin },
            events: {
                onReady: () => {
                    if (current !== generation) return;
                    ready = true;
                    player.mute();   // every new trailer starts muted, even one that loads out of view
                    if (visible(slide)) resume();
                },
                // The browser refused to play with sound: play muted instead.
                onAutoplayBlocked: () => {
                    if (current !== generation || !ready || retried || !visible(slide)) return;
                    retried = true;
                    player.mute();
                    resume();
                },
                onStateChange: (event) => {
                    if (current !== generation || event.data !== YT.PlayerState.PLAYING) return;
                    resuming = false;
                    errors = 0;
                    retried = false;
                },
                onError: () => { if (current === generation) drop(slide); },
            },
        });
    }

    // A trailer that will not play is taken out of the feed.
    function drop(slide) {
        destroyPlayer();
        if (++errors >= MAX_ERRORS) {
            fatal = 'Trailers are not playing right now. Please try again later.';
            status('');
            return;
        }
        observer.unobserve(slide.stage);
        slide.el.remove();
        slides.splice(slides.indexOf(slide), 1);
        fill().then(() => go(pos)).then(choose);
    }

    const observer = new IntersectionObserver((entries) => {
        for (const entry of entries) {
            const slide = slides.find((s) => s.stage === entry.target);
            if (slide) slide.ratio = entry.intersectionRatio;
        }
        choose();
    }, { threshold: [0, 0.25, 0.5, 0.51, 0.75, 1] });

    // ── Buttons ───────────────────────────────────────────────────────────────
    let afterSignIn = null;

    async function act(slide, action) {
        const { item } = slide;
        if (action === 'skip') {
            remember(item);
            feeds[item._cat].learn(item, 'skip');
            feeds[item._cat].rank();
            go(slides.indexOf(slide) + 1);
            return;
        }
        if (slide.saved === action) return;
        const buttons = [...slide.el.querySelectorAll('.tr-actions button')];
        buttons.forEach((b) => { b.disabled = true; });
        slide.note.textContent = 'Saving…';
        const type = item.media_type;
        const save = {
            watchlist: () => addToWatchlist(item.id, type, item.title, item.poster_path),
            watching: () => markAsWatching(item.id, type, item.title, item.poster_path),
            watched: () => markAsWatched(item.id, type, item.title, null, item.poster_path),
        };
        const unsave = { watchlist: removeFromWatchlist, watching: removeFromWatching, watched: removeFromWatched };
        const lists = { watchlist: getWatchlist, watching: getWatching, watched: getWatched };
        const have = await lists[action]();
        const listed = have.success && have.data.some(
            (r) => Number(r.media_id) === Number(item.id) && r.media_type === type);
        const result = !have.success ? have
            : listed ? { success: false, error: 'duplicate' } : await save[action]();
        buttons.forEach((b) => { b.disabled = false; });

        if (result.success) {
            if (slide.saved) await unsave[slide.saved](item.id);  // moved from one list to another
            slide.saved = action;
            remember(item);
            feeds[item._cat].learn(item, action);
            feeds[item._cat].rank();
            buttons.forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.action === action)));
            slide.note.textContent = 'Saved to your list.';
        } else if (result.error === 'Not authenticated' && !accountsDown) {
            slide.note.textContent = 'Sign in to save this title.';
            afterSignIn = () => act(slide, action);
            openAuthModal();
        } else {
            slide.note.textContent = /duplicate/i.test(result.error) ? 'Already on your list.' : result.error;
        }
    }

    // ── Sign-in modal: it covers the page, so the player goes while it is open ─
    let wasOpen = false;
    new MutationObserver(async () => {
        const open = modalOpen();
        if (open === wasOpen) return;
        wasOpen = open;
        if (open) { destroyPlayer(); return; }

        const signedInBefore = !!session;
        const previousKey = seenKey();
        session = await checkAuth();
        const switchedAccount = seenKey() !== previousKey;
        if (switchedAccount) loadSeenForSession();
        const retry = afterSignIn;
        afterSignIn = null;
        if (session && started && (!signedInBefore || switchedAccount)) {
            await retry?.();
            loadPicks().catch(() => {});
        }
        choose();
    }).observe($('authModal'), { attributes: true, attributeFilter: ['class'] });

    // ── Start ─────────────────────────────────────────────────────────────────
    function loadYouTube() {
        window.onYouTubeIframeAPIReady = choose;
        const script = document.createElement('script');
        script.src = 'https://www.youtube.com/iframe_api';
        script.onerror = () => {
            fatal = 'YouTube could not be loaded. Check your connection or blocker, then reload.';
            status('');
        };
        document.head.append(script);
    }

    async function start() {
        $('trStart').hidden = true;
        $('trToolbar').hidden = false;
        feedEl.hidden = false;
        status('Loading…');
        session = await checkAuth();
        loadSeenForSession();
        if (session) await loadPicks().catch(() => {});
        started = true;
        loadYouTube();
        await fill();
        choose();
    }

    $('trStartBtn').addEventListener('click', start, { once: true });
    $('trPrev').addEventListener('click', () => go(pos - 1));
    $('trNext').addEventListener('click', () => go(pos + 1));
    document.addEventListener('visibilitychange', choose);
    document.addEventListener('keydown', (event) => {
        if (!started || modalOpen() || event.altKey || event.ctrlKey || event.metaKey) return;
        if (event.target.closest?.('input, textarea, select')) return;
        if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return;
        event.preventDefault();
        go(pos + (event.key === 'ArrowDown' ? 1 : -1));
    });

    // ── Theme and account button ──────────────────────────────────────────────
    function applyTheme(mode) {
        document.documentElement.setAttribute('data-theme', mode);
        $('themeLabel').textContent = mode === 'dark' ? 'Dark' : 'Light';
    }
    applyTheme(localStorage.getItem('wn_theme') || 'dark');
    $('themeToggle').addEventListener('click', () => {
        const next = document.documentElement.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
        localStorage.setItem('wn_theme', next);
        applyTheme(next);
    });
    updateAuthUI();
})();
