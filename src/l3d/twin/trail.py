"""The audit trail and provenance: who changed what, when, from what to what, and where every number comes from.

* :func:`record` adds one entry (never fails the change it records). Entries carry the person (see ``l3d.actor``),
  an action such as ``part.move`` or ``bom.edit``, a one-line summary, the values before and after, the twin
  version the change produced, and details such as the AI calls behind an answer.
* :func:`provenance` explains one part's numbers: which capture and AI run measured it, the scale used, which
  values someone typed in, which heat model gave the temperature, and the AI calls (tokens, cost) behind it.
* :func:`csv_export` writes the trail as CSV for auditors.

Nothing here is specific to PCBs except the wording of a few sources; other kinds of models reuse it as is.
"""

from __future__ import annotations

import csv
import io
import logging
import time
from typing import Any

from l3d import actor
from l3d.storage import store

logger = logging.getLogger(__name__)

ACTIONS = {  # shown in the trail's action filter, in this order
    "part.move": "Part moved",
    "part.rename": "Part renamed",
    "part.add": "Part added",
    "part.delete": "Part deleted",
    "board.size": "Board size set",
    "bom.edit": "BOM edited",
    "bom.import": "Part list imported",
    "version.saved": "Version saved",
    "version.named": "Version named",
    "rules.changed": "Placement rules changed",
    "validation.run": "Checks run",
    "scenario.saved": "Scenario saved",
    "scenario.applied": "Scenario applied",
    "ai.answer": "AI answer",
    "guardrail.blocked": "Guardrail blocked",
    "guardrail.flagged": "Guardrail flagged",
    "board.measured": "Board measured",
    "board.deleted": "Board deleted",
}


def record(
    action: str,
    summary: str,
    board: str | None = None,
    part: int | None = None,
    before: Any = None,
    after: Any = None,
    version: int | None = None,
    detail: dict[str, Any] | None = None,
    source: str | None = None,
) -> int | None:
    """Add one trail entry. A failure is logged and swallowed: the trail must never undo or block the change."""
    try:
        who = actor.user()
        if version is None and board:
            version = latest_version(board)
        return store.add_event(
            dict(
                t=time.time(), username=who, action=action, board=board, part=part, summary=summary[:400],
                before=before, after=after, version=version, request_id=actor.request_id(), detail=detail,
                source=source or ("system" if who == "system" else "person"),
            )
        )  # fmt: skip
    except Exception:
        logger.exception("could not record trail entry %s for %s", action, board)
        return None


def latest_version(bid: str) -> int | None:
    """The newest saved version of a twin (what a change just produced), or ``None``."""
    try:
        from l3d.twin import history

        vs = history.versions(bid)
        return vs[-1]["n"] if vs else None
    except Exception:
        return None


def part_state(bid: str, ids: list[int]) -> dict[int, dict[str, Any]]:
    """Position, size and name of some parts right now (the "before" of an edit)."""
    try:
        from l3d import service

        if not service.ready(bid):
            return {}
        comps = {c["id"]: c for c in service.analysis(bid)["components"]}
        return {
            i: dict(
                type=c["type"],
                name=c.get("name"),
                x_mm=c.get("x_mm"),
                y_mm=c.get("y_mm"),
                w_mm=c.get("width_mm"),
                l_mm=c.get("length_mm"),
                temp_c=c.get("temp_est_c"),
            )
            for i, c in comps.items()
            if i in ids
        }
    except Exception:
        return {}


def record_part_edits(bid: str, ops: list[dict[str, Any]], before: dict[int, dict[str, Any]]) -> None:
    """One trail entry per edit from the Photo & edit tab or a what-if move, with the values before and after."""
    after = part_state(bid, [o["id"] for o in ops if "id" in o])
    for o in ops:
        kind, cid = o.get("op"), o.get("id")
        b, a = (before.get(cid), after.get(cid)) if isinstance(cid, int) else (None, None)
        if kind == "move":
            moved = ""
            if b and a and None not in (b["x_mm"], b["y_mm"], a["x_mm"], a["y_mm"]):
                moved = f" from ({b['x_mm']:g}, {b['y_mm']:g}) to ({a['x_mm']:g}, {a['y_mm']:g}) mm"
            record("part.move", f"Moved #{cid}{moved}", bid, cid, _pos(b), _pos(a))
        elif kind == "rename":
            record("part.rename", f"Renamed #{cid} to {o.get('name') or o.get('type')}", bid, cid,
                   _ident(b), _ident(a))  # fmt: skip
        elif kind == "delete":
            record("part.delete", f"Deleted #{cid}", bid, cid, b, None)
        elif kind == "add":
            record("part.add", f"Added a {o.get('type') or 'part'}", bid, None, None, dict(box=o.get("box")))
        elif kind == "board_size":
            record("board.size", f"Board size set to {o.get('w_mm')} × {o.get('l_mm')} mm", bid, None, None,
                   dict(w_mm=o.get("w_mm"), l_mm=o.get("l_mm")))  # fmt: skip


def _pos(s: dict[str, Any] | None) -> dict[str, Any] | None:
    return None if not s else dict(x_mm=s["x_mm"], y_mm=s["y_mm"], temp_c=s["temp_c"])


def _ident(s: dict[str, Any] | None) -> dict[str, Any] | None:
    return None if not s else dict(type=s["type"], name=s["name"])


def entries(**filters: Any) -> dict[str, Any]:
    """Trail entries for the Admin page, with board names and the filter choices."""
    rows = store.events(**filters)
    names = {b["id"]: b["name"] for b in store.list_boards()}
    for r in rows:
        r["board_name"] = names.get(r["board"]) if r["board"] else None
        r["label"] = ACTIONS.get(r["action"], r["action"])
    facets = store.event_facets()
    return dict(entries=rows, users=facets["users"], actions=[dict(key=k, label=v) for k, v in ACTIONS.items()])


def csv_export(**filters: Any) -> str:
    """The filtered trail as CSV (one row per entry; before/after as JSON text)."""
    import json

    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["When", "Who", "Action", "Board", "Part", "What changed", "Before", "After", "Version", "Request"])
    names = {b["id"]: b["name"] for b in store.list_boards()}
    for r in store.events(limit=100000, **filters):
        w.writerow([
            time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(r["t"])), r["username"], ACTIONS.get(r["action"], r["action"]),
            names.get(r["board"], r["board"] or ""), "" if r["part"] is None else f"#{r['part']}", r["summary"],
            "" if r["before"] is None else json.dumps(r["before"]), "" if r["after"] is None else json.dumps(r["after"]),
            r["version"] or "", r["request_id"] or "",
        ])  # fmt: skip
    return out.getvalue()


# ------------------------------------------------------------------ provenance
def _call_totals(calls: list[dict[str, Any]]) -> dict[str, Any]:
    return dict(
        calls=len(calls),
        tokens_in=sum(c["tokens_in"] or 0 for c in calls),
        tokens_out=sum(c["tokens_out"] or 0 for c in calls),
        cost_usd=round(sum(c["cost_usd"] or 0 for c in calls), 4),
        models=sorted({c["model"] for c in calls}),
        ids=[c["id"] for c in calls][:50],
    )


def provenance(bid: str, cid: int) -> dict[str, Any]:
    """Where each of a part's numbers comes from, as a list of ``{field, value, source, detail}``."""
    from l3d import service
    from l3d.twin import bom_page, history

    a = service.analysis(bid)
    c = service._component(a, cid)
    board = store.get_board(bid) or {}
    row = next((r for r in bom_page.rows(a, bid, service.LIB) if r["id"] == cid), {})
    edits = store.bom_edits(bid).get(cid, {})
    photo = bool(service.detections(bid))
    px = a["face"].get("px_mm")
    capture = (board.get("file") or "").replace("\\", "/").split("/")[-1] or "the uploaded file"
    extraction = [
        x for x in store.llm_calls(board=bid) if x["session"] is None and (x["feature"] or "extraction") == "extraction"
    ]
    ai = _call_totals(extraction)
    run = (
        f"{', '.join(ai['models'])} ({ai['calls']} AI calls, {ai['tokens_in'] + ai['tokens_out']:,} tokens, ${ai['cost_usd']:.3f})"
        if ai["calls"]
        else None
    )
    by_hand = dict(edits)

    def last_change(field_actions: tuple[str, ...]) -> dict[str, Any] | None:
        for e in store.events(board=bid, part=cid, limit=50):
            if e["action"] in field_actions:
                return dict(when=e["t"], who=e["username"], summary=e["summary"], version=e["version"])
        return None

    items: list[dict[str, Any]] = []
    ident_src = c.get("type_source") or ("model file" if not photo else "capture AI")
    items.append(dict(
        field="Identity", value=row.get("name") or c["type"],
        source="you" if "you" in str(ident_src) else ident_src,
        detail=(f"confidence {round((c.get('type_confidence') or 0) * 100)}%" if c.get("type_confidence") is not None else None),
        ai=run if photo and "you" not in str(ident_src) else None, change=last_change(("part.rename",)),
    ))  # fmt: skip
    size_detail = (
        f"measured in {capture} at {px:.3f} mm per pixel" if photo and px else f"taken from the geometry of {capture}"
    )
    items.append(dict(field="Size", value=f"{c['width_mm']:g} × {c['length_mm']:g} mm",
                      source="capture" if photo else "model file", detail=size_detail, ai=run if photo else None))  # fmt: skip
    items.append(dict(field="Height", value=f"{abs(c['height_mm']):g} mm", source="measured" if "measured" in str(c.get("height_note") or "") else "estimate",
                      detail=c.get("height_note") or ("from the model geometry" if not photo else "typical height for this part type")))  # fmt: skip
    if c.get("x_mm") is not None:
        items.append(dict(field="Position", value=f"x {c['x_mm']:g}, y {c['y_mm']:g} mm", source="capture" if photo else "model file",
                          detail="from the board's bottom-left corner", change=last_change(("part.move", "scenario.applied"))))  # fmt: skip
    if c.get("temp_est_c") is not None:
        items.append(dict(
            field="Temperature", value=f"{c['temp_est_c']:g} °C", source="heat model",
            detail=f"{c.get('heat_w') or 0:g} W from this part plus heat spreading from nearby parts; ambient {service.RULES['ambient_c']:g} °C",
        ))  # fmt: skip
    if row.get("max_temp_c"):
        items.append(
            dict(
                field="Rated temperature",
                value=f"{row['max_temp_c']:g} °C",
                source="part library",
                detail=f"typical rating for {c['type']}",
            )
        )
    for f, label in (("mpn", "Part number"), ("manufacturer", "Manufacturer"), ("unit_cost", "Unit cost")):
        if row.get(f) is None and f not in by_hand:
            continue
        typed = f in by_hand
        src = "you" if typed else ("price list" if f == "unit_cost" else "part library")
        if f == "unit_cost" and not typed:
            src = row.get("cost_source") or src
        items.append(dict(field=label, value=row.get(f) if not typed else by_hand[f], source=src,
                          change=last_change(("bom.edit",)) if typed else None))  # fmt: skip
    vs = history.versions(bid)
    return dict(
        part=cid, board=bid, board_name=board.get("name"), capture=capture, photo=photo,
        version=vs[-1]["n"] if vs else None, items=items, ai_run=ai,
        changes=store.events(board=bid, part=cid, limit=20),
    )  # fmt: skip
