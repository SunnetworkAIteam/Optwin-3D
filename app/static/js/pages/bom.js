// BOM page: every part with its identity (value, part number, maker, package, mounting, pins), quantity and cost,
// size, placement, heat, sound, vibration, health and open comments; identical parts can be grouped into one line.
// Columns sit under category headings so the table reads in blocks. Edit cells in place, see totals per board zone,
// export or import a part list.
import { api } from "../core/api.js";
import { $, $$, crumbs, esc, money, num, pct, toast } from "../core/dom.js";
import { go, onPage } from "../core/router.js";
import { S } from "../core/state.js";
import { drawVersions } from "../features/versions.js";

const root = $("#bom-page");
let data = null,
  board = null,
  groupedView = false,
  sortKey = "no",
  sortDir = 1;

// one line per part, in category blocks; the light cells can be edited. [key, heading, classes, category]
const COLS = [
  ["no", "#", "num", "Identity"],
  ["ref", "Ref", "", "Identity"],
  ["name", "Name / type", "wrap", "Identity"],
  ["value", "Value", "edit", "Identity"],
  ["mpn", "Part number", "edit", "Identity"],
  ["manufacturer", "Manufacturer", "edit", "Identity"],
  ["description", "Description", "wrap", "Identity"],
  ["confidence", "Confidence", "num", "Identity"],
  ["package", "Package", "edit", "Package"],
  ["mounting", "Mounting", "edit", "Package"],
  ["pins", "Pins", "num edit", "Package"],
  ["qty", "Qty", "num edit", "Quantity and cost"],
  ["unit_cost", "Unit cost $", "num edit", "Quantity and cost"],
  ["ext_cost", "Line cost $", "num", "Quantity and cost"],
  ["dims", "W × L × H mm", "num", "Placement"],
  ["perimeter_mm", "Perimeter mm", "num", "Placement"],
  ["zone", "Zone", "", "Placement"],
  ["rotation", "Rotation °", "num edit", "Placement"],
  ["heat_w", "Heat W", "num", "Condition"],
  ["temp_c", "°C", "num", "Condition"],
  ["noise_dba", "dBA", "num", "Condition"],
  ["vibration", "Vibration", "", "Condition"],
  ["health", "Health", "num", "Condition"],
  ["comments", "Comments", "num", "Review"],
  ["notes", "Notes", "edit", "Review"],
];
// one line per identical part
const GCOLS = [
  ["no", "#", "num", "Identity"],
  ["refs", "References", "wrap", "Identity"],
  ["type", "Type", "", "Identity"],
  ["value", "Value", "", "Identity"],
  ["mpn", "Part number", "", "Identity"],
  ["manufacturer", "Manufacturer", "", "Identity"],
  ["description", "Description", "wrap", "Identity"],
  ["package", "Package", "", "Package"],
  ["mounting", "Mounting", "", "Package"],
  ["pins", "Pins", "num", "Package"],
  ["qty", "Qty", "num", "Quantity and cost"],
  ["unit_cost", "Unit cost $", "num", "Quantity and cost"],
  ["ext_cost", "Line cost $", "num", "Quantity and cost"],
  ["dims", "W × L × H mm", "num", "Size"],
  ["heat_w", "Heat W (all)", "num", "Condition"],
  ["flagged", "Flagged", "num", "Condition"],
  ["comments", "Comments", "num", "Review"],
];

/** A price for a table cell: more decimals for parts that cost less than a cent. */
const price = (v) => (v == null ? "–" : v < 0.1 ? v.toFixed(4).replace(/0{1,2}$/, "") : v.toFixed(2));

function cell(r, [k, , cls = ""]) {
  if (k === "name")
    return `<td class="wrap"><a href="#/part/${board}/${r.id}">${esc(r.name)}</a>${r.name !== r.type ? `<div class="note">${esc(r.type)}</div>` : ""}${r.risks.length ? `<div class="note" style="color:var(--fail)">${r.risks.map(esc).join("; ")}</div>` : ""}</td>`;
  if (k === "unit_cost" && cls.includes("edit")) {
    const mine = r.cost_source === "you";
    const tip = mine
      ? "Your price"
      : r.cost_source
        ? "Typical price for this component type. Enter the actual price to replace it."
        : "No price yet";
    return `<td class="num"><input class="edit-cell money${mine ? " mine" : r.cost_source ? " est" : ""}" data-k="unit_cost" type="number" min="0" step="any" value="${r.unit_cost == null ? "" : price(r.unit_cost)}" title="${tip}" aria-label="unit cost in US dollars"></td>`;
  }
  if (k === "unit_cost" || k === "ext_cost")
    return `<td class="num ${r.cost_source === "you" ? "" : "est"}" title="${r.cost_source === "you" ? "Your price" : r.cost_source ? "Typical estimate" : ""}">${price(r[k])}</td>`;
  if (k === "confidence") {
    if (r.confidence == null) return `<td class="num note" title="${esc(r.source || "")}">–</td>`;
    const c = Math.round(r.confidence * 100);
    return `<td class="num" title="AI confidence in this identification (${esc(r.source || "")})"><span class="conf"><i class="${c >= 75 ? "hi" : c >= 50 ? "mid" : "lo"}" style="width:${c}%"></i></span>${c}%</td>`;
  }
  if (k === "dims") return `<td class="num">${num(r.w_mm)} × ${num(r.l_mm)} × ${num(r.h_mm)}</td>`;
  if (k === "health")
    return `<td class="num"><span class="pill ${r.health >= 80 ? "ok" : r.health >= 55 ? "warn" : r.health != null ? "fail" : ""}">${r.health ?? "–"}</span></td>`;
  if (k === "comments")
    return `<td class="num">${r.comments ? `<a class="pill warn" href="#/part/${board}/${r.id}" title="${esc(r.review_notes || "")}">${r.comments}</a>` : ""}</td>`;
  if (k === "package" && r.package && r.package_source && r.package_source !== "you" && cls.includes("edit"))
    return `<td><input class="edit-cell" data-k="package" value="${esc(r.package)}" title="${esc(r.package_source)}" aria-label="package" style="font-style:italic"></td>`;
  if (cls.includes("edit")) {
    const type = ["qty", "pins", "rotation"].includes(k) ? "number" : "text";
    return `<td class="${cls.includes("num") ? "num" : ""}"><input class="edit-cell" data-k="${k}" type="${type}" value="${esc(r[k] ?? "")}" ${r.edited.includes(k) ? 'style="font-weight:600"' : ""} aria-label="${k}"></td>`;
  }
  const v = r[k];
  return `<td class="${cls}">${typeof v === "number" ? num(v) : esc(v ?? "–")}</td>`;
}

function rowsShown() {
  const f = ($("#bp-filter")?.value || "").toLowerCase();
  const only = $("#bp-only")?.value || "all";
  if (groupedView) {
    let rows = data.grouped;
    if (only === "risk") rows = rows.filter((g) => g.flagged);
    if (only === "unnamed") rows = rows.filter((g) => !g.mpn);
    if (only === "comments") rows = rows.filter((g) => g.comments);
    if (f)
      rows = rows.filter((g) =>
        [g.refs, g.type, g.value, g.mpn, g.manufacturer, g.package, g.description].join(" ").toLowerCase().includes(f),
      );
    return sortRows(rows);
  }
  let rows = data.rows.filter((r) => r.kind === "part" || only === "all");
  if (only === "risk") rows = rows.filter((r) => r.risks.length);
  if (only === "unnamed") rows = rows.filter((r) => !r.mpn);
  if (only === "comments") rows = rows.filter((r) => r.comments);
  if (f)
    rows = rows.filter((r) =>
      [r.ref, r.name, r.type, r.value, r.mpn, r.manufacturer, r.package, r.description, r.zone]
        .join(" ")
        .toLowerCase()
        .includes(f),
    );
  return sortRows(rows);
}

function sortRows(rows) {
  const key = sortKey === "dims" ? "area_mm2" : sortKey;
  return rows.sort((a, b) => {
    const x = a[key],
      y = b[key];
    if (x == null) return 1;
    if (y == null) return -1;
    return (typeof x === "number" ? x - y : String(x).localeCompare(String(y))) * sortDir;
  });
}

function drawTable() {
  const rows = rowsShown();
  const cols = groupedView ? GCOLS : COLS;
  // category headings over their columns: Identity, Package, Quantity and cost, Placement, Condition, Review
  const cats = [];
  for (const c of cols) {
    const last = cats.at(-1);
    if (last && last.name === c[3]) last.span++;
    else cats.push({ name: c[3], span: 1 });
  }
  $("#bp-table").innerHTML = `<table class="tbl bom-tbl"><thead><tr class="cats">${cats
    .map((g) => `<th colspan="${g.span}" class="cat">${esc(g.name)}</th>`)
    .join("")}</tr><tr class="cols">${cols
    .map(
      ([k, h, cls = "", cat], i) =>
        `<th class="${cls.includes("num") ? "num" : ""}${i && cols[i - 1][3] !== cat ? " cat-start" : ""}"><button class="btn ghost sm" data-sort="${k}" style="padding:0;font-size:12px;color:inherit">${h}${sortKey === k ? (sortDir > 0 ? " ▲" : " ▼") : ""}</button></th>`,
    )
    .join("")}</tr></thead><tbody>${rows
    .map(
      (r) =>
        `<tr data-id="${r.id ?? ""}" data-ids="${(r.ids || (r.id != null ? [r.id] : [])).join(",")}" class="${(r.risks || []).length || r.flagged ? "risk" : ""}">${cols
          .map((c, i) => {
            const td = cell(r, c);
            return i && cols[i - 1][3] !== c[3] ? td.replace("<td", '<td data-cat-start=""') : td;
          })
          .join("")}</tr>`,
    )
    .join("")}</tbody></table>`;
  $("#bp-count").textContent = groupedView
    ? `${rows.length} grouped lines for ${data.summary.parts} parts`
    : `${rows.length} of ${data.rows.length} lines`;
  $$("#bp-table [data-sort]").forEach(
    (b) =>
      (b.onclick = () => {
        sortDir = sortKey === b.dataset.sort ? -sortDir : 1;
        sortKey = b.dataset.sort;
        drawTable();
      }),
  );
  $$("#bp-table .edit-cell").forEach(
    (inp) =>
      (inp.onchange = async () => {
        const id = inp.closest("tr").dataset.id;
        if (!id) return toast("This line exists in the imported file but not on this PCB, so it can't be edited");
        try {
          await api(`/api/boards/${board}/bom-page/${id}`, {
            method: "PATCH",
            json: { field: inp.dataset.k, value: inp.value },
          });
          await load();
          toast("BOM line updated");
        } catch (e) {
          toast(e.message);
        }
      }),
  );
}

function head() {
  const s = data.summary;
  return `<div class="page-head"><div><h1>Bill of materials</h1></div>
      <div class="acts" style="margin:0">
        <a class="btn" href="/api/boards/${board}/bom-page/export/xlsx" title="BOM, grouped lines, zones and summary sheets">Excel</a><a class="btn" href="/api/boards/${board}/bom-page/export/${groupedView ? "grouped" : "csv"}">CSV</a>
        <a class="btn" href="/api/boards/${board}/bom-page/export/cpl" title="Component positions for pick-and-place machines and KiCad">Pick and place</a>
        <a class="btn" href="/api/boards/${board}/bom-page/export/json" title="Complete PCB data as JSON">JSON</a>
        <a class="btn" href="/api/boards/${board}/report" target="_blank" rel="noopener" title="Printable report: overview, functions, costed BOM, thermal data, flags and comments">Report (PDF)</a>
        <label class="btn primary" title="CSV with Ref plus any of MPN, Manufacturer, Value, Package, Mounting, Pins, Rotation, Unit cost, Notes, Qty">Import BOM (CSV)<input type="file" id="bp-import" accept=".csv" hidden></label>
      </div></div>
    <div class="kpis">
      <div class="kpi"><b>${s.parts}</b><span>components across ${s.types} types</span></div>
      <div class="kpi"><b>${pct(s.identified_share)}</b><span>with a part number assigned</span></div>
      <div class="kpi" title="Sum of unit cost × quantity. Typical estimates are used until you enter actual prices."><b>${s.total_cost != null ? money(s.total_cost) : "–"}</b><span>total component cost${s.priced_by_you ? `, ${s.priced_by_you} with actual prices` : " (estimated)"}</span></div>
      <div class="kpi"><b>${num(s.total_heat_w)} W</b><span>total thermal load</span></div>
      <div class="kpi"><b style="color:${s.at_risk ? "var(--fail)" : "var(--ok)"}">${s.at_risk}</b><span>components flagged (${esc(s.risk_level)})</span></div>
    </div>
    <div class="bp-split">
      <section class="card bp-totals-card">
        <div class="bp-totals-head"><h4 class="sec">Totals</h4>
          <div class="seg" id="bp-by" role="tablist"><button data-by="function" class="${totalsBy === "function" ? "on" : ""}">By function</button><button data-by="zone" class="${totalsBy === "zone" ? "on" : ""}">By PCB zone</button></div></div>
        <div id="bp-totals"></div>
      </section>
      <section class="card bp-map-card">
        <div class="bp-totals-head"><h4 class="sec">On the PCB</h4><span class="note" id="bp-map-tip">Hover over a line to locate its component; click a component to jump to its line.</span></div>
        <div class="bp-map" id="bp-map"></div>
      </section>
    </div>
    <section class="card bp-versions" id="bp-versions"></section>
    <div class="bom-tools">
      <input type="search" id="bp-filter" placeholder="Search by component, part number or manufacturer" aria-label="Find in the BOM">
      <select id="bp-only" aria-label="Show"><option value="all">All lines</option><option value="risk">Flagged components</option><option value="unnamed">Missing part number</option><option value="comments">With open comments</option></select>
      <label class="switch"><input type="checkbox" id="bp-group" ${groupedView ? "checked" : ""}><span>Group identical components</span></label>
      <span class="note" id="bp-count"></span>
    </div>
    <div class="bom-scroll" id="bp-table"></div>`;
}

const ZONES = [
  "top left",
  "top center",
  "top right",
  "middle left",
  "middle center",
  "middle right",
  "bottom left",
  "bottom center",
  "bottom right",
];
let totalsBy = "function";

/** The totals card: what the parts do (power, memory, ...) or where they sit (a 3 × 3 grid of the board). */
function drawTotals() {
  const s = data.summary;
  $$("#bp-by button").forEach((b) => b.classList.toggle("on", b.dataset.by === totalsBy));
  if (totalsBy === "zone") {
    const byZone = Object.fromEntries(s.zones.map((z) => [z.zone, z]));
    $("#bp-totals").innerHTML = `<div class="zones">${ZONES.map((z) => {
      const v = byZone[z];
      return `<div class="zone"><b>${z[0].toUpperCase() + z.slice(1)}</b>${v ? `${v.parts} parts, ${num(v.heat_w)} W${v.risks ? `, <span style="color:var(--fail)">${v.risks} flagged</span>` : ""}` : "empty"}</div>`;
    }).join("")}</div>`;
    return;
  }
  const most = Math.max(1, ...s.functions.map((f) => f.parts));
  $("#bp-totals").innerHTML =
    `<table class="fn-tbl"><tr><th>Function</th><th class="num">Components</th><th class="num">Heat</th><th class="num">Est. cost</th></tr>${s.functions
      .map(
        (
          f,
        ) => `<tr data-fn="${esc(f.function)}"><td><span class="fn-name">${esc(f.function)}</span><span class="fn-bar"><i style="width:${(100 * f.parts) / most}%"></i></span></td>
        <td class="num">${f.parts}</td><td class="num">${num(f.heat_w)} W</td><td class="num">${f.cost ? money(f.cost) : "–"}</td></tr>`,
      )
      .join("")}</table>`;
}

/** The PCB drawn small: its photo with every part's box, or (for 3D files) its outline with the parts placed. */
function drawMap() {
  const m = data.board_map;
  const [W, L] = m.size;
  const boxes = Object.entries(m.parts)
    .map(([id, p]) => {
      if (m.picture && p.box) {
        const [x0, y0, x1, y1] = p.box;
        return `<rect data-id="${id}" x="${x0 * W}" y="${y0 * L}" width="${(x1 - x0) * W}" height="${(y1 - y0) * L}"/>`;
      }
      if (p.x == null || p.w == null) return "";
      return `<rect data-id="${id}" x="${p.x - p.w / 2}" y="${L - p.y - p.l / 2}" width="${p.w}" height="${p.l}"/>`;
    })
    .join("");
  $("#bp-map").innerHTML = `<svg viewBox="0 0 ${W} ${L}" preserveAspectRatio="xMidYMid meet">
    ${m.picture ? `<image href="${m.picture}" x="0" y="0" width="${W}" height="${L}" preserveAspectRatio="none"/>` : `<rect class="pcb" x="0" y="0" width="${W}" height="${L}" rx="4"/>`}
    <g class="parts ${m.picture ? "on-photo" : ""}">${boxes}</g></svg>`;
  $("#bp-map").style.aspectRatio = `${W} / ${L}`;
}

/** Light up parts on the map (by id); ``null`` clears. */
function showOnMap(ids) {
  $$("#bp-map rect.hl").forEach((r) => r.classList.remove("hl"));
  $("#bp-map")?.classList.toggle("focus", !!ids?.length);
  for (const id of ids || []) $(`#bp-map rect[data-id="${id}"]`)?.classList.add("hl");
}

/** Reload the BOM and redraw the page, keeping the filter the user typed. */
async function load() {
  const keep = $("#bp-filter")?.value || "",
    only = $("#bp-only")?.value || "all";
  data = await api(`/api/boards/${board}/bom-page`);
  root.innerHTML = head();
  $("#bp-filter").value = keep;
  $("#bp-only").value = only;
  drawTotals();
  drawMap();
  drawVersions(board);
  $$("#bp-by button").forEach(
    (b) =>
      (b.onclick = () => {
        totalsBy = b.dataset.by;
        drawTotals();
      }),
  );
  // a line lights up its part(s) on the map; a part on the map finds its line
  const table = $("#bp-table");
  table.onmouseover = (e) => {
    const tr = e.target.closest("tr[data-ids]");
    showOnMap(tr ? tr.dataset.ids.split(",").filter(Boolean) : null);
  };
  table.onmouseleave = () => showOnMap(null);
  $("#bp-map").onclick = (e) => {
    const id = e.target.closest("rect[data-id]")?.dataset.id;
    if (!id) return;
    const tr = $$("#bp-table tr[data-ids]").find((t) => t.dataset.ids.split(",").includes(id));
    if (!tr) return toast("This component is hidden by the active filter");
    tr.scrollIntoView({ block: "center", behavior: "smooth" });
    tr.classList.add("flash");
    setTimeout(() => tr.classList.remove("flash"), 1600);
    showOnMap([id]);
  };
  $("#bp-filter").oninput = drawTable;
  $("#bp-only").onchange = drawTable;
  $("#bp-group").onchange = (e) => {
    groupedView = e.target.checked;
    sortKey = "no";
    sortDir = 1;
    load();
  };
  $("#bp-import").onchange = async (e) => {
    const f = e.target.files[0];
    e.target.value = "";
    if (!f) return;
    const fd = new FormData();
    fd.append("file", f);
    try {
      const r = await api(`/api/boards/${board}/bom-page/import`, { method: "POST", body: fd });
      toast(
        `Imported ${r.applied} values${r.unmatched.length ? `; ${r.unmatched.length} references not found on this PCB` : ""}`,
        5000,
      );
      load();
    } catch (err) {
      toast(err.message, 6000);
    }
  };
  drawTable();
}

onPage("bom", async ({ board: bid }) => {
  const ready = S.boards.filter((b) => b.status === "ready");
  board = bid || S.current || ready.at(-1)?.id;
  if (!board) return go("/boards");
  if (!bid) return go(`/bom/${board}`);
  const b = S.boards.find((x) => x.id === board);
  $("#board-select").value = board;
  crumbs([["Workspace", "#/boards"], [b?.name || "PCB", `#/twin/${board}`], ["BOM"]]);
  root.innerHTML = '<p class="note">Loading BOM…</p>';
  try {
    await load();
  } catch (e) {
    root.innerHTML = `<p class="note">Couldn't load the BOM: ${esc(e.message)}</p>`;
  }
});
