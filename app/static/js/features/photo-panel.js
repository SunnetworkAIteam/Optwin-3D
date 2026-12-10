// Photo & edit tab: the AI boxes on the photo, editing them, and saving (rebuilds the 3D board).
import { PhotoEditor } from "../photo.js";
import { api } from "../core/api.js";
import { $, esc, num, toast } from "../core/dom.js";
import { S, viewer } from "../core/state.js";
import { ctab, hideBusy, selectBoard, showBusy } from "./board-view.js";
import { showDetail } from "./detail.js";

let editor = null; // created the first time the tab opens

// ------------------------------------------------------------------ photo editor
export async function openPhoto() {
  if (!S.data?.has_photo) return;
  if (!editor) {
    editor = new PhotoEditor($("#photo-canvas"), $("#photo-wrap"));
    editor.onChange = (n) => {
      $("#ph-pending").innerHTML = n ? `<span class="pending">${n} unsaved change${n > 1 ? "s" : ""}</span>` : "";
    };
    editor.onSelect = (p) => photoPanel(p);
  }
  if (editor.board === S.current && editor.ops.length) return;
  const d = await api(`/api/boards/${S.current}/detections`);
  editor.types = d.types;
  editor.board = S.current;
  await editor.load(`/api/boards/${S.current}/image/photo.jpg?t=${Date.now()}`, d.parts);
  const sm = S.data.summary;
  $("#ph-w").value = num(sm.face_size_mm[0], 1);
  $("#ph-l").value = num(sm.face_size_mm[1], 1);
  $("#ph-scale").textContent = sm.scale ? `scale: ${sm.scale.how}` : "";
  photoPanel(null);
}
function photoPanel(p) {
  const P = $("#photo-edit");
  if (!p) {
    P.classList.add("hidden");
    return;
  }
  P.classList.remove("hidden");
  P.innerHTML = `<h4>${p.isNew ? "New component" : "#" + p.id + (p.ref ? " " + esc(p.ref) : "")}</h4>
    <div class="note">${p.isNew ? "Added manually" : `AI confidence ${Math.round((p.conf || 0) * 100)}%${p.seen === 2 ? " · confirmed in both passes" : ""}`}${p.mark ? " · Marking: " + esc(p.mark) : ""}</div>
    <label>Type</label><select id="pe-type">${["unknown", ...editor.types].map((t) => `<option ${t === p.type ? "selected" : ""}>${esc(t)}</option>`).join("")}</select>
    <label>Name</label><input id="pe-name" value="${esc(p.name)}">
    <div class="acts"><button class="btn sm primary" id="pe-apply">Apply</button><button class="btn sm danger" id="pe-del">Delete</button>${p.isNew ? "" : '<button class="btn sm" id="pe-3d">Show in 3D</button>'}</div>`;
  $("#pe-apply").onclick = () => {
    editor.rename(p, $("#pe-type").value, $("#pe-name").value);
    photoPanel(p);
  };
  $("#pe-del").onclick = () => editor.remove(p);
  $("#pe-3d")?.addEventListener("click", () => {
    ctab("3d");
    viewer.focus(p.id);
    showDetail(p.id);
  });
}
$("#ph-filter").onchange = (e) => {
  editor.filter = e.target.value;
  editor.draw();
};
$("#ph-undo").onclick = () => editor?.undo();
$("#ph-save").onclick = async () => {
  const ops = editor.payload();
  const sm = S.data.summary,
    w = +$("#ph-w").value,
    l = +$("#ph-l").value;
  if (w && l && (Math.abs(w - sm.face_size_mm[0]) > 0.2 || Math.abs(l - sm.face_size_mm[1]) > 0.2))
    ops.push({ op: "board_size", w_mm: w, l_mm: l });
  if (!ops.length) return toast("No changes to save");
  showBusy("Saving changes and regenerating the twin…");
  try {
    await api(`/api/boards/${S.current}/edit`, { json: { ops } });
    editor.ops = [];
    editor.changed();
    editor.board = null;
    await selectBoard(S.current, true, true);
    toast(`Saved ${ops.length} change${ops.length > 1 ? "s" : ""}`);
  } catch (e) {
    toast("Couldn't save changes. " + e.message);
  }
  hideBusy();
};

/** Show only low-confidence boxes (used by "review them" on the Validation tab). */
export function showLowConfidence() {
  if (editor) {
    editor.filter = "low";
    editor.draw();
  }
}

$("#ph-truth").onclick = async () => {
  if (editor?.ops.length) return toast("Save your changes before setting the ground truth");
  try {
    const r = await api(`/api/boards/${S.current}/truth`, { method: "POST" });
    toast(`Ground truth saved (${r.parts} components). All runs on this PCB will now be scored against it.`, 4500);
  } catch (e) {
    toast(e.message);
  }
};
