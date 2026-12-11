// Workspace (home): the drop area to add a board and the other ways to start, this month's numbers, and one card with
// three tabs: your PCBs (a list or picture cards, with filters, search, rename and delete), their history (grouped by
// day) and what needs attention. Also the scan screen while a new board is measured, the PCB switcher in the top bar,
// and the polling that opens a PCB when it is ready.
import { api } from "../core/api.js";
import { $, $$, ago, crumbs, esc, friendlyError, num, toast } from "../core/dom.js";
import { go, onPage, where } from "../core/router.js";
import { S } from "../core/state.js";
import { addMsg, send } from "./chat.js";

const REFRESH_BUSY_MS = 1500; // poll often while a board is being analyzed
const REFRESH_IDLE_MS = 15000;
const SCAN_REVEAL_MS = 1600; // how long the found parts stay on the scan before the board opens
let refreshTimer = null;

export function srcBadge(b) {
  return b.source === "photo" ? '<span class="src">2D capture</span>' : '<span class="src">3D model</span>';
}

const isBusy = (b) => b.status === "queued" || b.status === "processing";
/** The list/card picture: the analysis picture when ready, else the uploaded capture (none for 3D models). */
const thumb = (b, x) => x.picture || (b.source === "photo" ? `/api/boards/${b.id}/image/input.jpg` : null);
const isBad = (b) => b.status === "failed" || b.status === "rejected";

/** Reload boards and parts; open a board that just finished if one is wanted. */
export async function refresh() {
  try {
    [S.boards, S.parts] = await Promise.all([api("/api/boards"), api("/api/parts")]);
  } catch (e) {
    return;
  }
  drawBoards();
  drawSwitcher();
  if (where().page === "home") drawHome();
  if (S.wanted) {
    const w = S.boards.find((b) => b.id === S.wanted);
    drawScan(w);
    if (w?.status === "ready") {
      S.wanted = null;
      await revealParts(w);
      hideScan();
      toast(`${w.name} is ready to review`);
      go(`/twin/${w.id}`);
      addMsg(
        "bot",
        `**${esc(w.name)}** is ready: ${w.parts} components, ${w.free_pct}% available area, peak temperature about ${w.max_temp_c} °C. Select any component, enable a layer, or ask me anything.`,
      );
    } else if (w && isBad(w)) {
      S.wanted = null;
      toast(`${w.name}: ${friendlyError(w.message)}`, 6000);
    }
  }
  clearTimeout(refreshTimer);
  refreshTimer = setTimeout(refresh, S.boards.some(isBusy) ? REFRESH_BUSY_MS : REFRESH_IDLE_MS);
}

// ------------------------------------------------------------------ your boards: picture cards
const filterText = () => $("#b-search").value.trim().toLowerCase();
let view = "all"; // all, ready, busy, comments or parts
let layout = "list"; // list or grid
try {
  layout = localStorage.getItem("ws-layout") || "list";
} catch {
  // private mode: the list stays the default
}
let home = { cards: {}, month: null, activity: [], attention: [] }; // extras from /api/home

const KIND = { photo: "2D capture", "3d": "3D model" };
/** "just now", "5 min ago", "3 h ago", "yesterday", "on Dec 1". */
function when(t) {
  const d = Date.now() / 1000 - t;
  if (d < 60) return "just now";
  if (d < 86400) return `${ago(t)} ago`;
  if (d < 2 * 86400) return "yesterday";
  return "on " + new Date(t * 1000).toLocaleDateString("en-US", { month: "short", day: "numeric" });
}
const money = (v) => (v == null ? "" : `$${v < 100 ? v.toFixed(2) : Math.round(v).toLocaleString("en-US")}`);
const pick = {
  all: () => true,
  ready: (b) => b.status === "ready",
  busy: isBusy,
  comments: (b) => b.comments > 0,
};

const CUBE = '<svg class="bc-ph" viewBox="0 0 24 24"><path d="M12 3 3 8l9 5 9-5-9-5zM3 8v8l9 5 9-5V8M12 13v8"/></svg>';

function cardHtml(b) {
  const x = home.cards[b.id] || {};
  const kind = b.note === "demo" ? "Sample" : KIND[b.source] || "3D model";
  const status = isBusy(b) ? ["run", "Processing"] : isBad(b) ? ["bad", "Stopped"] : ["ok", "Ready"];
  const pic = thumb(b, x);
  const progress = isBusy(b) ? Math.round((100 * (b.step || 0)) / (b.steps || 8)) : 0;
  const meta =
    b.status === "ready"
      ? `<span><b>${b.parts ?? "–"}</b> components</span><span><b>${num(b.size?.[0], 0)} × ${num(b.size?.[1], 0)}</b> mm</span>${
          x.est_cost != null
            ? `<span title="Sum of unit cost × quantity. Typical estimates are used until you enter actual prices."><b>${money(x.est_cost)}</b> est. cost</span>`
            : ""
        }`
      : isBad(b)
        ? `<span class="bc-err" title="${esc(b.message || "")}">${esc(friendlyError(b.message))}</span>`
        : `<span>${esc(b.message || "Queued")}, step ${b.step || 0} of ${b.steps || 8}</span>`;
  return `<article class="bcard ${b.id === S.current ? "sel" : ""}" tabindex="0" data-id="${b.id}">
    <div class="bc-th ${pic ? "" : "noimg"}">${pic ? `<img src="${pic}" alt="" loading="lazy" onerror="this.parentNode.classList.add('noimg');this.remove()">` : ""}${CUBE}
      <span class="bc-st ${status[0]}"><i></i>${status[1]}</span><span class="bc-kind">${kind}</span>
      ${isBusy(b) ? `<i class="bc-laser"></i><div class="bc-prog"><i style="width:${progress}%"></i></div>` : ""}</div>
    <div class="bc-bd"><div class="bc-nm"><b class="nm">${esc(b.name)}</b><button class="more" data-more="${b.id}" aria-label="More for ${esc(b.name)}">⋯</button></div>
      <div class="bc-meta">${meta}</div>
      <div class="bc-foot">${isBusy(b) ? "Started" : "Added"} ${when(b.created)}${
        b.comments ? `<span class="bc-cm">${b.comments} open comment${b.comments > 1 ? "s" : ""}</span>` : ""
      }</div></div></article>`;
}

/** One PCB as a row of the list: picture, name, status and the numbers people compare. */
function rowHtml(b) {
  const x = home.cards[b.id] || {};
  const kind = b.note === "demo" ? "Sample" : KIND[b.source] || "3D model";
  const status = isBusy(b)
    ? ["run", `Processing ${b.step || 0} of ${b.steps || 8}`]
    : isBad(b)
      ? ["bad", "Stopped"]
      : ["ok", "Ready"];
  const pic = thumb(b, x);
  const ready = b.status === "ready";
  const sub = [
    kind,
    ready && b.size ? `${num(b.size[0], 0)} × ${num(b.size[1], 0)} mm` : null,
    ready ? (b.note === "demo" || b.model === "fake" ? null : b.model) : isBad(b) ? null : b.message, // the demo has no real AI model
  ]
    .filter(Boolean)
    .map(esc)
    .join(" · ");
  const err = isBad(b) ? ` · <span class="br-err" title="${esc(b.message || "")}">${esc(friendlyError(b.message))}</span>` : "";
  const cov = x.coverage != null ? Math.round(x.coverage * 100) : null;
  const dash = '<span class="dim">–</span>';
  return `<tr class="brow ${b.id === S.current ? "sel" : ""}" tabindex="0" data-id="${b.id}">
    <td><div class="br-pcb"><div class="br-th ${pic ? "" : "noimg"} ${isBad(b) ? "bad" : ""}">${pic ? `<img src="${pic}" alt="" loading="lazy" onerror="this.parentNode.classList.add('noimg');this.remove()">` : ""}${CUBE}</div>
      <div><b class="nm" title="${esc(b.name)}">${esc(b.name)}</b><small>${sub}${err}</small></div></div></td>
    <td><span class="pill ${status[0] === "ok" ? "ok" : status[0] === "bad" ? "fail" : "run"}">${status[1]}</span></td>
    <td class="num">${ready ? (b.parts ?? "–") : dash}</td>
    <td>${cov != null ? `<span class="cbar"><i style="width:${cov}%"></i></span>${cov}%` : dash}</td>
    <td class="num">${x.est_cost != null ? money(x.est_cost) : dash}</td>
    <td class="num">${b.comments ? `<span class="cm">${b.comments} open</span>` : ready ? '<span class="dim">0</span>' : dash}</td>
    <td class="dim">${when(b.created)}</td>
    <td class="menu-cell"><button class="more" data-more="${b.id}" aria-label="More for ${esc(b.name)}">⋯</button></td></tr>`;
}

function partRowHtml(p) {
  return `<tr class="brow" tabindex="0" data-pid="${p.id}">
    <td><div class="br-pcb"><div class="br-th noimg">${CUBE}</div><div><b>${esc(p.name)}</b><small>Component · ${esc(p.type)}</small></div></div></td>
    <td colspan="5" class="dim">${num(p.w)} × ${num(p.d)} × ${num(p.h)} mm · ${num(p.heat_w)} W · click to find where it fits</td>
    <td></td><td class="menu-cell"><button class="more" data-pdel="${p.id}" aria-label="Delete ${esc(p.name)}">✕</button></td></tr>`;
}

const TABLE_HEAD = `<tr><th>PCB</th><th>Status</th><th class="num">Parts</th><th>Coverage</th><th class="num">Est. cost</th><th class="num">Comments</th><th>Updated</th><th></th></tr>`;
const asList = (rows) => `<table class="ws-tbl"><thead>${TABLE_HEAD}</thead><tbody>${rows}</tbody></table>`;

function partCardHtml(p) {
  return `<article class="bcard part" tabindex="0" data-pid="${p.id}">
    <div class="bc-th noimg"><svg viewBox="0 0 24 24"><rect x="6" y="6" width="12" height="12" rx="2"/><path d="M9 3v3M15 3v3M9 18v3M15 18v3M3 9h3M3 15h3M18 9h3M18 15h3"/></svg>
      <span class="bc-kind">Component</span></div>
    <div class="bc-bd"><div class="bc-nm"><b>${esc(p.name)}</b><button class="more" data-pdel="${p.id}" aria-label="Delete ${esc(p.name)}">✕</button></div>
      <div class="bc-meta"><span>${esc(p.type)}</span><span><b>${num(p.w)} × ${num(p.d)} × ${num(p.h)}</b> mm</span><span><b>${num(p.heat_w)}</b> W</span></div>
      <div class="bc-foot">Click to find compatible placements</div></div></article>`;
}

export function drawBoards() {
  const f = filterText();
  const match = (b) => !f || b.name.toLowerCase().includes(f);
  const count = { all: S.boards.length, ready: 0, busy: 0, comments: 0, parts: S.parts.length };
  for (const b of S.boards) for (const k of ["ready", "busy", "comments"]) if (pick[k](b)) count[k]++;
  for (const [k, n] of Object.entries(count)) {
    const el = $(`#n-${k}`);
    el.textContent = n;
    el.classList.toggle("zero", !n);
  }
  $$("#b-tabs button").forEach((b) => b.classList.toggle("on", b.dataset.f === view));
  $$("#b-view button").forEach((b) => b.classList.toggle("on", b.dataset.v === layout));
  const grid = $("#boards");
  grid.className = layout === "grid" ? "bp-grid" : "ws-list";
  const wrap = (html, empty) => (html ? (layout === "grid" ? html : asList(html)) : emptyHtml(empty));
  if (view === "parts") {
    const list = S.parts.filter((p) => !f || p.name.toLowerCase().includes(f));
    grid.innerHTML = wrap(
      list.map(layout === "grid" ? partCardHtml : partRowHtml).join(""),
      f ? "No components match your search." : "No components yet. Add one under More import options.",
    );
    return;
  }
  const list = S.boards.filter((b) => pick[view](b) && match(b));
  list.sort((a, b) => b.created - a.created);
  grid.innerHTML = wrap(
    list.map(layout === "grid" ? cardHtml : rowHtml).join(""),
    f
      ? "No PCBs match your search."
      : view === "all"
        ? "No PCBs yet. Upload a capture above to get started."
        : "No PCBs in this view.",
  );
}
const emptyHtml = (text) => `<p class="bp-empty">${text}</p>`;

$("#b-search").oninput = drawBoards;
$$("#b-view button").forEach(
  (b) =>
    (b.onclick = () => {
      layout = b.dataset.v;
      try {
        localStorage.setItem("ws-layout", layout);
      } catch {
        // not kept between visits in private mode
      }
      drawBoards();
    }),
);
// the three tabs of the card: PCBs, History, Needs attention
let tab = "pcbs";
$$("#ws-tabs button").forEach(
  (b) =>
    (b.onclick = () => {
      tab = b.dataset.t;
      $$("#ws-tabs button").forEach((x) => x.classList.toggle("on", x === b));
      for (const t of ["pcbs", "history", "attention"]) $(`#ws-${t}`).classList.toggle("hidden", t !== tab);
      $("#ws-tools-pcbs").classList.toggle("hidden", tab !== "pcbs");
      $("#ws-tools-history").classList.toggle("hidden", tab !== "history");
    }),
);
$$("#b-tabs button").forEach(
  (b) =>
    (b.onclick = () => {
      view = b.dataset.f;
      drawBoards();
    }),
);

$("#boards").addEventListener("click", async (e) => {
  const part = e.target.closest("[data-pid]");
  if (part) return partClick(e, part);
  const card = e.target.closest(".bcard[data-id], tr[data-id]");
  if (!card) return;
  const id = card.dataset.id;
  const b = S.boards.find((x) => x.id === id);
  const act = e.target.dataset.act;
  if (e.target.dataset.more) return openMenu(card, b);
  if (act === "rename") return renameBoard(card, b);
  if (act === "delete") {
    if (!e.target.dataset.armed) {
      e.target.dataset.armed = 1;
      e.target.textContent = "Delete permanently?";
      return;
    }
    await api(`/api/boards/${id}`, { method: "DELETE" });
    if (S.current === id) S.current = null;
    toast("PCB deleted");
    return refresh();
  }
  if (act === "bom") return go(`/bom/${id}`);
  if (e.target.closest(".h-menu, input")) return;
  if (b?.status === "ready") go(`/twin/${id}`);
  else if (b && isBusy(b)) {
    S.wanted = id;
    startScan(null, b.source === "photo", `/api/boards/${id}/image/input.jpg`);
    drawScan(b);
  } else toast(b ? b.message || "Still processing" : "PCB not found");
});
$("#boards").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && e.target.matches(".bcard, .brow")) e.target.click();
});

function openMenu(card, b) {
  $$(".h-menu").forEach((m) => m.remove());
  $(".bc-bd, .menu-cell", card).insertAdjacentHTML(
    "beforeend",
    `<div class="h-menu" role="menu">
      <button data-act="rename">Rename</button>
      ${b.status === "ready" ? '<button data-act="bom">Open BOM</button>' : ""}
      <button data-act="delete" class="danger">Delete</button></div>`,
  );
}
document.addEventListener("click", (e) => {
  if (!e.target.closest(".h-menu, .more")) $$(".h-menu").forEach((m) => m.remove());
});

function renameBoard(card, b) {
  $$(".h-menu").forEach((m) => m.remove());
  const nm = $(".nm", card);
  nm.innerHTML = `<input class="edit-cell" value="${esc(b.name)}" aria-label="PCB name">`;
  const inp = $("input", nm);
  inp.focus();
  inp.select();
  let saved = false;
  const done = async () => {
    if (saved) return;
    saved = true;
    if (inp.value.trim() && inp.value !== b.name)
      await api(`/api/boards/${b.id}`, { method: "PATCH", json: { name: inp.value } });
    refresh();
  };
  inp.onkeydown = (ev) => {
    if (ev.key === "Enter") done();
    if (ev.key === "Escape") {
      saved = true;
      drawBoards();
    }
  };
  inp.onblur = done;
}

async function partClick(e, card) {
  if (e.target.dataset.pdel) {
    await api(`/api/parts/${e.target.dataset.pdel}`, { method: "DELETE" });
    return refresh();
  }
  const p = S.parts.find((x) => x.id === card.dataset.pid);
  const bid = S.current || latestReady();
  if (!bid) return toast("No PCBs yet. Import one to begin.");
  go(`/twin/${bid}`);
  send(`Where should I mount the ${p.name}?`);
}

/** Kept for other modules that redraw the parts list after adding one. */
export const drawParts = drawBoards;

const latestReady = () => S.boards.filter((b) => b.status === "ready").at(-1)?.id;

// ------------------------------------------------------------------ this month, recent activity, needs attention
const DOT = { ready: "g", comment: "o", prices: "p", inspection: "r", failed: "r", version: "b" };
const TODO = {
  comments: (x) => [`${x.n} open comment${x.n > 1 ? "s" : ""}`, "Reply to or resolve open threads", "Review", "o"],
  check: (x) => [
    `${x.n} component${x.n > 1 ? "s" : ""} to verify`,
    "Low confidence; verify them in Capture & edit",
    "Verify",
    "y",
  ],
  prices: () => ["Estimated pricing", "Enter actual prices for an accurate BOM cost", "Edit BOM", "g"],
  missing: (x) => [`${x.n} missing component${x.n > 1 ? "s" : ""}`, "Found in the latest inspection", "View", "r"],
};

async function drawHome() {
  try {
    home = await api("/api/home");
  } catch (e) {
    return;
  }
  drawBoards();
  const m = home.month;
  $("#m-label").textContent = m.label;
  $("#m-boards").textContent = m.boards;
  $("#m-parts").textContent = m.parts.toLocaleString("en-US");
  $("#m-cov").textContent = m.coverage != null ? `${Math.round(m.coverage * 100)}%` : "–";
  $("#m-cost").textContent = `$${m.ai_cost.toFixed(2)}`;
  drawHistory();
  $("#b-att-n").textContent = home.attention_total;
  const ct = $("#ct-att-n");
  if (ct) {
    ct.textContent = home.attention_total;
    ct.classList.toggle("hidden", !home.attention_total);
  }
  $("#b-att-n").classList.toggle("hidden", !home.attention_total);
  $("#b-attention").innerHTML =
    home.attention
      .map((x) => {
        const [tag, sub, act, tone] = TODO[x.kind](x);
        return `<li><span class="tg ${tone}">${tag}</span><div><b>${esc(x.board_name)}</b><span>${sub}</span></div>
          <button class="btn sm" data-go="${x.go}" data-kind="${x.kind}">${act}</button></li>`;
      })
      .join("") || '<li class="bp-none">All clear. No action required.</li>';
}

// History: every event, newest first, grouped by day, with a filter by kind
const KINDS = {
  pcbs: ["ready", "failed"],
  versions: ["version"],
  comments: ["comment"],
  prices: ["prices"],
  inspections: ["inspection"],
};
let histKind = "all";
function dayOf(t) {
  const d = new Date(t * 1000),
    today = new Date();
  const days = Math.floor((new Date(today.toDateString()) - new Date(d.toDateString())) / 864e5);
  return days === 0 ? "Today" : days === 1 ? "Yesterday" : days < 7 ? "Earlier this week" : "Earlier";
}
function drawHistory() {
  const list = home.activity.filter((a) => histKind === "all" || KINDS[histKind].includes(a.kind));
  let last = "",
    html = "";
  for (const a of list) {
    const day = dayOf(a.t);
    if (day !== last) html += `<h4>${day}</h4>`;
    last = day;
    const text = a.who
      ? `<b>${esc(a.who)}</b> ${esc(a.text)} on <b>${esc(a.board_name)}</b>`
      : `<b>${esc(a.board_name)}</b> ${esc(a.text)}`;
    html += `<div class="ev" data-go="/${a.kind === "version" ? "bom" : "twin"}/${a.board}"><i class="dot ${DOT[a.kind] || "g"}"></i><span>${text}</span><time>${when(a.t)}</time></div>`;
  }
  $("#b-activity").innerHTML = html || '<p class="bp-none">No activity yet.</p>';
}
$$("#h-filter button").forEach(
  (b) =>
    (b.onclick = () => {
      histKind = b.dataset.k;
      $$("#h-filter button").forEach((x) => x.classList.toggle("on", x === b));
      drawHistory();
    }),
);

$("#b-activity").addEventListener("click", (e) => {
  const li = e.target.closest("[data-go]");
  if (li) go(li.dataset.go);
});
$("#b-attention").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-go]");
  if (!b) return;
  if (b.dataset.kind === "check") S.openPhotoTab = true;
  go(b.dataset.go);
});

// ------------------------------------------------------------------ the ruler around the drop area
function drawRulers() {
  const top = $("#vf-rule-t"),
    left = $("#vf-rule-l");
  if (top.childElementCount) return;
  let h = "";
  for (let x = 0; x <= 1400; x += 20)
    h += `<i style="left:${x}px;height:${x % 100 ? 5 : 11}px"></i>${x && x % 200 === 0 ? `<em style="left:${x + 4}px">${x / 4} mm</em>` : ""}`;
  top.innerHTML = h;
  let v = "";
  for (let y = 0; y <= 600; y += 20) v += `<i style="top:${y}px;width:${y % 100 ? 5 : 11}px"></i>`;
  left.innerHTML = v;
}

// ------------------------------------------------------------------ the ways to add a board
$$("#start [data-pick]").forEach((b) => (b.onclick = () => $(b.dataset.pick).click()));
// the whole drop area opens the photo picker too
$("#vf").addEventListener("click", (e) => {
  if (!e.target.closest("button")) $("#up-photo").click();
});

// a file dragged anywhere over the page adds it as a board
const main = $("#home-main");
let dragDepth = 0;
main.addEventListener("dragenter", (e) => {
  if (![...(e.dataTransfer?.types || [])].includes("Files")) return;
  dragDepth++;
  $("#drop-veil").classList.remove("hidden");
});
main.addEventListener("dragleave", () => {
  if (--dragDepth <= 0) $("#drop-veil").classList.add("hidden");
});
main.addEventListener("dragover", (e) => e.preventDefault());
main.addEventListener("drop", async (e) => {
  e.preventDefault();
  dragDepth = 0;
  $("#drop-veil").classList.add("hidden");
  const f = e.dataTransfer.files[0];
  if (!f) return;
  const { uploadBoard } = await import("./uploads.js");
  uploadBoard(f, /\.(jpe?g|png|webp|bmp|tiff?)$/i.test(f.name));
});

// ------------------------------------------------------------------ scan screen while a board is measured
const STEPS = [
  [2, "Validating input", "Checking that the capture is a PCB and the resolution is sufficient"],
  [3, "Detecting components", ""],
  [4, "Verifying low-confidence detections", ""],
  [6, "Computing height, thermal and clearance data", ""],
  [8, "Generating digital twin", ""],
];
let scanPreview = null; // object URL of the file just added, shown while it is measured

/** Start the scan screen for a board that was just added (``photoUrl`` for a photo already on the server). */
export function startScan(file, isPhoto, photoUrl = null) {
  if (scanPreview?.startsWith("blob:")) URL.revokeObjectURL(scanPreview);
  scanPreview = isPhoto && file ? URL.createObjectURL(file) : photoUrl;
  const img = $("#scan-img");
  img.onerror = () => {
    scanPreview = null;
    img.onerror = null;
    img.src = "/static/img/walker.png";
    $("#scan-photo").classList.add("model");
  };
  img.src = scanPreview || "/static/img/walker.png";
  $("#scan-photo").classList.toggle("model", !scanPreview);
  $("#scan-name").textContent = file?.name || "";
  $$(".scan-photo .sbox").forEach((x) => x.remove());
  $("#scan").classList.remove("hidden", "done");
  $("#start").classList.add("hidden");
  drawScan(null);
}

function drawScan(b) {
  if ($("#scan").classList.contains("hidden")) return;
  const step = b?.step || 0;
  if (b) $("#scan-name").textContent = b.name;
  const state = $("#scan-state");
  state.className = "chip " + (b && isBad(b) ? "bad" : b?.status === "ready" ? "ok" : "warn");
  state.textContent = b && isBad(b) ? "Stopped" : b?.status === "ready" ? "Ready" : "Processing";
  if (b && isBad(b)) {
    $("#scan-note").textContent = b.message ? friendlyError(b.message) : "Processing stopped unexpectedly.";
    $("#scan-note").title = b.message || "";
  }
  $("#scan-steps").innerHTML = STEPS.map(([at, title, hint], i) => {
    const prevAt = i ? STEPS[i - 1][0] : 0;
    const cls = step >= at ? "done" : step > prevAt || (i === 0 && b && isBusy(b)) ? "now" : "next";
    const detail = cls === "now" && b?.message ? esc(b.message) : cls === "done" ? "" : esc(hint);
    return `<li class="${cls}"><span class="st">${cls === "done" ? "✓" : i + 1}</span><div><b>${title}</b>${detail ? `<small>${detail}</small>` : ""}</div></li>`;
  }).join("");
  $("#scan-count").innerHTML =
    b?.status === "ready"
      ? `<span><b>${b.parts}</b> components detected</span><span><b>${b.free_pct}%</b> available PCB area</span>`
      : "";
}

/** Show the parts that were found on the photo for a moment before the board opens. */
async function revealParts(b) {
  if ($("#scan").classList.contains("hidden") || !scanPreview) return;
  $("#scan").classList.add("done");
  drawScan(b);
  try {
    const d = await api(`/api/boards/${b.id}`);
    const box = $("#scan-photo");
    const colors = {
      "cpu socket": "#e6c27a",
      "ram slot": "#8ad13a",
      "vrm heatsink": "#f08a5d",
      "chipset heatsink": "#5ec8e0",
      capacitor: "#7fd6a6",
    };
    d.parts
      .filter((p) => p.img_box)
      .forEach((p, i) => {
        const [x0, y0, x1, y1] = p.img_box;
        const el = document.createElement("i");
        el.className = "sbox";
        el.style.cssText = `left:${x0 * 100}%;top:${y0 * 100}%;width:${(x1 - x0) * 100}%;height:${(y1 - y0) * 100}%;--c:${colors[p.type] || "#9fd3c0"};animation-delay:${Math.min(i * 12, 900)}ms`;
        if ((x1 - x0) * (y1 - y0) > 0.006) el.innerHTML = `<em>${esc(p.name)}</em>`;
        box.appendChild(el);
      });
  } catch (e) {
    return;
  }
  await new Promise((r) => setTimeout(r, SCAN_REVEAL_MS));
}

function hideScan() {
  $("#scan").classList.add("hidden");
  $("#start").classList.remove("hidden");
}
$("#scan-hide").onclick = () => {
  hideScan();
  toast("Still processing. The PCB will open automatically when it's ready.");
};

// ------------------------------------------------------------------ the board switcher in the top bar
function drawSwitcher() {
  const ready = S.boards.filter((b) => b.status === "ready");
  $("#board-select").innerHTML =
    `<option value="">${ready.length ? "Choose a PCB" : "No PCBs yet"}</option>` +
    ready
      .map((b) => `<option value="${b.id}" ${b.id === S.current ? "selected" : ""}>${esc(b.name)}</option>`)
      .join("");
  document.querySelectorAll("#rail a[data-needs-board]").forEach((a) => {
    const bid = S.current || ready.at(-1)?.id;
    a.classList.toggle("off", !bid);
    if (bid) a.href = `#/${a.dataset.page}/${bid}`;
  });
}
$("#board-select").onchange = (e) => {
  const bid = e.target.value;
  if (!bid) return;
  const page = where().page;
  go(["twin", "bom", "inspect"].includes(page) ? `/${page}/${bid}` : `/twin/${bid}`);
};
export { drawSwitcher };

onPage("home", async (p) => {
  crumbs([["History"]]);
  const want = { history: "history", attention: "attention", pcbs: "pcbs" }[p?.tab];
  if (want) $(`#ws-tabs button[data-t="${want}"]`)?.click();
  drawRulers();
  drawBoards();
  drawHome();
});
