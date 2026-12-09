"""The Boards page summary: what each board card shows beyond the board list (picture, coverage, parts to check,
estimated cost, last inspection), this month's numbers, recent activity, and the things that need attention.

Everything here is read from data the app already keeps (boards, their analysis, comments, BOM edits, AI calls and
inspection jobs); nothing is called or computed by the AI. A board's numbers are cached until its files change.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import functools
import os
import statistics
import time
from typing import Any

from l3d import service
from l3d.storage import store
from l3d.twin import bom_page, jobs, runs

ACTIVITY_LIMIT = 40  # the History tab groups these by day
ATTENTION_LIMIT = 5
CHECK_BELOW = 0.5  # parts read with less confidence than this are worth checking in Photo and edit


def _month_start(now: float) -> float:
    d = dt.datetime.fromtimestamp(now)
    return dt.datetime(d.year, d.month, 1).timestamp()


def _stamp(bid: str) -> float:
    """Changes whenever the board's analysis or its BOM edits change, so the cached numbers stay true."""
    try:
        a = os.path.getmtime(os.path.join(store.board_dir(bid), "analysis.json"))
    except OSError:
        a = 0.0
    edits = store.bom_edits(bid)
    return a + len(edits) + sum(len(v) for v in edits.values()) * 1e-3


@functools.lru_cache(maxsize=256)
def _board_numbers(bid: str, stamp: float) -> dict[str, Any]:
    a = service.analysis(bid)
    q = runs.run_quality(a)
    confs = [c["type_confidence"] for c in a["components"] if c.get("type_confidence") is not None]
    rows = [r for r in bom_page.rows(a, bid, service.LIB) if r["kind"] == "part"]
    totals = bom_page.summary(rows)
    return dict(
        coverage=q["coverage"],
        to_check=sum(1 for v in confs if v < CHECK_BELOW),
        est_cost=totals["total_cost"],
        priced_by_you=totals["priced_by_you"],
    )


def _picture(bid: str, source: str) -> str | None:
    """The card picture: the board photo, or the 3D board's parts view."""
    folder = store.board_dir(bid)
    for name in ("photo.jpg", "components.png") if source == "photo" else ("components.png",):
        if os.path.exists(os.path.join(folder, name)):
            return f"/api/boards/{bid}/image/{name}"
    return None


def _last_inspection(bid: str) -> dict[str, Any] | None:
    try:
        done = [j for j in jobs.list_jobs(bid, "inspection") if j["status"] == "done"]
    except OSError:
        return None
    if not done:
        return None
    job = jobs.get(bid, done[0]["id"]) or {}
    result = job.get("result") or {}
    return dict(t=job.get("created", 0), counts=result.get("counts") or {}, verdict=result.get("verdict"))


def overview(now: float | None = None) -> dict[str, Any]:
    """Cards, this month's numbers, recent activity and what needs attention, for the Boards page."""
    now = now or time.time()
    boards = store.list_boards()
    names = {b["id"]: b["name"] for b in boards}
    priced = {p["board"]: p for p in store.price_edits()}
    cards: dict[str, dict[str, Any]] = {}
    activity: list[dict[str, Any]] = []
    attention: list[dict[str, Any]] = []
    open_comments = store.open_comment_counts()

    for b in boards:
        bid, summary = b["id"], b["summary"] or {}
        source = summary.get("source", "3d")
        card: dict[str, Any] = dict(picture=_picture(bid, source) if b["status"] == "ready" else None)
        if b["status"] == "ready":
            with contextlib.suppress(OSError, KeyError, ValueError):  # a damaged board still gets a card
                card.update(_board_numbers(bid, _stamp(bid)))
            done_at = b["created"] + (b.get("seconds") or 0)
            cov = card.get("coverage")
            activity.append(
                dict(
                    t=done_at, kind="ready", board=bid,
                    text=f"finished measuring: {summary.get('components', 0)} parts"
                    + (f", {round(cov * 100)}% coverage" if cov else ""),
                )
            )  # fmt: skip
            insp = _last_inspection(bid)
            if insp:
                card["inspection"] = insp
                found = ", ".join(f"{n} {k}" for k, n in sorted(insp["counts"].items()))
                activity.append(
                    dict(t=insp["t"], kind="inspection", board=bid,
                         text=f"inspection found {found}" if found else "inspection found no problems")
                )  # fmt: skip
                missing = insp["counts"].get("missing", 0)
                if missing:
                    attention.append(dict(kind="missing", board=bid, n=missing, go=f"/inspect/{bid}"))
            if card.get("to_check") and source == "photo":
                attention.append(dict(kind="check", board=bid, n=card["to_check"], go=f"/twin/{bid}"))
            if card.get("est_cost") and not card.get("priced_by_you"):
                attention.append(dict(kind="prices", board=bid, n=0, go=f"/bom/{bid}"))
        elif b["status"] in ("failed", "rejected"):
            activity.append(
                dict(t=b["created"], kind="failed", board=bid, text=b["message"] or "could not be measured")
            )
        if open_comments.get(bid):
            attention.insert(0, dict(kind="comments", board=bid, n=open_comments[bid], go=f"/twin/{bid}"))
        if bid in priced:
            p = priced[bid]
            activity.append(
                dict(
                    t=p["last"],
                    kind="prices",
                    board=bid,
                    text=f"has {p['n']} real price{'' if p['n'] == 1 else 's'} in the BOM",
                )
            )
        cards[bid] = card

    for c in store.recent_comments(10):
        if c["board"] in names:
            what = "replied" if c["parent"] else "commented"
            on = f" on part #{c['part']}" if c["part"] is not None else ""
            text = c["text"] if len(c["text"]) <= 70 else c["text"][:67] + "..."
            who = "Admin" if c["role"] == "admin" else "User"
            activity.append(
                dict(t=c["created"], kind="comment", board=c["board"], who=who, text=f'{what}{on}: "{text}"')
            )

    for ver in store.recent_twin_versions(ACTIVITY_LIMIT):  # the living BOM: every saved version of a twin
        if ver["board"] in names and ver["reason"] not in ("Measured", "Re-run", "First saved version"):
            label = f" ({ver['name']})" if ver["name"] else ""
            activity.append(
                dict(
                    t=ver["t"],
                    kind="version",
                    board=ver["board"],
                    text=f"saved version {ver['n']}{label}: {ver['reason']}",
                )
            )

    for a in activity:
        a["board_name"] = names.get(a["board"], a["board"])
    for x in attention:
        x["board_name"] = names.get(x["board"], x["board"])
    # at most one "prices are estimates" reminder (the newest board), so the list stays about real work
    seen_prices = False
    trimmed = []
    for x in attention:
        if x["kind"] == "prices":
            if seen_prices:
                continue
            seen_prices = True
        trimmed.append(x)

    start = _month_start(now)
    month = [b for b in boards if b["created"] >= start]
    month_ready = [b for b in month if b["status"] == "ready"]
    covs: list[float] = [v for b in month_ready if (v := cards[b["id"]].get("coverage"))]
    return dict(
        cards=cards,
        month=dict(
            label=dt.datetime.fromtimestamp(now).strftime("%b %Y"),
            boards=len(month),
            parts=sum((b["summary"] or {}).get("components", 0) for b in month_ready),
            coverage=round(statistics.mean(covs), 3) if covs else None,
            ai_cost=round(store.usage_cost_since(start), 2),
        ),
        activity=sorted(activity, key=lambda a: -a["t"])[:ACTIVITY_LIMIT],
        attention=trimmed[:ATTENTION_LIMIT],
        attention_total=len(trimmed),
    )
