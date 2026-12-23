// ---- Theme ----
function applyTheme(mode) {
  document.documentElement.setAttribute("data-theme", mode);
  const icon = document.getElementById("themeIcon");
  const label = document.getElementById("themeLabel");
  if (icon) icon.textContent = mode === "dark" ? "🌙" : "☀️";
  if (label) label.textContent = mode === "dark" ? "Dark" : "Light";
}

(function loadTheme() {
  applyTheme(localStorage.getItem("wn_theme") || "dark");
})();

document.getElementById("themeToggle")?.addEventListener("click", () => {
  const next = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
  localStorage.setItem("wn_theme", next);
  applyTheme(next);
});

// ---- Toast ----
function showToast(msg, variant = "info") {
  const t = document.getElementById("toast");
  if (!t) return;
  t.textContent = msg;
  t.classList.add("show");
  t.classList.toggle("toast-error", variant === "error");
  setTimeout(() => t.classList.remove("show"), 3500);
}

// ---- Hero search → /browse?q=... ----
function goSearch() {
  const q = document.getElementById("heroSearchInput")?.value.trim();
  if (!q) return;
  window.location.href = `/browse?q=${encodeURIComponent(q)}`;
}

document.getElementById("heroSearchBtn")?.addEventListener("click", goSearch);
document.getElementById("heroSearchInput")?.addEventListener("keydown", (e) => {
  if (e.key === "Enter") goSearch();
});

// ---- Card builders ----
function makeMovieCard(movie) {
  const poster = movie.poster_path
    ? `https://image.tmdb.org/t/p/w342${movie.poster_path}`
    : "https://via.placeholder.com/342x513?text=No+Image";
  const rating = movie.vote_average ? movie.vote_average.toFixed(1) : "—";
  const year = movie.release_date ? movie.release_date.slice(0, 4) : "";
  const card = document.createElement("a");
  card.className = "home-card";
  card.href = `/movie/${movie.id}`;
  card.innerHTML = `
    <img class="home-card__poster" src="${escapeHtml(poster)}" alt="${escapeHtml(movie.title || "Movie")}" loading="lazy" />
    <div class="home-card__info">
      <span class="home-card__title">${escapeHtml(movie.title || "Untitled")}</span>
      <span class="home-card__meta">⭐ ${rating} · ${year}</span>
    </div>
    <span class="home-card__badge home-card__badge--movie">Movie</span>
  `;
  return card;
}

function makeTvCard(show) {
  const poster = show.poster_path
    ? `https://image.tmdb.org/t/p/w342${show.poster_path}`
    : "https://via.placeholder.com/342x513?text=No+Image";
  const rating = show.vote_average ? show.vote_average.toFixed(1) : "—";
  const year = show.first_air_date ? show.first_air_date.slice(0, 4) : "";
  const card = document.createElement("a");
  card.className = "home-card";
  card.href = `/tv/${show.id}`;
  card.innerHTML = `
    <img class="home-card__poster" src="${escapeHtml(poster)}" alt="${escapeHtml(show.name || "Show")}" loading="lazy" />
    <div class="home-card__info">
      <span class="home-card__title">${escapeHtml(show.name || "Untitled")}</span>
      <span class="home-card__meta">⭐ ${rating} · ${year}</span>
    </div>
    <span class="home-card__badge home-card__badge--tv">TV</span>
  `;
  return card;
}

function makeAnimeCard(anime) {
  const poster = anime.images?.jpg?.image_url || "https://via.placeholder.com/342x513?text=No+Image";
  const rating = anime.score ? anime.score.toFixed(1) : "—";
  const year = anime.aired?.from ? anime.aired.from.slice(0, 4) : "";
  const card = document.createElement("a");
  card.className = "home-card";
  card.href = `/anime/${anime.mal_id}`;
  card.innerHTML = `
    <img class="home-card__poster" src="${escapeHtml(poster)}" alt="${escapeHtml(anime.title || "Anime")}" loading="lazy" />
    <div class="home-card__info">
      <span class="home-card__title">${escapeHtml(anime.title || "Untitled")}</span>
      <span class="home-card__meta">⭐ ${rating} · ${year}</span>
    </div>
    <span class="home-card__badge home-card__badge--anime">Anime</span>
  `;
  return card;
}

// ---- Populate rows ----
async function populateRow(rowId, url, cardFn, itemsKey) {
  const row = document.getElementById(rowId);
  if (!row) return;
  try {
    const resp = await fetch(url);
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) throw new Error(data.error);
    const items = data[itemsKey] || [];
    row.innerHTML = "";
    items.slice(0, 20).forEach((item) => row.appendChild(cardFn(item)));
  } catch (e) {
    const message = document.createElement("p");
    message.className = "home-row__loading";
    message.textContent = rowId === "topAnimeRow" && e.message ? e.message : "Could not load content. Please try again later.";
    row.replaceChildren(message);
  }
}

// ---- Hero background cycling ----
async function loadHeroBg() {
  const bg = document.getElementById("heroBg");
  if (!bg) return;
  try {
    const resp = await fetch("/api/movies?category=trending&page=1");
    const data = await resp.json();
    const movies = (data.movies || []).filter((m) => m.backdrop_path);
    if (!movies.length) return;
    let idx = 0;
    function showNext() {
      const m = movies[idx % movies.length];
      bg.style.backgroundImage = `url(https://image.tmdb.org/t/p/w1280${m.backdrop_path})`;
      idx++;
    }
    showNext();
    setInterval(showNext, 6000);
  } catch (_) {}
}

// ---- Mixed card (for recommendations which already have media_type) ----
function makeMixedCard(item) {
  if (item.media_type === "tv") return makeTvCard(item);
  return makeMovieCard(item);
}

// ---- Signed-in row: picks from your history, or titles like the last one you watched ----
async function loadRecommendations() {
  if (!supabase) return;

  const session = await checkAuth();
  if (!session) return;

  // Show "For You" nav link for signed-in users
  const fyLink = document.getElementById("forYouNavLink");
  if (fyLink) fyLink.style.display = "";

  // Fetch the most recently watched movie or TV item (anime not supported by TMDB recs)
  const { data: watched, error } = await supabase
    .from("watched")
    .select("media_id, media_type, title")
    .eq("user_id", session.user.id)
    .in("media_type", ["movie", "tv"])
    .order("created_at", { ascending: false })
    .limit(1);

  if (error || !watched || watched.length === 0) return;

  const seed = watched[0];
  const fetchItems = async (query, options) => {
    const resp = await fetch(`/api/recommendations?${query}`, options);
    if (!resp.ok) return [];
    return ((await resp.json()).results || []).slice(0, 20);
  };

  // The server identifies the user from the access token.
  let heading = "✨ Picked for you";
  let items = await fetchItems(`media_type=${seed.media_type}`, {
    headers: { Authorization: `Bearer ${session.access_token}` },
  });
  if (!items.length) {
    heading = `Because you watched ${seed.title || "your last title"}`;
    items = await fetchItems(`media_type=${seed.media_type}&media_id=${seed.media_id}`);
  }
  if (!items.length) return;

  const section = document.getElementById("recsSection");
  const title = document.getElementById("recsTitle");
  const row = document.getElementById("recsRow");
  if (!section || !title || !row) return;

  title.textContent = heading;
  row.innerHTML = "";
  items.forEach((item) => row.appendChild(makeMixedCard(item)));
  section.style.display = "";
}

// ---- Init ----
loadHeroBg();
loadRecommendations().catch((e) => console.warn("Recommendations unavailable:", e));
populateRow("trendingMoviesRow", "/api/movies?category=trending&page=1", makeMovieCard, "movies");
populateRow("trendingTvRow", "/api/tv_shows?category=trending&page=1", makeTvCard, "shows");
populateRow("topAnimeRow", "/api/anime?category=top&page=1", makeAnimeCard, "anime");
