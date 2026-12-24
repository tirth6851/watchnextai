// Shared helpers. Loaded before every other script.

// Escape text before it goes into an innerHTML template (element text or a quoted attribute).
function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
  ));
}

// Links that come from an API may only point at web pages, never javascript: and the like.
function safeUrl(url) {
  return /^https?:\/\//i.test(url || "") ? url : "#";
}

const POSTER_PLACEHOLDER = "/static/images/poster-placeholder.svg";
const PERSON_PLACEHOLDER = "/static/images/person-placeholder.svg";

// "More Like This": titles similar to this one, minus what the signed-in viewer has watched.
// Signed out, or if the lists cannot be read, nothing is left out.
async function moreLikeThis(type, id, count = 12) {
    const page = async (n) => {
        const res = await fetch(`/api/recommendations?media_type=${type}&media_id=${id}&page=${n}`);
        return res.ok ? (await res.json()).results || [] : [];
    };
    const [first, watched] = await Promise.all([page(1), getWatched().catch(() => null)]);
    if (!watched?.success) return first.slice(0, count);
    const done = new Set(watched.data.filter((r) => r.media_type === type).map((r) => Number(r.media_id)));
    const unwatched = (items) => items.filter((i) => !done.has(Number(i.id)));
    let picks = unwatched(first);
    // Someone who has watched most of the first page gets the rest from the second.
    if (picks.length < count && first.length) picks = picks.concat(unwatched(await page(2)));
    return picks.slice(0, count);
}
