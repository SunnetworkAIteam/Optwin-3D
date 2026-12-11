// Library tab: the editable part types used by every calculation.
import { api } from "../core/api.js";
import { $, $$, closeModal, esc, modal, toast } from "../core/dom.js";
import { S } from "../core/state.js";

// Library
export async function drawLib() {
  S.lib = await api("/api/library");
  const f = ($("#lib-filter").value || "").toLowerCase();
  const cols = [
    ["w", "W"],
    ["d", "D"],
    ["h", "H"],
    ["heat_w", "Heat W"],
    ["c_per_w", "°C/W"],
    ["clearance_mm", "Gap"],
    ["pins", "Pins"],
  ];
  const names = Object.keys(S.lib)
    .filter((n) => !f || n.includes(f) || (S.lib[n].role || "").toLowerCase().includes(f))
    .sort();
  $("#lib-table").innerHTML =
    `<table class="tbl"><tr><th>Type</th>${cols.map(([, h]) => `<th>${h}</th>`).join("")}<th>Edge</th><th></th></tr>` +
    names
      .map((n) => {
        const t = S.lib[n];
        return `<tr data-n="${esc(n)}"><td title="${esc(t.role || "")}"><b>${esc(n)}</b></td>${cols.map(([k]) => `<td><input class="edit-cell" style="width:46px" data-k="${k}" value="${t[k] ?? ""}"></td>`).join("")}
      <td><input type="checkbox" data-k="edge" ${t.edge ? "checked" : ""}></td><td><button class="btn ghost sm" data-del="${esc(n)}">✕</button></td></tr>`;
      })
      .join("") +
    "</table>";
  $$("#lib-table input").forEach(
    (inp) =>
      (inp.onchange = async () => {
        const tr = inp.closest("tr"),
          body = {};
        $$("input", tr).forEach((i) => (body[i.dataset.k] = i.type === "checkbox" ? i.checked : i.value));
        try {
          await api(`/api/library/${encodeURIComponent(tr.dataset.n)}`, { method: "PUT", json: body });
          toast("Saved. Applied to all future analyses.");
        } catch (e) {
          toast(e.message);
        }
      }),
  );
  $$("#lib-table [data-del]").forEach(
    (b) =>
      (b.onclick = async () => {
        await api(`/api/library/${encodeURIComponent(b.dataset.del)}`, { method: "DELETE" });
        drawLib();
      }),
  );
}
$("#lib-filter").oninput = drawLib;
$("#lib-add").onclick = () => {
  modal(`<h3>Add a component type</h3><div class="field"><label>Type name</label><input id="lt-name" placeholder="e.g. TPM module"></div>
    <div class="row">${["w", "d", "h", "heat_w", "c_per_w", "clearance_mm", "pins"].map((k) => `<div class="field" style="flex:1"><label>${k}</label><input id="lt-${k}" type="number" step="0.1"></div>`).join("")}</div>
    <div class="field"><label>Role</label><input id="lt-role"></div><div class="field inline"><input type="checkbox" id="lt-edge"><label for="lt-edge">Must be placed at a PCB edge</label></div>
    <div class="acts"><button class="btn" data-close>Cancel</button><button class="btn primary" id="lt-save">Add</button></div>`);
  $("#lt-save").onclick = async () => {
    const n = $("#lt-name").value.trim().toLowerCase();
    if (!n) return;
    const body = { role: $("#lt-role").value, edge: $("#lt-edge").checked };
    ["w", "d", "h", "heat_w", "c_per_w", "clearance_mm", "pins"].forEach((k) => {
      if ($("#lt-" + k).value) body[k] = $("#lt-" + k).value;
    });
    await api(`/api/library/${encodeURIComponent(n)}`, { method: "PUT", json: body });
    closeModal();
    drawLib();
    toast("Component type added");
  };
};
