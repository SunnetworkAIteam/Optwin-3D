// Part page: one part's full dashboard — 3D close-up, identity and part number, size, heat, sound, vibration,
// health, room around it, where else it fits, alternatives, neighbours, BOM fields and its own question box.
import { marked } from "../../vendor/marked.esm.js";
import { MiniViewer } from "../viewer.js";
import { api } from "../core/api.js";
import { $, $$, crumbs, esc, money, num, pct, toast } from "../core/dom.js";
import { go, onPage } from "../core/router.js";
import { S, session } from "../core/state.js";
import { guardLabel } from "../features/chat.js";
import { loadComments, onCommentsChange, partCommentsHtml, wireComments } from "../features/comments.js";

let mini = null;
const root = $("#part-page");

const pillFor = (c) => (c == null ? "" : c >= 0.75 ? "ok" : c >= 0.5 ? "warn" : "fail");
const healthColour = { good: "var(--ok)", watch: "var(--warn)", risk: "var(--fail)" };

export function identityCard(d) {
  const id = d.identity || {},
    bom = d.bom || {};
  const verified =
    d.verified === "confirmed"
      ? '<span class="pill ok">confirmed in a close-up</span>'
      : d.verified === "renamed"
        ? '<span class="pill warn">renamed after a close-up</span>'
        : d.verified === "disputed"
          ? `<span class="pill fail">close-up says ${esc(d.verify?.name || "?")}</span>`
          : "";
  return `<section class="card"><h3>Identity</h3>
    <table class="spec" style="margin-top:8px">
      <tr><td>Identified as</td><td><b>${esc(d.type)}</b>${d.role ? `<div class="note">${esc(d.role)}</div>` : ""}</td></tr>
      <tr><td>Confidence</td><td><span class="pill ${pillFor(d.confidence)}">${d.source === "you" ? "set manually" : d.source === "model file" ? "from 3D model metadata" : pct(d.confidence)}</span>
        ${d.seen === 2 ? ' <span class="pill ok">seen in both AI looks</span>' : ""} ${verified}</td></tr>
      ${d.marking ? `<tr><td>Marking</td><td>${esc(d.marking)}</td></tr>` : ""}
      <tr><td>Part number</td><td>${bom.mpn ? `<b>${esc(bom.mpn)}</b>` : "not yet identified"}${bom.manufacturer ? `, ${esc(bom.manufacturer)}` : ""}${id.description ? `<div class="note">${esc(id.description)}</div>` : ""}${id.source ? `<div class="note">${esc(id.source)}</div>` : ""}</td></tr>
      <tr><td>Pins and solder joints</td><td>${esc(d.solder_joints)}${d.mount ? `, ${esc(d.mount)}` : ""}</td></tr>
      <tr><td>Replaceable</td><td>${esc(d.replaceable || "–")}${d.why ? `<div class="note">${esc(d.why)}</div>` : ""}</td></tr>
    </table></section>`;
}

export function sizeCard(d) {
  return `<section class="card"><h3>Size and position</h3>
    <div class="stat-row" style="margin-top:12px">
      <div class="stat"><b>${num(d.size[0], 2)} × ${num(d.size[1], 2)}</b><span>width × length, mm</span></div>
      <div class="stat"><b>${num(d.size[2], 2)} mm</b><span>height${d.height_note ? `, ${esc(d.height_note)}` : ""}</span></div>
      <div class="stat"><b>${num(d.area_mm2, 0)} mm²</b><span>footprint (${esc(d.shape)})</span></div>
      <div class="stat"><b>${num(d.physics.perimeter_mm, 1)} mm</b><span>perimeter</span></div>
    </div>
    <table class="spec" style="margin-top:12px">
      <tr><td>Position</td><td>x ${num(d.x_mm)} mm, y ${num(d.y_mm)} mm from the bottom-left corner of the PCB</td></tr>
      <tr><td>Clearance</td><td>${num(d.edge_gap_mm)} mm to the PCB edge, ${num(d.nearest_gap_mm)} mm to the nearest component</td></tr>
    </table></section>`;
}

export function physicsCard(d) {
  const ph = d.physics,
    h = ph.health;
  const tempPct = ph.max_temp_c && ph.temp_c != null ? Math.min(100, (100 * ph.temp_c) / ph.max_temp_c) : 0;
  return `<section class="card"><h3>Heat, sound and vibration</h3>
    <div class="gauge" style="margin-top:12px">
      <div class="dial" style="background:conic-gradient(${healthColour[h.level]} ${h.score * 3.6}deg, var(--line-2) 0)"><span>${h.score}</span></div>
      <div><b>Health ${h.score} of 100: ${esc(h.level)}</b>
        <div class="note">${h.reasons.length ? h.reasons.map(esc).join("; ") : "Healthy thermal margin and high-confidence identification."}</div>
        ${h.life_years != null ? `<div class="note">Expected life at this temperature: about ${num(h.life_years)} years of continuous operation.</div>` : ""}</div>
    </div>
    <table class="spec" style="margin-top:12px">
      <tr><td>Temperature</td><td><b>${num(ph.temp_c)} °C</b>${ph.max_temp_c ? ` of ${num(ph.max_temp_c)} °C rated` : ""}<div class="meter"><i style="width:${tempPct}%;background:${tempPct > 90 ? "var(--fail)" : tempPct > 75 ? "var(--warn)" : "var(--ok)"}"></i></div></td></tr>
      <tr><td>Heat</td><td>${num(ph.heat_w)} W${ph.heat_range_w ? ` (typical ${ph.heat_range_w[0]}–${ph.heat_range_w[1]} W)` : ""}</td></tr>
      <tr><td>Sound</td><td>${ph.noise_dba ? `about ${num(ph.noise_dba)} dBA at 30 cm, ${esc(ph.noise_source || "")}` : "silent"}</td></tr>
      <tr><td>Vibration</td><td>${esc(ph.vibration)}${ph.vibration_source ? `, ${esc(ph.vibration_source)}` : ""}</td></tr>
      ${ph.sensitive_to?.length ? `<tr><td>Sensitive to</td><td>${ph.sensitive_to.map(esc).join(", ")}</td></tr>` : ""}
    </table>
    <p class="note">Estimated from typical values for this component type and the PCB's thermal map. Replace them with datasheet values in the Library tab.</p></section>`;
}

export function fitsCard(f) {
  const room = f.room || {};
  const spots = f.spots || [];
  return `<section class="card"><h3>Clearance and alternative placements</h3>
    <div class="two-col" style="margin-top:12px">
      <div class="room" aria-label="Clearance on each side">
        <span style="grid-column:2;grid-row:1">${num(room.up)} mm</span>
        <span style="grid-column:1;grid-row:2">${num(room.left)} mm</span>
        <span class="me">this component</span>
        <span style="grid-column:3;grid-row:2">${num(room.right)} mm</span>
        <span style="grid-column:2;grid-row:3">${num(room.down)} mm</span>
      </div>
      <div><p class="note" style="margin-top:0">${num(room.free_mm2_within_10mm, 0)} mm² of available area within 10 mm.</p>
        ${
          spots.length
            ? `<ol style="margin:0;padding-left:18px">${spots.map((s) => `<li>x ${num(s.x_mm)}, y ${num(s.y_mm)} mm: <span class="pill ${s.status === "fail" ? "fail" : s.status === "warn" ? "warn" : "ok"}">${s.status === "ok" || s.status === "info" ? "fits" : s.status === "warn" ? "fits with warnings" : "does not fit"}</span>, about ${num(s.temp_after_c, 0)} °C</li>`).join("")}</ol>
          <button class="btn sm" data-a="spots" style="margin-top:8px">Show on the PCB</button>`
            : '<p class="note">No other available location on this PCB is large enough.</p>'
        }
        ${f.swaps?.length ? `<p class="note">${f.swaps.length} of ${f.swaps_total} alternatives fit in its current location.</p>` : ""}
      </div>
    </div></section>`;
}

export function altsCard(a) {
  if (!a || !a.rows?.length) return "";
  const cls = { yes: "ok", "possible with changes": "warn", no: "fail" };
  return `<section class="card wide"><h3>Alternatives</h3><div class="tblwrap" style="margin-top:8px"><table class="tbl">
    <tr><th>Component</th><th>Size mm</th><th class="num">Area saved</th><th class="num">Height change</th><th class="num">Est. °C</th><th>Verdict</th></tr>
    ${a.rows
      .map(
        (
          x,
        ) => `<tr><td><b>${esc(x.name)}</b><div class="note">${esc(x.vendor)}${x.notes ? `, ${esc(x.notes)}` : ""}</div>${x.problems.length ? `<div class="note" style="color:var(--warn)">${x.problems.map(esc).join("<br>")}</div>` : ""}</td>
        <td>${esc(x.size)}</td><td class="num">${x.area_saved_mm2 > 0 ? "+" : ""}${num(x.area_saved_mm2, 0)} mm²</td><td class="num">${x.height_change_mm > 0 ? "+" : ""}${num(x.height_change_mm)} mm</td>
        <td class="num">${num(x.T_new, 0)}</td><td><span class="pill ${cls[x.answer]}">${esc(x.answer)}</span></td></tr>`,
      )
      .join("")}</table></div></section>`;
}

function bomCard(d) {
  const b = d.bom;
  const field = (k, label, value, type = "text") =>
    `<div class="field"><label for="pb-${k}">${label}</label><input id="pb-${k}" data-k="${k}" type="${type}" value="${esc(value ?? "")}" ${type === "number" ? 'step="1" min="0"' : ""}></div>`;
  return `<section class="card"><h3>BOM details</h3><div class="two-col" style="margin-top:10px;gap:0 12px">
    ${field("mpn", "Part number", b.mpn)}${field("manufacturer", "Manufacturer", b.manufacturer)}</div>
    ${field("notes", "Notes", b.notes)}<p class="note">Changes are saved automatically and reflected on the BOM page.</p></section>`;
}

export function neighboursCard(d) {
  return `<section class="card"><h3>Neighboring components and history</h3>
    ${d.neighbours.length ? `<p style="margin:10px 0 0">${d.neighbours.map((n) => `<a href="#/part/${S.current}/${n.id}">#${n.id} ${esc(n.ref || n.type)}</a> ${n.dist_mm} mm`).join(", ")}</p>` : '<p class="note">No components within 6 mm.</p>'}
    <h4 class="sec">Edit history</h4>
    ${d.history.length ? `<ul style="margin:0;padding-left:18px">${d.history.map((h) => `<li>${esc(h.field)}: ${esc(h.value || "removed")} <span class="note">${new Date(h.created * 1000).toLocaleString()}</span></li>`).join("")}</ul>` : '<p class="note">No edits yet.</p>'}</section>`;
}

function askCard(d) {
  return `<section class="card wide"><h3>Ask about this component</h3>
    <form id="part-ask" class="row" style="margin-top:10px"><input id="part-q" placeholder="For example: Can this be replaced with a smaller alternative?" aria-label="Question about this component"><button class="btn primary">Ask</button></form>
    <div id="part-answer"></div></section>`;
}

async function render({ board, part }) {
  if (!board || part == null) return go("/boards");
  const b = S.boards.find((x) => x.id === board);
  root.innerHTML = '<p class="note">Loading component…</p>';
  let d;
  try {
    d = await api(`/api/boards/${board}/parts/${part}/page`);
  } catch (e) {
    root.innerHTML = `<p class="note">Couldn't open this component: ${esc(e.message)}. <a href="#/twin/${board}">Back to the digital twin</a></p>`;
    return;
  }
  if (S.current !== board) {
    const { selectBoard } = await import("../features/board-view.js");
    selectBoard(board, true);
  }
  crumbs([["Workspace", "#/boards"], [b?.name || d.board_name, `#/twin/${board}`], [`#${d.id} ${d.name}`]]);
  const i = d.ids.indexOf(d.id);
  const prev = d.ids[(i - 1 + d.ids.length) % d.ids.length],
    next = d.ids[(i + 1) % d.ids.length];
  root.innerHTML = `
    <div class="part-head">
      <h1>#${d.id} ${esc(d.ref || "")} ${esc(d.name)}<small>${esc(d.type)}${d.role ? `, ${esc(d.role)}` : ""}</small></h1>
      <div class="step-nav">
        <a class="btn" href="#/part/${board}/${prev}" title="Previous component">Previous</a><a class="btn" href="#/part/${board}/${next}" title="Next component">Next</a>
        <button class="btn primary" data-a="twin">View on twin</button></div>
    </div>
    <div class="part-grid">
      <div style="display:grid;gap:16px">
        <div class="part-view" id="part-3d"></div>
        ${d.has_crop ? `<figure class="part-photo-fig"><img class="part-photo" src="/api/boards/${board}/parts/${d.id}/crop.jpg?context=1&enhanced=1" alt="Enhanced close-up of the component from the PCB capture"><figcaption class="note">Enhanced view; component shown inside the gold frame. Measurements use the original.</figcaption></figure>` : ""}
        ${sizeCard(d)}
      </div>
      <div style="display:grid;gap:16px">${identityCard(d)}${physicsCard(d)}</div>
      <div id="prov-slot" class="wide"></div>
      <div id="fits-slot" class="wide"><section class="card"><p class="note">Calculating surrounding clearance…</p></section></div>
      <div id="alts-slot" class="wide"></div>
      ${bomCard(d)}${neighboursCard(d)}
      <div class="wide"><h3 class="sec-h">Comments</h3><div id="part-comments"></div></div>
      ${askCard(d)}
    </div>`;
  partId = d.id;
  await loadComments(board);
  $("#part-comments").innerHTML = partCommentsHtml(d.id);
  if (!mini) mini = new MiniViewer($("#part-3d"));
  else mini.attach($("#part-3d"));
  mini.show(
    { size: d.size, shape: d.shape, type: d.type },
    d.has_crop ? `/api/boards/${board}/parts/${d.id}/crop.jpg` : null,
  );
  wire(d, board);
  api(`/api/boards/${board}/parts/${d.id}/provenance`)
    .then((prov) => {
      if ($("#prov-slot") && partId === d.id) $("#prov-slot").innerHTML = provenanceCard(prov);
    })
    .catch(() => {});
  const [f, alts] = await Promise.all([
    api(`/api/boards/${board}/parts/${d.id}/fits`).catch(() => null),
    d.alternatives ? api(`/api/boards/${board}/parts/${d.id}/alternatives`).catch(() => null) : null,
  ]);
  if (f) {
    $("#fits-slot").innerHTML = fitsCard(f);
    $("#fits-slot [data-a=spots]")?.addEventListener("click", async () => {
      go(`/twin/${board}`);
      const { viewer } = await import("../core/state.js");
      setTimeout(() => {
        viewer.apply({ highlight: [d.id], options: [] });
        viewer.showSpots(f.spots);
      }, 400);
    });
  }
  if (alts) $("#alts-slot").innerHTML = altsCard(alts);
}

const SOURCE = {
  you: "Your edit",
  capture: "Measured from capture",
  "capture AI": "AI, from the capture",
  "model file": "3D model file",
  "heat model": "Heat model",
  "part library": "Part library",
  "price list": "Price list",
  measured: "Measured",
  estimate: "Typical value",
};

/** Where each number on this part came from: the capture, the AI run, the heat model, the library or a person. */
export function provenanceCard(p) {
  const when = (t) =>
    new Date(t * 1000).toLocaleString("en-US", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
  const run = p.ai_run?.calls
    ? `<p class="note">Found by ${esc(p.ai_run.models.join(", "))} in ${p.ai_run.calls} AI call${p.ai_run.calls === 1 ? "" : "s"}: ${(p.ai_run.tokens_in + p.ai_run.tokens_out).toLocaleString("en-US")} tokens, ${money(p.ai_run.cost_usd)}. Current version: v${p.version ?? "–"}.</p>`
    : `<p class="note">Current version: v${p.version ?? "–"}.</p>`;
  return `<section class="card prov"><h3>Where these numbers come from</h3>${run}
    <div class="tblwrap"><table class="tbl"><tr><th>Field</th><th>Value</th><th>Source</th><th>How we got it</th></tr>
    ${p.items
      .map(
        (
          i,
        ) => `<tr><td>${esc(i.field)}</td><td><b>${i.field === "Unit cost" && typeof i.value === "number" ? money(i.value) : esc(String(i.value ?? "–"))}</b></td>
        <td><span class="pill src-${esc(String(i.source).replace(/\s+/g, "-"))}">${esc(SOURCE[i.source] || String(i.source).replace(/^./, (ch) => ch.toUpperCase()))}</span></td>
        <td>${esc(i.detail || "")}${i.change ? `<div class="note">Last changed by ${esc(i.change.who)}, ${when(i.change.when)}${i.change.version ? `, v${i.change.version}` : ""}</div>` : ""}</td></tr>`,
      )
      .join("")}</table></div></section>`;
}

let partId = null;
wireComments($("#part-page"), () => partId);
onCommentsChange(() => {
  const box = $("#part-comments");
  if (box && partId != null) box.innerHTML = partCommentsHtml(partId);
});

function wire(d, board) {
  $("[data-a=twin]", root).onclick = async () => {
    go(`/twin/${board}`);
    const { showDetail } = await import("../features/detail.js");
    const { viewer } = await import("../core/state.js");
    setTimeout(() => {
      viewer.focus(d.id);
      showDetail(d.id);
    }, 400);
  };
  $$("input[data-k]", root).forEach(
    (inp) =>
      (inp.onchange = async () => {
        try {
          await api(`/api/boards/${board}/bom-page/${d.id}`, {
            method: "PATCH",
            json: { field: inp.dataset.k, value: inp.value },
          });
          toast("Component updated");
        } catch (e) {
          toast(e.message);
        }
      }),
  );
  $("#part-ask").onsubmit = async (e) => {
    e.preventDefault();
    const q = $("#part-q").value.trim();
    if (!q) return;
    $("#part-answer").innerHTML = '<p class="note">Thinking…</p>';
    try {
      const r = await api("/api/chat", { json: { message: q, session: session.id, board, part: d.id } });
      const note = guardLabel(r.guard, r.by);
      $("#part-answer").innerHTML =
        `<div class="msg bot" style="max-width:none;margin-top:10px">${marked.parse(r.text || "")}${note ? `<div class="by">${esc(note)}</div>` : ""}</div>`;
    } catch (err) {
      $("#part-answer").innerHTML = `<p class="note">${esc(err.message)}</p>`;
    }
  };
}

onPage("part", render);
