// DOM helpers, formatting and modal dialogs shared by every module.

export const $ = (s, el = document) => el.querySelector(s);
export const $$ = (s, el = document) => [...el.querySelectorAll(s)];
export const esc = (s) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
export const toast = (t, ms = 2600) => {
  const d = document.createElement("div");
  d.className = "toast";
  d.textContent = t;
  document.body.appendChild(d);
  setTimeout(() => d.remove(), ms);
};
export const num = (v, d = 1) =>
  v === null || v === undefined || v === "" ? "–" : (+v).toFixed(d).replace(/\.0+$/, "");
export const pct = (v) => (v === null || v === undefined ? "–" : Math.round(v * 100) + "%");

/** Short relative time for a unix timestamp in seconds ("now", "5 min", "3 h", "12 Mar"). */
export function ago(t) {
  const d = Date.now() / 1000 - t;
  if (d < 60) return "now";
  if (d < 3600) return Math.round(d / 60) + " min";
  if (d < 86400) return Math.round(d / 3600) + " h";
  return new Date(t * 1000).toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

/** Open a modal dialog with the given HTML; any element with data-close closes it. */
export function modal(html) {
  closeModal();
  const bg = document.createElement("div");
  bg.className = "modal-bg";
  bg.innerHTML = `<div class="modal">${html}</div>`;
  bg.addEventListener("click", (e) => {
    if (e.target === bg || e.target.dataset.close !== undefined) closeModal();
  });
  document.body.appendChild(bg);
  return bg;
}

export function closeModal() {
  $$(".modal-bg").forEach((m) => m.remove());
}

/** The breadcrumb in the top bar: `[["Boards", "#/boards"], ["Demo board"]]` (the last item is the current page). */
export function crumbs(items) {
  $("#crumbs").innerHTML = items
    .map(([text, href]) => (href ? `<a href="${href}">${esc(text)}</a>` : `<b>${esc(text)}</b>`))
    .join('<span class="sep">/</span>');
}

/** Money in US$ with enough decimals for small amounts. */
export const money = (v) =>
  v == null
    ? "–"
    : "$" +
      (Math.abs(v) > 0 && Math.abs(v) < 0.01
        ? v.toFixed(4)
        : v.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 }));

/** Seconds as "42 s" or "3 min 5 s". */
export const secs = (v) =>
  v == null ? "–" : v < 60 ? `${Math.round(v)} s` : `${Math.floor(v / 60)} min ${Math.round(v % 60)} s`;

/** A short, plain-language reason for a failed analysis (the full technical message belongs in a tooltip). */
export function friendlyError(msg) {
  const m = String(msg || "");
  if (/API_KEY is not set/i.test(m)) return "AI key missing: add it to the .env file";
  if (/\b401\b|authentication_error|invalid (bearer|x-api-key|api key)/i.test(m)) return "AI key rejected: check the key in .env";
  if (/\b429\b|rate.?limit/i.test(m)) return "AI rate limit reached: try again shortly";
  if (/\b5(00|02|03|29)\b|overloaded|unavailable/i.test(m)) return "AI service unavailable: try again shortly";
  if (/timed? ?out|timeout/i.test(m)) return "The analysis timed out: try again";
  const plain = m.replace(/^[A-Za-z]+(Error|Exception): /, "");
  return plain.length > 90 ? plain.slice(0, 87) + "…" : plain || "Analysis failed";
}
