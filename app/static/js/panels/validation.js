// Validation tab: how complete and reliable the extraction is, and AI usage.
import { api } from "../core/api.js";
import { $, esc, num, pct, toast } from "../core/dom.js";
import { S } from "../core/state.js";
import { ctab } from "../features/board-view.js";
import { showLowConfidence } from "../features/photo-panel.js";

const money = (v) => (v == null ? "–" : "$" + (v > 0 && v < 0.01 ? v.toFixed(4) : v.toFixed(3)));
const secs = (v) =>
  v == null ? "–" : v < 60 ? `${Math.round(v)} s` : `${Math.floor(v / 60)} min ${Math.round(v % 60)} s`;
const tokens = (a, b) => `${(a || 0).toLocaleString()} / ${(b || 0).toLocaleString()}`;
const health = (u) =>
  `${pct(u.cache_hit_rate)} from cache · ${u.errors ? `<span style="color:var(--fail)">${u.errors} failed</span>` : "0 failed"} · ${u.retries} retries`;

/** Cost, tokens and time for the open board. */
function boardCost(b) {
  if (!b.calls && b.analysis_sec == null) return "";
  return `<h4 class="sec">Cost and time to analyze this PCB</h4><div class="kpis">
    <div class="kpi"><b>${money(b.cost_usd)}</b><span>AI cost</span></div>
    <div class="kpi"><b>${secs(b.analysis_sec)}</b><span>analysis time</span></div>
    <div class="kpi"><b>${money(b.cost_per_named_part_usd)}</b><span>per named part</span></div></div>
    <table class="spec" style="margin-top:12px">
      <tr><td>AI calls</td><td>${b.calls} · ${health(b)}</td></tr>
      <tr><td>Tokens in / out</td><td>${tokens(b.tokens_in, b.tokens_out)}</td></tr>
      <tr><td>AI time</td><td>${secs(b.ai_sec)} in total · ${b.avg_call_sec != null ? b.avg_call_sec + " s" : "–"} per call</td></tr>
    </table>`;
}

/** AI usage across every board and chat. */
function appUsage(m) {
  const t = m.totals;
  if (!t.calls) return "";
  let h = `<h4 class="sec">AI usage (all PCBs and chats)</h4><div class="kpis">
    <div class="kpi"><b>${money(t.cost_usd)}</b><span>total AI cost</span></div>
    <div class="kpi"><b>${money(m.avg_cost_per_board_usd)}</b><span>average per PCB</span></div>
    <div class="kpi"><b>${pct(t.cache_hit_rate)}</b><span>calls from cache (free)</span></div></div>
    <p class="note">${t.calls} calls · ${tokens(t.tokens_in, t.tokens_out)} tokens in / out · ${health(t)}${t.errors ? " · lower ML_AI_PARALLEL in .env if calls are rate-limited" : ""}</p>`;
  h +=
    `<table class="tbl"><tr><th>Model</th><th>Job</th><th>Calls</th><th>Cached</th><th>Failed</th><th>Tokens in/out</th><th>Avg time</th><th>Cost</th></tr>` +
    m.by_model
      .map(
        (r) =>
          `<tr><td>${esc(r.model)}</td><td>${esc(r.kind)}</td><td>${r.calls}</td><td>${r.cached}</td><td>${r.errors}</td><td>${tokens(r.tokens_in, r.tokens_out)}</td><td>${r.avg_call_sec != null ? r.avg_call_sec + " s" : "–"}</td><td>${money(r.cost_usd)}</td></tr>`,
      )
      .join("") +
    "</table>";
  if (m.boards.length)
    h +=
      `<h4 class="sec">Cost per PCB (analysis)</h4><table class="tbl"><tr><th>PCB</th><th>Calls</th><th>Analysis time</th><th>Named parts</th><th>Per part</th><th>Cost</th></tr>` +
      m.boards
        .map(
          (b) =>
            `<tr><td>${esc(b.name)}</td><td>${b.calls}</td><td>${secs(b.analysis_sec)}</td><td>${b.named_parts ?? "–"}</td><td>${money(b.cost_per_named_part_usd)}</td><td>${money(b.cost_usd)}</td></tr>`,
        )
        .join("") +
      "</table>";
  if (m.chats.length)
    h +=
      `<h4 class="sec">Cost per chat</h4><table class="tbl"><tr><th>Chat</th><th>Answers</th><th>AI calls</th><th>Per answer</th><th>Cost</th></tr>` +
      m.chats
        .map(
          (c) =>
            `<tr><td>${esc(c.title)}</td><td>${c.answers}</td><td>${c.calls}</td><td>${money(c.cost_per_answer_usd)}</td><td>${money(c.cost_usd)}</td></tr>`,
        )
        .join("") +
      "</table>";
  return h;
}

/** Accuracy against the answer key, and the other runs of this board with a "run again" control. */
function accuracyAndRuns(runs) {
  const me = runs.find((r) => r.id === S.current);
  let h = "";
  if (me?.accuracy) {
    const a = me.accuracy;
    h += `<h4 class="sec">Accuracy against the answer key</h4><div class="kpis">
      <div class="kpi"><b>${pct(a.precision)}</b><span>precision: found parts that are real</span></div>
      <div class="kpi"><b>${pct(a.recall)}</b><span>recall: real parts found</span></div>
      <div class="kpi"><b>${pct(a.f1)}</b><span>F1 score</span></div>
      <div class="kpi"><b>${pct(a.naming)}</b><span>named correctly</span></div></div>
      <p class="note">${a.matched} of ${a.truth} parts in the answer key matched (${esc(a.truth_source)}).</p>`;
  } else if (S.data.source === "photo") {
    h += `<p class="note">No answer key yet. Check the parts in <b>Photo &amp; edit</b>, then choose <b>Save as answer key</b> to score every AI run of this PCB.</p>`;
  }
  if (S.data.source === "photo") {
    const models = (S.status?.detect_models || []).map(
      (m) =>
        `<option value="${esc(m.model)}" ${m.ready ? "" : "disabled"}>${esc(m.label)}${m.ready ? "" : " (no key)"}</option>`,
    );
    h += `<h4 class="sec">Runs of this PCB (${runs.length})</h4>
      <div class="row"><select id="v-model" aria-label="AI model">${models.join("")}</select><button class="btn sm" id="v-rerun">Run again</button></div>
      ${runs.length > 1 ? `<p class="note"><a href="#/compare?a=${runs[0].id}&b=${runs.at(-1).id}">Compare the first and the latest run part by part</a></p>` : ""}`;
  }
  return h;
}

async function rerun() {
  try {
    const model = S.data.note === "demo" ? null : $("#v-model").value;
    const r = await api(`/api/boards/${S.current}/rerun`, { json: { model } });
    S.wanted = r.id;
    toast("Running the analysis again. The new run opens when it is ready.");
    const { refresh } = await import("../features/boards.js");
    refresh();
  } catch (e) {
    toast(e.message);
  }
}

// Validation
export async function drawValidation() {
  const el = $("#valid");
  if (!S.data) {
    el.innerHTML = '<p class="note">Open a PCB to see how complete and reliable its extraction is.</p>';
    return;
  }
  const sm = S.data.summary,
    v = sm.vision,
    sc = sm.score;
  let h = "";
  if (S.data.source === "photo" && v) {
    const low = S.data.parts.filter((p) => (p.confidence ?? 1) < 0.75).length;
    const core = [
      "cpu socket",
      "ram slot",
      "pcie x16 slot",
      "m.2 slot",
      "24-pin atx power connector",
      "cpu power connector",
      "chipset heatsink",
      "vrm heatsink",
      "i/o ports",
    ].filter((t) => !S.data.parts.some((p) => p.type === t));
    h += `<h4 class="sec">Extraction from the photo</h4><div class="kpis">
      <div class="kpi"><b>${v.found}</b><span>parts found</span></div><div class="kpi"><b>${v.identified}</b><span>named with confidence</span></div>
      <div class="kpi"><b>${v.n_est ? Math.round(v.n_est) : "–"}</b><span>estimated total on the board</span></div></div>
      <div style="margin-top:12px">Coverage <b>${pct(v.coverage)}</b><div class="meter"><i style="width:${(v.coverage || 0) * 100}%"></i></div></div>
      <div style="margin-top:8px">Extraction (found and named) <b>${pct(v.extraction)}</b><div class="meter"><i style="width:${(v.extraction || 0) * 100}%;background:var(--accent)"></i></div></div>
      <table class="spec" style="margin-top:12px">
        <tr><td>How it was checked</td><td>Two independent AI looks: the photo, then the photo rotated 90° with smaller tiles. Pass 1 found ${v.n1}, pass 2 found ${v.n2}, both found ${v.matched}. The total is a capture–recapture estimate from their overlap${v.reliable ? "" : " (few matches: treat it as rough)"}.</td></tr>
        ${v.verify ? `<tr><td>Close-up check</td><td>${v.verify.checked} uncertain parts were zoomed in and named again without our first guess: <b>${v.verify.confirmed} confirmed</b>, ${v.verify.renamed} renamed, ${v.verify.disputed} disagree (listed for review)${v.conf_before != null ? `. Mean confidence went from ${pct(v.conf_before)} to ${pct(v.mean_conf)}` : ""}.</td></tr>` : ""}
        <tr><td>Mean confidence</td><td>${pct(v.mean_conf)} · ${low} parts below 75% <a href="#" id="v-low">review them</a></td></tr>
        <tr><td>Scale</td><td>${esc(sm.scale?.how)} · ${num(sm.scale?.mm_per_px, 4)} mm per pixel</td></tr>
        <tr><td>Board</td><td>${num(sm.face_size_mm[0], 1)} × ${num(sm.face_size_mm[1], 1)} mm${sm.check?.form_factor ? " · " + esc(sm.check.form_factor) : ""}${sm.check?.brand ? " · " + esc(sm.check.brand + " " + (sm.check.model || "")) : ""}</td></tr>
        <tr><td>Core parts missing</td><td>${core.length ? core.map(esc).join(", ") : '<span class="pill ok">none</span>'}</td></tr>
        <tr><td>AI calls</td><td>${v.calls}${v.failed ? ` · <span style="color:var(--fail)">${v.failed} failed</span>` : ""}${S.settings.show_ai_names ? " · " + esc(v.model) : ""}</td></tr>
      </table><p class="note">Tiny dark parts can be missed by both looks, so the true total may be a little higher. Fix anything wrong in <b>Photo &amp; edit</b> — your corrections are saved.</p>`;
  } else {
    h += `<h4 class="sec">Extraction from the 3D file</h4><div class="kpis">
      <div class="kpi"><b>${sm.components}</b><span>parts on the main side</span></div><div class="kpi"><b>${sm.other_side_components ?? 0}</b><span>on the other side</span></div>
      <div class="kpi"><b>${sm.names_from_file ?? 0}/${sm.named_parts_in_file ?? 0}</b><span>named from the file</span></div></div>
      <table class="spec" style="margin-top:12px"><tr><td>Scan</td><td>${esc(sm.scanner)} · ${sm.points?.toLocaleString?.() ?? sm.points} points · spacing ${num(sm.point_spacing_mm, 3)} mm · noise ${num(sm.noise_mm, 3)} mm</td></tr>
      <tr><td>Pixel size</td><td>${num(sm.pixel_mm, 3)} mm</td></tr></table>`;
    if (sc)
      h += `<h4 class="sec">Accuracy against the answer key</h4><div class="kpis"><div class="kpi"><b>${sc.found}/${sc.parts_on_face}</b><span>parts found</span></div>
      <div class="kpi"><b>${num(sc.size_error_pct)}%</b><span>size error</span></div><div class="kpi"><b>${num(sc.free_space_iou_pct)}%</b><span>free-space match</span></div></div>`;
  }
  try {
    const [bm, m, runs] = await Promise.all([
      api(`/api/boards/${S.current}/metrics`),
      api("/api/metrics"),
      api(`/api/boards/${S.current}/runs`),
    ]);
    h += accuracyAndRuns(runs) + boardCost(bm) + appUsage(m);
  } catch (e) {}
  el.innerHTML = h;
  $("#v-rerun")?.addEventListener("click", rerun);
  $("#v-low")?.addEventListener("click", (e) => {
    e.preventDefault();
    ctab("photo");
    $("#ph-filter").value = "low";
    setTimeout(showLowConfidence, 300);
  });
}
