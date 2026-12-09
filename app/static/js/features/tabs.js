// Right-hand tool panel tabs: Assistant, Parts, Alternatives, Quality, Library, Comments.
import { $$ } from "../core/dom.js";
import { drawSkus } from "../panels/alternatives.js";
import { drawLib } from "../panels/library.js";
import { drawValidation } from "../panels/validation.js";

export function tab(t) {
  $$("#rtabs button").forEach((b) => b.classList.toggle("on", b.dataset.t === t));
  $$("#right .tab").forEach((d) => d.classList.toggle("on", d.id === "tab-" + t));
  if (t === "alts") drawSkus();
  if (t === "lib") drawLib();
  if (t === "valid") drawValidation();
}
$$("#rtabs button").forEach((b) => (b.onclick = () => tab(b.dataset.t)));
