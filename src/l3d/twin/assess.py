"""The scenario engine: the twin as it is, or with some parts moved, measured by the pack's checks and scorecard.

One engine serves the live scorecard (while you drag a part in What-if), saved scenarios and their comparison, and
virtual validation, so all three always agree.

How a scenario is measured, without re-running the whole analysis:

* **Heat.** The board's heat map is a sum of one field per part (watts × °C per watt, fading with distance). Moving
  a part takes its field away where it was and adds it where it goes. Only a window of four spread-lengths around
  the part is recomputed, so a move costs milliseconds, and every other part's temperature updates with it.
* **Space.** The label map is repainted with the moved footprints: free area, the largest free spot and how crowded
  each zone is come from that.
* **Rules.** Overlaps, clearances, height limit, keep-outs and the board edge are checked on the repainted map.

Everything here is computed from the measured twin; nothing asks the AI.
"""

from __future__ import annotations

import os
import re
import threading
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from scipy import ndimage as ndi

from l3d.analysis.advisor import Layout
from l3d.storage import store
from l3d.twin import packs, placement
from l3d.twin.simulate import _to_px

NEAR_RATING = 0.9  # within 10% of the rating counts as "near"
EDGE_EXEMPT = re.compile(
    r"connector|port|jack|header|usb|hdmi|rj\d*|audio|displayport|\bdp\b|vga|hole|mount|led|button|switch|antenna|"
    r"bracket|\bi/?o\b|fan|sata|power",
    re.I,
)

_lock = threading.Lock()
_cache: dict[str, tuple[tuple, Layout, dict[int, dict[str, Any]]]] = {}


def twin(bid: str) -> tuple[Layout, dict[int, dict[str, Any]]]:
    """The board's layout and per-part facts (rating, height, name), cached until the analysis or library changes."""
    from l3d import service
    from l3d.twin import bom_page

    npz = os.path.join(store.board_dir(bid), "analysis.npz")
    key = (os.path.getmtime(npz), id(service.LIB), len(store.bom_edits(bid)))
    with _lock:
        hit = _cache.get(bid)
        if hit and hit[0] == key:
            return hit[1], hit[2]
    L = service.layout(bid)
    rows = {r["id"]: r for r in bom_page.rows(L.a, bid, service.LIB)}
    facts = {
        c["id"]: dict(
            type=c["type"],
            name=(rows.get(c["id"]) or {}).get("name") or c["type"],
            rating=(rows.get(c["id"]) or {}).get("max_temp_c"),
            height=abs(float(c.get("height_mm") or 0)),
            heat_w=float(c.get("heat_w") or 0),
            x_mm=c.get("x_mm"),
            y_mm=c.get("y_mm"),
        )
        for c in L.comps
    }
    with _lock:
        if len(_cache) > 6:
            _cache.pop(next(iter(_cache)))
        _cache[bid] = (key, L, facts)
    return L, facts


@dataclass
class State:
    """The twin with ``moves`` applied: label map, heat map and every part's temperature."""

    bid: str
    L: Layout
    facts: dict[int, dict[str, Any]]
    moves: list[dict[str, Any]]
    labels: np.ndarray
    T: np.ndarray
    temps: dict[int, float | None]
    overlaps: dict[int, list[int]] = field(default_factory=dict)
    off_board: list[int] = field(default_factory=list)
    usage: dict[str, Any] = field(default_factory=dict)
    _issues: list[dict[str, Any]] | None = None

    @property
    def occupied(self) -> np.ndarray:
        return (self.labels > 0) & self.L.region


def _field(L: Layout, mask_ds: np.ndarray, typ: str, watts: float) -> tuple[tuple[slice, slice], np.ndarray] | None:
    """One part's heat field (°C added), only inside a window around it: (window, values)."""
    if watts <= 0 or not mask_ds.any():
        return None
    t = L.lib.get(typ, {})
    cpw = t.get("c_per_w", L.rules["deg_c_per_watt"])
    spread = t.get("spread_mm", L.rules["heat_spread_mm"])
    step = L.px * L.k
    pad = int(np.ceil(4 * spread / step)) + 1
    rows, cols = np.nonzero(mask_ds)
    win = (
        slice(max(0, rows.min() - pad), min(mask_ds.shape[0], rows.max() + pad + 1)),
        slice(max(0, cols.min() - pad), min(mask_ds.shape[1], cols.max() + pad + 1)),
    )
    d = ndi.distance_transform_edt(~mask_ds[win]) * step
    return win, watts * cpw * np.exp(-0.5 * (d / spread) ** 2)


def _clean_moves(L: Layout, moves: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    ids = {c["id"] for c in L.comps}
    out, seen = [], set()
    for m in moves or []:
        try:
            cid, x, y = int(m["id"]), float(m["x_mm"]), float(m["y_mm"])
        except (KeyError, TypeError, ValueError) as e:
            raise ValueError("each move needs id, x_mm and y_mm") from e
        if cid not in ids:
            raise ValueError(f"no part #{cid} on this PCB")
        if cid in seen:
            continue
        seen.add(cid)
        out.append(dict(id=cid, x_mm=round(x, 1), y_mm=round(y, 1), rotate=bool(m.get("rotate"))))
    return out[:40]


def build(bid: str, moves: list[dict[str, Any]] | None = None) -> State:
    """The twin with ``moves`` (``[{id, x_mm, y_mm, rotate?}]``) applied."""
    L, facts = twin(bid)
    moves = _clean_moves(L, moves)
    k = L.k
    labels = L.labels
    T = L.T
    overlaps: dict[int, list[int]] = {}
    off: list[int] = []
    if moves:
        labels = L.labels.copy()
        T = L.T.copy()
        moved = {m["id"] for m in moves}
        for m in moves:
            labels[labels == m["id"]] = 0
        for m in moves:
            c = L.comp(m["id"])
            w, h = (c["length_mm"], c["width_mm"]) if m["rotate"] else (c["width_mm"], c["length_mm"])
            r, col = _to_px(L, m["x_mm"], m["y_mm"])
            fp = L.footprint(r, col, w, h)
            if not fp.any() or not L.region[fp].all():
                off.append(m["id"])
            hit = L.labels[fp & L.region]
            others = sorted({int(v) for v in np.unique(hit)} - {0, m["id"]} - moved)
            hit_moved = sorted({int(v) for v in np.unique(labels[fp & L.region])} - {0, m["id"]})
            if others or hit_moved:
                overlaps[m["id"]] = sorted(set(others) | set(hit_moved))
            labels[fp & L.region] = m["id"]
            watts = facts[m["id"]]["heat_w"]
            old = _field(L, L.labels[::k, ::k] == m["id"], c["type"], watts)
            new = _field(L, labels[::k, ::k] == m["id"], c["type"], watts)
            if old:
                T[old[0]] -= old[1]
            if new:
                T[new[0]] += new[1]
        T[~L.region[::k, ::k]] = np.nan
    temps = _part_temps(L, labels, T, facts)
    return State(bid, L, facts, moves, labels, T, temps, overlaps, off)


def _part_temps(L: Layout, labels: np.ndarray, T: np.ndarray, facts: dict[int, dict]) -> dict[int, float | None]:
    ids = list(facts)
    ds = labels[:: L.k, :: L.k]
    if ds.shape != T.shape:  # grids always match; guard against a rounding difference
        ds = ds[: T.shape[0], : T.shape[1]]
    vals = ndi.maximum(np.nan_to_num(T, nan=-np.inf), ds, index=ids) if ids else []
    out: dict[int, float | None] = {}
    for cid, v in zip(ids, vals, strict=False):
        out[cid] = round(float(v), 1) if np.isfinite(v) else None
    return out


# ------------------------------------------------------------------ the pack's checks
def _issue(check: str, status: str, parts: list[int], text: str, **extra: Any) -> dict[str, Any]:
    return dict(check=check, status=status, parts=parts, text=text, **extra)


def issues(s: State) -> list[dict[str, Any]]:
    """Every finding of the PCB pack's checks on this state, most severe first."""
    if s._issues is not None:
        return s._issues
    L, facts, rs = s.L, s.facts, placement.rules(s.bid)
    out: list[dict[str, Any]] = []
    name = lambda cid: f"#{cid} {facts[cid]['name']}"  # noqa: E731

    # heat vs rating
    for cid, t in s.temps.items():
        rating = facts[cid]["rating"]
        if t is None or not rating:
            continue
        if t >= rating:
            out.append(_issue("heat_rating", "fail", [cid], f"{name(cid)} runs at {t:g} °C, over its {rating:g} °C rating",
                              value=t, limit=rating))  # fmt: skip
        elif t >= NEAR_RATING * rating:
            out.append(_issue("heat_rating", "warn", [cid],
                              f"{name(cid)} runs at {t:g} °C, {rating - t:.0f} °C below its {rating:g} °C rating",
                              value=t, limit=rating))  # fmt: skip
    # board temperature
    hottest = float(np.nanmax(s.T)) if np.isfinite(s.T).any() else L.rules["ambient_c"]
    hot_part = max((c for c in s.temps if s.temps[c] is not None), key=lambda c: s.temps[c] or 0, default=None)
    for status, key in (("fail", "max_board_temp_c"), ("warn", "warn_temp_c")):
        if hottest >= L.rules[key]:
            out.append(_issue("board_temp", status, [hot_part] if hot_part else [],
                              f"Hottest point is {hottest:.1f} °C{f' at {name(hot_part)}' if hot_part else ''} "
                              f"(board {'limit' if status == 'fail' else 'warning level'} {L.rules[key]:g} °C)",
                              value=round(hottest, 1), limit=L.rules[key]))  # fmt: skip
            break
    # overlaps and off-board (moved parts)
    for cid in s.off_board:
        out.append(_issue("overlap", "fail", [cid], f"{name(cid)} would sit partly off the board"))
    for cid, others in s.overlaps.items():
        out.append(_issue("overlap", "fail", [cid, *others[:3]],
                          f"{name(cid)} would overlap {', '.join(f'#{o}' for o in others[:4])}"
                          + (f" and {len(others) - 4} more" if len(others) > 4 else "")))  # fmt: skip
    # clearance (your minimum gap rule)
    gap_rule = rs.get("min_gap_mm")
    if gap_rule:
        out += _clearance(s, float(gap_rule), name)
    # height limit
    if rs.get("max_height_mm"):
        for cid, f in facts.items():
            if f["height"] > rs["max_height_mm"]:
                out.append(_issue("height", "fail", [cid], f"{name(cid)} is {f['height']:.1f} mm tall "
                                  f"(limit {rs['max_height_mm']:g} mm)", value=f["height"], limit=rs["max_height_mm"]))  # fmt: skip
    # keep-outs
    for ko in rs.get("keepouts") or []:
        inside = sorted({int(v) for v in np.unique(s.labels[placement._keepout_mask(L, ko)])} - {0})
        for cid in inside:
            out.append(_issue("keepout", "fail", [cid], f"{name(cid)} is inside the keep-out area “{ko['label']}”"))
    # board edge
    if L.keep and L.keep > 0:
        present = np.bincount(s.labels.ravel()) if s.labels.size else np.zeros(1)
        ids = [c for c in facts if not EDGE_EXEMPT.search(facts[c]["type"]) and c < len(present) and present[c]]
        if ids:
            mins = ndi.minimum(L.edge_dist, s.labels, index=ids)
            for cid, d in zip(ids, mins, strict=False):
                if np.isfinite(d) and d < L.keep and cid in s.temps:
                    out.append(_issue("edge", "warn", [cid], f"{name(cid)} is {d:.1f} mm from the board edge "
                                      f"(edge keep-out {L.keep:g} mm)", value=round(float(d), 1), limit=L.keep))  # fmt: skip
    # crowded zones
    use = placement.usage(L, s.occupied)
    for z in use["zones"]:
        if z["crowded"]:
            out.append(_issue("crowding", "info", [], f"The {z['row']} {z['col']} zone is {z['used'] * 100:.0f}% covered "
                              "by parts: little room for rework, probes or airflow", zone=f"{z['row']} {z['col']}"))  # fmt: skip
    order = {"fail": 0, "warn": 1, "info": 2}
    out.sort(key=lambda i: (order[i["status"]], -(i.get("value") or 0) if i["check"] == "heat_rating" else 0))
    s._issues = out
    s.usage = use
    return out


def _clearance(s: State, gap_mm: float, name) -> list[dict[str, Any]]:
    """Pairs of parts closer than ``gap_mm`` (each pair once)."""
    L, labels = s.L, s.labels
    pad = int(np.ceil(gap_mm / L.px)) + 2
    found: dict[tuple[int, int], float] = {}
    boxes = ndi.find_objects(labels)
    for i, sl in enumerate(boxes, start=1):
        if sl is None or i not in s.facts:
            continue
        win = (
            slice(max(0, sl[0].start - pad), min(labels.shape[0], sl[0].stop + pad)),
            slice(max(0, sl[1].start - pad), min(labels.shape[1], sl[1].stop + pad)),
        )
        sub = labels[win]
        others = (sub > 0) & (sub != i)
        if not others.any():
            continue
        d, (ir, ic) = ndi.distance_transform_edt(~others, return_indices=True)
        own = sub == i
        dd = np.where(own, d, np.inf)
        j = np.unravel_index(int(np.argmin(dd)), dd.shape)
        gap = float(dd[j]) * L.px
        if gap < gap_mm:
            other = int(sub[ir[j], ic[j]])
            pair = (min(i, other), max(i, other))
            found[pair] = min(found.get(pair, np.inf), gap)
    out = []
    for (a, b), g in sorted(found.items(), key=lambda kv: kv[1])[:60]:
        what = "touch" if g < L.px * 1.5 else f"are {g:.1f} mm apart"
        out.append(_issue("clearance", "fail", [a, b], f"{name(a)} and {name(b)} {what} (rule: {gap_mm:g} mm)",
                          value=round(g, 1), limit=gap_mm))  # fmt: skip
    return out


# ------------------------------------------------------------------ scorecard
def score(s: State) -> dict[str, Any]:
    """The pack's scorecard numbers for one state."""
    found = issues(s)
    use = s.usage
    hottest = float(np.nanmax(s.T)) if np.isfinite(s.T).any() else s.L.rules["ambient_c"]
    hot_part = max((c for c in s.temps if s.temps[c] is not None), key=lambda c: s.temps[c] or 0, default=None)
    rule_checks = {"overlap", "clearance", "height", "keepout", "board_temp"}
    return dict(
        hottest_c=round(hottest, 1),
        hottest_part=hot_part,
        over_rating=sum(1 for i in found if i["check"] == "heat_rating" and i["status"] == "fail"),
        near_rating=sum(1 for i in found if i["check"] == "heat_rating" and i["status"] == "warn"),
        free_pct=use["free_pct"],
        largest_free_mm2=use["largest_free_mm2"],
        violations=sum(1 for i in found if i["check"] in rule_checks and i["status"] == "fail"),
        warnings=sum(1 for i in found if i["status"] == "warn"),
    )


def compare(base: dict[str, Any], other: dict[str, Any], pack: packs.Pack | None = None) -> list[dict[str, Any]]:
    """Each scorecard metric before and after, and whether the change is better, worse or the same."""
    pack = pack or packs.PCB
    out = []
    for m in pack.metrics:
        a, b = base.get(m.key), other.get(m.key)
        if a is None or b is None:
            verdict = "same"
            delta = None
        else:
            delta = round(b - a, m.digits)
            if abs(delta) <= m.tolerance:
                verdict = "same"
            else:
                verdict = "better" if (delta < 0) == (m.better == "lower") else "worse"
        out.append(dict(key=m.key, label=m.label, unit=m.unit, before=a, after=b, delta=delta, verdict=verdict))
    return out


def scorecard(bid: str, moves: list[dict[str, Any]] | None) -> dict[str, Any]:
    """The live scorecard: the twin now vs with ``moves``, metric by metric, plus what each moved part does."""
    base_state = build(bid)
    s = build(bid, moves)
    base, now = score(base_state), score(s)
    new_issues = _new_issues(issues(base_state), issues(s))
    parts = []
    for m in s.moves:
        cid = m["id"]
        parts.append(dict(id=cid, name=s.facts[cid]["name"], x_mm=m["x_mm"], y_mm=m["y_mm"],
                          temp_before=base_state.temps.get(cid), temp_after=s.temps.get(cid),
                          rating=s.facts[cid]["rating"]))  # fmt: skip
    worse = sum(1 for r in compare(base, now) if r["verdict"] == "worse")
    better = sum(1 for r in compare(base, now) if r["verdict"] == "better")
    return dict(
        moves=s.moves,
        before=base,
        after=now,
        metrics=compare(base, now),
        parts=parts,
        new_issues=new_issues[:8],
        fixed_issues=_new_issues(issues(s), issues(base_state))[:8],
        overall="better" if better and not worse else "worse" if worse and not better else "mixed" if worse else "same",
    )


def _key(i: dict[str, Any]) -> tuple:
    return (i["check"], i["status"], tuple(i["parts"]), i.get("zone"))


def _new_issues(before: list[dict], after: list[dict]) -> list[dict]:
    """Issues in ``after`` that ``before`` doesn't have (ignoring info)."""
    seen = {_key(i) for i in before}
    return [i for i in after if i["status"] != "info" and _key(i) not in seen]
