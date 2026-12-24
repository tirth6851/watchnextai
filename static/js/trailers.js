// The trailers page: one YouTube player at a time, scroll to the next.
// Video keys are only held in memory. trailer-mix.js picks what is next; auth.js has the lists.

(() => {
    const SEEN_KEY = 'wn_trailers_seen';
    const TASTE_KEY = 'wn_trailers_taste';
    const AGREED_KEY = 'wn_trailers_started';   // Start was pressed on this browser before
    const AHEAD = 3;          // slides kept ready below the one on screen
    const BATCH = 4;          // small, so a like shows up soon
    const EXPLORE_POOL = 15;  // unpicked explore titles to keep to choose from
    const EXPLORE_LISTS = ['trending', 'popular', 'top_rated'];
    const REFILL_GAP = 45000; // the recommendations endpoint allows 60 requests an hour
    const MAX_ERRORS = 4;     // players failing in a row before giving up

    const $ = (id) => document.getElementById(id);
    const feedEl = $('trFeed');
    const slides = [];        // { item, el, stage, note, ratio, saved }
    // Keyed per account (or 'anon'), so a shared browser never carries one person's
    // history into another's session, and signing in or switching accounts swaps it in.
    let seen = new Set();

    let started = false;
    let session = null;
    let pos = 0;              // index of the slide on screen
    let mix = null;           // picks what is next, for the current account
    let likes = [];           // liked titles still to fetch similar ones for
    let lastRefill = 0;
    let refills = 0;
    let exploreStep = Math.floor(Math.random() * 9);   // start somewhere different each visit
    let failures = 0;         // loads failed in a row
    let held = [];            // looked up, waiting so films or series do not run on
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
    let playedMs = 0;         // how long the current trailer has actually played
    let playingSince = 0;
    let ended = false;

    function seenKey() { return `${SEEN_KEY}:${session?.user?.id || 'anon'}`; }

    function tasteKey() { return `${TASTE_KEY}:${session?.user?.id || 'anon'}`; }

    function stored(key, fallback) {
        try { return JSON.parse(localStorage.getItem(key)) || fallback; } catch { return fallback; }
    }

    function saveTaste() {
        try { localStorage.setItem(tasteKey(), JSON.stringify(mix.taste)); } catch { /* full or blocked */ }
    }

    // Loads whichever account is current: what it has seen and what it likes. Nothing is
    // carried over from the account before.
    function loadSession() {
        seen = new Set(stored(seenKey(), []));
        mix = createMix({ taste: stored(tasteKey(), {}), isSeen: (key) => seen.has(key) });
        pending = [];
        held = [];
        likes = [];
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
    function addItems(target, items, type, source, boost = 0) {
        const cat = type === 'movie' ? 'movies' : 'tv';
        target.add((items || []).map((i) => ({ ...i, _cat: cat })), source, boost);
    }

    async function getJson(url, options) {
        const response = await fetch(url, options);
        const data = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(data.error || 'Request failed');
        return data;
    }

    const similarUrl = (type, id) => `/api/recommendations?media_type=${type}&media_id=${id}`;

    // Signed-in picks: nothing already on a list. Returns as soon as the first titles similar
    // to yours are in; the full personal picks are slower and are added when they arrive.
    async function loadPicks() {
        const target = mix;
        const [want, watching, watched] = await Promise.all([getWatchlist(), getWatching(), getWatched()]);
        if (target !== mix) return;
        const rows = [
            ...(watched.data || []).slice().sort((a, b) => (b.rating || 0) - (a.rating || 0)),
            ...(watching.data || []),
            ...(want.data || []),
        ].filter((r) => r.media_type === 'movie' || r.media_type === 'tv');
        for (const r of rows) seen.add(feedKey(r.media_type === 'movie' ? 'movies' : 'tv', r.media_id));
        const liked = rows.filter((r) => !r.rating || r.rating > 2);
        // One seed from each list first, so recent saves count as well as old ratings.
        const seeds = [...new Set([watching.data?.[0], want.data?.at(-1), ...liked])]
            .filter((r) => r && (r.media_type === 'movie' || r.media_type === 'tv'))
            .slice(0, 4);
        const add = (type, boost) => (data) => addItems(target, data.results, type, 'foryou', boost);
        const auth = { headers: { Authorization: `Bearer ${session.access_token}` } };
        for (const type of ['movie', 'tv']) {
            getJson(`/api/recommendations?media_type=${type}`, auth).then(add(type, 2), () => {});
        }
        seedTaste(target, liked.slice(0, 8));
        if (seeds.length) {
            await Promise.any(seeds.map((r) =>
                getJson(similarUrl(r.media_type, r.media_id)).then(add(r.media_type, 1)))).catch(() => {});
        }
    }

    // The first visit on a browser knows nothing yet, so start from the genres on your lists.
    async function seedTaste(target, rows) {
        if (!rows.length || Object.keys(target.taste).length) return;
        const ids = rows.map((r) => `${r.media_type}:${r.media_id}`);
        try {
            const data = await getJson(`/api/trailers?ids=${ids.join(',')}`);
            for (const t of data.results) {
                target.learn({ ...t, _cat: t.media_type === 'movie' ? 'movies' : 'tv' }, 1);
            }
            if (target === mix) saveTaste();
        } catch { /* the picks still work without it */ }
    }

    // Trending, popular and top rated, a page at a time: what to explore beyond your picks.
    async function loadExplore() {
        const step = exploreStep % 300;   // three lists of 100 pages, then round again
        const list = EXPLORE_LISTS[step % 3];
        const page = Math.floor(step / 3) + 1;
        const target = mix;
        const answers = await Promise.allSettled([
            getJson(`/api/movies?category=${list}&page=${page}`),
            getJson(`/api/tv_shows?category=${list}&page=${page}`),
        ]);
        if (answers.every((a) => a.status === 'rejected')) throw new Error('unavailable');
        exploreStep++;
        const [movies, shows] = answers.map((a) => a.value || {});
        addItems(target, movies.movies, 'movie', 'explore');
        addItems(target, shows.shows, 'tv', 'explore');
    }

    // Something was liked: fetch titles like it, so the feed keeps moving towards your taste.
    function like(item) {
        likes.push(item);
        refill();
    }

    async function refill() {
        if (!likes.length || refills >= 30 || Date.now() - lastRefill < REFILL_GAP) return;
        const item = likes.pop();
        const target = mix;
        lastRefill = Date.now();
        refills++;
        try {
            const data = await getJson(similarUrl(item.media_type, item.id));
            addItems(target, data.results, item.media_type, 'foryou', 1.5);
        } catch { /* the next like tries again */ }
    }

    // What the trailer on screen says, once, when you move on from it.
    function judge(slide) {
        const ms = playedMs + (playingSince ? Date.now() - playingSince : 0);
        if (slide.judged || !ms) return;   // one that never played says nothing
        slide.judged = true;
        let unmuted = false;
        try { unmuted = !player.isMuted(); } catch { /* not ready */ }
        const weight = watchWeight({ seconds: ms / 1000, ended, unmuted });
        if (!weight) return;
        mix.learn(slide.item, weight);
        saveTaste();
        if (weight >= 1) like(slide.item);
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
        // Something to look at while the player loads.
        stage.style.backgroundImage = `url("https://i.ytimg.com/vi/${encodeURIComponent(data.video_key)}/hqdefault.jpg")`;
        const actions = node('div', 'tr-actions');
        const note = node('p', 'tr-note');
        note.setAttribute('role', 'status');
        const slide = { item, el, stage, note, ratio: 0, saved: null };

        for (const [action, label] of [['watchlist', 'Want to watch'], ['watching', 'Watching'],
            ['watched', 'Watched'], ['skip', 'Not for me']]) {
            // Not for me stays in the browser; the others save to an account.
            const button = node('button', action === 'skip' ? 'pill-btn' : 'pill-btn needs-account', label);
            button.type = 'button';
            button.dataset.action = action;
            button.setAttribute('aria-pressed', 'false');
            button.addEventListener('click', () => act(slide, action));
            actions.append(button);
        }
        const signIn = node('button', 'pill-btn pill-btn--primary guest-only', 'Sign in to save');
        signIn.type = 'button';
        signIn.addEventListener('click', () => openAuthModal());
        actions.append(signIn);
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

    // Adds what was looked up, never a third film or series running. One that would be is held
    // until the other kind turns up, unless that is taking too long.
    function show(titles) {
        const waiting = held.concat(titles);
        const fits = (t) => slides.length < 2
            || slides.slice(-2).some((s) => s.item.media_type !== t.media_type);
        let added = 0;
        while (waiting.length) {
            let i = waiting.findIndex(fits);
            if (i < 0) {
                if (added || waiting.length <= BATCH) break;
                i = 0;
            }
            addSlide(waiting.splice(i, 1)[0]);
            added++;
        }
        held = waiting;
        mix.settle(slides.map((s) => s.item));
    }

    // Keep a few slides ready below the current one. The feed has no end.
    function fill() {
        filling ??= (async () => {
            try {
                for (let tries = 0; tries < 8 && slides.length - pos - 1 < AHEAD; tries++) {
                    const batch = pending.splice(0);
                    // Titles of one kind are waiting: look for the other to put between them.
                    const kind = held.length ? (held[0].media_type === 'movie' ? 'tv' : 'movies') : undefined;
                    for (let loads = 0; loads < 6
                        && (mix.size('explore') < EXPLORE_POOL || (kind && !mix.size(null, kind))); loads++) {
                        try { await loadExplore(); } catch (e) {
                            if (!batch.length && !mix.size()) throw e;
                            break;
                        }
                    }
                    while (batch.length < BATCH) {
                        const item = mix.next(kind);
                        if (!item) break;
                        batch.push(item);
                    }
                    if (!batch.length) {
                        if (held.length) { held.splice(0).forEach(addSlide); }
                        break;
                    }
                    try {
                        const ids = batch.map((i) => `${i._cat === 'movies' ? 'movie' : 'tv'}:${i.id}`);
                        const data = await getJson(`/api/trailers?ids=${ids.join(',')}`);
                        show(data.results.map((t) => {
                            const picked = batch.find((i) => i.id === t.id
                                && (i._cat === 'movies') === (t.media_type === 'movie'));
                            return { ...t, _source: picked?._source, _outside: picked?._outside };
                        }));
                    } catch (e) {
                        pending = batch;
                        throw e;
                    }
                }
                failures = 0;
                status(slides.length ? '' : 'No trailers found. Try again with Next.');
            } catch {
                // Try again by itself a few times before asking for a press.
                if (++failures <= 3) {
                    status('Could not load more trailers. Trying again…');
                    setTimeout(() => fill().then(choose), 2000 * failures ** 2);
                } else {
                    status('Could not load more trailers. Press Next to try again.');
                }
            }
        // Cleared here, not inside: with nothing to load the function above ends at once, and
        // clearing it inside ran before the assignment, so nothing ever loaded again.
        })().finally(() => { filling = null; });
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
        ready = retried = resuming = ended = false;
        playedMs = playingSince = 0;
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
        timer = setTimeout(() => activate(best), 120);
    }

    function activate(slide) {
        if (!window.YT?.Player || modalOpen() || !visible(slide)) return;
        if (playing && playing !== slide) judge(playing);
        destroyPlayer();
        refill();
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
                    if (current !== generation) return;
                    if (playingSince) playedMs += Date.now() - playingSince;
                    playingSince = 0;
                    if (event.data === YT.PlayerState.ENDED) ended = true;
                    if (event.data !== YT.PlayerState.PLAYING) return;
                    playingSince = Date.now();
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
            slide.judged = true;
            mix.learn(item, MIX_WEIGHTS.skip);
            saveTaste();
            go(slides.indexOf(slide) + 1);
            return;
        }
        if (slide.saved === action) return;
        const buttons = [...slide.el.querySelectorAll('.tr-actions button[data-action]')];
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
            slide.judged = true;
            mix.learn(item, MIX_WEIGHTS[action]);
            saveTaste();
            like(item);
            buttons.forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.action === action)));
            slide.note.textContent = 'Saved to your list.';
            // Done with this one, as with Not for me. Not if they scrolled on while it saved.
            if (action !== 'watchlist' && slides[pos] === slide) go(pos + 1);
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
        if (switchedAccount) loadSession();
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

    // Only after Start, because nothing may be loaded from YouTube before it.
    function preconnect() {
        for (const href of ['https://www.youtube-nocookie.com', 'https://i.ytimg.com',
            'https://image.tmdb.org']) {
            const link = node('link');
            link.rel = 'preconnect';
            link.href = href;
            document.head.append(link);
        }
    }

    async function start() {
        $('trStart').hidden = true;
        $('trToolbar').hidden = false;
        feedEl.hidden = false;
        status('Loading…');
        preconnect();
        loadYouTube();   // load the player while the titles are being picked
        session = await checkAuth();
        loadSession();
        const explore = loadExplore().catch(() => {});   // alongside your picks, not after them
        if (session) await loadPicks().catch(() => {});
        await explore;
        started = true;
        await fill();
        choose();
    }

    $('trStartBtn').addEventListener('click', () => {
        try { localStorage.setItem(AGREED_KEY, '1'); } catch { /* blocked: ask again next time */ }
        start();
    }, { once: true });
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

    // Agreed once already, so go straight to the trailers. Kept last: everything is set up.
    if (stored(AGREED_KEY, null)) start();
})();
