// Alternatives tab: checked alternatives for one part, and the editable SKU catalog.
import { api } from "../core/api.js";
import { $, $$, closeModal, esc, modal, num, toast } from "../core/dom.js";
import { S, viewer } from "../core/state.js";
import { send } from "../features/chat.js";
import { tab } from "../features/tabs.js";

// Alternatives
export async function loadAlternatives(id) {
  const r = await api(`/api/boards/${S.current}/parts/${id}/alternatives`);
  const cls = { yes: "ok", "possible with changes": "warn", no: "fail" };
  $("#alt-part").innerHTML =
    `<h4 class="sec">Alternatives for #${id} · ${esc(r.current.type)} (${esc(r.current.size)} mm, ~${num(r.current.temp_c)} °C)</h4>
    ${
      r.rows.length
        ? `<table class="tbl"><tr><th>Option</th><th>Area saved</th><th>Height</th><th>Est. °C</th><th>Verdict</th><th></th></tr>` +
          r.rows
            .map(
              (
                x,
              ) => `<tr><td><b>${esc(x.name)}</b><div class="note">${esc(x.size)} mm · ${esc(x.vendor)} · ${x.heat_w} W${x.notes ? " · " + esc(x.notes) : ""}</div>
      ${x.problems.length ? `<div class="note" style="color:var(--warn)">${x.problems.map(esc).join("<br>")}</div>` : ""}</td>
      <td>${x.area_saved_mm2 > 0 ? "+" : ""}${num(x.area_saved_mm2, 0)} mm²</td><td>${x.height_change_mm > 0 ? "+" : ""}${num(x.height_change_mm)} mm</td>
      <td>${num(x.T_new, 0)}</td><td><span class="pill ${cls[x.answer]}">${esc(x.answer)}</span></td>
      <td><button class="btn sm" data-chk="${esc(x.size.replace(/ /g, ""))}" data-type="${esc(S.skus.find((s) => s.id === x.id)?.type || r.current.type)}" data-name="${esc(x.name)}">Full analysis</button></td></tr>`,
            )
            .join("") +
          "</table>"
        : `<p class="note">No catalog entries for a ${esc(r.current.type)} yet. Add them below.</p>`
    }`;
  $$("#alt-part [data-chk]").forEach(
    (b) =>
      (b.onclick = () => {
        tab("chat");
        send(`Replace #${id} with a ${b.dataset.chk} ${b.dataset.type}`);
      }),
  );
  viewer.apply({ highlight: [id], options: [] });
}
export async function drawSkus() {
  S.skus = await api("/api/skus");
  const f = ($("#sku-filter").value || "").toLowerCase();
  const cols = [
    ["name", "Name"],
    ["function", "Function"],
    ["type", "Type"],
    ["w", "W"],
    ["d", "D"],
    ["h", "H"],
    ["heat_w", "W heat"],
    ["pins", "Pins"],
    ["vendor", "Vendor"],
  ];
  const rows = S.skus.filter((s) => !f || JSON.stringify(s).toLowerCase().includes(f));
  $("#sku-table").innerHTML =
    `<div class="tblwrap"><table class="tbl"><tr>${cols.map(([, h]) => `<th>${h}</th>`).join("")}<th></th></tr>` +
    rows
      .map(
        (s) =>
          `<tr data-id="${esc(s.id)}">${cols.map(([k]) => `<td><input class="edit-cell" data-k="${k}" value="${esc(s[k] ?? "")}" ${["w", "d", "h", "heat_w", "pins"].includes(k) ? 'style="width:52px"' : ""}></td>`).join("")}
     <td><button class="btn ghost sm" data-del="${esc(s.id)}" title="Delete">✕</button></td></tr>`,
      )
      .join("") +
    "</table></div>";
  $$("#sku-table input").forEach(
    (inp) =>
      (inp.onchange = async () => {
        const tr = inp.closest("tr"),
          item = { ...S.skus.find((s) => s.id === tr.dataset.id) };
        $$("input", tr).forEach((i) => (item[i.dataset.k] = i.value));
        try {
          await api("/api/skus", { method: "PUT", json: item });
          toast("Catalog entry saved");
        } catch (e) {
          toast(e.message);
        }
      }),
  );
  $$("#sku-table [data-del]").forEach(
    (b) =>
      (b.onclick = async () => {
        await api(`/api/skus/${b.dataset.del}`, { method: "DELETE" });
        drawSkus();
      }),
  );
}
$("#sku-filter").oninput = drawSkus;
$("#sku-add").onclick = () => {
  modal(`<h3>Add an alternative component</h3>
    ${[
      ["name", "Name (e.g. Intel LGA1851 socket)"],
      ["function", "Function (e.g. CPU socket, Memory, Storage, VRM)"],
      ["vendor", "Vendor"],
    ]
      .map(([k, l]) => `<div class="field"><label>${l}</label><input id="n-${k}"></div>`)
      .join("")}
    <div class="field"><label>Component type</label><select id="n-type">${Object.keys(S.lib)
      .sort()
      .map((t) => `<option>${esc(t)}</option>`)
      .join("")}</select></div>
    <div class="row">${["w", "d", "h", "heat_w", "pins"].map((k) => `<div class="field" style="flex:1"><label>${{ w: "W mm", d: "D mm", h: "H mm", heat_w: "Heat W", pins: "Pins" }[k]}</label><input id="n-${k}" type="number" step="0.1"></div>`).join("")}</div>
    <div class="field"><label>Notes</label><input id="n-notes"></div>
    <div class="acts"><button class="btn" data-close>Cancel</button><button class="btn primary" id="n-save">Add</button></div>`);
  $("#n-save").onclick = async () => {
    const it = {};
    ["name", "function", "vendor", "type", "w", "d", "h", "heat_w", "pins", "notes"].forEach(
      (k) => (it[k] = $("#n-" + k).value),
    );
    try {
      await api("/api/skus", { method: "PUT", json: it });
      closeModal();
      drawSkus();
      toast("Catalog entry added");
    } catch (e) {
      toast(e.message);
    }
  };
};
