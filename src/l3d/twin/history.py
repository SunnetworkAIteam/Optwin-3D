"""The living BOM and the twin timeline.

Every change to a PCB's twin (measured, edited in Photo & edit, a part moved for real, a part renamed, a BOM cell
edited, a part list imported, a re-run) saves a version: its BOM lines and a few headline numbers. Versions are
compared line by line with the same redline as Compare (added, removed, quantity, cost) plus the parts that moved,
so the BOM page can say what changed, and the timeline can chart how the design evolved. A version can be named,
for example "Variant B", so two setups can be kept and compared.
"""

from __future__ import annotations

import hashlib
import json
import logging
from typing import Any

from l3d.storage import store
from l3d.twin import bom_page

logger = logging.getLogger(__name__)

MOVED_MM = 1.0  # a part whose center shifted more than this between two versions counts as moved
_KEEP = ("kind", "id", "ref", "type", "name", "mpn", "value", "package", "qty", "unit_cost", "ext_cost", "function",
         "x_mm", "y_mm", "heat_w", "notes")  # fmt: skip


def _stats(rows: list[dict[str, Any]], analysis: dict[str, Any]) -> dict[str, Any]:
    s = analysis.get("summary", {})
    parts = [r for r in rows if r.get("kind") == "part"]
    return dict(
        parts=sum(r.get("qty") or 1 for r in parts),
        lines=len({bom_page._line_key(r) for r in parts}),
        free_pct=s.get("free_pct"),
        max_temp_c=s.get("max_temp_c"),
        est_cost=round(sum(r.get("ext_cost") or 0 for r in parts), 2),
    )


def snapshot(bid: str, reason: str) -> int | None:
    """Save the twin's current BOM as a new version. Returns the version number, or ``None`` if nothing changed."""
    from l3d import service  # here, not at import: service imports this module's callers

    a = service.analysis(bid)
    rows = [{k: r.get(k) for k in _KEEP} for r in bom_page.rows(a, bid, service.LIB)]
    digest = hashlib.sha1(json.dumps(rows, sort_keys=True, default=str).encode()).hexdigest()
    prev = store.twin_versions(bid)
    stats = _stats(rows, a)
    n = store.add_twin_version(bid, reason, digest, rows, stats)
    if n is not None:
        _trail_version(bid, n, reason, prev[-1]["stats"] if prev else None, stats)
    return n


def _trail_version(bid: str, n: int, reason: str, before: dict | None, after: dict) -> None:
    """Audit trail: a new version, with the headline numbers before and after; a measurement also lists the AI run."""
    from l3d.twin import trail

    if reason in ("Measured", "Re-run"):
        calls = [c for c in store.llm_calls(board=bid) if c["session"] is None]
        ai = trail._call_totals(calls)
        trail.record("board.measured", f"{reason}: {after.get('parts')} parts found"
                     + (f" with {', '.join(ai['models'])}, ${ai['cost_usd']:.3f}" if ai["calls"] else ""),
                     bid, version=n, after=after, detail=dict(ai=ai))  # fmt: skip
    else:
        trail.record("version.saved", f"Version {n}: {reason}", bid, version=n, before=before, after=after)


def safe_snapshot(bid: str, reason: str) -> None:
    """Snapshot without ever failing the change that triggered it: a history problem is logged, the edit stands."""
    try:
        snapshot(bid, reason)
    except Exception:
        logger.exception("could not save a twin version for %s (%s); the change itself is kept", bid, reason)


def versions(bid: str) -> list[dict[str, Any]]:
    """Every version, oldest first, with its headline numbers (the timeline)."""
    return store.twin_versions(bid)


def _moved(rows_a: list[dict[str, Any]], rows_b: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_id = {r["id"]: r for r in rows_a if r.get("kind") == "part" and r.get("id") is not None}
    out = []
    for r in rows_b:
        a = by_id.get(r.get("id"))
        if not a or r.get("kind") != "part" or None in (a.get("x_mm"), r.get("x_mm"), a.get("y_mm"), r.get("y_mm")):
            continue
        d = ((r["x_mm"] - a["x_mm"]) ** 2 + (r["y_mm"] - a["y_mm"]) ** 2) ** 0.5
        if d > MOVED_MM:
            out.append(dict(id=r["id"], ref=r.get("ref"), name=r.get("name") or r.get("type"), moved_mm=round(d, 1)))
    return out


def diff(bid: str, n: int, base: int | None = None) -> dict[str, Any]:
    """What changed in version ``n`` against ``base`` (default: the version before it)."""
    vs = store.twin_versions(bid)
    nums = [v["n"] for v in vs]
    if n not in nums:
        raise LookupError(f"no version {n} of this PCB")
    if base is None:
        i = nums.index(n)
        base = nums[i - 1] if i else None
    rows_b = store.twin_version_rows(bid, n) or []
    rows_a = (store.twin_version_rows(bid, base) or []) if base else []
    d = bom_page.bom_diff(rows_a, rows_b)
    d["moved"] = _moved(rows_a, rows_b)
    d["a"], d["b"] = base, n
    return d


def name_version(bid: str, n: int, name: str | None) -> None:
    """Name a version (for example "Variant B"), or clear its name."""
    if not store.name_twin_version(bid, n, name):
        raise LookupError(f"no version {n} of this PCB")


def describe_ops(ops: list[dict[str, Any]]) -> str:
    """A short reason for a set of Photo & edit changes ("Moved #7", "Added 2 parts")."""
    kinds = [o.get("op") for o in ops]
    if len(ops) == 1:
        o = ops[0]
        return {
            "move": f"Moved #{o.get('id')}",
            "delete": f"Deleted #{o.get('id')}",
            "rename": f"Renamed #{o.get('id')}",
            "add": "Added a part",
            "board_size": "Set the PCB size",
        }.get(str(o.get("op")), "Edited")
    return "Edited " + ", ".join(f"{kinds.count(k)} {k}" for k in dict.fromkeys(kinds))
