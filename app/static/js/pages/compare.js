// Compare: two runs of the same board (another AI model, another date) or two different boards, side by side in
// 3D with linked cameras, every part colored (in both, only in A, only in B, named differently, moved), the numbers
// of both runs apple to apple, and an assistant that answers questions about this comparison.
import { marked } from "../../vendor/marked.esm.js";
import { Viewer } from "../viewer.js";
import { api } from "../core/api.js";
import { $, $$, crumbs, esc, money, num, pct, secs, toast } from "../core/dom.js";
import { go, onPage } from "../core/router.js";
import { S } from "../core/state.js";

const COLOURS = { same: "#64748b", missing: "#c2412d", added: "#2f8f5b", renamed: "#d9a21b", moved: "#5b8def" };
let va = null,
  vb = null;
let pair = null; // the two run ids on screen, for the assistant

function viewers() {
  if (!va) {
    va = new Viewer($("#cv-a"));
    vb = new Viewer($("#cv-b"));
    va.link(vb);
    vb.link(va);
  }
}

function picker() {
  const ready = S.boards.filter((b) => b.status === "ready");
  const opt = (sel) =>
    ready
      .map(
        (b) =>
          `<option value="${b.id}" ${b.id === sel ? "selected" : ""}>${esc(b.name)}${b.model && b.model !== "fake" ? ` (${esc(b.model)})` : ""}</option>`,
      )
      .join("");
  return (a, b) => `
    <div class="field"><label for="cmp-a">Run A</label><select id="cmp-a">${opt(a)}</select></div>
    <div class="field"><label for="cmp-b">Run B</label><select id="cmp-b">${opt(b)}</select></div>
    <button class="btn primary" id="cmp-go">Compare</button>`;
}

function better(a, b, higherIsBetter = true) {
  if (a == null || b == null || a === b) return ["", ""];
  const aWins = higherIsBetter ? a > b : a < b;
  return aWins ? ["better", ""] : ["", "better"];
}

function numbersTable(r) {
  const A = r.a,
    B = r.b;
  const row = (label, a, b, fmt, hib = true) => {
    const [ca, cb] = better(a, b, hib);
    return `<tr><td>${label}</td><td class="num ${ca}">${fmt(a)}</td><td class="num ${cb}">${fmt(b)}</td></tr>`;
  };
  const acc = (x, k) => x.accuracy?.[k] ?? null;
  return `<table class="tbl" style="max-width:760px"><tr><th></th><th class="num">A: ${esc(A.name)}</th><th class="num">B: ${esc(B.name)}</th></tr>
    <tr><td>AI model</td><td class="num">${esc(A.model || "–")}</td><td class="num">${esc(B.model || "–")}</td></tr>
    ${row("Components detected", A.quality.parts, B.quality.parts, (v) => num(v, 0))}
    ${row("Identified with confidence", A.quality.identified, B.quality.identified, (v) => num(v, 0))}
    ${row("Coverage (estimated)", A.quality.coverage, B.quality.coverage, pct)}
    ${row("Average confidence", A.quality.avg_confidence, B.quality.avg_confidence, pct)}
    ${row("Low-confidence components", A.quality.low_confidence, B.quality.low_confidence, (v) => num(v, 0), false)}
    ${row("Precision (ground truth)", acc(A, "precision"), acc(B, "precision"), pct)}
    ${row("Recall (ground truth)", acc(A, "recall"), acc(B, "recall"), pct)}
    ${row("F1 (ground truth)", acc(A, "f1"), acc(B, "f1"), pct)}
    ${row("AI cost", A.cost_usd, B.cost_usd, money, false)}
    ${row("Analysis time", A.analysis_sec, B.analysis_sec, secs, false)}
    ${row("Tokens in", A.tokens_in, B.tokens_in, (v) => (v == null ? "–" : v.toLocaleString()), false)}
    </table><p class="note">Green indicates the better value. Accuracy requires ground truth: verify a run in Capture &amp; edit and set it as ground truth.</p>`;
}

function diffLists(r) {
  const d = r.diff;
  const item = (p) =>
    `<li>#${p.id} ${esc(p.name)} <span class="note">${num(p.size[0])} × ${num(p.size[1])} mm</span></li>`;
  const section = (title, list, render) =>
    list.length
      ? `<h4 class="sec">${title} (${list.length})</h4><ul class="diff-list">${list.map(render).join("")}</ul>`
      : "";
  const both = d.both?.length
    ? `<p class="note">${d.both.length} parts are in both${r.same_input ? "" : " (matched by part type)"}.</p>`
    : "";
  return `${both}${section(r.same_input ? "Only in A (missed by B)" : "Only in A", d.only_a, item)}
    ${section(r.same_input ? "Only in B (missed by A)" : "Only in B", d.only_b, item)}
    ${section("Identified differently", d.renamed, (e) => `<li>#${e.a.id} ${esc(e.a.type)} in A, ${esc(e.b.type)} in B</li>`)}
    ${section("Moved or resized", d.moved, (e) => `<li>#${e.a.id} ${esc(e.a.name)}: ${e.shift_mm != null ? `moved ${num(e.shift_mm)} mm` : ""}${e.size_change ? `, size ${Math.round(e.size_change * 100)}% different` : ""}</li>`)}
    ${r.same_input && !d.only_a.length && !d.only_b.length && !d.renamed.length && !d.moved.length ? '<p class="note">No differences found: both runs detected identical components and positions.</p>' : ""}`;
}

async function run(a, b) {
  viewers();
  $("#cmp-out").innerHTML = '<p class="note">Comparing…</p>';
  try {
    const [da, db, r] = await Promise.all([
      api(`/api/boards/${a}`),
      api(`/api/boards/${b}`),
      api("/api/runs/compare", { json: { a, b } }),
    ]);
    await Promise.all([va.load(a, da), vb.load(b, db)]);
    const h = r.diff.highlight;
    const ca = {},
      cb = {};
    (h.a.same || []).forEach((id) => (ca[id] = COLOURS.same));
    (h.b.same || []).forEach((id) => (cb[id] = COLOURS.same));
    h.a.missing.forEach((id) => (ca[id] = COLOURS.missing));
    h.a.renamed.forEach((id) => (ca[id] = COLOURS.renamed));
    h.a.moved.forEach((id) => (ca[id] = COLOURS.moved));
    h.b.added.forEach((id) => (cb[id] = COLOURS.added));
    h.b.renamed.forEach((id) => (cb[id] = COLOURS.renamed));
    h.b.moved.forEach((id) => (cb[id] = COLOURS.moved));
    va.paint(ca);
    vb.paint(cb);
    $("#cv-a-cap").textContent = `A: ${da.name}, ${da.summary.components} parts`;
    $("#cv-b-cap").textContent = `B: ${db.name}, ${db.summary.components} parts`;
    const key = (c, label) => `<span><i style="background:${c}"></i>${label}</span>`;
    $("#cmp-key").innerHTML = r.same_input
      ? `${key(COLOURS.same, "in both")}${key(COLOURS.missing, "only in A")}${key(COLOURS.added, "only in B")}
        ${key(COLOURS.renamed, "named differently")}${key(COLOURS.moved, "moved or resized")}
        <span>${pct(r.diff.agreement)} of parts agree, same PCB</span>`
      : `${key(COLOURS.same, "in both (same part type)")}${key(COLOURS.missing, "only in A")}${key(COLOURS.added, "only in B")}
        <span>${pct(r.diff.agreement)} of parts in common, different PCBs</span>`;
    openChat(a, b, da.name, db.name, r.same_input);
    bomDiff = r.bom_diff;
    $("#cmp-out").innerHTML =
      `<div class="two-col" style="margin-top:12px"><section class="card"><h3>Numbers</h3>${numbersTable(r)}</section>
      <section class="card"><h3>Component differences</h3>${diffLists(r)}</section></div>
      <section class="card bomdiff" style="margin-top:16px">${bomChanges(r.bom_diff)}</section>
      <section class="card" style="margin-top:16px"><h3>PCB summary</h3><div class="tblwrap">${r.summary.markdown ? renderMd(r.summary.markdown) : ""}</div>
      <ul>${r.summary.notes.map((n) => `<li>${esc(n)}</li>`).join("")}</ul></section>`;
  } catch (e) {
    $("#cmp-out").innerHTML = `<p class="note">Couldn't complete the comparison: ${esc(e.message)}</p>`;
  }
}

// ------------------------------------------------------------------ one page, two jobs: compare PCBs, inspect a photo
/** The switch at the top of Compare and Inspect, which are one page with two modes. */
export function modeSwitch(active) {
  return `<button data-mode="compare" class="${active === "compare" ? "on" : ""}">Compare PCBs or runs</button><button data-mode="inspect" class="${
    active === "inspect" ? "on" : ""
  }">Inspect a new capture</button>`;
}
document.addEventListener("click", (e) => {
  const b = e.target.closest(".mode-switch button[data-mode]");
  if (!b || b.classList.contains("on")) return;
  if (b.dataset.mode === "compare") return go("/compare");
  const bid = S.current || S.boards.filter((x) => x.status === "ready").at(-1)?.id;
  if (!bid) return toast("No PCBs yet. Import one from the Workspace to begin.");
  go(`/inspect/${bid}`);
});

// ------------------------------------------------------------------ BOM changes: a redline of the BOM from A to B
let bomDiff = null,
  bomShow = "changed";
const CHANGE = {
  added: ["Added in B", "ok"],
  removed: ["Only in A", "fail"],
  quantity: ["Quantity", "warn"],
  cost: ["Cost", "warn"],
  same: ["Same", ""],
};

function bomChanges(d) {
  if (!d) return "";
  const c = d.count;
  const delta = d.cost_b - d.cost_a;
  const tabs = [
    ["changed", "All changes", c.added + c.removed + c.quantity + c.cost],
    ["added", "Added in B", c.added],
    ["removed", "Only in A", c.removed],
    ["quantity", "Quantity", c.quantity],
    ["cost", "Cost", c.cost],
    ["all", "All lines", d.changes.length],
  ];
  return `<div class="bomdiff-head"><div><h3>BOM changes</h3>
      <p class="note">Line-by-line comparison from A to B, matched on component type, part number or value, and package.</p></div>
      <div class="bomdiff-sum"><span><b>${d.parts_a}</b> to <b>${d.parts_b}</b> parts</span>
      <span><b>${money(d.cost_a)}</b> to <b>${money(d.cost_b)}</b> est. cost <em class="${delta > 0 ? "up" : delta < 0 ? "down" : ""}">${delta > 0 ? "+" : ""}${money(delta)}</em></span></div></div>
    <div class="seg" id="bd-tabs">${tabs.map(([k, label, n]) => `<button data-k="${k}" class="${bomShow === k ? "on" : ""}">${label} <em>${n}</em></button>`).join("")}</div>
    <div class="tblwrap" id="bd-table">${bomChangeTable(d)}</div>`;
}

function bomChangeTable(d) {
  const rows = d.changes.filter((x) =>
    bomShow === "all" ? true : bomShow === "changed" ? x.change !== "same" : x.change === bomShow,
  );
  if (!rows.length) return '<p class="note">No lines in this view.</p>';
  const arrow = (a, b, f = (v) => v) => (a === b ? f(a) : `<span class="was">${f(a)}</span> → <b>${f(b)}</b>`);
  return `<table class="tbl"><tr><th>Change</th><th>Component</th><th>Part number / value</th><th>Package</th><th class="num">Qty A → B</th><th class="num">Cost A → B</th><th>References</th></tr>${rows
    .map(
      (x) => `<tr><td><span class="pill ${CHANGE[x.change][1]}">${CHANGE[x.change][0]}</span></td>
        <td>${esc(x.name || x.type)}<div class="note">${esc(x.function || "")}</div></td>
        <td>${esc(x.mpn || x.value || "–")}</td><td>${esc(x.package || "–")}</td>
        <td class="num">${arrow(x.qty_a, x.qty_b)}</td>
        <td class="num">${arrow(x.cost_a, x.cost_b, (v) => (v == null ? "–" : money(v)))}</td>
        <td class="note">${esc(x.refs_b || x.refs_a)}</td></tr>`,
    )
    .join("")}</table>`;
}

document.addEventListener("click", (e) => {
  const b = e.target.closest("#bd-tabs button");
  if (!b || !bomDiff) return;
  bomShow = b.dataset.k;
  $$("#bd-tabs button").forEach((x) => x.classList.toggle("on", x === b));
  $("#bd-table").innerHTML = bomChangeTable(bomDiff);
});

function renderMd(md) {
  // the comparison table from the server is a small Markdown table
  const lines = md.split("\n").filter((l) => l.startsWith("|"));
  const rows = lines
    .filter((l) => !/^\|[-| ]+\|$/.test(l))
    .map((l) =>
      l
        .split("|")
        .slice(1, -1)
        .map((c) => c.trim()),
    );
  return `<table class="tbl">${rows.map((r, i) => `<tr>${r.map((c) => (i === 0 || c === "Part type" ? `<th>${esc(c)}</th>` : `<td>${esc(c)}</td>`)).join("")}</tr>`).join("")}</table>`;
}

// ------------------------------------------------------------------ assistant for this comparison
const CHIPS_SAME = [
  "Summarize the differences",
  "Which run is more accurate?",
  "Which run is cheaper and faster?",
  "What did B miss?",
];
const CHIPS_OTHER = [
  "Summarize the differences",
  "What do the PCBs have in common?",
  "Which PCB has more free space?",
  "What is only on B?",
];

/** "A#12" / "B#7" (and "#12", meaning A) in an answer become links that show the part in its 3D view. */
function linkParts(html) {
  const ids = { A: new Set(va?.data?.parts.map((p) => p.id)), B: new Set(vb?.data?.parts.map((p) => p.id)) };
  return html.replace(/(^|[\s(>])([AB])?#(\d{1,4})\b(?![^<]*>)/g, (m, pre, side, n) => {
    const s = side || "A";
    return ids[s].has(+n)
      ? `${pre}<a class="part-link" data-side="${s}" data-part="${n}" href="#">${side || ""}#${n}</a>`
      : m;
  });
}

function addMsg(who, md, by) {
  const d = document.createElement("div");
  d.className = "msg " + who;
  d.innerHTML = who === "bot" ? linkParts(marked.parse(md)) + (by ? `<div class="by">${esc(by)}</div>` : "") : md;
  $("#cmp-msgs").appendChild(d);
  $("#cmp-msgs").scrollTop = 1e9;
  return d;
}

const sessionId = () => `compare-${pair[0]}-${pair[1]}`;

async function openChat(a, b, nameA, nameB, sameInput) {
  const same = pair && pair[0] === a && pair[1] === b;
  pair = [a, b];
  $("#cmp-chat-ctx").textContent = `A: ${nameA}  vs  B: ${nameB}`;
  $("#cmp-chips").innerHTML = (sameInput ? CHIPS_SAME : CHIPS_OTHER)
    .map((c) => `<button type="button">${esc(c)}</button>`)
    .join("");
  $$("#cmp-chips button").forEach((btn) => (btn.onclick = () => ask(btn.textContent)));
  if (same) return;
  $("#cmp-msgs").innerHTML = "";
  let past = [];
  try {
    past = await api(`/api/chat/${encodeURIComponent(sessionId())}`);
  } catch {
    past = [];
  }
  if (!past.length)
    addMsg("bot", "Ask me anything about this comparison: differences, accuracy, cost, processing time or individual components.");
  for (const m of past) addMsg(m.role === "user" ? "user" : "bot", m.role === "user" ? esc(m.content) : m.content);
}

async function ask(q) {
  q = (q ?? $("#cmp-q").value).trim();
  if (!q || !pair) return;
  $("#cmp-q").value = "";
  addMsg("user", esc(q));
  const wait = addMsg("bot", '<span class="typing"><i></i><i></i><i></i></span>');
  try {
    const r = await api("/api/chat", { json: { message: q, session: sessionId(), board: pair[0], compare: pair } });
    wait.remove();
    const by = r.by?.startsWith("built-in") ? "Assistant (offline: calculations only)" : "Assistant";
    addMsg("bot", r.text || "(no answer)", S.settings?.show_ai_names ? r.by : by);
  } catch (e) {
    wait.remove();
    addMsg("bot", "Error: " + esc(e.message));
  }
}

$("#cmp-msgs").addEventListener("click", (e) => {
  const link = e.target.closest("a.part-link");
  if (!link) return;
  e.preventDefault();
  const v = link.dataset.side === "B" ? vb : va;
  const id = +link.dataset.part;
  v.apply({ highlight: [id], options: [] });
  v.focus(id);
});
$("#cmp-ask").onsubmit = (e) => {
  e.preventDefault();
  ask();
};
$("#cmp-q").onkeydown = (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    ask();
  }
};

onPage("compare", async ({ a, b }) => {
  crumbs([["Compare"]]);
  $("#cmp-mode").innerHTML = modeSwitch("compare");
  const { refresh } = await import("../features/boards.js");
  await refresh(); // a re-run may have finished since the last poll
  const ready = S.boards.filter((x) => x.status === "ready");
  if (ready.length < 2) {
    $("#cmp-pick").innerHTML =
      "";
    $("#cmp-out").innerHTML = "";
    document.querySelector(".cmp-views").classList.add("hidden");
    $("#cmp-chat").classList.add("hidden");
    return;
  }
  document.querySelector(".cmp-views").classList.remove("hidden");
  $("#cmp-chat").classList.remove("hidden");
  // default: the open board against its latest re-run, else the two newest boards
  if (!a || !b) {
    const cur = S.current && ready.find((x) => x.id === S.current);
    const sibling =
      cur &&
      ready.filter((x) => x.id !== cur.id && (x.run_of === (cur.run_of || cur.id) || cur.run_of === x.id)).at(-1);
    a = cur?.id || ready.at(-2).id;
    b = sibling?.id || ready.filter((x) => x.id !== a).at(-1).id;
    return go(`/compare?a=${a}&b=${b}`);
  }
  $("#cmp-pick").innerHTML = picker()(a, b);
  $("#cmp-go").onclick = () => {
    const na = $("#cmp-a").value,
      nb = $("#cmp-b").value;
    if (na === nb) return toast("Select two different runs to compare");
    go(`/compare?a=${na}&b=${nb}`);
  };
  await run(a, b);
});
