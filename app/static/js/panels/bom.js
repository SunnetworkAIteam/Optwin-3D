// Parts tab: the BOM grouped by type and as a filterable table.
import { colourOf } from "../viewer.js";
import { api } from "../core/api.js";
import { $, $$, esc, num } from "../core/dom.js";
import { S, viewer } from "../core/state.js";
import { showDetail } from "../features/detail.js";

// Parts (BOM)
export async function loadBom() {
  if (!S.current) return;
  S.bom = await api(`/api/boards/${S.current}/bom`);
  $("#bom-csv").href = `#/bom/${S.current}`;
  $("#bom-group").innerHTML =
    `<table class="tbl"><tr><th>Type</th><th>Qty</th><th>Typical size (mm)</th></tr>` +
    S.bom.grouped
      .map(
        (g) =>
          `<tr class="click" data-type="${esc(g.type)}"><td><i style="display:inline-block;width:9px;height:9px;border-radius:2px;background:${colourOf(g.type)};margin-right:6px"></i>${esc(g.type)}</td><td>${g.qty}</td><td>${esc(g.typical_size_mm)}</td></tr>`,
      )
      .join("") +
    "</table>";
  $$("#bom-group tr[data-type]").forEach(
    (tr) =>
      (tr.onclick = () => {
        $("#bom-filter").value = tr.dataset.type;
        drawBom();
        viewer.apply({
          highlight: S.bom.rows.filter((r) => r.type === tr.dataset.type && r.id).map((r) => r.id),
          options: [],
        });
      }),
  );
  drawBom();
}
function drawBom() {
  if (!S.bom) return;
  const f = $("#bom-filter").value.toLowerCase();
  const rows = S.bom.rows.filter(
    (r) => !f || [r.ref, r.name, r.type, r.side, r.source].join(" ").toLowerCase().includes(f),
  );
  $("#bom-table").innerHTML =
    `<h4 class="sec">${rows.length} of ${S.bom.rows.length} components</h4><table class="tbl"><tr><th>#</th><th>Ref</th><th>Name / type</th><th>W×L×H mm</th><th>°C</th><th>Source</th></tr>` +
    rows
      .map(
        (
          r,
        ) => `<tr class="click" data-id="${r.id ?? ""}"><td>${r.no}</td><td>${esc(r.ref)}</td><td>${esc(r.name)}${r.name !== r.type ? `<br><span class="note">${esc(r.type)}</span>` : ""}</td>
      <td>${num(r.w_mm, 1)} × ${num(r.l_mm, 1)} × ${num(r.h_mm, 1)}</td><td>${r.temp_c ?? "–"}</td>
      <td><span class="pill ${r.source === "model file" ? "file" : r.source === "you" ? "you" : (r.confidence ?? 1) < 0.5 ? "fail" : (r.confidence ?? 1) < 0.75 ? "warn" : "ok"}">${esc(r.source)}${r.confidence != null && r.source !== "model file" ? " " + Math.round(r.confidence * 100) + "%" : ""}</span></td></tr>`,
      )
      .join("") +
    "</table>";
  $$("#bom-table tr[data-id]").forEach(
    (tr) =>
      (tr.onclick = () => {
        if (tr.dataset.id) {
          viewer.focus(+tr.dataset.id);
          showDetail(+tr.dataset.id);
        }
      }),
  );
}
$("#bom-filter").oninput = drawBom;
