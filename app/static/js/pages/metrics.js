// Metrics: AI cost and usage across the app, and every run's quality, accuracy, cost and time, compared
// apple to apple across models and over time.
import { api } from "../core/api.js";
import { $, $$, crumbs, esc, money, num, pct, secs } from "../core/dom.js";
import { onPage } from "../core/router.js";

const root = $("#metrics-page");
// categorical slots in fixed order (validated palette); a model keeps its colour while the page is open
const SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17"];
const METRICS = {
  f1: { label: "Accuracy (F1)", get: (r) => r.accuracy?.f1, fmt: pct, max: 1 },
  confidence: { label: "Average confidence", get: (r) => r.quality.avg_confidence, fmt: pct, max: 1 },
  parts: { label: "Components detected", get: (r) => r.quality.parts, fmt: (v) => num(v, 0) },
  cost: { label: "AI cost per run", get: (r) => r.cost_usd, fmt: money },
  time: { label: "Analysis time", get: (r) => r.analysis_sec, fmt: secs },
};
const state = { metric: "f1", data: null, month: null };

function chart(runs, models, metric) {
  const m = METRICS[metric];
  const pts = runs.map((r, i) => ({ r, i, v: m.get(r) })).filter((p) => p.v != null);
  if (!pts.length) return `<p class="note">No run has a value for ${esc(m.label.toLowerCase())} yet.</p>`;
  const W = 1100,
    H = 220,
    L = 52,
    R = 12,
    T = 12,
    B = 28;
  const ymax = m.max || Math.max(...pts.map((p) => p.v)) * 1.15 || 1;
  const x = (i) => L + (runs.length === 1 ? (W - L - R) / 2 : (i * (W - L - R)) / (runs.length - 1));
  const y = (v) => T + (H - T - B) * (1 - v / ymax);
  const ticks = [0, 0.25, 0.5, 0.75, 1].map((k) => k * ymax);
  let svg = `<svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(m.label)} for each run, by model">`;
  svg += ticks
    .map(
      (t) =>
        `<line class="axis" x1="${L}" x2="${W - R}" y1="${y(t)}" y2="${y(t)}" stroke-dasharray="${t ? "2 4" : ""}"/><text x="${L - 6}" y="${y(t) + 4}" text-anchor="end">${esc(m.fmt(t))}</text>`,
    )
    .join("");
  models.forEach((model, k) => {
    const mine = pts.filter((p) => (p.r.model || "unknown") === model);
    if (!mine.length) return;
    const c = SERIES[k % SERIES.length];
    if (mine.length > 1)
      svg += `<polyline class="series" stroke="${c}" points="${mine.map((p) => `${x(p.i)},${y(p.v)}`).join(" ")}"/>`;
    svg += mine
      .map(
        (p) =>
          `<circle class="dot" cx="${x(p.i)}" cy="${y(p.v)}" r="5" fill="${c}"><title>${esc(p.r.name)}\n${esc(model)}: ${esc(m.fmt(p.v))}\n${new Date(p.r.created * 1000).toLocaleString()}</title></circle>`,
      )
      .join("");
  });
  svg += `<text x="${L}" y="${H - 6}">oldest run</text><text x="${W - R}" y="${H - 6}" text-anchor="end">newest run</text></svg>`;
  const legend = models
    .map((mo, k) => `<span><i style="background:${SERIES[k % SERIES.length]}"></i>${esc(mo)}</span>`)
    .join("");
  return svg + `<div class="chart-legend">${legend}</div>`;
}

function render() {
  const { usage, runs, models } = state.data;
  const t = usage.totals;
  const modelNames = models.map((m) => m.model);
  const m = state.month;
  const month = m
    ? `<section class="card mt-month"><div class="mt-month-h"><h3>This month</h3><span>${esc(m.label)}</span></div><div class="mt-stats">
        <div><b>${num(m.boards, 0)}</b><span>PCBs</span></div><div><b>${num(m.parts, 0)}</b><span>Components analyzed</span></div>
        <div><b>${m.coverage != null ? `${Math.round(m.coverage * 100)}%` : "–"}</b><span>Avg. detection coverage</span></div>
        <div><b>$${m.ai_cost.toFixed(2)}</b><span>AI spend</span></div></div></section>`
    : "";
  root.innerHTML = `
    <div class="page-head"><div><h1>Metrics</h1>
      </div></div>${month}    <div class="kpis">
      <div class="kpi"><b>${runs.length}</b><span>Analysis runs</span></div>
      <div class="kpi"><b>${money(t.cost_usd)}</b><span>Total AI cost</span></div>
      <div class="kpi"><b>${money(usage.avg_cost_per_board_usd)}</b><span>Average cost per PCB</span></div>
      <div class="kpi"><b>${pct(t.cache_hit_rate)}</b><span>Cache hit rate</span></div>
      <div class="kpi"><b style="color:${t.errors ? "var(--fail)" : "inherit"}">${pct(t.error_rate)}</b><span>Failure rate (${t.retries} retries)</span></div>
    </div>
    <section class="card" style="margin-top:16px">
      <div class="row" style="justify-content:space-between"><h3>Runs over time</h3>
        <div class="seg metric-pick" role="group" aria-label="Measure">${Object.entries(METRICS)
          .map(([k, v]) => `<button data-m="${k}" class="${k === state.metric ? "on" : ""}">${v.label}</button>`)
          .join("")}</div></div>
      ${chart(runs, modelNames, state.metric)}
    </section>
    <section class="card" style="margin-top:16px"><h3>By model</h3><div class="tblwrap" style="margin-top:8px"><table class="tbl">
      <tr><th>Model</th><th class="num">Runs</th><th class="num">Components detected</th><th class="num">Confidence</th><th class="num">Coverage</th><th class="num">Accuracy (F1)</th><th class="num">Cost per run</th><th class="num">Time per run</th></tr>
      ${models.map((m) => `<tr><td>${esc(m.model)}</td><td class="num">${m.runs}</td><td class="num">${num(m.avg_parts, 0)}</td><td class="num">${pct(m.avg_confidence)}</td><td class="num">${pct(m.avg_coverage)}</td><td class="num">${pct(m.avg_f1)}</td><td class="num">${money(m.avg_cost_usd)}</td><td class="num">${secs(m.avg_sec)}</td></tr>`).join("")}
    </table></div><p class="note">Accuracy is shown for PCBs with ground truth (the sample project includes one; set your own in Capture &amp; edit).</p></section>
    <section class="card" style="margin-top:16px"><h3>All runs</h3><div class="tblwrap" style="margin-top:8px;max-height:420px"><table class="tbl">
      <tr><th>PCB</th><th>Model</th><th>When</th><th class="num">Components</th><th class="num">Confidence</th><th class="num">F1</th><th class="num">Cost</th><th class="num">Time</th><th></th></tr>
      ${[...runs]
        .reverse()
        .map(
          (
            r,
          ) => `<tr><td><a href="#/twin/${r.id}">${esc(r.name)}</a></td><td>${esc(r.model || "–")}</td><td>${new Date(r.created * 1000).toLocaleDateString()}</td><td class="num">${r.quality.parts}</td><td class="num">${pct(r.quality.avg_confidence)}</td><td class="num">${pct(r.accuracy?.f1)}</td><td class="num">${money(r.cost_usd)}</td><td class="num">${secs(r.analysis_sec)}</td>
        <td>${r.run_of ? `<a href="#/compare?a=${r.run_of}&b=${r.id}">compare with the first run</a>` : ""}</td></tr>`,
        )
        .join("")}
    </table></div></section>
    <section class="card" style="margin-top:16px"><h3>AI calls by model and job</h3><div class="tblwrap" style="margin-top:8px"><table class="tbl">
      <tr><th>Model</th><th>Job</th><th class="num">Calls</th><th class="num">Cached</th><th class="num">Failed</th><th class="num">Tokens in</th><th class="num">Tokens out</th><th class="num">Avg time</th><th class="num">Cost</th></tr>
      ${usage.by_model.map((r) => `<tr><td>${esc(r.model)}</td><td>${esc(r.kind)}</td><td class="num">${r.calls}</td><td class="num">${r.cached}</td><td class="num">${r.errors}</td><td class="num">${(r.tokens_in || 0).toLocaleString()}</td><td class="num">${(r.tokens_out || 0).toLocaleString()}</td><td class="num">${r.avg_call_sec != null ? r.avg_call_sec + " s" : "–"}</td><td class="num">${money(r.cost_usd)}</td></tr>`).join("") || '<tr><td colspan="9" class="note">No AI calls yet.</td></tr>'}
    </table></div></section>`;
  $$("[data-m]", root).forEach(
    (b) =>
      (b.onclick = () => {
        state.metric = b.dataset.m;
        render();
      }),
  );
}

onPage("metrics", async () => {
  crumbs([["Metrics"]]);
  root.innerHTML = '<p class="note">Loading metrics…</p>';
  try {
    const [data, home] = await Promise.all([api("/api/metrics/overview"), api("/api/home").catch(() => null)]);
    state.data = data;
    state.month = home?.month || null;
    if (!state.data.runs.some((r) => r.accuracy)) state.metric = "confidence";
    render();
  } catch (e) {
    root.innerHTML = `<p class="note">Couldn't load metrics: ${esc(e.message)}</p>`;
  }
});
