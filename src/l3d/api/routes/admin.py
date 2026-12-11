"""Admin only: the audit trail (what changed, by whom, from what to what), the request log and backups."""

from __future__ import annotations

import time

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, Response

from l3d import service
from l3d.ops import backup
from l3d.storage import store

router = APIRouter(prefix="/api/admin")


# ------------------------------------------------------------------ audit trail
def _filters(board, user, action, part, days):
    return dict(board=board or None, username=user or None, action=action or None, part=part,
                since=time.time() - days * 86400 if days else None)  # fmt: skip


@router.get("/trail")
def trail_entries(board: str = "", user: str = "", action: str = "", part: int | None = None, days: int = 0,
                  limit: int = 200):  # fmt: skip
    """Audit trail: who changed what and when, with the values before and after and the version it produced."""
    from l3d.twin import trail

    return trail.entries(**_filters(board, user, action, part, days), limit=min(max(limit, 1), 2000))


@router.get("/trail.csv")
def trail_csv(board: str = "", user: str = "", action: str = "", part: int | None = None, days: int = 0):
    """The filtered audit trail as a CSV file."""
    from l3d.twin import trail

    return Response(trail.csv_export(**_filters(board, user, action, part, days)), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="optwin_audit_trail.csv"'})  # fmt: skip


@router.get("/audit")
def audit(limit: int = 200, user: str | None = None):
    """Recent changes made through the app: who, what, result and how long it took."""
    return store.audit_log(min(max(limit, 1), 2000), user)


# ------------------------------------------------------------------ backups
@router.get("/backups")
def list_backups():
    """Every backup, newest first, with the schedule settings."""
    cfg = backup.BackupSettings.from_env()
    return dict(backups=backup.list_backups(), every_hours=cfg.every_hours, keep=cfg.keep, folder=cfg.folder)


@router.post("/backups")
def create_backup():
    """Make a backup now."""
    return backup.create(reason="manual")


@router.get("/backups/{name}")
def download_backup(name: str):
    """Download one backup zip."""
    try:
        return FileResponse(backup.path_of(name), filename=name, media_type="application/zip")
    except FileNotFoundError:
        raise HTTPException(404, "no such backup") from None


@router.post("/backups/{name}/restore")
def restore_backup(name: str):
    """Restore a backup. A safety backup of the current data is made first."""
    try:
        backup.path_of(name)
    except FileNotFoundError:
        raise HTTPException(404, "no such backup") from None
    backup.create(reason=f"before restoring {name}")
    try:
        result = backup.restore(name)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    service.reload_library()
    return result
