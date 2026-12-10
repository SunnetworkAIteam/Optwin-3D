// Part inspector: opens beside the 3D board when a part is clicked. The part stays in the spotlight on the board
// while the inspector shows everything about it (identity, size, heat, fit, alternatives, BOM fields, actions),
// so nobody has to leave the board to read the details. The full part page is one click away.
import { marked } from "../../vendor/marked.esm.js";
import { MiniViewer } from "../viewer.js";
import { api } from "../core/api.js";
import { $, $$, esc, num, toast } from "../core/dom.js";
import { go } from "../core/router.js";
import { S, session, viewer } from "../core/state.js";
import { altsCard, fitsCard, identityCard, physicsCard, sizeCard } from "../pages/part.js";
import { ctab, hideBusy, selectBoard, showBusy } from "./board-view.js";
import { send, showContext } from "./chat.js";
import { onCommentsChange, openCount, partCommentsHtml, wireComments } from "./comments.js";
import { tab } from "./tabs.js";

const box = $("#detail");
let mini = null; // the small 3D view of the selected part, created on first use
let d = null; // the part shown
let itab = "overview";
const lazy = {}; // fits and alternatives, loaded when their tab is first opened

/** Called by the tour so its own controls stay in charge of the spotlight. */
export const inspector = { onClose: null, spotlight: true };

const healthPill = (h) => (h == null ? "" : h >= 80 ? "ok" : h >= 55 ? "warn" : "fail");

// ------------------------------------------------------------------ open / close
export async function showDetail(id, { orbit = false } = {}) {
  if (!S.current) return;
  const want = id;
  S.wantDetail = id;
  S.selected = id;
  showContext();
  if (viewer.mode === "orbit" || viewer.mode === "tour") viewer.isolate(id, { orbit });
  else viewer.apply({ highlight: [id], options: [] });
  box.classList.add("open"); // open at once; fill in when the data arrives
  viewer.setInset(innerWidth > 760 ? box.offsetWidth + 24 : 0);
  $("#d-title").innerHTML = `<h3>#${id} <small>loading…</small></h3>`;
  $("#d-stats").innerHTML = "";
  $("#d-body").innerHTML = "";
  $("#d-answer")?.remove();
  let page;
  try {
    page = await api(`/api/boards/${S.current}/parts/${id}/page`);
  } catch (e) {
    $("#d-title").innerHTML = `<h3>#${id} <small>Couldn't load this component: ${esc(e.message)}</small></h3>`;
    return;
  }
  if (S.wantDetail !== want) return; // another part was clicked meanwhile
  d = S.detail = page;
  delete lazy.fits;
  delete lazy.alts;
  drawHead();
  drawVisual();
  drawTab();
}

export function closeDetail() {
  box.classList.remove("open");
  viewer.setInset(0);
  viewer.clearIsolate();
  S.detail = d = null;
  S.selected = null;
  showContext();
  inspector.onClose?.();
}

// ------------------------------------------------------------------ header, close-up and key numbers
function drawHead() {
  const ph = d.physics || {};
  $("#d-title").innerHTML =
    `<h3>#${d.id} ${esc(d.ref || "")} ${esc(d.name)}</h3><small>${esc(d.type)}${d.role ? ", " + esc(d.role) : ""}</small>`;
  const i = d.ids.indexOf(d.id);
  $("#d-prev").title = `Previous component (${i + 1} of ${d.ids.length})`;
  $("#d-next").title = `Next component (${i + 1} of ${d.ids.length})`;
  const h = ph.health?.score;
  $("#d-stats").innerHTML = `
    <div><b>${num(d.size[0], 1)} × ${num(d.size[1], 1)}</b><span>mm footprint</span></div>
    <div><b>${num(d.size[2], 1)} mm</b><span>height</span></div>
    <div><b>${ph.temp_c != null ? num(ph.temp_c, 0) + " °C" : "–"}</b><span>${ph.max_temp_c ? `of ${num(ph.max_temp_c, 0)} °C rated` : "temperature"}</span></div>
    <div><b class="pill ${healthPill(h)}">${h ?? "–"}</b><span>health</span></div>`;
}

function drawVisual() {
  const photo = d.photo || {};
  const sharp = photo.sharp !== false;
  if (!mini) mini = new MiniViewer($("#mini"));
  else mini.attach($("#mini"));
  // a tiny part covers only a few photo pixels: a plain color reads better on the 3D model than a smeared texture
  const tex = d.has_crop && sharp ? `/api/boards/${S.current}/parts/${d.id}/crop.jpg` : null;
  mini.show({ size: d.size, shape: d.shape, type: d.type }, tex);
  const fig = $("#d-photo");
  fig.classList.toggle("hidden", !d.has_crop);
  if (!d.has_crop) return;
  showPhoto(true);
  const px = photo.part_px ? `${photo.part_px[0]} × ${photo.part_px[1]} px in the PCB capture` : "";
  $("#d-photo figcaption").innerHTML = sharp
    ? `Component shown inside the gold frame. ${esc(px)}. Enhanced for viewing; measurements use the original.`
    : `Component shown inside the gold frame. It covers only ${esc(px)}, so detail is limited even after enhancement. A closer capture of this area gives a sharper view.`;
}
function showPhoto(enhanced) {
  const url = `/api/boards/${S.current}/parts/${d.id}/crop.jpg?context=1${enhanced ? "&enhanced=1" : ""}`;
  const fig = $("#d-photo");
  fig.classList.add("loading");
  $("#d-photo img").onload = () => fig.classList.remove("loading");
  $("#d-photo img").src = url;
  $("#d-photo-tag").textContent = enhanced ? "Enhanced view" : "Original view";
  $("#d-photo-swap").textContent = enhanced ? "View original" : "View enhanced";
  $("#d-photo-swap").dataset.enhanced = enhanced ? "1" : "";
}
$("#d-photo-swap").onclick = (e) => d && showPhoto(!e.target.dataset.enhanced);
$("#d-photo img").onclick = () => d && window.open($("#d-photo img").src, "_blank");

// ------------------------------------------------------------------ tabs
function drawTab() {
  $$("#d-tabs button").forEach((b) => b.classList.toggle("on", b.dataset.i === itab));
  const altTab = $('#d-tabs [data-i="alts"]');
  altTab.textContent = d.alternatives ? `Alternatives (${d.alternatives})` : "Alternatives";
  const n = openCount(d.id);
  $('#d-tabs [data-i="comments"]').textContent = n ? `Comments (${n})` : "Comments";
  const body = $("#d-body");
  body.scrollTop = 0;
  if (itab === "overview") body.innerHTML = overview();
  if (itab === "physics") body.innerHTML = physicsCard(d);
  if (itab === "bom") body.innerHTML = bomTab();
  if (itab === "actions") body.innerHTML = actionsTab();
  if (itab === "comments") body.innerHTML = partCommentsHtml(d.id);
  if (itab === "fit")
    loadInto("fits", `/api/boards/${S.current}/parts/${d.id}/fits`, fitsCard, "Calculating surrounding clearance…");
  if (itab === "alts") {
    if (!d.alternatives) body.innerHTML = '<p class="note">No alternatives in the catalog for this component type.</p>';
    else loadInto("alts", `/api/boards/${S.current}/parts/${d.id}/alternatives`, altsCard, "Finding alternatives…");
  }
  wire();
}
$$("#d-tabs button").forEach(
  (b) =>
    (b.onclick = () => {
      itab = b.dataset.i;
      if (d) drawTab();
    }),
);

/** Open the Comments tab of the part on show (used by the comment pins and the Comments panel). */
export function showCommentsTab() {
  itab = "comments";
  if (d) drawTab();
}
wireComments($("#d-body"), () => d?.id);
onCommentsChange(() => {
  if (!d) return;
  const n = openCount(d.id);
  $('#d-tabs [data-i="comments"]').textContent = n ? `Comments (${n})` : "Comments";
  if (itab === "comments") $("#d-body").innerHTML = partCommentsHtml(d.id);
});

async function loadInto(key, url, render, waiting) {
  const body = $("#d-body");
  const id = d.id;
  if (!lazy[key]) {
    body.innerHTML = `<p class="note">${waiting}</p>`;
    try {
      lazy[key] = await api(url);
    } catch (e) {
      body.innerHTML = `<p class="note">${esc(e.message)}</p>`;
      return;
    }
  }
  if (!d || d.id !== id || (itab !== key && !(key === "fits" && itab === "fit"))) return;
  body.innerHTML = render(lazy[key]) || '<p class="note">No data available.</p>';
  wire();
}

function overview() {
  const nb = d.neighbours.length
    ? `<section class="card"><h3>Neighbors</h3><div class="chips">${d.neighbours
        .map(
          (n) =>
            `<button class="chip" data-nb="${n.id}">#${n.id} ${esc(n.ref || n.type)} <small>${n.dist_mm} mm</small></button>`,
        )
        .join("")}</div></section>`
    : "";
  return identityCard(d) + sizeCard(d) + nb;
}

function bomTab() {
  const b = d.bom || {};
  const field = (k, label, value) =>
    `<div class="field"><label for="ib-${k}">${label}</label><input id="ib-${k}" data-k="${k}" value="${esc(value ?? "")}"></div>`;
  return `<section class="card"><h3>BOM fields</h3>
    ${field("mpn", "Part number", b.mpn)}${field("manufacturer", "Manufacturer", b.manufacturer)}${field("notes", "Notes", b.notes)}
    <p class="note">Changes are saved automatically and reflected on the BOM page.</p></section>`;
}

function actionsTab() {
  const editable = S.data.has_photo;
  return `<section class="card"><h3>Component actions</h3><div class="acts">
      <button class="btn sm" data-a="spots">Show alternative placements</button>
      ${viewer.mode === "orbit" ? `<button class="btn sm" data-a="walk">Walk to component</button>` : ""}
      <button class="btn sm" data-a="focus">Zoom to component</button>
      <button class="btn sm" data-q="Replace #${d.id} with ">Replace…</button>
      <button class="btn sm" data-q="Make #${d.id} 30% smaller" data-send>30% smaller</button>
      <button class="btn sm" data-q="Move #${d.id}" data-send>Move</button>
      <button class="btn sm" data-a="rename">Rename or change type</button>
      <button class="btn sm" data-look>Request AI close-up analysis</button>
      ${editable ? `<button class="btn sm danger" data-a="delete">Delete</button>` : ""}
    </div><div id="d-form"></div></section>`;
}

// ------------------------------------------------------------------ wiring inside the body
function wire() {
  const body = $("#d-body");
  $$("[data-nb]", body).forEach((a) => (a.onclick = () => showDetail(+a.dataset.nb)));
  $$("input[data-k]", body).forEach(
    (inp) =>
      (inp.onchange = async () => {
        try {
          await api(`/api/boards/${S.current}/bom-page/${d.id}`, {
            method: "PATCH",
            json: { field: inp.dataset.k, value: inp.value },
          });
          d.bom[inp.dataset.k] = inp.value;
          toast("Component updated");
        } catch (e) {
          toast(e.message);
        }
      }),
  );
  $$("[data-q]", body).forEach(
    (b) =>
      (b.onclick = () => {
        tab("chat");
        if (b.dataset.send !== undefined) send(b.dataset.q);
        else {
          $("#q").value = b.dataset.q;
          $("#q").focus();
        }
      }),
  );
  $("[data-look]", body)?.addEventListener("click", () => {
    tab("chat");
    send(`look at part #${d.id}: what is written on it and what exactly is it?`);
  });
  $$("[data-a=spots]", body).forEach(
    (b) =>
      (b.onclick = async () => {
        showBusy("Finding all compatible placements…");
        try {
          const f = lazy.fits || (lazy.fits = await api(`/api/boards/${S.current}/parts/${d.id}/fits`));
          viewer.clearIsolate();
          viewer.apply({ highlight: [d.id], options: [] });
          viewer.showSpots(f.spots);
          toast(
            f.spots.length ? `${f.spots.length} compatible placements found; green is optimal` : "No other location on this PCB can fit this component",
          );
        } catch (e) {
          toast(e.message);
        }
        hideBusy();
      }),
  );
  $("[data-a=focus]", body)?.addEventListener("click", () => {
    ctab("3d");
    viewer.focus(d.id);
  });
  $("[data-a=walk]", body)?.addEventListener("click", async () => {
    const id = d.id;
    const { setMode } = await import("../twin/modes.js");
    setMode("walk");
    viewer.walkTo(id, () => showDetail(id));
  });
  $("[data-a=delete]", body)?.addEventListener("click", async (e) => {
    if (!e.target.dataset.armed) {
      e.target.dataset.armed = 1;
      e.target.textContent = "Click again to confirm";
      return;
    }
    showBusy("Deleting and regenerating the twin…");
    await api(`/api/boards/${S.current}/edit`, { json: { ops: [{ op: "delete", id: d.id }] } });
    closeDetail();
    await selectBoard(S.current, true, true);
    toast("Component deleted");
  });
  $("[data-a=rename]", body)?.addEventListener("click", async () => {
    if (!Object.keys(S.lib).length) S.lib = await api("/api/library");
    $("#d-form").innerHTML =
      `<div class="field" style="margin-top:12px"><label for="r-type">Type</label><select id="r-type">${Object.keys(
        S.lib,
      )
        .sort()
        .map((t) => `<option ${t === d.type ? "selected" : ""}>${esc(t)}</option>`)
        .join("")}</select></div>
      <div class="field"><label for="r-name">Name</label><input id="r-name" value="${esc(d.name)}"></div><button class="btn primary sm" id="r-save">Save</button>`;
    $("#r-save").onclick = async () => {
      showBusy("Saving…");
      await api(`/api/boards/${S.current}/rename_part`, {
        json: { id: d.id, type: $("#r-type").value, name: $("#r-name").value },
      });
      await selectBoard(S.current, true, true);
      showDetail(d.id);
      toast("Changes saved. Thermal map and BOM updated.");
    };
  });
}

// ------------------------------------------------------------------ header buttons and the question box
function stepPart(dir) {
  if (!d) return;
  const i = d.ids.indexOf(d.id);
  showDetail(d.ids[(i + dir + d.ids.length) % d.ids.length]);
}
$("#d-prev").onclick = () => stepPart(-1);
$("#d-next").onclick = () => stepPart(1);
$("#d-full").onclick = () => d && go(`/part/${S.current}/${d.id}`);
$("#d-close").onclick = () => {
  closeDetail();
  viewer.apply(null);
};
$("#d-ask").onsubmit = async (e) => {
  e.preventDefault();
  const q = $("#d-q").value.trim();
  if (!q || !d) return;
  let out = $("#d-answer");
  if (!out) {
    out = document.createElement("div");
    out.id = "d-answer";
    out.className = "d-answer";
    $("#d-ask").before(out);
  }
  out.innerHTML = '<p class="note">Thinking…</p>';
  $("#d-q").value = "";
  try {
    const r = await api("/api/chat", { json: { message: q, session: session.id, board: S.current, part: d.id } });
    out.innerHTML = `<button class="icon-btn" aria-label="Hide answer" data-hide>✕</button><p class="q">${esc(q)}</p>${marked.parse(r.text || "")}`;
    $("[data-hide]", out).onclick = () => out.remove();
  } catch (err) {
    out.innerHTML = `<p class="note">${esc(err.message)}</p>`;
  }
};
document.addEventListener("keydown", (e) => {
  if (!box.classList.contains("open") || e.target.closest("input, textarea, select")) return;
  if (viewer.mode === "walk") return; // arrows walk the board there
  if (e.key === "ArrowRight" || e.key === "]") stepPart(1);
  if (e.key === "ArrowLeft" || e.key === "[") stepPart(-1);
});
