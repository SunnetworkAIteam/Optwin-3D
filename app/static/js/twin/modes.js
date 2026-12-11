// Board modes: Orbit, Walk (street level), Tour (guided), Exploded and What-if (drag a part to test a new place).
import { api } from "../core/api.js";
import { $, $$, closeModal, esc, modal, num, toast } from "../core/dom.js";
import { S, viewer } from "../core/state.js";
import { selectBoard, showBusy, hideBusy } from "../features/board-view.js";
import { closeDetail, inspector, showDetail } from "../features/detail.js";

const card = $("#mode-card");
const strip = $("#tour-strip");
const map = $("#minimap");
const TOUR_STEP_MS = 9000;
let tour = null;

const WALK_HELP = `<button class="card-x" data-close-card aria-label="Close" title="Close">×</button><h4>Walking the PCB</h4>
  <ul class="how"><li><b>Click the PCB</b> to walk there</li><li><b>Drag</b> to look around the penguin</li>
  <li><b>Scroll</b> to zoom in or out</li><li><b>Space</b> to jump</li><li><b>Click a component</b> to walk up to it and open it</li></ul>
  <p class="note">Arrows or W A S D move the penguin the way you look; Shift runs; Enter opens the component in front of it.</p>`;

// the walking tips show once; after that (or after closing them) the walk starts clean
function walkHelp() {
  try {
    if (localStorage.getItem("walk-help-seen")) return "";
    localStorage.setItem("walk-help-seen", "1");
  } catch {
    // private mode: the tips may show again next visit
  }
  return WALK_HELP;
}

function showCard(html) {  card.innerHTML = html;
  card.classList.toggle("hidden", !html);
  card.classList.toggle("at-top", viewer.mode === "walk"); // keep the walker visible at the bottom
}
const partOf = (id) => S.data?.parts.find((p) => p.id === id);

/** Switch mode; returns to Orbit when the same mode is chosen again. */
export function setMode(mode) {
  if (!S.data) return;
  if (viewer.mode === mode && mode !== "orbit") mode = "orbit";
  stopTour();
  viewer.clearIsolate();
  viewer.setMode(mode);
  $$("#modes button").forEach((b) => b.classList.toggle("on", b.dataset.mode === mode));
  map.classList.toggle("hidden", mode !== "walk");
  if (mode === "orbit") showCard("");
  if (mode === "walk") {
    showCard(walkHelp());
    viewer.renderer.domElement.focus?.();
    viewer.drawMinimap(map);
  }
  if (mode === "explode")
    showCard(
      "<h4>Exploded view</h4>Taller components lift higher to reveal what sits underneath. Click a component to open it.",
    );
  if (mode === "whatif") showPlacement();
  if (mode === "tour") startTour();
}
$$("#modes button").forEach((b) => (b.onclick = () => setMode(b.dataset.mode)));

// ------------------------------------------------------------------ walk
let mapAt = 0;
viewer.onWalkFrame = () => {
  const now = performance.now();
  if (now - mapAt < 80) return; // about 12 map updates a second is plenty
  mapAt = now;
  viewer.drawMinimap(map);
};
map.addEventListener("click", (e) => {
  const r = map.getBoundingClientRect();
  viewer.minimapClick(map, e.clientX - r.left, e.clientY - r.top);
});
viewer.onNear = (id) => {
  if (viewer.mode !== "walk") return;
  const p = partOf(id);
  showCard(
    p
      ? `<h4>#${p.id} ${esc(p.name || p.type)}</h4>${num(p.size[0])} × ${num(p.size[1])} × ${num(p.size[2])} mm${p.temp_c != null ? `, about ${num(p.temp_c)} °C` : ""}.
         <div class="acts"><button class="btn sm primary" data-info="${p.id}">Open details (Enter)</button></div>`
      : "",
  );
};
viewer.onEnter = (id) => showDetail(id);

/** A part was clicked on the board. In walk mode, walk up to it first. */
export function pick(id) {
  if (tour) return gotoStop(tour.stops.indexOf(id) >= 0 ? tour.stops.indexOf(id) : null, id);
  if (viewer.mode === "walk") return viewer.walkTo(id, () => showDetail(id));
  showDetail(id);
}

// ------------------------------------------------------------------ tour
function narrate(p) {
  const bits = [`${num(p.size[0])} × ${num(p.size[1])} mm`, `${num(p.size[2])} mm tall`];
  if (p.temp_c != null) bits.push(`runs at about ${num(p.temp_c, 0)} °C`);
  return bits.join(", ") + ".";
}
function startTour() {
  const stops = viewer.tourStops(10);
  if (!stops.length) return;
  tour = { stops, i: 0, timer: null, paused: false, extra: null };
  showCard("");
  inspector.onClose = () => tour && setMode("orbit");
  showStop();
}
function gotoStop(i, id) {
  if (i == null) {
    // a part outside the tour: pause on it, the tour can carry on afterwards
    tour.paused = true;
    tour.extra = id;
    drawStrip();
    clearTimeout(tour.timer);
    return showDetail(id, { orbit: true });
  }
  tour.i = i;
  tour.extra = null;
  showStop();
}
function drawStrip() {
  const n = tour.stops.length;
  const p = partOf(tour.extra ?? tour.stops[tour.i]);
  strip.innerHTML = `<div class="progress">${tour.stops
    .map(
      (id, k) =>
        `<button class="${k < tour.i ? "done" : k === tour.i && tour.extra == null ? "on" : ""}" data-stop="${k}" title="${esc(partOf(id)?.name || "")}"></button>`,
    )
    .join("")}</div>
    <div class="row-t"><div><b>${tour.extra != null ? "Outside the tour" : `Stop ${tour.i + 1} of ${n}`}: ${esc(p?.name || p?.type || "")}</b>
      <p>${p ? narrate(p) : ""}</p></div>
    <div class="tour-acts">
      <button class="icon-btn" data-tour="prev" title="Back" ${tour.i || tour.extra != null ? "" : "disabled"}>‹</button>
      <button class="icon-btn" data-tour="pause" title="${tour.paused ? "Play" : "Pause"}">${tour.paused ? "▶" : "❚❚"}</button>
      <button class="icon-btn" data-tour="next" title="${tour.i + 1 < n ? "Next" : "Finish"}">›</button>
      <button class="icon-btn" data-tour="end" title="End the tour">✕</button></div></div>
    <i class="timer ${tour.paused ? "" : "run"}" style="--ms:${TOUR_STEP_MS}ms"></i>`;
  strip.classList.remove("hidden");
}
function showStop() {
  if (!tour) return;
  const id = tour.stops[tour.i];
  drawStrip();
  showDetail(id, { orbit: true });
  clearTimeout(tour.timer);
  if (!tour.paused) tour.timer = setTimeout(() => step(1), TOUR_STEP_MS);
}
function step(dir) {
  if (!tour) return;
  if (tour.extra != null && dir < 0) return gotoStop(tour.i);
  tour.i += tour.extra != null ? 0 : dir;
  tour.extra = null;
  if (tour.i >= tour.stops.length || tour.i < 0) return setMode("orbit");
  showStop();
}
function stopTour() {
  if (!tour) return;
  clearTimeout(tour.timer);
  tour = null;
  inspector.onClose = null;
  strip.classList.add("hidden");
  strip.innerHTML = "";
  closeDetail();
}
strip.addEventListener("click", (e) => {
  const t = e.target.closest("button");
  if (!t || !tour) return;
  if (t.dataset.stop) return gotoStop(+t.dataset.stop);
  if (t.dataset.tour === "next") return step(1);
  if (t.dataset.tour === "prev") return step(-1);
  if (t.dataset.tour === "end") return setMode("orbit");
  if (t.dataset.tour === "pause") {
    tour.paused = !tour.paused;
    if (tour.paused) {
      clearTimeout(tour.timer);
      viewer.controls.autoRotate = false;
      return drawStrip();
    }
    return showStop();
  }
});

// ------------------------------------------------------------------ what-if: placement on the PCB
let pending = null,
  placement = null;
const INTRO = `Drag any component to a new location. It snaps to whole millimeters, slides freely where it fits and resists collisions. Green boxes mark the optimal placements.`;

function placementHtml() {
  if (!placement) return "";
  const u = placement.usage,
    r = placement.rules;
  const rules = [
    r.min_gap_mm != null ? `gap ≥ ${num(r.min_gap_mm)} mm` : null,
    r.max_height_mm != null ? `height ≤ ${num(r.max_height_mm)} mm` : null,
    r.keepouts.length ? `${r.keepouts.length} keep-out area${r.keepouts.length > 1 ? "s" : ""}` : null,
  ].filter(Boolean);
  return `<div class="pl-use"><div class="pl-bar"><i style="width:${u.used_pct}%"></i></div>
      <span><b>${num(u.used_pct)}%</b> of the PCB used, <b>${num(u.free_pct)}%</b> available; largest open area <b>${num(u.largest_free_mm2, 0)} mm²</b>${
        u.crowded.length ? `. High-density zones: ${esc(u.crowded.join(", "))}` : ""
      }.</span></div>
    <p class="note">Placement rules: ${rules.length ? esc(rules.join(", ")) : "none set"}. <button class="link" data-rules>Edit rules</button></p>`;
}
async function showPlacement() {
  showCard(`<h4>Simulate</h4>${INTRO}`);
  try {
    placement = await api(`/api/boards/${S.current}/placement`);
  } catch {
    placement = null; // the move checks still work without the summary
  }
  if (viewer.mode !== "whatif") return;
  viewer.showZones((placement?.rules.keepouts || []).map((k) => k.box).filter(Boolean));
  showCard(`<h4>Simulate</h4>${INTRO}${placementHtml()}`);
}

function rulesModal() {
  const r = placement?.rules || { keepouts: [] };
  const row = (k = {}) =>
    `<div class="row ko"><input placeholder="Name" value="${esc(k.label || "")}" data-f="label"><input type="number" step="0.5" placeholder="x mm" value="${k.x ?? ""}" data-f="x">
      <input type="number" step="0.5" placeholder="y mm" value="${k.y ?? ""}" data-f="y"><input type="number" step="0.5" placeholder="width" value="${k.w ?? ""}" data-f="w">
      <input type="number" step="0.5" placeholder="length" value="${k.l ?? ""}" data-f="l"><button class="btn ghost sm" data-del-ko aria-label="Remove">✕</button></div>`;
  modal(`<h3>Placement rules</h3><p class="note">Validated every time you move a component on this PCB.</p>
    <div class="row"><div class="field" style="flex:1"><label for="r-gap">Minimum clearance between components (mm)</label><input id="r-gap" type="number" step="0.1" min="0" value="${r.min_gap_mm ?? ""}"></div>
      <div class="field" style="flex:1"><label for="r-h">Height limit (mm)</label><input id="r-h" type="number" step="0.5" min="0" value="${r.max_height_mm ?? ""}"></div></div>
    <h4 class="sec">Keep-out areas</h4><p class="note">Restricted zones where no component may be placed, in mm from the PCB's bottom-left corner.</p>
    <div id="r-kos">${r.keepouts.map(row).join("")}</div><button class="btn sm" id="r-add">Add a keep-out area</button>
    <div class="acts"><button class="btn" data-close>Cancel</button><button class="btn primary" id="r-save">Save rules</button></div>`);
  $("#r-add").onclick = () => $("#r-kos").insertAdjacentHTML("beforeend", row());
  $("#r-kos").onclick = (e) => e.target.closest("[data-del-ko]")?.closest(".ko").remove();
  $("#r-save").onclick = async () => {
    const keepouts = $$("#r-kos .ko").map((k) => Object.fromEntries($$("input", k).map((i) => [i.dataset.f, i.value])));
    try {
      placement = await api(`/api/boards/${S.current}/placement`, {
        method: "PUT",
        json: { min_gap_mm: $("#r-gap").value, max_height_mm: $("#r-h").value, keepouts },
      });
      closeModal();
      toast("Placement rules saved");
      showPlacement();
    } catch (err) {
      toast(err.message, 5000);
    }
  };
}

// the drag tip: heat and fit right under the cursor
const tip = document.createElement("div");
tip.className = "drag-tip hidden";
document.body.appendChild(tip);
viewer.onDragMove = (e) => {
  tip.style.left = `${e.clientX + 18}px`;
  tip.style.top = `${e.clientY + 14}px`;
};
viewer.onDragStart = async (id) => {
  tip.className = "drag-tip";
  tip.textContent = "Checking…";
  try {
    const f = await api(`/api/boards/${S.current}/parts/${id}/fits`);
    if (viewer.mode === "whatif") viewer.showSpots(f.spots || []);
  } catch {
    // best spots are a help, not a must
  }
};

viewer.onDrag = async (id, at, phase, e) => {
  const p = partOf(id);
  const ask = (pending = api(`/api/boards/${S.current}/whatif/check`, { json: { part: id, ...at } }));
  let r;
  try {
    r = await ask;
  } catch (err) {
    tip.className = "drag-tip hidden";
    return showCard(`<h4>Simulate</h4>${esc(err.message)}`);
  }
  if (ask !== pending) return; // a newer check is on its way
  viewer.setGhostStatus(r.status);
  tip.className = `drag-tip ${r.status}${phase === "end" ? " hidden" : ""}`;
  tip.innerHTML = `<b>${esc(r.verdict)}</b> · ${num(r.temp_after_c)} °C`;
  if (e) viewer.onDragMove(e);
  const temp =
    r.temp_before_c != null ? `${num(r.temp_before_c)} → ${num(r.temp_after_c)} °C` : `${num(r.temp_after_c)} °C`;
  const a = r.area;
  const area = a
    ? `<p class="ba"><span>Frees <b>${num(a.freed_mm2, 0)} mm²</b> where it was</span><span>Takes <b>${num(a.takes_free_mm2, 0)} mm²</b> of available area here</span>
       <span>Largest open area <b>${num(a.largest_free_before_mm2, 0)}</b> → <b>${num(a.largest_free_after_mm2, 0)} mm²</b></span></p>`
    : "";
  const canApply = phase === "end" && r.status !== "fail" && S.data.has_photo;
  showCard(`<h4>#${id} ${esc(p.name || p.type)} at x ${num(r.x_mm)}, y ${num(r.y_mm)} mm: <span class="verdict ${r.status}">${esc(r.verdict)}</span></h4>
    Moved ${num(r.moved_mm)} mm; temperature at new location ${temp}.${area}
    <ul class="checks">${r.checks.map((c) => `<li class="${c.status}"><b>${esc(c.name)}:</b> ${esc(c.text)}</li>`).join("")}</ul>
    ${phase === "end" ? `<div class="acts">${canApply ? `<button class="btn sm primary" data-apply="${id}" data-x="${r.x_mm}" data-y="${r.y_mm}">Apply this placement</button>` : ""}<button class="btn sm" data-reset>Revert</button></div>` : ""}`);
};

// ------------------------------------------------------------------ buttons inside the card
card.addEventListener("click", async (e) => {
  const t = e.target.closest("button");
  if (!t) return;
  if (t.dataset.rules !== undefined) return rulesModal();
  if (t.dataset.closeCard !== undefined) return showCard("");
  if (t.dataset.info) return showDetail(+t.dataset.info);
  if (t.dataset.reset !== undefined) {
    viewer.clearGhost();
    viewer.showSpots([]);
    return showPlacement();
  }
  if (t.dataset.apply) {
    showBusy("Moving the component and regenerating the twin…");
    try {
      await api(`/api/boards/${S.current}/whatif/apply`, {
        json: { part: +t.dataset.apply, x_mm: +t.dataset.x, y_mm: +t.dataset.y },
      });
      await selectBoard(S.current, true, true);
      toast("Component moved. New BOM version saved.");
      setMode("whatif");
    } catch (err) {
      toast(err.message, 5000);
    }
    hideBusy();
  }
});

document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && viewer.mode !== "orbit" && !document.querySelector(".modal-bg")) setMode("orbit");
});
