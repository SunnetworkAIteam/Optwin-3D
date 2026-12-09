// Hash router: every page has its own address, so links, the back button and refresh all work.
//
//   #/  or  #/boards       the boards        #/welcome               what Optwin is (from the logo)
//   #/twin/<board>         the twin
//   #/part/<board>/<id>    a part's page     #/bom/<board>           the BOM page
//   #/compare?a=..&b=..    compare           #/metrics               metrics
//   #/inspect/<board>      inspect (in Compare)  #/admin              backups, audit log
import { $$ } from "./dom.js";

const handlers = {};
let current = { page: null, params: {} };

/** Register what to do when a page opens: `fn(params)`; `params` has the path parts and the query. */
export function onPage(page, fn) {
  handlers[page] = fn;
}

/** Go to a page by path (e.g. `go("/twin/abc")`). */
export function go(path) {
  const target = "#" + path;
  if (location.hash === target) route();
  else location.hash = target;
}

/** The page on screen and its parameters. */
export function where() {
  return current;
}

function parse() {
  const raw = location.hash.replace(/^#/, "") || "/";
  const [path, query] = raw.split("?");
  const parts = path.split("/").filter(Boolean).map(decodeURIComponent);
  const params = Object.fromEntries(new URLSearchParams(query || ""));
  const page = parts[0] === "welcome" || !parts[0] ? "splash" : parts[0] === "boards" ? "home" : parts[0];
  if (page === "home") params.tab = parts[1]; // History page: #/boards/history or #/boards/attention
  if (page === "twin" || page === "bom" || page === "inspect") params.board = parts[1];
  if (page === "part") Object.assign(params, { board: parts[1], part: parts[2] != null ? +parts[2] : null });
  return { page: handlers[page] ? page : "home", params };
}

/** Show the page for the current address and run its handler. */
export async function route() {
  current = parse();
  $$(".page").forEach((p) => p.classList.toggle("on", p.dataset.page === current.page));
  document.body.dataset.page = current.page;
  $$("#top a[data-page]").forEach((a) =>
    a.classList.toggle(
      "on",
      a.dataset.page === current.page ||
        ((current.page === "part" || current.page === "home") && a.dataset.page === "twin") || // History is part of Twin
        (current.page === "inspect" && a.dataset.page === "compare"), // inspecting is part of Compare
    ),
  );
  document.getElementById("content").scrollTop = 0;
  try {
    await handlers[current.page]?.(current.params);
  } catch (e) {
    console.error(e);
  }
}

window.addEventListener("hashchange", route);
