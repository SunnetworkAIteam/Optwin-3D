"""Backups of everything the app stores, and restoring from one.

A backup is one zip file::

    optiq_backup_20261125_143000.zip
        manifest.json        when, app version, counts, file list checksum
        app.db               a consistent copy made with SQLite's online backup API (safe while the app runs)
        boards/ parts/       every board's input and analysis files, every uploaded part
        *.json, logo.*       the user's library, catalogue edits and branding

Backups are written to ``BACKUP_DIR`` (default ``<project>/backups``), made automatically every
``BACKUP_EVERY_HOURS`` (default 24; 0 turns the schedule off) and the newest ``BACKUP_KEEP`` (default 14) are kept.

Restoring checks the zip first (manifest, database integrity), keeps the current store as
``store.before_restore_<time>`` and only then swaps the restored copy in, so a bad backup never replaces good data.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import os
import shutil
import sqlite3
import tempfile
import threading
import time
import zipfile
from dataclasses import dataclass
from typing import Any

from l3d import config
from l3d.storage import store

logger = logging.getLogger(__name__)

PREFIX = "optiq_backup_"
_FOLDERS = ("boards", "parts")
_SKIP = {"app.db", "app.db-wal", "app.db-shm", "llm_cache"}  # the db is copied separately; the AI cache is rebuildable
_lock = threading.Lock()  # one backup or restore at a time


@dataclass(frozen=True)
class BackupSettings:
    """Where backups go, how often they are made and how many are kept."""

    folder: str
    every_hours: float
    keep: int

    @classmethod
    def from_env(cls) -> BackupSettings:
        """Read the backup settings from the environment."""
        env = os.environ.get
        return cls(
            folder=env("BACKUP_DIR", os.path.join(config.PROJECT_ROOT, "backups")),
            every_hours=float(env("BACKUP_EVERY_HOURS", 24)),
            keep=max(1, int(env("BACKUP_KEEP", 14))),
        )


def _copy_database(dst: str) -> None:
    """A consistent copy of the live database (other threads may keep writing while it runs)."""
    src_path = os.path.join(store.STORE, "app.db")
    if not os.path.exists(src_path):
        sqlite3.connect(dst).close()
        return
    src = sqlite3.connect(src_path, timeout=store.BUSY_TIMEOUT_S)
    out = sqlite3.connect(dst)
    try:
        src.backup(out)
    finally:
        out.close()
        src.close()


def _store_files() -> list[tuple[str, str]]:
    """(absolute path, path inside the zip) for every file worth keeping."""
    files: list[tuple[str, str]] = []
    root = store.STORE
    if not os.path.isdir(root):
        return files
    for name in sorted(os.listdir(root)):
        path = os.path.join(root, name)
        if name in _SKIP or name.startswith("."):
            continue
        if os.path.isfile(path):
            files.append((path, name))
        elif name in _FOLDERS:
            for folder, _dirs, names in os.walk(path):
                for n in sorted(names):
                    full = os.path.join(folder, n)
                    files.append((full, os.path.relpath(full, root)))
    return files


def _counts(db_path: str) -> dict[str, int]:
    conn = sqlite3.connect(db_path)
    try:
        out = {}
        for table in ("boards", "chats", "catalog", "users"):
            try:
                out[table] = int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
            except sqlite3.OperationalError:
                out[table] = 0
        return out
    finally:
        conn.close()


def create(reason: str = "manual") -> dict[str, Any]:
    """Write a new backup zip and prune old ones. Returns its description (name, size, counts)."""
    cfg = BackupSettings.from_env()
    os.makedirs(cfg.folder, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    name = f"{PREFIX}{stamp}.zip"
    k = 1
    while os.path.exists(os.path.join(cfg.folder, name)):  # two backups in the same second keep both
        k += 1
        name = f"{PREFIX}{stamp}_{k}.zip"
    final = os.path.join(cfg.folder, name)
    with _lock, tempfile.TemporaryDirectory() as tmp:
        db_copy = os.path.join(tmp, "app.db")
        _copy_database(db_copy)
        files = _store_files()
        digest = hashlib.sha256()
        for _path, arc in files:
            digest.update(arc.encode())
        manifest = dict(
            app="optiq",
            created=time.time(),
            reason=reason,
            counts=_counts(db_copy),
            files=len(files),
            files_sha256=digest.hexdigest(),
        )
        partial = final + ".part"
        with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as z:
            z.writestr("manifest.json", json.dumps(manifest, indent=1))
            z.write(db_copy, "app.db")
            for path, arc in files:
                if os.path.exists(path):  # a board may be deleted while the backup runs
                    z.write(path, arc)
        os.replace(partial, final)  # a backup is either complete or absent
    prune(cfg)
    logger.info("backup written: %s (%s)", name, reason)
    return describe(final)


def describe(path: str) -> dict[str, Any]:
    """Name, size, time and manifest of one backup zip."""
    info: dict[str, Any] = dict(name=os.path.basename(path), size=os.path.getsize(path), created=os.path.getmtime(path))
    try:
        with zipfile.ZipFile(path) as z:
            info["manifest"] = json.loads(z.read("manifest.json"))
    except (KeyError, zipfile.BadZipFile, json.JSONDecodeError):
        info["manifest"] = None
    return info


def list_backups() -> list[dict[str, Any]]:
    """Every backup, newest first."""
    folder = BackupSettings.from_env().folder
    if not os.path.isdir(folder):
        return []
    paths = [os.path.join(folder, n) for n in os.listdir(folder) if n.startswith(PREFIX) and n.endswith(".zip")]
    return [describe(p) for p in sorted(paths, key=os.path.getmtime, reverse=True)]


def path_of(name: str) -> str:
    """The full path of a backup by file name (only names inside the backup folder are accepted)."""
    safe = os.path.basename(name)
    path = os.path.join(BackupSettings.from_env().folder, safe)
    if not (safe.startswith(PREFIX) and safe.endswith(".zip") and os.path.exists(path)):
        raise FileNotFoundError(name)
    return path


def prune(cfg: BackupSettings | None = None) -> None:
    """Delete the oldest backups beyond the configured number to keep."""
    cfg = cfg or BackupSettings.from_env()
    for old in list_backups()[cfg.keep :]:
        os.remove(os.path.join(cfg.folder, old["name"]))


def restore(name: str) -> dict[str, Any]:
    """Replace the current store with a backup, after checking the backup is complete and readable."""
    src = path_of(name)
    with _lock, tempfile.TemporaryDirectory(dir=os.path.dirname(os.path.abspath(store.STORE))) as tmp:
        staged = os.path.join(tmp, "store")
        with zipfile.ZipFile(src) as z:
            bad = z.testzip()
            if bad:
                raise ValueError(f"the backup is damaged ({bad})")
            if "manifest.json" not in z.namelist() or "app.db" not in z.namelist():
                raise ValueError("this zip is not an Optwin backup")
            for member in z.namelist():
                target = os.path.realpath(os.path.join(staged, member))
                if not target.startswith(os.path.realpath(staged) + os.sep):
                    raise ValueError("the backup contains unsafe paths")
            z.extractall(staged)
        conn = sqlite3.connect(os.path.join(staged, "app.db"))
        try:
            if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("the backup's database failed its integrity check")
        finally:
            conn.close()
        os.remove(os.path.join(staged, "manifest.json"))
        keep_as = f"{store.STORE}.before_restore_{dt.datetime.now():%Y%m%d_%H%M%S}"
        if os.path.exists(store.STORE):
            os.replace(store.STORE, keep_as)
        shutil.move(staged, store.STORE)
    logger.warning("store restored from %s; previous store kept at %s", name, keep_as)
    return dict(restored=name, previous_store=keep_as)


# ------------------------------------------------------------------ schedule
_scheduler: threading.Thread | None = None
_stop = threading.Event()


def _last_backup_time() -> float:
    backups = list_backups()
    return backups[0]["created"] if backups else 0.0


def _loop(every_s: float) -> None:
    while not _stop.is_set():
        due = _last_backup_time() + every_s - time.time()
        if due <= 0:
            try:
                create(reason="scheduled")
            except Exception:  # a failed backup must never stop the app; it is retried next round
                logger.exception("scheduled backup failed")
            due = every_s
        _stop.wait(min(max(due, 60.0), 3600.0))


def start_schedule() -> None:
    """Start the background backup thread (once). Does nothing when ``BACKUP_EVERY_HOURS`` is 0."""
    global _scheduler
    cfg = BackupSettings.from_env()
    if cfg.every_hours <= 0 or (_scheduler and _scheduler.is_alive()):
        return
    _stop.clear()
    _scheduler = threading.Thread(target=_loop, args=(cfg.every_hours * 3600,), name="backups", daemon=True)
    _scheduler.start()


def stop_schedule() -> None:
    """Stop the background backup thread."""
    _stop.set()
