// Branding (product name, colors, theme) and the Settings dialog.
import { api, setUserName, userName } from "../core/api.js";
import { $, closeModal, esc, modal, toast } from "../core/dom.js";
import { S } from "../core/state.js";
import { drawModelChoice } from "./uploads.js";

function lighten(hex, k) {
  const n = parseInt(hex.slice(1), 16),
    r = (n >> 16) & 255,
    g = (n >> 8) & 255,
    b = n & 255;
  const f = (c) =>
    Math.round(c + (255 - c) * k)
      .toString(16)
      .padStart(2, "0");
  return "#" + f(r) + f(g) + f(b);
}
export function applySettings(s) {
  S.settings = s;
  document.documentElement.dataset.theme = s.theme === "dark" ? "dark" : "light";
  const root = document.documentElement.style;
  root.setProperty("--accent", s.accent);
  root.setProperty("--accent-2", lighten(s.accent, 0.15));
  if (s.theme !== "dark") root.setProperty("--accent-soft", lighten(s.accent, 0.9));
  else root.removeProperty("--accent-soft");
  // the highlighted part of the name: "twin" in Optwin (or the Q of the earlier name optiQa)
  const name = esc(s.brand);
  $("#brand").innerHTML = /win$/i.test(name)
    ? name.replace(/win$/i, '<span class="q">$&</span>')
    : name.replace("Q", '<span class="q">Q</span>');
  document.title = `${s.brand}: ${s.tagline}`;
  const logo = s.logo || "/api/logo";
  $("#logo").src = logo;
}
export async function loadStatus() {
  S.status = await api("/api/status");
  S.user = S.status.user;
  applySettings(S.status.settings);
  drawModelChoice(S.status.detect_models);
  // who is signed in: only the role is shown, bottom left
  const det = (S.status.detect_models || []).find((m) => m.default);
  $("#h-model").textContent = det && S.settings.show_ai_names !== false ? det.label : "";
  document
    .querySelectorAll("[data-role=admin]")
    .forEach((el) => el.classList.toggle("hidden", S.user.role !== "admin"));
  document.body.dataset.role = S.user.role;
}
$("#settings-btn").onclick = () => {
  const s = S.settings;
  modal(`<h3>Settings</h3>
    <div class="field"><label for="s-me">Your name</label><input id="s-me" maxlength="40" placeholder="Shown in the audit trail next to your changes" value="${esc(userName())}"></div>
    <div class="field"><label>Product name</label><input id="s-brand" value="${esc(s.brand)}"></div>
    <div class="field"><label>Tagline</label><input id="s-tag" value="${esc(s.tagline)}"></div>
    <div class="field"><label>Welcome text</label><textarea id="s-wel" rows="2">${esc(s.welcome)}</textarea></div>
    <div class="row"><div class="field" style="flex:1"><label>Accent color</label><input type="color" id="s-acc" value="${esc(s.accent)}" style="height:38px"></div>
      <div class="field" style="flex:1"><label>Theme</label><select id="s-theme"><option value="light">Light</option><option value="dark">Dark</option></select></div></div>
    <div class="field inline"><input type="checkbox" id="s-names" ${s.show_ai_names ? "checked" : ""}><label for="s-names">Show AI model names in the app</label></div>
    <h4 class="sec">AI models</h4><table class="tbl">${Object.entries(S.status.models)
      .map(
        ([k, v]) =>
          `<tr><td>${k}</td><td>${esc(v.model || "–")}</td><td>${v.model ? (v.ready ? '<span class="pill ok">ready</span>' : '<span class="pill warn">no key</span>') : ""}</td></tr>`,
      )
      .join("")}</table>
    <p class="note">API keys and models are set on the server in the <code>.env</code> file (never in the browser): ANTHROPIC_API_KEY, GEMINI_API_KEY, GROQ_API_KEY, ML_DETECT_MODEL, ML_CHAT_MODEL…</p>
    <div class="acts"><button class="btn" data-close>Cancel</button><button class="btn primary" id="s-save">Save</button></div>`);
  $("#s-theme").value = s.theme;
  $("#s-acc").oninput = (e) => document.documentElement.style.setProperty("--accent", e.target.value);
  $("#s-save").onclick = async () => {
    setUserName($("#s-me").value);
    const ns = await api("/api/settings", {
      method: "PUT",
      json: {
        brand: $("#s-brand").value,
        tagline: $("#s-tag").value,
        welcome: $("#s-wel").value,
        accent: $("#s-acc").value,
        theme: $("#s-theme").value,
        show_ai_names: $("#s-names").checked,
      },
    });
    applySettings(ns);
    closeModal();
    toast("Settings saved");
  };
};
