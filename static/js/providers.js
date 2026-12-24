// Streaming platform filter on the browse page. Uses `state` and helpers from script.js.

const PROVIDERS_SHOWN = 10; // the rest sit behind "More platforms"
let providerList = [];
let providerListKey = "";   // "type:region" of the list on screen
let providerName = "";
let providerRegion = localStorage.getItem("wn_region") || "";
let showAllProviders = false;
let regionsLoaded = false;

function addProviderParams(params) {
  if (!state.providerId) return;
  params.set("provider", String(state.providerId));
  if (providerRegion) params.set("region", providerRegion);
  if (state.pay) params.set("pay", state.pay);
}

function regionName() {
  const select = document.getElementById("regionSelect");
  return select?.selectedOptions?.[0]?.textContent || providerRegion;
}

// Replaces "Trending", "Upcoming" and so on: a platform filter lists what that platform has.
function providerHeader() {
  if (!state.providerId || !["movies", "tv"].includes(state.currentContentType)) return false;
  const order = state.currentCategory === "top_rated" ? "Top rated" : "Most popular";
  const kind = state.currentContentType === "tv" ? "shows" : "films";
  const price = state.pay === "free" ? ", free or with ads" : state.pay === "paid" ? ", paid" : "";
  pageTitle.textContent = `On ${providerName}`;
  pageHint.textContent = `${order} ${kind} in ${regionName()}${price}.`;
  return true;
}

function emptyMessage(kind, firstPage) {
  if (state.providerId && firstPage) {
    return `No ${kind} found on ${providerName} in ${regionName()} with these filters. Try another price, genre or country.`;
  }
  return `No more ${kind} to load.`;
}

function renderProviders() {
  const list = document.getElementById("providerList");
  const payChoice = document.getElementById("payChoice");
  if (!list) return;
  list.innerHTML = "";

  const add = (label, pressed, onClick, logo) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "provider-btn";
    button.setAttribute("aria-pressed", String(pressed));
    button.innerHTML = (logo ? `<img src="https://image.tmdb.org/t/p/w92${escapeHtml(logo)}" alt="" loading="lazy">` : "")
      + escapeHtml(label);
    button.onclick = onClick;
    list.appendChild(button);
  };

  add("All", !state.providerId, () => selectProvider(null));
  // Keep the chosen platform visible even when it is further down the list.
  providerList
    .filter((p, i) => showAllProviders || i < PROVIDERS_SHOWN || p.id === state.providerId)
    .forEach((p) => add(p.name, p.id === state.providerId, () => selectProvider(p), p.logo));
  if (providerList.length > PROVIDERS_SHOWN) {
    add(showAllProviders ? "Fewer platforms" : "More platforms", false, () => {
      showAllProviders = !showAllProviders;
      renderProviders();
    });
  }

  if (payChoice) {
    payChoice.hidden = !state.providerId;
    payChoice.querySelectorAll(".pay-btn").forEach((b) => {
      b.setAttribute("aria-pressed", String(b.dataset.pay === state.pay));
      b.onclick = () => selectPay(b.dataset.pay);
    });
  }
}

function applyProviderChange() {
  renderProviders();
  updateHeader();
  resetAndLoad();
}

function selectProvider(provider) {
  state.providerId = provider ? provider.id : null;
  providerName = provider ? provider.name : "";
  if (!provider) state.pay = "";
  // Remember the country being shown, so film and series pages use the same one.
  if (provider && providerRegion) localStorage.setItem("wn_region", providerRegion);
  applyProviderChange();
}

function selectPay(pay) {
  state.pay = pay;
  applyProviderChange();
}

async function loadProviders(type) {
  const query = new URLSearchParams({ type: type === "tv" ? "tv" : "movie" });
  if (providerRegion) query.set("region", providerRegion);
  const key = `${type}:${providerRegion}`;
  if (key === providerListKey) return;
  providerListKey = key;
  try {
    const res = await fetch(`/api/providers?${query}`);
    if (!res.ok) throw new Error();
    const data = await res.json();
    if (key !== providerListKey) return; // the tab or country changed meanwhile
    providerList = data.providers || [];
    providerRegion = data.region;
    providerListKey = `${type}:${providerRegion}`;
    await loadRegions();
    // Films and series are not sold on exactly the same platforms.
    if (state.providerId && !providerList.some((p) => p.id === state.providerId)) {
      selectProvider(null);
    } else {
      renderProviders();
      updateHeader();
    }
  } catch {
    providerListKey = ""; // try again next time
    document.getElementById("providerBar").hidden = !state.providerId;
  }
}

async function loadRegions() {
  const select = document.getElementById("regionSelect");
  if (!select) return;
  if (!regionsLoaded) {
    const res = await fetch("/api/regions");
    if (!res.ok) return;
    const { regions = [] } = await res.json();
    select.innerHTML = regions
      .map((r) => `<option value="${escapeHtml(r.code)}">${escapeHtml(r.name)}</option>`)
      .join("");
    select.onchange = () => {
      providerRegion = select.value;
      localStorage.setItem("wn_region", providerRegion);
      loadProviders(state.currentContentType).then(() => {
        if (state.providerId) resetAndLoad();
      });
    };
    regionsLoaded = true;
  }
  select.value = providerRegion;
}

// Films and series only, and not during a search across everything.
function syncProviderBar() {
  const bar = document.getElementById("providerBar");
  if (!bar) return;
  const type = state.currentContentType;
  bar.hidden = state.isGlobalSearch || (type !== "movies" && type !== "tv");
  if (!bar.hidden) loadProviders(type);
}
