// Experts tab: ask the panel (thermal, cost, manufacturing, reliability) about the open board.
import { marked } from "../../vendor/marked.esm.js";
import { api } from "../core/api.js";
import { $, $$, esc, toast } from "../core/dom.js";
import { S } from "../core/state.js";

let personas = null;

export async function drawPersonas() {
  if (personas) return;
  personas = await api("/api/personas");
  $("#persona-picks").innerHTML = personas
    .map((p) => `<label><input type="checkbox" value="${esc(p.key)}" checked> ${p.icon} ${esc(p.title)}</label>`)
    .join("");
}

$("#panel-ask").onsubmit = async (e) => {
  e.preventDefault();
  if (!S.current) return toast("Open a PCB first");
  const question = $("#panel-q").value.trim();
  const which = $$("#persona-picks input:checked").map((i) => i.value);
  if (!question || !which.length) return toast("Ask a question and pick at least one expert");
  $("#panel-out").innerHTML = '<p class="note">The experts are reading the twin…</p>';
  try {
    const r = await api(`/api/boards/${S.current}/personas`, { json: { question, personas: which } });
    $("#panel-out").innerHTML =
      r.answers
        .map((a) => `<div class="persona"><h4>${a.icon} ${esc(a.title)}</h4>${marked.parse(a.answer)}</div>`)
        .join("") +
      `<div class="persona combined"><h4>What to do first</h4><p>${esc(r.combined)}</p></div>
       <p class="note">Answered by ${esc(r.by)} from the PCB's numbers. Heat and life are estimates.</p>`;
  } catch (err) {
    $("#panel-out").innerHTML = `<p class="note">${esc(err.message)}</p>`;
  }
};
