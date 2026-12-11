"""Background jobs that belong to a board (inspection, height measurement), with their status kept on disk.

A job's record lives in ``<board>/jobs/<job id>.json``, so its result survives a restart and the UI can poll it.
A job that was still running when the app stopped is reported as interrupted instead of hanging forever.
"""

from __future__ import annotations

import contextvars
import logging
import os
import time
import uuid
from collections.abc import Callable
from concurrent.futures import Executor
from typing import Any

from l3d.ai import llm
from l3d.jsonio import read_json, write_json
from l3d.storage import store

logger = logging.getLogger(__name__)
_started_at = time.time()


def _dir(bid: str) -> str:
    path = os.path.join(store.board_dir(bid), "jobs")
    os.makedirs(path, exist_ok=True)
    return path


def _path(bid: str, jid: str) -> str:
    return os.path.join(_dir(bid), os.path.basename(jid) + ".json")


def _save(bid: str, job: dict[str, Any]) -> None:
    write_json(_path(bid, job["id"]), job, indent=1, default=float)


def new_id(kind: str) -> str:
    """A fresh job id (``<kind>_<random>``)."""
    return f"{kind}_{uuid.uuid4().hex[:8]}"


def submit(
    pool: Executor,
    bid: str,
    kind: str,
    fn: Callable[[Callable[[str], None]], dict[str, Any]],
    jid: str | None = None,
    **meta: Any,
) -> str:
    """Run ``fn(progress)`` in the background for board ``bid``. Returns the job id.

    ``fn`` returns the job's result dict; ``progress(text)`` updates the status line shown in the UI.
    Pass ``jid`` (from :func:`new_id`) when ``fn`` needs to know its own id.
    """
    jid = jid or new_id(kind)
    job = dict(id=jid, board=bid, kind=kind, status="queued", message="waiting", created=time.time(), meta=meta)
    _save(bid, job)

    def progress(text: str) -> None:
        job.update(status="running", message=text)
        _save(bid, job)

    def run() -> None:
        started = time.time()
        try:
            with llm.tagged(board=bid, feature={"heights": "height refine"}.get(kind, kind)):
                result = fn(progress)
            job.update(status="done", message="finished", result=result, seconds=round(time.time() - started, 1))
        except Exception as e:  # a failed job reports why; it never takes the app down
            logger.exception("job %s on board %s failed", jid, bid)
            job.update(status="failed", message=f"{type(e).__name__}: {e}"[:400])
        finally:
            _save(bid, job)
            from l3d import service  # late import: service imports this module's users

            service.save_llm_log()

    pool.submit(contextvars.copy_context().run, run)  # keeps who started it (audit trail, AI usage)
    return jid


def get(bid: str, jid: str) -> dict[str, Any] | None:
    """One job's record, or ``None``."""
    path = _path(bid, jid)
    if not os.path.exists(path):
        return None
    job = read_json(path)
    if job["status"] in ("queued", "running") and job["created"] < _started_at:
        job.update(status="failed", message="interrupted by a restart: run it again")
    return job


def list_jobs(bid: str, kind: str | None = None) -> list[dict[str, Any]]:
    """A board's jobs, newest first (optionally of one kind), without their full results."""
    out = []
    for name in os.listdir(_dir(bid)):
        if name.endswith(".json") and (kind is None or name.startswith(kind + "_")):
            job = get(bid, name[:-5])
            if job:
                job.pop("result", None)
                out.append(job)
    return sorted(out, key=lambda j: -j["created"])
