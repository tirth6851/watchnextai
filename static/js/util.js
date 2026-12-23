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
