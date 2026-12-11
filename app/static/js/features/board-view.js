// The Twin page: opening a board, the Twin / Photo & edit tabs, camera and display controls, the type legend,
// the collapsible tool panel and part hover tips.
import { colourOf } from "../viewer.js";
import { api } from "../core/api.js";
import { $, $$, crumbs, esc, num } from "../core/dom.js";
import { go, onPage } from "../core/router.js";
import { S, viewer } from "../core/state.js";
import { loadBom } from "../panels/bom.js";
import { drawValidation } from "../panels/validation.js";
import { applyLayer } from "../twin/layers.js";
import { drawSwitcher, srcBadge } from "./boards.js";
import { addMsg, showContext } from "./chat.js";
import { loadComments } from "./comments.js";
import { closeDetail } from "./detail.js";
import { openPhoto } from "./photo-panel.js";

export function showBusy(h) {
  $("#busy").classList.remove("hidden");
  $("#busy").innerHTML = h;
}
export function hideBusy() {
  $("#busy").classList.add("hidden");
}

/** Forget the open board (after it is deleted). */
export function resetView() {
  viewer.clearBoard();
  S.data = S.current = S.bom = S.selected = null;
  $("#board-title").textContent = "";
  $("#ctabs [data-c=photo]").disabled = true;
  $("#legend").classList.add("hidden");
  drawSwitcher();
}

/** Open a board in the twin (reloads it when `force`, e.g. after an edit). */
export async function selectBoard(bid, keepTab = false, force = false) {
  if (bid === S.current && S.data && !force) return;
  S.current = bid;
  S.selected = null;
  closeDetail();
  showBusy("Loading digital twin…");
  try {
    S.data = await api(`/api/boards/${bid}`);
    await viewer.load(bid, S.data);
    loadComments(bid);
    $("#ctabs [data-c=photo]").disabled = !S.data.has_photo;
    const sm = S.data.summary;
    $("#board-title").innerHTML =
      `${srcBadge({ source: S.data.source })} <b>${esc(S.data.name)}</b><span class="meta">${num(sm.face_size_mm[0], 0)} × ${num(sm.face_size_mm[1], 0)} mm · ${sm.components} components</span>`;
    if (!keepTab) ctab("3d");
    loadBom();
    drawValidation();
    drawLegend();
    showContext();
    if (S.layer) applyLayer(S.layer);
    if (S.cTab === "photo") openPhoto();
  } catch (e) {
    addMsg("bot", "Couldn't open this PCB: " + esc(e.message));
  }
  hideBusy();
  drawSwitcher();
}

onPage("twin", async ({ board, c }) => {
  const ready = S.boards.filter((b) => b.status === "ready");
  const bid = board || S.current || ready.at(-1)?.id;
  if (!bid) return go("/boards");
  if (!board) return go(`/twin/${bid}${c ? `?c=${c}` : ""}`); // keep "open Photo & edit" from the History bar
  const b = S.boards.find((x) => x.id === bid);
  crumbs([["History", "#/boards"], [b?.name || "Digital twin"]]);
  if (b && b.status !== "ready") {
    S.wanted = bid;
    showBusy(
      `<b>${esc(b.name)}</b><span class="note" style="color:var(--view-ink)">${esc(b.message || "Queued")}</span><div class="bar"><i style="width:${Math.round((100 * (b.step || 0)) / b.steps)}%"></i></div>`,
    );
    return;
  }
  await selectBoard(bid, true);
  viewer.resize();
  if (S.openPhotoTab || (c === "photo" && S.data?.has_photo)) {
    S.openPhotoTab = false; // asked for from History ("parts to check") or its Photo & edit tab
    ctab("photo");
  } else if (c !== "photo" && S.cTab === "photo") ctab("3d");});

// ------------------------------------------------------------------ Twin / Photo & edit
export function ctab(t) {
  if (t !== S.cTab) closeDetail();
  S.cTab = t;
  $$("#ctabs button[data-c]").forEach((b) => b.classList.toggle("on", b.dataset.c === t));
  $("#photo-tab").classList.toggle("hidden", t !== "photo");
  if (t === "photo") openPhoto();
}
$$("#ctabs button[data-c]").forEach((b) => (b.onclick = () => !b.disabled && ctab(b.dataset.c)));

// ------------------------------------------------------------------ camera and display
$$("#views button").forEach(
  (b) =>
    (b.onclick = () => {
      $$("#views button").forEach((x) => x.classList.toggle("on", x === b));
      viewer.setView(b.dataset.v);
    }),
);
const toggle = (id, key, after) =>
  ($(id).onclick = (e) => {
    const on = !viewer.opts[key];
    viewer.set(key, on);
    e.currentTarget.classList.toggle("on", on);
    after?.(on);
  });
toggle("#t-labels", "labels");
toggle("#t-free", "free");
toggle("#t-types", "types", () => drawLegend());
$("#t-spin").onclick = (e) => {
  const on = !viewer.controls.autoRotate;
  viewer.spin(on);
  e.currentTarget.classList.toggle("on", on);
};
$("#colour").oninput = (e) => viewer.colour(e.target.value);
$("#t-reset").onclick = () => viewer.resetColours();
$("#t-shot").onclick = () => viewer.screenshot(S.data?.name);

/** The legend: the active layer's colour ramp, or the part types when "Types" is on. */
export function drawLegend() {
  const L = $("#legend");
  const info = viewer.layer;
  if (info) {
    L.innerHTML = `<div class="title"><span>${esc(info.title)}</span><span>${esc(info.unit)}</span></div>
      <div class="ramp" style="background:linear-gradient(90deg,${info.stops.join(",")})"></div>
      <div class="ends"><span>${num(info.range[0], 0)}</span><span>${num(info.range[1], 0)}</span></div>
      <div class="note" style="color:var(--view-muted);margin-top:4px">${esc(info.note)}</div>`;
  } else if (viewer.opts.types && S.data) {
    const counts = {};
    S.data.parts.forEach((p) => (counts[p.type] = (counts[p.type] || 0) + 1));
    L.innerHTML =
      '<div class="types">' +
      Object.entries(counts)
        .sort((a, b) => b[1] - a[1])
        .slice(0, 14)
        .map(([t, n]) => `<div><i style="background:${colourOf(t)}"></i>${esc(t)} ×${n}</div>`)
        .join("") +
      "</div>";
  } else L.innerHTML = "";
  L.classList.toggle("hidden", !L.innerHTML);
}

// ------------------------------------------------------------------ hover tips
const tip = $("#hover-tip");
viewer.onHover = (id, e) => {
  if (id == null || !S.data || viewer.mode === "walk") return tip.classList.add("hidden");
  const p = S.data.parts.find((q) => q.id === id);
  if (!p) return tip.classList.add("hidden");
  const v = viewer.layer?.parts?.[id]?.value;
  const extra =
    viewer.layer && v != null
      ? `<br><small>${esc(viewer.layer.title)}: ${num(v)} ${esc(viewer.layer.unit)}</small>`
      : "";
  tip.innerHTML = `#${p.id} ${esc(p.ref || "")} ${esc(p.name || p.type)}${extra}`;
  const r = $("#stage").getBoundingClientRect();
  tip.style.left = e.clientX - r.left + "px";
  tip.style.top = e.clientY - r.top + "px";
  tip.classList.remove("hidden");
};

// ------------------------------------------------------------------ collapsible panel
$("#right-toggle").onclick = () => {
  const twin = $(".twin");
  const closed = twin.classList.toggle("panel-closed");
  $("#right-toggle").setAttribute("aria-expanded", String(!closed));
  $("#right-toggle").title = closed ? "Show panel" : "Hide panel";
  setTimeout(() => viewer.resize(), 50);
};
