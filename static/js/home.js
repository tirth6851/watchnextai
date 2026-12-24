// ---- Theme ----
function applyTheme(mode) {
  document.documentElement.setAttribute("data-theme", mode);
  const label = document.getElementById("themeLabel");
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

// ---- Item builders ----
const GENRES = { 12: "Adventure", 14: "Fantasy", 16: "Animation", 18: "Drama", 27: "Horror", 28: "Action",
  35: "Comedy", 36: "History", 37: "Western", 53: "Thriller", 80: "Crime", 99: "Documentary", 878: "Science fiction",
  9648: "Mystery", 10402: "Music", 10749: "Romance", 10751: "Family", 10752: "War", 10759: "Action and adventure",
  10762: "Kids", 10764: "Reality", 10765: "Sci-fi and fantasy", 10766: "Soap", 10767: "Talk", 10768: "War and politics" };

// One shape for films, series and anime.
function toEntry(item, type) {
  if (type === "anime") {
    return { href: `/anime/${item.mal_id}`, title: item.title || "Untitled",
      poster: item.images?.jpg?.image_url || POSTER_PLACEHOLDER, year: (item.aired?.from || "").slice(0, 4),
      genres: (item.genres || []).slice(0, 2).map((g) => g.name).join(", "), rating: item.score, overview: item.synopsis || "" };
  }
  const tv = type === "tv";
  return { href: `/${tv ? "tv" : "movie"}/${item.id}`, title: (tv ? item.name : item.title) || "Untitled",
    poster: item.poster_path ? `https://image.tmdb.org/t/p/w342${item.poster_path}` : POSTER_PLACEHOLDER,
    year: ((tv ? item.first_air_date : item.release_date) || "").slice(0, 4),
    genres: (item.genre_ids || []).map((id) => GENRES[id]).filter(Boolean).slice(0, 2).join(", "),
    rating: item.vote_average, overview: item.overview || "" };
}

function shorten(text, max) {
  if (text.length <= max) return text;
  return `${text.slice(0, max).replace(/\s+\S*$/, "").replace(/[.,;:]$/, "")}…`;
}

function metaHtml(e) {
  const rating = e.rating ? `Rated ${e.rating.toFixed(1)}` : "";
  return [e.year, e.genres, rating].filter(Boolean).map((part) => `<span>${escapeHtml(part)}</span>`).join("");
}

const posterHtml = (e) => `<img src="${escapeHtml(e.poster)}" alt="" loading="lazy" />`;

function makeShelfItem(e) {
  const li = document.createElement("li");
  li.innerHTML = `<a href="${escapeHtml(e.href)}">${posterHtml(e)}<h3>${escapeHtml(e.title)}</h3><p class="meta">${metaHtml(e)}</p></a>`;
  return li;
}

function makeListItem(e, rank) {
  const li = document.createElement("li");
  li.innerHTML = `<a href="${escapeHtml(e.href)}"><b>${rank}</b>${posterHtml(e)}<div><h3>${escapeHtml(e.title)}</h3>` +
    `<p class="meta">${metaHtml(e)}</p><p class="syn">${escapeHtml(shorten(e.overview, 110))}</p></div></a>`;
  return li;
}

function showLead(e) {
  const lead = document.getElementById("leadFilm");
  if (!lead) return;
  lead.href = e.href;
  lead.innerHTML = `${posterHtml(e)}<div><p>Number 1 this week</p><h3>${escapeHtml(e.title)}</h3>` +
    `<p class="meta">${metaHtml(e)}</p><p class="syn">${escapeHtml(shorten(e.overview, 170))}</p></div>`;
  lead.hidden = false;
}

// ---- Populate rows ----
function showNote(row, text) {
  const note = document.createElement("li");
  note.className = "row-note";
  note.textContent = text;
  row.replaceChildren(note);
}

async function fetchList(url, key) {
  const resp = await fetch(url);
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) throw new Error(data.error);
  return data[key] || [];
}

async function populateShelf(rowId, url, type, key) {
  const row = document.getElementById(rowId);
  if (!row) return;
  try {
    const items = await fetchList(url, key);
    row.replaceChildren(...items.slice(0, 6).map((item) => makeShelfItem(toEntry(item, type))));
  } catch (e) {
    showNote(row, type === "anime" && e.message ? e.message : "Could not load this list. Please try again later.");
  }
}

// The first film leads the page, the next six make the numbered list.
async function populateFilms() {
  const row = document.getElementById("trendingMoviesRow");
  if (!row) return;
  try {
    const items = await fetchList("/api/movies?category=trending&page=1", "movies");
    const [first, ...rest] = items.map((item) => toEntry(item, "movie"));
    if (first) showLead(first);
    row.replaceChildren(...rest.slice(0, 6).map((e, i) => makeListItem(e, i + 2)));
  } catch (_) {
    showNote(row, "Could not load this list. Please try again later.");
  }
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
    return ((await resp.json()).results || []).slice(0, 6);
  };

  // The server identifies the user from the access token.
  let heading = "Picked for you";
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
  row.replaceChildren(...items.map((item) => makeShelfItem(toEntry(item, item.media_type === "tv" ? "tv" : "movie"))));
  section.style.display = "";
}

// ---- Init ----
loadRecommendations().catch((e) => console.warn("Recommendations unavailable:", e));
populateFilms();
populateShelf("trendingTvRow", "/api/tv_shows?category=trending&page=1", "tv", "shows");
populateShelf("topAnimeRow", "/api/anime?category=top&page=1", "anime", "anime");
