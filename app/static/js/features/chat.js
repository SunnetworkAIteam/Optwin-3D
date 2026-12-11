// Assistant chat: messages, sending a question with the twin's context (selected part, layer on screen),
// clickable part numbers in answers, and flying the camera to the part an answer is about.
import { marked } from "../../vendor/marked.esm.js";
import { api } from "../core/api.js";
import { $, $$, esc } from "../core/dom.js";
import { go } from "../core/router.js";
import { S, session, viewer } from "../core/state.js";
import { refresh } from "./boards.js";
import { selectBoard } from "./board-view.js";
import { drawChats } from "./chats.js";

marked.setOptions({ breaks: true });

/** Make "#12" in an answer a link that shows the part on the twin. */
function linkParts(html) {
  if (!S.data) return html;
  const ids = new Set(S.data.parts.map((p) => p.id));
  return html.replace(/(^|[\s(>])#(\d{1,4})\b(?![^<]*>)/g, (m, pre, n) =>
    ids.has(+n) ? `${pre}<a class="part-link" data-part="${n}" href="#">#${n}</a>` : m,
  );
}

export function addMsg(who, md, by) {
  const d = document.createElement("div");
  d.className = "msg " + (who === "user" ? "you" : who);
  d.innerHTML = who === "bot" ? linkParts(marked.parse(md)) + (by ? `<div class="by">${esc(by)}</div>` : "") : md;
  $("#msgs").appendChild(d);
  $("#msgs").scrollTop = 1e9;
  return d;
}
$("#msgs").addEventListener("click", async (e) => {
  const a = e.target.closest("a.part-link");
  if (!a) return;
  e.preventDefault();
  const id = +a.dataset.part;
  viewer.apply({ highlight: [id], options: [] });
  viewer.focus(id);
  const { showDetail } = await import("./detail.js");
  showDetail(id);
});

/** How the safety checks went for one answer, for the line under it. */
export function guardLabel(g, by) {
  if (!g) return "";
  if (g.blocked) return "Stopped by Optwin's safety rules";
  if (g.flags?.length) return `${g.flags.length} item${g.flags.length === 1 ? "" : "s"} not verified against this twin`;
  return by && !by.startsWith("built-in") ? "Checked against this twin" : "";
}

function byLabel(by) {
  if (!by) return "";
  if (by.startsWith("built-in")) return S.settings.show_ai_names ? by : "Assistant (offline: calculations only)";
  return S.settings.show_ai_names ? `Assistant, ${by}` : "Assistant";
}

/** The context line above the question box: what "this part" and the layer refer to. */
export function showContext() {
  const el = $("#context-chip");
  const p = S.selected != null ? S.data?.parts.find((q) => q.id === S.selected) : null;
  const bits = [];
  if (p) bits.push(`Context: <b>#${p.id} ${esc(p.name || p.type)}</b>`);
  if (S.layer && viewer.layer) bits.push(`${esc(viewer.layer.title)} layer on`);
  el.innerHTML = bits.length
    ? `<span>${bits.join(", ")}</span>${p ? '<button title="Clear the selected component">✕</button>' : ""}`
    : "";
  el.classList.toggle("hidden", !bits.length);
}
$("#context-chip").addEventListener("click", async (e) => {
  if (e.target.tagName !== "BUTTON") return;
  const { closeDetail } = await import("./detail.js");
  closeDetail();
  viewer.apply(null);
});

export async function send(q) {
  q = (q ?? $("#q").value).trim();
  if (!q) return;
  $("#q").value = "";
  addMsg("user", esc(q));
  const wait = addMsg("bot", '<span class="typing"><i></i><i></i><i></i></span>');
  try {
    const r = await api("/api/chat", {
      json: { message: q, session: session.id, board: S.current, part: S.selected, layer: S.layer || null },
    });
    wait.remove();
    addMsg("bot", r.text || "(no answer)", [byLabel(r.by), guardLabel(r.guard, r.by)].filter(Boolean).join(", "));
    drawChats();
    const v = r.viewer;
    if (v?.compare) return go(`/compare?a=${v.board}&b=${v.compare}`);
    if (v?.pending) {
      S.wanted = v.board;
      refresh();
      return;
    }
    if (v?.reload) {
      await selectBoard(v.board || S.current, true, true);
      return;
    }
    if (v?.board && v.board !== S.current) {
      go(`/twin/${v.board}`);
      await selectBoard(v.board);
      viewer.apply(v);
    } else if (v) viewer.apply(v);
    if (r.focus != null && S.data?.parts.some((p) => p.id === r.focus)) viewer.focus(r.focus);
    if (/is now \*\*/.test(r.text || "")) await selectBoard(S.current, true, true);
  } catch (e) {
    wait.remove();
    addMsg("bot", "Error: " + esc(e.message));
  }
}
$("#ask").onsubmit = (e) => {
  e.preventDefault();
  send();
};
$("#q").onkeydown = (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    send();
  }
};
const CHIPS = [
  "Give me the BOM",
  "What runs hottest?",
  "Where is the free space?",
  "Alternatives for this part",
  "Replace the M.2 slot with a 22x42 M.2 slot",
  "Ask the expert panel if this PCB is ready",
  "Check a riser",
];
$("#chips").innerHTML = CHIPS.map((c) => `<button type="button">${esc(c)}</button>`).join("");
$$("#chips button").forEach((b) => (b.onclick = () => send(b.textContent)));
