// Admin: backups with one-click restore, and the audit log of every change.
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
    <div class="page-head"><div><h1>Admin</h1><p class="lede">Backups and audit trail for all PCB data.</p></div></div>
    <div>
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
    <section class="card" style="margin-top:16px"><h3>Audit trail</h3>
      <div class="tblwrap" style="max-height:460px;margin-top:8px"><table class="tbl"><tr><th>When</th><th>User</th><th>Action</th><th>Result</th><th class="num">Time</th></tr>
      ${
        audit
          .map(
            (
              a,
            ) => `<tr><td>${new Date(a.t * 1000).toLocaleString()}</td><td>${esc(a.username || "–")} <span class="note">${esc(a.role || "")}</span></td><td><code>${esc(a.method)} ${esc(a.path)}</code></td>
        <td><span class="pill ${a.status < 300 ? "ok" : a.status < 500 ? "warn" : "fail"}">${a.status}</span></td><td class="num">${Math.round(a.ms)} ms</td></tr>`,
          )
          .join("") || '<tr><td colspan="5" class="note">No changes recorded yet.</td></tr>'
      }
      </table></div></section>`;
  wire();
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
