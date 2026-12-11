// Adding boards from the Boards page: photos (with the AI model to use), 3D models / scans, single parts and the
// demo board. A new board shows the scan screen while it is measured, then opens by itself.
import { api } from "../core/api.js";
import { $, esc, toast } from "../core/dom.js";
import { go } from "../core/router.js";
import { S } from "../core/state.js";
import { refresh, startScan } from "./boards.js";
import { addMsg } from "./chat.js";

/** The detection models offered for photos, with the default first. */
export function drawModelChoice(models) {
  $("#up-model-choice").innerHTML = (models || [])
    .map(
      (m) =>
        `<option value="${esc(m.model)}" ${m.default ? "selected" : ""} ${m.ready ? "" : "disabled"}>${esc(m.label)}${m.ready ? "" : " (add its key in .env)"}</option>`,
    )
    .join("");
}

/** Add a board from a file: upload it, show the scan screen, and open the board when it is measured. */
export async function uploadBoard(f, isPhoto) {
  const fd = new FormData();
  fd.append("file", f);
  fd.append("name", f.name.replace(/\.[^.]+$/, ""));
  if (isPhoto && $("#up-model-choice").value) fd.append("model", $("#up-model-choice").value);
  try {
    const r = await api("/api/boards", { method: "POST", body: fd });
    S.wanted = r.id;
    go("/boards");
    startScan(f, isPhoto);
    refresh();
  } catch (err) {
    toast("Upload failed. " + err.message + " Please try again.", 6000);
  }
}
for (const [id, isPhoto] of [
  ["#up-photo", true],
  ["#up-model", false],
])
  $(id).onchange = (e) => {
    const f = e.target.files[0];
    e.target.value = "";
    if (f) uploadBoard(f, isPhoto);
  };

$("#up-part").onchange = async (e) => {
  const f = e.target.files[0];
  e.target.value = "";
  if (!f) return;
  const fd = new FormData();
  fd.append("file", f);
  try {
    const p = await api("/api/parts", { method: "POST", body: fd });
    addMsg(
      "bot",
      `Analyzed **${esc(p.name)}**: ${esc(p.type)} (${Math.round(p.type_confidence * 100)}% confidence), ${p.w_mm} × ${p.d_mm} × ${p.h_mm} mm, ${esc(p.shape)}, about ${p.heat_w} W.\n\nTry asking: *Where should I mount it?*`,
    );
    toast(`${p.name} added to your components`);
    refresh();
  } catch (err) {
    toast("Unable to read this file. " + err.message, 6000);
  }
};

async function demo() {
  try {
    const r = await api("/api/demo", { method: "POST" });
    S.wanted = r.id;
    go("/boards");
    startScan(null, false, `/api/boards/${r.id}/image/input.jpg`);
    refresh();
  } catch (err) {
    toast(err.message);
  }
}
$("#w-demo").onclick = demo;
