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

function showCard(html) {
  card.innerHTML = html;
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
$$("#modes [data-mode]").forEach((b) => (b.onclick = () => setMode(b.dataset.mode)));
$("#modes [data-checks]").onclick = () => runChecks();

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
const INTRO = `Drag any component to a new location. It snaps to whole millimeters, slides freely where it fits and resists collisions. Green boxes mark the optimal placements. Move several parts to build a scenario; the scorecard shows what each change does to the whole board.`;
const draft = new Map(); // the scenario being built: part id -> {id, x_mm, y_mm}
let lastScore = null;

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
    <p class="note">Placement rules: ${rules.length ? esc(rules.join(", ")) : "none set"}. <button class="link" data-rules>Edit rules</button></p>
    <div class="acts"><button class="btn sm" data-scenarios>Saved scenarios</button><button class="btn sm" data-checks>Run checks</button></div>`;
}
async function showPlacement() {
  showCard(`<h4>Simulate</h4>${INTRO}`);
  draft.clear();
  lastScore = null;
  viewer.clearPins();
  try {
    placement = await api(`/api/boards/${S.current}/placement`);
  } catch {
    placement = null; // the move checks still work without the summary
  }
  if (viewer.mode !== "whatif") return;
  viewer.showZones((placement?.rules.keepouts || []).map((k) => k.box).filter(Boolean));
  if (draft.size) return; // a scenario was put on the twin meanwhile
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
  const moves = [...[...draft.values()].filter((d) => d.id !== id), { id, x_mm: at.x_mm, y_mm: at.y_mm }];
  liveScore(moves);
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
  if (phase === "end") {
    draft.set(id, { id, x_mm: r.x_mm, y_mm: r.y_mm });
    viewer.pinGhost();
  }
  const several = draft.size > 1;
  const canApply = phase === "end" && r.status !== "fail" && S.data.has_photo && !several;
  showCard(`<h4>#${id} ${esc(p.name || p.type)} at x ${num(r.x_mm)}, y ${num(r.y_mm)} mm: <span class="verdict ${r.status}">${esc(r.verdict)}</span></h4>
    Moved ${num(r.moved_mm)} mm; temperature at new location ${temp}.${area}
    <ul class="checks">${r.checks.map((c) => `<li class="${c.status}"><b>${esc(c.name)}:</b> ${esc(c.text)}</li>`).join("")}</ul>
    <div id="wi-score">${scoreHtml(lastScore)}</div>
    ${
      phase === "end"
        ? `<div class="acts">${canApply ? `<button class="btn sm primary" data-apply="${id}" data-x="${r.x_mm}" data-y="${r.y_mm}">Apply this placement</button>` : ""}
          <button class="btn sm${several ? " primary" : ""}" data-save-scenario>Save as scenario</button><button class="btn sm" data-scenarios>Saved scenarios</button><button class="btn sm" data-reset>Revert${several ? " all" : ""}</button></div>`
        : ""
    }`);
};

// ------------------------------------------------------------------ live scorecard
let scoreBusy = false,
  scoreNext = null;
function liveScore(moves) {
  scoreNext = moves;
  if (!scoreBusy) pumpScore();
}
async function pumpScore() {
  // one request at a time; while dragging, only the latest position is scored
  if (!scoreNext) return;
  const moves = scoreNext;
  scoreNext = null;
  scoreBusy = true;
  try {
    lastScore = await api(`/api/boards/${S.current}/whatif/score`, { json: { moves } });
    const box = $("#wi-score");
    if (box) box.innerHTML = scoreHtml(lastScore);
  } catch {
    // the move checks above still tell the story
  }
  scoreBusy = false;
  if (scoreNext) pumpScore();
}

const VERDICT = { better: "Better", worse: "Worse", same: "No change" };
const OVERALL = { better: "Better overall", worse: "Worse overall", mixed: "Trade-off", same: "No change" };
const fmt = (v, unit) =>
  v == null ? "–" : `${num(v, unit === "mm²" ? 0 : 1)}${unit ? (unit === "%" ? "%" : ` ${unit}`) : ""}`;

function scoreHtml(sc) {
  if (!sc) return "";
  const moves =
    sc.parts.length > 1 ? `<p class="note">This scenario moves ${sc.parts.map((p) => `#${p.id}`).join(", ")}.</p>` : "";
  const news = sc.new_issues.length
    ? `<p class="note">New: ${sc.new_issues.map((i) => esc(i.text)).join("; ")}</p>`
    : "";
  const fixed = sc.fixed_issues.length
    ? `<p class="note">Clears: ${sc.fixed_issues.map((i) => esc(i.text)).join("; ")}</p>`
    : "";
  return `<div class="scorecard"><div class="sc-head"><b>Scorecard</b><span class="sc-tag ${sc.overall}">${OVERALL[sc.overall]}</span></div>
    <table>${sc.metrics
      .map(
        (m) =>
          `<tr class="${m.verdict}"><td>${esc(m.label)}</td><td class="num">${fmt(m.before, m.unit)}</td><td class="num">${fmt(m.after, m.unit)}</td><td><span class="sc-v ${m.verdict}">${VERDICT[m.verdict]}</span></td></tr>`,
      )
      .join("")}</table>${moves}${fixed}${news}</div>`;
}

// ------------------------------------------------------------------ scenarios
function saveScenarioModal() {
  if (!draft.size) return toast("Move a component first");
  modal(`<h3>Save as scenario</h3><p class="note">Keeps these ${draft.size} move${draft.size > 1 ? "s" : ""} so you can compare and apply them later. The twin itself doesn't change.</p>
    <div class="field"><label for="sc-name">Name</label><input id="sc-name" maxlength="60" placeholder="For example: CPU cooler zone"></div>
    <div class="field"><label for="sc-note">Note (optional)</label><input id="sc-note" maxlength="300"></div>
    <div class="acts"><button class="btn" data-close>Cancel</button><button class="btn primary" id="sc-save">Save scenario</button></div>`);
  $("#sc-name").focus();
  $("#sc-save").onclick = async () => {
    try {
      await api(`/api/boards/${S.current}/scenarios`, {
        json: { name: $("#sc-name").value, note: $("#sc-note").value, moves: [...draft.values()] },
      });
      closeModal();
      toast("Scenario saved");
    } catch (err) {
      toast(err.message, 5000);
    }
  };
}

async function scenariosModal() {
  modal('<h3>Scenarios</h3><p class="note">Scoring each scenario against the twin as it is now…</p>');
  let list;
  try {
    list = await api(`/api/boards/${S.current}/scenarios`);
  } catch (err) {
    return modal(
      `<h3>Scenarios</h3><p class="note">${esc(err.message)}</p><div class="acts"><button class="btn" data-close>Close</button></div>`,
    );
  }
  const key = (s, k) => s.after?.[k];
  const bg = modal(`<h3>Scenarios</h3>
    ${
      list.length
        ? `<p class="note">Each scenario is scored against the twin as it is now. Pick two or more to compare them side by side.</p>
      <div class="tblwrap" style="max-height:52vh"><table class="tbl sc-list"><tr><th></th><th>Scenario</th><th>Overall</th><th class="num">Hottest</th><th class="num">Over rating</th><th class="num">Free area</th><th class="num">Violations</th><th></th></tr>
      ${list
        .map(
          (
            s,
          ) => `<tr><td><input type="checkbox" value="${esc(s.id)}" aria-label="Compare ${esc(s.name)}" ${s.stale ? "disabled" : ""}></td>
          <td><b>${esc(s.name)}</b><div class="note">${s.moves.length} move${s.moves.length > 1 ? "s" : ""}, by ${esc(s.by)}, ${new Date(s.created * 1000).toLocaleDateString()}${s.stale ? `. ${esc(s.stale)}` : ""}</div>${s.note ? `<div class="note">${esc(s.note)}</div>` : ""}</td>
          <td>${s.overall ? `<span class="sc-tag ${s.overall}">${OVERALL[s.overall]}</span>` : "–"}</td>
          <td class="num">${fmt(key(s, "hottest_c"), "°C")}</td><td class="num">${fmt(key(s, "over_rating"), "")}</td><td class="num">${fmt(key(s, "free_pct"), "%")}</td><td class="num">${fmt(key(s, "violations"), "")}</td>
          <td class="sc-acts"><button class="btn ghost sm" data-show="${esc(s.id)}" ${s.stale ? "disabled" : ""}>Show</button>${S.data.has_photo && !s.stale ? `<button class="btn ghost sm" data-apply-sc="${esc(s.id)}">Apply</button>` : ""}<button class="btn ghost sm" data-del-sc="${esc(s.id)}" aria-label="Delete ${esc(s.name)}">Delete</button></td></tr>`,
        )
        .join("")}</table></div>`
        : '<p class="note">No scenarios yet. In Simulate, drag one or more components, then choose Save as scenario.</p>'
    }
    <div class="acts"><button class="btn" data-close>Close</button>${list.length > 1 ? '<button class="btn primary" id="sc-compare">Compare selected</button>' : ""}</div>`);
  bg.querySelector(".modal").classList.add("wide");
  const byId = (id) => list.find((s) => s.id === id);
  $("#sc-compare")?.addEventListener("click", () => {
    const ids = $$(".sc-list input:checked").map((i) => i.value);
    if (ids.length < 1) return toast("Pick at least one scenario");
    compareModal(ids);
  });
  $$("[data-show]", bg).forEach(
    (b) =>
      (b.onclick = () => {
        closeModal();
        showScenario(byId(b.dataset.show).moves);
      }),
  );
  $$("[data-del-sc]", bg).forEach(
    (b) =>
      (b.onclick = async () => {
        await api(`/api/boards/${S.current}/scenarios/${b.dataset.delSc}`, { method: "DELETE" });
        toast("Scenario deleted");
        scenariosModal();
      }),
  );
  $$("[data-apply-sc]", bg).forEach(
    (b) =>
      (b.onclick = async () => {
        const s = byId(b.dataset.applySc);
        closeModal();
        showBusy(`Applying “${s.name}” and regenerating the twin…`);
        try {
          await api(`/api/boards/${S.current}/scenarios/${s.id}/apply`, { method: "POST" });
          await selectBoard(S.current, true, true);
          toast("Scenario applied. New version saved.");
          setMode("whatif");
        } catch (err) {
          toast(err.message, 6000);
        }
        hideBusy();
      }),
  );
}

async function compareModal(ids) {
  const c = await api(`/api/boards/${S.current}/scenarios/compare`, { json: { ids } });
  const bg =
    modal(`<h3>Compare scenarios</h3><p class="note">The best value in each row is marked. Lower is better for heat and violations; higher is better for free area.</p>
    <div class="tblwrap"><table class="tbl sc-compare"><tr><th></th>${c.columns.map((col) => `<th class="num">${esc(col.name)}</th>`).join("")}</tr>
    ${c.rows
      .map(
        (r) =>
          `<tr><td>${esc(r.label)}</td>${r.values.map((v, i) => `<td class="num${r.best[i] ? " best" : ""}">${fmt(v, r.unit)}${r.best[i] ? ' <span class="sr">best</span>' : ""}</td>`).join("")}</tr>`,
      )
      .join("")}</table></div>
    <div class="acts"><button class="btn" id="cmp-back">Back to scenarios</button><button class="btn primary" data-close>Done</button></div>`);
  bg.querySelector(".modal").classList.add("wide");
  $("#cmp-back").onclick = scenariosModal;
}

/** Put a set of moves on the twin as the scenario being built, and score it. */
async function showScenario(moves) {
  if (viewer.mode !== "whatif") setMode("whatif");
  await new Promise((r) => setTimeout(r, 50));
  draft.clear();
  viewer.clearPins();
  for (const m of moves) {
    draft.set(m.id, m);
    viewer.ghostAtMm(m.id, m.x_mm, m.y_mm, "ok");
    viewer.pinGhost();
  }
  viewer.clearGhost();
  lastScore = await api(`/api/boards/${S.current}/whatif/score`, { json: { moves } }).catch(() => null);
  showCard(`<h4>Scenario on the twin</h4><p class="note">Blue boxes show where the parts would go.</p><div id="wi-score">${scoreHtml(lastScore)}</div>
    <div class="acts"><button class="btn sm" data-save-scenario>Save as scenario</button><button class="btn sm" data-scenarios>Saved scenarios</button><button class="btn sm" data-reset>Revert all</button></div>`);
}

// ------------------------------------------------------------------ virtual validation
const CHECK_LABEL = {
  heat_rating: "Heat vs rating",
  board_temp: "Board temperature",
  overlap: "Overlap",
  clearance: "Clearance",
  height: "Height limit",
  keepout: "Keep-out",
  edge: "Board edge",
  crowding: "Crowded zone",
};
const STATUS = { fail: "Fails", warn: "Warning", info: "Note" };

async function runChecks() {
  if (!S.current) return;
  modal(
    '<h3>Running checks</h3><p class="note">Checking heat, clearances, height, keep-outs and the board edge, then testing fixes on the twin…</p>',
  );
  let r;
  try {
    r = await api(`/api/boards/${S.current}/validation`, { json: {} });
  } catch (err) {
    return modal(
      `<h3>Checks</h3><p class="note">${esc(err.message)}</p><div class="acts"><button class="btn" data-close>Close</button></div>`,
    );
  }
  showChecks(r);
}

function showChecks(r) {
  const c = r.counts,
    sc = r.score;
  const main = r.issues.filter((i) => i.status !== "info"),
    notes = r.issues.filter((i) => i.status === "info");
  const ai = r.summary.by !== "Optwin checks";
  const flagged = r.summary.flags?.length;
  const item = (i) => {
    const cause = i.cause || {};
    const fix = i.fix;
    return `<li class="vcheck ${i.status}"><div class="vc-h"><span class="pill ${i.status}">${STATUS[i.status]}</span><span class="vc-k">${esc(CHECK_LABEL[i.check] || i.check)}</span></div>
      <p>${esc(i.text)}</p>
      ${cause.text || cause.history ? `<p class="note"><b>Why:</b> ${esc(cause.text || "")}${cause.history ? `${cause.text ? ". " : ""}${esc(cause.history.text)}` : ""}</p>` : ""}
      ${fix ? `<p class="note"><b>Fix, tested on the twin:</b> ${esc(fix.text)}</p>` : ""}
      <div class="acts left"><button class="btn ghost sm" data-show-parts="${i.parts.join(",")}">Show on twin</button>
        ${fix?.kind === "move" ? `<button class="btn ghost sm" data-try='${esc(JSON.stringify({ id: fix.part, x_mm: fix.x_mm, y_mm: fix.y_mm }))}'>Try the fix</button>` : ""}
        ${fix?.kind === "move" && S.data.has_photo ? `<button class="btn ghost sm" data-apply-fix='${esc(JSON.stringify({ part: fix.part, x_mm: fix.x_mm, y_mm: fix.y_mm }))}'>Apply the fix</button>` : ""}</div></li>`;
  };
  const bg =
    modal(`<div class="row" style="justify-content:space-between;align-items:flex-start"><div><h3>Design checks, v${r.version ?? "–"}</h3>
      <p class="note">${c.fail} failing, ${c.warn} warning${c.warn === 1 ? "" : "s"}, ${c.info} note${c.info === 1 ? "" : "s"}. Hottest point ${num(sc.hottest_c)} °C, ${num(sc.free_pct)}% of the board free. Ran in ${num(r.seconds)} s.</p></div>
      <a class="btn sm" href="/api/boards/${encodeURIComponent(r.board)}/validation/report" target="_blank" rel="noopener">Printable report</a></div>
    <div class="v-summary"><p>${esc(r.summary.text)}</p><p class="note">${ai ? `Summary written by ${S.settings.show_ai_names ? esc(r.summary.by) : "AI"} from the check results. ${flagged ? `${flagged} item${flagged > 1 ? "s" : ""} could not be verified against the twin and ${flagged > 1 ? "are" : "is"} marked.` : "Part ids, part numbers and temperatures in it were verified against the twin."}` : "Summary generated from the check results."}</p></div>
    ${main.length ? `<ul class="vc-list">${main.map(item).join("")}</ul>` : '<p class="ok-line">All checks pass.</p>'}
    ${notes.length ? `<details class="v-notes"><summary>${notes.length} note${notes.length > 1 ? "s" : ""}</summary><ul class="vc-list">${notes.map(item).join("")}</ul></details>` : ""}
    <div class="acts"><button class="btn" data-close>Close</button><button class="btn primary" id="v-again">Run again</button></div>`);
  bg.querySelector(".modal").classList.add("wide");
  $("#v-again").onclick = runChecks;
  $$("[data-show-parts]", bg).forEach(
    (b) =>
      (b.onclick = () => {
        const ids = b.dataset.showParts.split(",").filter(Boolean).map(Number);
        closeModal();
        if (!ids.length) return;
        viewer.apply({ highlight: ids, options: [] });
        viewer.focus(ids[0]);
      }),
  );
  $$("[data-try]", bg).forEach(
    (b) =>
      (b.onclick = () => {
        closeModal();
        showScenario([JSON.parse(b.dataset.try)]);
      }),
  );
  $$("[data-apply-fix]", bg).forEach(
    (b) =>
      (b.onclick = async () => {
        closeModal();
        showBusy("Applying the fix and regenerating the twin…");
        try {
          await api(`/api/boards/${S.current}/whatif/apply`, { json: JSON.parse(b.dataset.applyFix) });
          await selectBoard(S.current, true, true);
          toast("Fix applied. New version saved.");
        } catch (err) {
          toast(err.message, 6000);
        }
        hideBusy();
      }),
  );
}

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
  if (t.dataset.saveScenario !== undefined) return saveScenarioModal();
  if (t.dataset.scenarios !== undefined) return scenariosModal();
  if (t.dataset.checks !== undefined) return runChecks();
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
