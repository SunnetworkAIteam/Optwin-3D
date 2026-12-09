// The Explore pop-up on the product page: drop or choose a photo, CAD model or 3D scan to build a new twin, or pick
// up a recent one. It replaces the old Workspace upload area.
import { api } from "../core/api.js";
import { $, closeModal, esc, modal } from "../core/dom.js";
import { go } from "../core/router.js";
import { uploadBoard } from "./uploads.js";

const PHOTO = /\.(jpe?g|png|webp|bmp|tiff?)$/i;
const ACCEPT =
  ".jpg,.jpeg,.png,.webp,.bmp,.tif,.tiff,.glb,.gltf,.obj,.stl,.ply,.off,.3mf,.step,.stp,.iges,.igs,.e57,.las,.laz,.xyz,.csv,.json,.pts";

function start(file) {
  if (!file) return;
  closeModal();
  uploadBoard(file, PHOTO.test(file.name)); // a photo is read by the AI; a model or scan is measured directly
}

async function recent() {
  try {
    const r = await api("/api/boards");
    const list = (Array.isArray(r) ? r : r.boards || []).filter((b) => b.status === "ready");
    list.sort((a, b) => (b.created || 0) - (a.created || 0));
    return list.slice(0, 3);
  } catch {
    return [];
  }
}

export async function openExplore() {
  modal(`<button class="card-x" data-close aria-label="Close" title="Close">×</button>
    <div class="ex">
      <h3>Start exploring</h3>
      <label class="ex-drop" id="ex-drop">
        <input type="file" id="ex-file" accept="${ACCEPT}" hidden />
        <span class="ex-ic"><svg viewBox="0 0 24 24"><path d="M12 16V4M6 10l6-6 6 6M4 20h16" /></svg></span>
        <b>Choose your model</b>
      </label>      <div class="ex-recent" id="ex-recent"></div>
      <p class="ex-foot">Fitting a single component? <button class="link" type="button" id="ex-part">Measure it on its own</button></p>
    </div>`);
  const drop = $("#ex-drop");
  $("#ex-file").onchange = (e) => start(e.target.files[0]);
  drop.ondragover = (e) => {
    e.preventDefault();
    drop.classList.add("over");
  };
  drop.ondragleave = () => drop.classList.remove("over");
  drop.ondrop = (e) => {
    e.preventDefault();
    start(e.dataTransfer.files[0]);
  };
  $("#ex-part").onclick = () => {
    closeModal();
    $("#up-part").click();
  };
  const list = await recent();
  const box = $("#ex-recent");
  if (box && list.length)
    box.innerHTML = `<h4>Pick up where you left off</h4>${list
      .map(
        (b) =>
          `<button type="button" class="ex-item" data-open="${esc(b.id)}"><b>${esc(b.name)}</b><span>${
            b.parts ? `${b.parts} parts` : ""
          }</span><svg viewBox="0 0 24 24"><path d="M9 6l6 6-6 6" /></svg></button>`,
      )
      .join("")}`;
  box?.addEventListener("click", (e) => {
    const b = e.target.closest("[data-open]");
    if (!b) return;
    closeModal();
    go(`/twin/${b.dataset.open}`);
  });
}

document.addEventListener("click", (e) => {
  if (e.target.closest("#hz-explore")) openExplore();
});
// leaving the page closes the pop-up
addEventListener("hashchange", () => document.querySelector(".ex") && closeModal());