// Layer switcher: project heat, height, free space, sound or health onto the twin.
import { api } from "../core/api.js";
import { $$, toast } from "../core/dom.js";
import { S, viewer } from "../core/state.js";
import { drawLegend } from "../features/board-view.js";
import { showContext } from "../features/chat.js";

/** Show a layer on the open board ("" = plain board). */
export async function applyLayer(name) {
  S.layer = name || "";
  $$("#layers button").forEach((b) => b.classList.toggle("on", b.dataset.layer === S.layer));
  if (!S.current) return;
  try {
    viewer.setLayer(S.layer ? await api(`/api/boards/${S.current}/layers/${S.layer}`) : null);
  } catch (e) {
    viewer.setLayer(null);
    toast("Couldn't display this layer: " + e.message);
  }
  drawLegend();
  showContext();
}

$$("#layers button").forEach((b) => (b.onclick = () => applyLayer(b.dataset.layer)));
