// Saved chats: start a new one, reopen an old one (with its board), all from the picker above the messages.
import { api } from "../core/api.js";
import { $, ago, esc } from "../core/dom.js";
import { S, session } from "../core/state.js";
import { addMsg } from "./chat.js";

export const GREETING = `Hi, I'm your PCB assistant. Ask me anything about the PCB on screen, for example:\n- *Give me the BOM*\n- *What runs hottest?*\n- *Alternatives for this part* (select a component first)\n- *Replace U1 with a 19x19 chip*\n- *Ask the expert panel if this PCB is ready*`;

export function newChat() {
  session.start();
  $("#msgs").innerHTML = "";
  addMsg("bot", GREETING);
  drawChats();
}
$("#new-chat").onclick = newChat;

export async function openChat(sid) {
  session.start(sid);
  $("#msgs").innerHTML = "";
  let h = [];
  try {
    h = await api(`/api/chat/${sid}`);
  } catch (e) {}
  if (!h.length) addMsg("bot", GREETING);
  h.forEach((m) => addMsg(m.role === "user" ? "user" : "bot", m.role === "user" ? esc(m.content) : m.content));
  drawChats();
}

export async function drawChats() {
  try {
    S.sessions = await api("/api/sessions");
  } catch (e) {
    return;
  }
  const known = S.sessions.some((s) => s.id === session.id);
  $("#chat-pick").innerHTML =
    (known ? "" : `<option value="${esc(session.id)}" selected>New chat</option>`) +
    S.sessions
      .map(
        (s) =>
          `<option value="${esc(s.id)}" ${s.id === session.id ? "selected" : ""}>${esc(s.title)} (${ago(s.updated)})</option>`,
      )
      .join("");
}
$("#chat-pick").onchange = (e) => openChat(e.target.value);
