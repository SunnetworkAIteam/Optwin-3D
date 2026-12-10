// Comments pinned to parts, for team reviews: write a note on a part and press Save; reply, edit, resolve or delete.
// Open comments show as numbered pins on the 3D board, in the part inspector, in the Comments panel (with
// filters), as a count on the BOM and the Boards page, and as review notes in the BOM exports.
import { api } from "../core/api.js";
import { $, $$, ago, esc, toast } from "../core/dom.js";
import { S, viewer } from "../core/state.js";

let threads = []; // the current board's comment threads
let boardId = null;
let filter = "open";
const listeners = new Set(); // redraw hooks (the inspector tab)

/** Call ``fn`` whenever the comments change. */
export function onCommentsChange(fn) {
  listeners.add(fn);
}

/** Load the comments of a board, update the 3D pins and everything that shows them. */
export async function loadComments(bid = S.current) {
  if (!bid) return;
  boardId = bid;
  try {
    threads = (await api(`/api/boards/${bid}/comments`)).threads;
  } catch (e) {
    threads = [];
  }
  const counts = {};
  for (const t of threads) if (!t.resolved && t.part != null) counts[t.part] = (counts[t.part] || 0) + 1;
  viewer.setCommentPins(counts, (id) => openOnPart(id));
  const open = threads.filter((t) => !t.resolved).length;
  const btn = $('#rtabs [data-t="comments"]');
  if (btn) btn.textContent = open ? `Comments (${open})` : "Comments";
  drawPanel();
  listeners.forEach((fn) => fn());
}

/** Open comments on one part (for counts in the inspector). */
export const openCount = (partId) => threads.filter((t) => t.part === partId && !t.resolved).length;

async function openOnPart(id) {
  const { showDetail, showCommentsTab } = await import("./detail.js");
  await showDetail(id);
  showCommentsTab();
}

// ------------------------------------------------------------------ rendering
function when(t) {
  return `${ago(t.created)} ago${t.updated - t.created > 5 ? ", edited" : ""}`;
}

function commentHtml(c, isReply) {
  return `<div class="cmt ${isReply ? "reply" : ""}" data-cid="${c.id}">
    <div class="cmt-head"><span class="cmt-by ${c.by === "Admin" ? "admin" : ""}">${esc(c.by)}</span><span class="cmt-when">${when(c)}</span></div>
    <div class="cmt-text">${esc(c.text).replace(/\n/g, "<br>")}</div>
    <div class="cmt-acts">
      ${isReply ? "" : `<button data-act="reply">Reply</button><button data-act="${c.resolved ? "reopen" : "resolve"}">${c.resolved ? "Reopen" : "Resolve"}</button>`}
      ${c.can_edit ? '<button data-act="edit">Edit</button><button data-act="delete" class="danger">Delete</button>' : ""}
    </div></div>`;
}

/** One thread: the comment, its replies, and the reply box when open. */
export function threadHtml(t, { showPart = false } = {}) {
  const part = showPart && t.part != null ? viewer.data?.parts.find((p) => p.id === t.part) : null;
  return `<article class="thread ${t.resolved ? "resolved" : ""}" data-tid="${t.id}" data-part="${t.part ?? ""}">
    ${part ? `<button class="thread-part" data-go="${t.part}">#${t.part} ${esc(part.name || part.type)}</button>` : ""}
    ${commentHtml(t, false)}${t.replies.map((r) => commentHtml(r, true)).join("")}
    ${t.resolved ? '<span class="pill ok resolved-tag">Resolved</span>' : ""}</article>`;
}

/** The comment box: a text area with Save and Cancel; nothing is stored until Save. */
function editorHtml(value = "", saveLabel = "Save", placeholder = "Write a comment") {
  return `<div class="cmt-editor"><textarea rows="3" placeholder="${placeholder}" maxlength="2000">${esc(value)}</textarea>
    <div class="cmt-editor-acts"><button class="btn sm" data-act="cancel">Cancel</button><button class="btn primary sm" data-act="save">${saveLabel}</button></div></div>`;
}

/** The comments of one part, for the inspector tab. */
export function partCommentsHtml(partId) {
  const mine = threads.filter((t) => t.part === partId);
  const open = mine.filter((t) => !t.resolved),
    done = mine.filter((t) => t.resolved);
  return `<section class="card comments-card">
    <div class="cmt-new">${editorHtml("", "Save comment", "Add a comment about this component")}</div>
    ${open.map((t) => threadHtml(t)).join("") || (done.length ? "" : '<p class="note">No comments yet. Comments appear as pins on the twin, visible to your whole team.</p>')}
    ${done.length ? `<details class="cmt-done"><summary>${done.length} resolved</summary>${done.map((t) => threadHtml(t)).join("")}</details>` : ""}
  </section>`;
}

function drawPanel() {
  const box = $("#cmt-list");
  if (!box) return;
  $$("#cmt-filter button").forEach((b) => b.classList.toggle("on", b.dataset.f === filter));
  const list = threads.filter((t) =>
    filter === "open" ? !t.resolved : filter === "resolved" ? t.resolved : filter === "mine" ? t.mine : true,
  );
  box.innerHTML =
    list.map((t) => threadHtml(t, { showPart: true })).join("") ||
    `<p class="note">${filter === "open" ? "No open comments on this PCB. Select a component and open its Comments tab to add one." : "No comments in this view."}</p>`;
}

// ------------------------------------------------------------------ actions (one handler for every place)
async function save(method, url, json, done) {
  try {
    await api(url, { method, json });
    await loadComments(boardId);
    if (done) toast(done);
  } catch (e) {
    toast(e.message, 5000);
  }
}

/** Handle clicks on comment buttons inside ``root``; ``partOf()`` gives the part a new comment is about. */
export function wireComments(root, partOf = () => null) {
  root.addEventListener("click", async (e) => {
    const b = e.target.closest("button");
    if (!b || !root.contains(b)) return;
    if (b.dataset.go) return openOnPart(+b.dataset.go);
    const act = b.dataset.act;
    if (!act) return;
    const cmt = b.closest(".cmt"),
      thread = b.closest(".thread"),
      editor = b.closest(".cmt-editor");
    const base = `/api/boards/${boardId}/comments`;
    if (editor) {
      const text = $("textarea", editor).value.trim();
      if (act === "cancel") {
        if (editor.closest(".cmt-new")) $("textarea", editor).value = "";
        else editor.remove();
        root.querySelectorAll(".cmt-text.hidden").forEach((t) => t.classList.remove("hidden"));
        return;
      }
      if (!text) return toast("Comment can't be empty");
      if (editor.dataset.edit) return save("PATCH", `${base}/${editor.dataset.edit}`, { text }, "Comment saved");
      if (editor.dataset.reply) return save("POST", base, { parent: +editor.dataset.reply, text }, "Reply saved");
      return save("POST", base, { part: partOf(), text }, "Comment saved");
    }
    const cid = +cmt?.dataset.cid;
    if (act === "reply") {
      thread.querySelectorAll(".cmt-editor").forEach((x) => x.remove());
      thread.insertAdjacentHTML("beforeend", editorHtml("", "Save reply", "Write a reply"));
      const ed = thread.lastElementChild;
      ed.dataset.reply = thread.dataset.tid;
      return $("textarea", ed).focus();
    }
    if (act === "edit") {
      const t = $(".cmt-text", cmt);
      const all = threads.flatMap((x) => [x, ...x.replies]);
      t.classList.add("hidden");
      t.insertAdjacentHTML("afterend", editorHtml(all.find((x) => x.id === cid)?.text || ""));
      const ed = t.nextElementSibling;
      ed.dataset.edit = cid;
      return $("textarea", ed).focus();
    }
    if (act === "resolve" || act === "reopen")
      return save(
        "PATCH",
        `${base}/${cid}`,
        { resolved: act === "resolve" },
        act === "resolve" ? "Resolved" : "Reopened",
      );
    if (act === "delete") {
      if (!b.dataset.armed) {
        b.dataset.armed = 1;
        b.textContent = "Delete permanently?";
        return;
      }
      return save("DELETE", `${base}/${cid}`, null, "Comment deleted");
    }
  });
}

// the Comments panel on the right of the board
$$("#cmt-filter button").forEach(
  (b) =>
    (b.onclick = () => {
      filter = b.dataset.f;
      drawPanel();
    }),
);
if ($("#cmt-list")) wireComments($("#cmt-list"));
