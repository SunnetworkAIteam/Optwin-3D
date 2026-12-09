"""Admin only: the audit log and backups."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from l3d import service
from l3d.ops import backup
from l3d.storage import store

router = APIRouter(prefix="/api/admin")


# ------------------------------------------------------------------ audit log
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
