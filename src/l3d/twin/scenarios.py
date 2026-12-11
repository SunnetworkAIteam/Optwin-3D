"""Scenarios: named sets of moves you can keep, compare side by side and apply.

A scenario is a list of moves (``[{id, x_mm, y_mm, rotate?}]``) saved in the board's folder. Its scorecard is
always measured fresh by ``assess`` against the twin as it is now, so a scenario saved last week still tells the truth
after other edits. Applying a scenario makes the moves for real in one step, which saves one new version.
"""

from __future__ import annotations

import os
import time
import uuid
from typing import Any

from l3d import actor
from l3d.jsonio import read_json, write_json
from l3d.storage import store
from l3d.twin import assess

MAX_SCENARIOS = 30


def _path(bid: str) -> str:
    return os.path.join(store.board_dir(bid), "scenarios.json")


def _load(bid: str) -> list[dict[str, Any]]:
    p = _path(bid)
    return read_json(p) if os.path.exists(p) else []


def _get(bid: str, sid: str) -> dict[str, Any]:
    sc = next((s for s in _load(bid) if s["id"] == sid), None)
    if not sc:
        raise LookupError("no such scenario")
    return sc


def list_all(bid: str) -> list[dict[str, Any]]:
    """Saved scenarios, newest first, each with its scorecard against the twin as it is now."""
    out = []
    for sc in reversed(_load(bid)):
        try:
            card = assess.scorecard(bid, sc["moves"])
            out.append({**sc, "metrics": card["metrics"], "overall": card["overall"], "after": card["after"]})
        except ValueError as e:  # a part in the scenario no longer exists
            out.append({**sc, "stale": str(e)})
    return out


def save(bid: str, name: str, moves: list[dict[str, Any]], note: str = "") -> dict[str, Any]:
    """Save a set of moves as a named scenario."""
    from l3d.twin import trail

    L, _ = assess.twin(bid)
    moves = assess._clean_moves(L, moves)
    if not moves:
        raise ValueError("move at least one part before saving a scenario")
    items = _load(bid)
    name = (name or "").strip()[:60] or f"Scenario {len(items) + 1}"
    card = assess.scorecard(bid, moves)
    sc = dict(id=uuid.uuid4().hex[:10], name=name, note=(note or "")[:300], moves=moves, created=time.time(),
              by=actor.user(), base_version=_version(bid), saved_score=card["after"])  # fmt: skip
    items = (items + [sc])[-MAX_SCENARIOS:]
    write_json(_path(bid), items, indent=1)
    trail.record("scenario.saved", f"Saved scenario “{name}”: {len(moves)} move(s), {card['overall']} overall", bid,
                 after=dict(moves=moves, score=card["after"]), detail=dict(scenario=sc["id"]))  # fmt: skip
    return {**sc, "metrics": card["metrics"], "overall": card["overall"], "after": card["after"]}


def delete(bid: str, sid: str) -> None:
    _get(bid, sid)
    write_json(_path(bid), [s for s in _load(bid) if s["id"] != sid], indent=1)


def compare(bid: str, ids: list[str]) -> dict[str, Any]:
    """The twin now and up to four scenarios, metric by metric, with the best value of each metric marked."""
    from l3d.twin import packs

    pack = packs.pack_for(bid)
    base = assess.score(assess.build(bid))
    cols: list[dict[str, Any]] = [dict(id=None, name="Now", score=base)]
    for sid in ids[:4]:
        sc = _get(bid, sid)
        cols.append(
            dict(id=sid, name=sc["name"], moves=sc["moves"], score=assess.score(assess.build(bid, sc["moves"])))
        )
    rows = []
    for m in pack.metrics:
        vals = [c["score"].get(m.key) for c in cols]
        ok = [v for v in vals if v is not None]
        best = (min(ok) if m.better == "lower" else max(ok)) if ok else None
        rows.append(dict(key=m.key, label=m.label, unit=m.unit, better=m.better, values=vals,
                         best=[v is not None and best is not None and abs(v - best) <= m.tolerance for v in vals]))  # fmt: skip
    return dict(columns=[{k: v for k, v in c.items() if k != "score"} for c in cols], rows=rows)


def _version(bid: str) -> int | None:
    vs = store.twin_versions(bid)
    return vs[-1]["n"] if vs else None


def apply(bid: str, sid: str) -> dict[str, Any]:
    """Make the scenario's moves for real: one edit, one new version, one audit trail entry."""
    from l3d.twin import service as twin_service
    from l3d.twin import trail

    sc = _get(bid, sid)
    if any(m.get("rotate") for m in sc["moves"]):
        raise ValueError(
            "This scenario rotates a part; rotations can be tried in What-if but not applied to a capture yet."
        )
    card = assess.scorecard(bid, sc["moves"])
    ops = [twin_service.move_op(bid, m["id"], m["x_mm"], m["y_mm"]) for m in sc["moves"]]
    out = twin_service.edit_ops(bid, ops, reason=f"Applied scenario “{sc['name']}”")
    trail.record("scenario.applied", f"Applied scenario “{sc['name']}”: {len(ops)} move(s)", bid,
                 before=card["before"], after=card["after"], detail=dict(scenario=sid, moves=sc["moves"]))  # fmt: skip
    return out
