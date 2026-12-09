// Inspect (the second mode of the Compare page): check a new photo of a board against its measured PCB (missing,
// burnt, shifted or extra parts), and add angled photos or a video so the 3D PCB gets real part heights.
import { api } from "../core/api.js";
import { $, $$, crumbs, esc, num, toast } from "../core/dom.js";
import { go, onPage } from "../core/router.js";
import { S } from "../core/state.js";
import { modeSwitch } from "./compare.js";

const root = $("#inspect-page");
let board = null,
  poll = null;

const KIND_TEXT = {
  missing: "Missing",
  damaged: "Discolored or burnt",
  "wrong part": "Different part fitted",
  shifted: "Shifted",
  changed: "Changed",
  extra: "Extra part or object",
};

function layout(b) {
  return `<div class="page-head"><div><p class="lede">A new photo checked against the PCB.</p></div>
      <div class="seg mode-switch">${modeSwitch("inspect")}</div></div>
    <div class="inspect-grid">
      <div style="display:grid;gap:16px">
        <section class="card"><h3>New photo</h3>
          <label class="drop" id="ins-drop" style="margin-top:10px"><input type="file" id="ins-file" accept=".jpg,.jpeg,.png,.webp" hidden>
            <b>Choose or drop a photo</b><span class="note">Same board, roughly the same view. Framing and small rotations are fine.</span></label>
          <div class="field" style="margin-top:12px"><label for="ins-mode">Check</label>
            <select id="ins-mode"><option value="quick">Quick: compare the photos (no AI, no cost)</option><option value="full">Full: also find parts with the AI</option></select></div>
          <button class="btn" id="ins-test">Try a test photo with planted defects</button>
        </section>
        <section class="card"><h3>Real heights from more views</h3>
          <p class="note">A top photo cannot show height, so heights start as typical values. Add angled photos or a short video and Optwin measures each tall part.</p>
          <label class="btn" style="margin-top:4px">Add angled photos or a video<input type="file" id="views-file" accept=".jpg,.jpeg,.png,.webp,.mp4,.mov,.m4v,.webm" multiple hidden></label>
          <div class="views-strip" id="views-strip" style="margin-top:10px"></div>
          <div id="views-info" class="note"></div>
          <button class="btn primary" id="views-measure" style="margin-top:8px">Measure heights and update the 3D PCB</button>
        </section>
        <section class="card"><h3>Past inspections</h3><div id="ins-history"></div></section>
      </div>
      <section class="card" id="ins-result"><h3>Result</h3><p class="note">Run an inspection to see the result here.</p></section>
    </div>`;
}

function drawResult(job) {
  const el = $("#ins-result");
  if (job.status !== "done") {
    el.innerHTML = `<h3>Result</h3><p class="note">${job.status === "failed" ? `The inspection failed: ${esc(job.message)}` : esc(job.message || "Waiting to start")}</p>${job.status === "failed" ? "" : '<div class="bar"><i style="width:60%"></i></div>'}`;
    return;
  }
  const r = job.result;
  const fails = r.findings.filter((f) => f.severity === "fail").length;
  const title =
    r.verdict === "pass"
      ? "No differences found"
      : `${r.findings.length} finding${r.findings.length > 1 ? "s" : ""}, ${fails} serious`;
  el.innerHTML = `<h3>Result</h3>
    <div class="verdict-banner ${r.verdict}" style="margin-top:10px">${r.verdict === "pass" ? "Pass" : r.verdict === "warn" ? "Check" : "Fail"}: ${esc(title)}</div>
    <img class="insp-img" src="${r.image}?t=${Date.now()}" alt="The new photo aligned to the original, with findings marked">
    <p class="note">${esc(r.alignment.method)}. ${r.checked} parts compared, ${r.mode === "full" ? "with AI part finding" : "by image only"}${job.seconds ? `, in ${num(job.seconds)} s` : ""}.</p>
    ${r.findings.length ? `<ol class="findings">${r.findings.map((f) => `<li><span class="pill ${f.severity}">${esc(KIND_TEXT[f.kind] || f.kind)}</span> ${f.part != null ? `<a href="#/part/${board}/${f.part}">#${f.part} ${esc(f.ref || "")} ${esc(f.name)}</a>` : esc(f.name)}${f.shift_mm ? `, ${num(f.shift_mm)} mm` : ""}${f.note ? ` <span class="note">${esc(f.note)}</span>` : ""}${f.delta_e != null ? ` <span class="note">colour change ${num(f.delta_e)}</span>` : ""}</li>`).join("")}</ol>` : ""}
    ${r.planted ? `<p class="note">Planted in the test photo: ${r.planted.map((p) => `#${p.part} ${esc(p.kind)}`).join(", ")}.</p>` : ""}`;
}

async function history() {
  const list = await api(`/api/boards/${board}/inspections`).catch(() => []);
  $("#ins-history").innerHTML = list.length
    ? `<ul style="margin:8px 0 0;padding-left:18px">${list.map((j) => `<li><a href="#" data-job="${j.id}">${new Date(j.created * 1000).toLocaleString()}</a> <span class="note">${esc(j.meta?.mode || "")}, ${esc(j.status)}</span></li>`).join("")}</ul>`
    : '<p class="note">None yet.</p>';
  $$("#ins-history [data-job]").forEach(
    (a) =>
      (a.onclick = async (e) => {
        e.preventDefault();
        drawResult(await api(`/api/boards/${board}/jobs/${a.dataset.job}`));
      }),
  );
}

function follow(jid, after) {
  clearInterval(poll);
  const tick = async () => {
    let job;
    try {
      job = await api(`/api/boards/${board}/jobs/${jid}`);
    } catch (e) {
      clearInterval(poll);
      return;
    }
    after(job);
    if (job.status === "done" || job.status === "failed") {
      clearInterval(poll);
      history();
    }
  };
  poll = setInterval(tick, 1200);
  tick();
}

async function start(form) {
  try {
    const r = await api(`/api/boards/${board}/inspections`, { method: "POST", body: form });
    follow(r.id, drawResult);
  } catch (e) {
    toast(e.message, 6000);
  }
}

async function drawViews() {
  const v = await api(`/api/boards/${board}/views`).catch(() => null);
  if (!v) return;
  const imgs = [...v.photos, ...v.frames];
  $("#views-strip").innerHTML = imgs
    .map((n) => `<img src="/api/boards/${board}/views/${encodeURIComponent(n)}" alt="Extra view ${esc(n)}">`)
    .join("");
  const h = v.heights;
  $("#views-info").innerHTML =
    `${v.photos.length} photo(s), ${v.videos.length} video(s)${v.frames.length ? ` (${v.frames.length} frames taken)` : ""}.` +
    (h
      ? ` Last measured ${new Date(h.measured * 1000).toLocaleString()}: ${Object.keys(h.parts).length} part heights from ${h.views} views.`
      : "") +
    (v.videos.length && !v.splat_service
      ? " Videos are kept for a 3D reconstruction service; set SPLAT_SERVICE_URL to connect one."
      : "");
  $("#views-measure").disabled = !imgs.length;
}

function wire() {
  $("#ins-file").onchange = (e) => {
    const f = e.target.files[0];
    e.target.value = "";
    if (!f) return;
    const fd = new FormData();
    fd.append("file", f);
    fd.append("mode", $("#ins-mode").value);
    start(fd);
  };
  const drop = $("#ins-drop");
  drop.ondragover = (e) => {
    e.preventDefault();
    drop.classList.add("over");
  };
  drop.ondragleave = () => drop.classList.remove("over");
  drop.ondrop = (e) => {
    e.preventDefault();
    drop.classList.remove("over");
    const f = e.dataTransfer.files[0];
    if (!f) return;
    const fd = new FormData();
    fd.append("file", f);
    fd.append("mode", $("#ins-mode").value);
    start(fd);
  };
  $("#ins-test").onclick = () => {
    const fd = new FormData();
    fd.append("test", "true");
    fd.append("mode", $("#ins-mode").value);
    start(fd);
  };
  $("#views-file").onchange = async (e) => {
    const files = [...e.target.files];
    e.target.value = "";
    for (const f of files) {
      const fd = new FormData();
      fd.append("file", f);
      try {
        await api(`/api/boards/${board}/views`, { method: "POST", body: fd });
      } catch (err) {
        toast(`${f.name}: ${err.message}`, 6000);
      }
    }
    drawViews();
  };
  $("#views-measure").onclick = async () => {
    try {
      const r = await api(`/api/boards/${board}/heights`, { method: "POST" });
      $("#views-info").textContent = "Measuring heights…";
      follow(r.id, async (job) => {
        if (job.status === "done") {
          toast(`Updated ${job.result.updated} part heights. The 3D PCB is rebuilt.`, 5000);
          if (S.current === board) {
            const { selectBoard } = await import("../features/board-view.js");
            selectBoard(board, true, true);
          }
          drawViews();
        } else if (job.status === "failed") toast(job.message, 6000);
        else $("#views-info").textContent = job.message;
      });
    } catch (e) {
      toast(e.message, 6000);
    }
  };
}

onPage("inspect", async ({ board: bid }) => {
  clearInterval(poll);
  const ready = S.boards.filter((b) => b.status === "ready");
  board = bid || S.current || ready.at(-1)?.id;
  if (!board) return go("/boards");
  if (!bid) return go(`/inspect/${board}`);
  const b = S.boards.find((x) => x.id === board);
  $("#board-select").value = board;
  crumbs([["Workspace", "#/boards"], [b?.name || "PCB", `#/twin/${board}`], ["Compare and inspect"]]);
  if (b && b.source !== "photo") {
    root.innerHTML = `<div class="page-head"><div><p class="lede">Photo checks work for PCBs measured from a photo. This PCB came from a 3D file.</p></div>
      <div class="seg mode-switch">${modeSwitch("inspect")}</div></div>`;
    return;
  }
  root.innerHTML = layout(b);
  wire();
  drawViews();
  history();
});
