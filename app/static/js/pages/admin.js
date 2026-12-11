// Admin: backups with one-click restore, the audit trail of every change (who, what, before → after, version)
// with filters and CSV export, and the raw request log for troubleshooting.
import { api } from "../core/api.js";
import { $, $$, closeModal, crumbs, esc, modal, toast } from "../core/dom.js";
import { onPage } from "../core/router.js";
import { S } from "../core/state.js";

const root = $("#admin-page");
const size = (b) =>
  b > 1e9 ? (b / 1e9).toFixed(1) + " GB" : b > 1e6 ? (b / 1e6).toFixed(1) + " MB" : Math.round(b / 1e3) + " kB";

async function draw() {
  const [audit, backups] = await Promise.all([api("/api/admin/audit?limit=150"), api("/api/admin/backups")]);
  root.innerHTML = `
    <div class="page-head"><div><h1>Admin</h1><p class="lede">Audit trail, backups and the request log for all PCB data.</p></div></div>
    <section class="card" id="trail"><p class="note">Loading the audit trail…</p></section>
    <div style="margin-top:16px">
      <section class="card"><h3>Backups</h3>
        <p class="note">${backups.every_hours > 0 ? `Created automatically every ${backups.every_hours} h` : "Automatic backups are off (BACKUP_EVERY_HOURS=0)"}; the latest ${backups.keep} are retained in <code>${esc(backups.folder)}</code>. Current data is backed up automatically before any restore.</p>
        <button class="btn primary" id="bk-now" style="margin:6px 0 10px">Back up now</button>
        <table class="tbl"><tr><th>Backup</th><th>PCBs</th><th>Size</th><th></th></tr>
        ${
          backups.backups
            .map(
              (
                b,
              ) => `<tr><td>${new Date(b.created * 1000).toLocaleString()}<div class="note">${esc(b.manifest?.reason || "")}</div></td><td>${b.manifest?.counts?.boards ?? "–"}</td><td>${size(b.size)}</td>
          <td><a class="btn ghost sm" href="/api/admin/backups/${encodeURIComponent(b.name)}">Download</a><button class="btn ghost sm" data-restore="${esc(b.name)}">Restore</button></td></tr>`,
            )
            .join("") || '<tr><td colspan="4" class="note">No backups yet.</td></tr>'
        }</table>
      </section>
    </div>
    <details class="card reqlog" style="margin-top:16px"><summary><h3>Request log</h3><span class="note">Every change request the server received, for troubleshooting</span></summary>
      <div class="tblwrap" style="max-height:360px;margin-top:8px"><table class="tbl"><tr><th>When</th><th>User</th><th>Request</th><th>Result</th><th class="num">Time</th></tr>
      ${
        audit
          .map(
            (
              a,
            ) => `<tr><td>${new Date(a.t * 1000).toLocaleString()}</td><td>${esc(a.username || "–")}</td><td><code>${esc(a.method)} ${esc(a.path)}</code></td>
        <td><span class="pill ${a.status < 300 ? "ok" : a.status < 500 ? "warn" : "fail"}">${a.status}</span></td><td class="num">${Math.round(a.ms)} ms</td></tr>`,
          )
          .join("") || '<tr><td colspan="5" class="note">No requests recorded yet.</td></tr>'
      }
      </table></div></details>`;
  wire();
  drawTrail();
}

// ------------------------------------------------------------------ audit trail
const trail = { board: "", user: "", action: "", days: "", boards: [] };
const FIELD = {
  x_mm: "x",
  y_mm: "y",
  w_mm: "width",
  l_mm: "length",
  temp_c: "temp",
  min_gap_mm: "gap",
  max_height_mm: "height limit",
  parts: "parts",
  hottest_c: "hottest",
  free_pct: "free area",
  cost: "cost",
};
const fmtVal = (v) =>
  v == null || v === ""
    ? "–"
    : typeof v === "number"
      ? +v.toFixed(2) + ""
      : Array.isArray(v)
        ? `${v.length} item${v.length === 1 ? "" : "s"}`
        : typeof v === "object"
          ? "…"
          : String(v);

/** "x 41 → 63, y 12 → 30": only what changed, at most four fields. */
function change(e) {
  const b = e.before || {},
    a = e.after || {};
  if (e.action === "guardrail.blocked") return `<span class="note">“${esc((a.message || "").slice(0, 90))}”</span>`;
  if (e.action === "guardrail.flagged") return esc((a.flags || []).map((f) => `${f.value}: ${f.why}`).join("; "));
  const keys = [...new Set([...Object.keys(b), ...Object.keys(a)])].filter(
    (k) => JSON.stringify(b[k]) !== JSON.stringify(a[k]) && typeof (a[k] ?? b[k]) !== "object",
  );
  if (!e.before)
    keys.splice(
      0,
      keys.length,
      ...Object.keys(a)
        .filter((k) => typeof a[k] !== "object")
        .slice(0, 3),
    );
  return keys
    .slice(0, 4)
    .map(
      (k) =>
        `<span class="chg"><em>${esc(FIELD[k] || k.replace(/_/g, " "))}</em> ${e.before ? `${esc(fmtVal(b[k]))} → ` : ""}<b>${esc(fmtVal(a[k]))}</b></span>`,
    )
    .join(" ");
}

function trailQuery() {
  const q = new URLSearchParams();
  for (const k of ["board", "user", "action", "days"]) if (trail[k]) q.set(k, trail[k]);
  return q.toString();
}

async function drawTrail() {
  const box = $("#trail");
  if (!box) return;
  const [data, boards] = await Promise.all([
    api(`/api/admin/trail?limit=300&${trailQuery()}`),
    trail.boards.length ? trail.boards : api("/api/boards").catch(() => []),
  ]);
  trail.boards = boards;
  const opt = (v, label, cur) => `<option value="${esc(v)}" ${v === cur ? "selected" : ""}>${esc(label)}</option>`;
  const groups = [
    ["", "All actions"],
    ["part.", "Part changes"],
    ["bom.", "BOM edits"],
    ["version.", "Versions"],
    ["ai.", "AI answers"],
    ["guardrail.", "Safety checks"],
    ...data.actions.map((a) => [a.key, a.label]),
  ];
  box.innerHTML = `
    <div class="row trail-head"><div><h3>Audit trail</h3><p class="note">Who changed what, when, the values before and after, and the version each change produced.</p></div>
      <a class="btn ghost sm" href="/api/admin/trail.csv?${trailQuery()}" download>Export CSV</a></div>
    <div class="row trail-filters">
      <select id="tf-board" aria-label="PCB">${opt("", "All PCBs", trail.board)}${boards.map((b) => opt(b.id, b.name, trail.board)).join("")}</select>
      <select id="tf-user" aria-label="Person">${opt("", "Everyone", trail.user)}${data.users.map((u) => opt(u, u, trail.user)).join("")}</select>
      <select id="tf-action" aria-label="Action">${groups.map(([k, l]) => opt(k, l, trail.action)).join("")}</select>
      <select id="tf-days" aria-label="Period">${[
        ["", "Any time"],
        ["1", "Last 24 hours"],
        ["7", "Last 7 days"],
        ["30", "Last 30 days"],
      ]
        .map(([k, l]) => opt(k, l, trail.days))
        .join("")}</select>
    </div>
    <div class="tblwrap" style="max-height:520px;margin-top:8px"><table class="tbl trail-tbl">
      <tr><th>When</th><th>Who</th><th>What happened</th><th>Before → after</th><th>Where</th><th class="num">Version</th></tr>
      ${
        data.entries
          .map((e) => {
            const tone = e.action.startsWith("guardrail.") ? (e.action.endsWith("blocked") ? "fail" : "warn") : "";
            const where = e.board
              ? `<a href="#/twin/${encodeURIComponent(e.board)}">${esc(e.board_name || e.board)}</a>${e.part != null ? ` · <a href="#/part/${encodeURIComponent(e.board)}/${e.part}">#${e.part}</a>` : ""}`
              : '<span class="note">–</span>';
            return `<tr><td>${new Date(e.t * 1000).toLocaleString()}</td><td>${esc(e.username)}</td>
              <td><span class="pill ${tone}">${esc(e.label)}</span><div>${esc(e.summary)}</div></td>
              <td class="chgs">${change(e)}</td><td>${where}</td><td class="num">${e.version ? `v${e.version}` : "–"}</td></tr>`;
          })
          .join("") || '<tr><td colspan="6" class="note">Nothing matches these filters yet.</td></tr>'
      }</table></div>`;
  for (const k of ["board", "user", "action", "days"])
    $(`#tf-${k}`).onchange = (ev) => {
      trail[k] = ev.target.value;
      drawTrail();
    };
}

function wire() {
  $("#bk-now").onclick = async () => {
    $("#bk-now").disabled = true;
    try {
      await api("/api/admin/backups", { method: "POST" });
      toast("Backup created");
      draw();
    } catch (err) {
      toast(err.message, 5000);
      $("#bk-now").disabled = false;
    }
  };
  $$("[data-restore]", root).forEach(
    (b) =>
      (b.onclick = () => {
        modal(`<h3>Restore this backup?</h3><p>All PCBs, chats, edits and settings will be restored to the state captured in this backup. Current data is backed up first, so this can be undone.</p>
          <div class="acts"><button class="btn" data-close>Cancel</button><button class="btn primary" id="rs-go">Restore</button></div>`);
        $("#rs-go").onclick = async () => {
          $("#rs-go").disabled = true;
          try {
            await api(`/api/admin/backups/${encodeURIComponent(b.dataset.restore)}/restore`, { method: "POST" });
            closeModal();
            toast("Backup restored. Reloading…");
            setTimeout(() => location.reload(), 1200);
          } catch (err) {
            toast(err.message, 6000);
            closeModal();
          }
        };
      }),
  );
}

onPage("admin", async () => {
  crumbs([["Admin"]]);
  if (S.user && S.user.role !== "admin") {
    root.innerHTML = '<p class="note">You need administrator access to view this page.</p>';
    return;
  }
  root.innerHTML = '<p class="note">Loading…</p>';
  try {
    await draw();
  } catch (e) {
    root.innerHTML = `<p class="note">${esc(e.message)}</p>`;
  }
});
