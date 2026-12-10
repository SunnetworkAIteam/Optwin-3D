// The living BOM: every change to the twin saves a version. This panel shows the timeline (how parts, BOM lines,
// free area and the hottest point changed over the versions), the list of versions, what changed in the one you
// pick against an earlier one, and lets you name a version as a variant ("Variant B") to keep and compare.
import { api } from "../core/api.js";
import { $, esc, money, num, toast } from "../core/dom.js";

let state = { board: null, list: [], pick: null, base: null };

function when(t) {
  return new Date(t * 1000).toLocaleString("en-US", {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

/** A small line chart of one number across the versions. */
function spark(list, key, label, fmt) {
  const vals = list.map((v) => v.stats?.[key]).filter((v) => v != null);
  if (!vals.length) return "";
  const W = 220,
    H = 46,
    lo = Math.min(...vals),
    hi = Math.max(...vals),
    span = hi - lo || 1;
  const pts = list
    .map((v, i) => [v.stats?.[key], i])
    .filter(([v]) => v != null)
    .map(([v, i]) => [
      list.length > 1 ? (i * (W - 8)) / (list.length - 1) + 4 : W / 2,
      H - 6 - ((v - lo) / span) * (H - 14),
    ]);
  const last = vals.at(-1),
    first = vals[0],
    d = last - first;
  return `<div class="vs-spark"><div class="vs-sl"><span>${label}</span><b>${fmt(last)}</b>${
    list.length > 1 && d ? `<em class="${d > 0 ? "up" : "down"}">${d > 0 ? "+" : ""}${fmt(d)}</em>` : ""
  }</div>
    <svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" aria-hidden="true"><polyline points="${pts.map((p) => p.join(",")).join(" ")}"/>${pts
      .map((p, i) => `<circle cx="${p[0]}" cy="${p[1]}" r="${i === pts.length - 1 ? 3.5 : 2.2}"/>`)
      .join("")}</svg></div>`;
}

function changeTable(d) {
  const rows = d.changes.filter((x) => x.change !== "same");
  const tag = {
    added: ["Added", "ok"],
    removed: ["Removed", "fail"],
    quantity: ["Quantity", "warn"],
    cost: ["Cost", "warn"],
  };
  const arrow = (a, b, f = (v) => v) => (a === b ? f(a) : `<span class="was">${f(a)}</span> → <b>${f(b)}</b>`);
  const lines = rows
    .map(
      (
        x,
      ) => `<tr><td><span class="pill ${tag[x.change][1]}">${tag[x.change][0]}</span></td><td>${esc(x.name || x.type)}</td>
        <td>${esc(x.mpn || x.value || "–")}</td><td class="num">${arrow(x.qty_a, x.qty_b)}</td>
        <td class="num">${arrow(x.cost_a, x.cost_b, (v) => (v == null ? "–" : money(v)))}</td></tr>`,
    )
    .join("");
  const moved = d.moved
    .map(
      (m) =>
        `<tr><td><span class="pill run">Moved</span></td><td>${esc(m.name)} <span class="note">${esc(m.ref || "#" + m.id)}</span></td><td>–</td><td class="num">–</td><td class="num">${num(m.moved_mm)} mm</td></tr>`,
    )
    .join("");
  if (!lines && !moved) return '<p class="note">No BOM lines changed and no components moved in this version.</p>';
  return `<table class="tbl"><tr><th>Change</th><th>Component</th><th>Part number / value</th><th class="num">Qty</th><th class="num">Cost or shift</th></tr>${moved}${lines}</table>`;
}

async function drawDiff() {
  const out = $("#vs-diff");
  if (!out || state.pick == null) return;
  if (state.list.length < 2) {
    out.innerHTML =
      '<p class="note">This is the first version. Moving, swapping, renaming or editing a component saves a new version here.</p>';
    return;
  }
  out.innerHTML = '<p class="note">Comparing…</p>';
  try {
    const q = state.base ? `?base=${state.base}` : "";
    const d = await api(`/api/boards/${state.board}/bom-page/versions/${state.pick}/diff${q}`);
    const label = (n) => {
      const v = state.list.find((x) => x.n === n);
      return v ? `v${n}${v.name ? ` (${esc(v.name)})` : ""}` : "nothing";
    };
    out.innerHTML = `<div class="vs-dh"><b>What changed</b><span class="note">${label(d.a)} → ${label(d.b)}: ${d.count.added} added, ${d.count.removed} removed, ${
      d.count.quantity + d.count.cost
    } changed, ${d.moved.length} moved</span></div>${changeTable(d)}`;
  } catch (e) {
    out.innerHTML = `<p class="note">Couldn't compare versions: ${esc(e.message)}</p>`;
  }
}

function drawList() {
  const nums = state.list.map((v) => v.n);
  $("#vs-list").innerHTML = state.list
    .slice()
    .reverse()
    .map(
      (
        v,
      ) => `<button class="vs-item ${v.n === state.pick ? "on" : ""}" data-n="${v.n}"><b>v${v.n}</b>${v.name ? `<span class="vs-name">${esc(v.name)}</span>` : ""}
        <span>${esc(v.reason || "Saved")}</span><time>${when(v.t)}</time></button>`,
    )
    .join("");
  const i = nums.indexOf(state.pick);
  $("#vs-base").innerHTML =
    `<option value="">Previous version</option>` +
    state.list
      .filter((v) => v.n < state.pick)
      .map(
        (v) =>
          `<option value="${v.n}" ${v.n === state.base ? "selected" : ""}>v${v.n}${v.name ? ` (${esc(v.name)})` : ""}</option>`,
      )
      .join("");
  $("#vs-base").disabled = i <= 0;
  const cur = state.list.find((v) => v.n === state.pick);
  $("#vs-name").value = cur?.name || "";
}

/** Draw the versions panel into `#bp-versions` for a PCB. */
export async function drawVersions(board) {
  const box = $("#bp-versions");
  if (!box) return;
  try {
    const list = await api(`/api/boards/${board}/bom-page/versions`);
    const keepPick =
      state.board === board && list.some((v) => v.n === state.pick) && state.pick !== state.list.at(-1)?.n;
    state = { board, list, pick: keepPick ? state.pick : (list.at(-1)?.n ?? null), base: keepPick ? state.base : null };
  } catch (e) {
    box.innerHTML = `<p class="note">Version history unavailable: ${esc(e.message)}</p>`;
    return;
  }
  const L = state.list;
  box.innerHTML = `<div class="bp-totals-head"><h4 class="sec">Versions</h4><span class="note">A new BOM version is saved automatically every time the twin changes.</span></div>
    <div class="vs-sparks">${spark(L, "parts", "Components", (v) => num(v, 0))}${spark(L, "lines", "BOM lines", (v) => num(v, 0))}${spark(
      L,
      "free_pct",
      "Available PCB area",
      (v) => `${num(v)}%`,
    )}${spark(L, "max_temp_c", "Peak temperature", (v) => `${num(v)} °C`)}</div>
    <div class="vs-body"><div class="vs-list" id="vs-list"></div>
      <div class="vs-main"><div class="vs-tools"><label>Compare with <select id="vs-base"></select></label>
        <input id="vs-name" placeholder="Name this version, e.g. Variant B" aria-label="Version name" maxlength="60"><button class="btn sm" id="vs-save">Save name</button></div>
        <div id="vs-diff"></div></div></div>`;
  drawList();
  drawDiff();
  $("#vs-list").onclick = (e) => {
    const b = e.target.closest("[data-n]");
    if (!b) return;
    state.pick = +b.dataset.n;
    state.base = null;
    drawList();
    drawDiff();
  };
  $("#vs-base").onchange = (e) => {
    state.base = e.target.value ? +e.target.value : null;
    drawDiff();
  };
  $("#vs-save").onclick = async () => {
    try {
      await api(`/api/boards/${board}/bom-page/versions/${state.pick}`, {
        method: "PATCH",
        json: { name: $("#vs-name").value },
      });
      toast($("#vs-name").value ? `Saved as ${$("#vs-name").value}` : "Name cleared");
      const keep = state.pick;
      state.list = await api(`/api/boards/${board}/bom-page/versions`);
      state.pick = keep;
      drawList();
    } catch (err) {
      toast(err.message, 5000);
    }
  };
}
