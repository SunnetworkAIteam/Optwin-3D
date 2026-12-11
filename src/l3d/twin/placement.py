"""Placement on the PCB: how the board's area is used, the placement rules you set, and what a move frees or blocks.

* **Board use:** share of the board covered by parts, the free share, and a 3 × 3 map of how crowded each zone is.
* **Placement rules** (per PCB, kept in ``rules.json`` in its folder): a minimum gap between parts, a height limit,
  and keep-out areas (rectangles in mm from the board's bottom-left corner) where nothing may be placed.
* **Before and after:** for a what-if move, the area the part frees where it was, the free area it takes where it
  goes, and the largest free spot on the board before and after the move.

Every number is computed from the measured layout; nothing here asks the AI.
"""

from __future__ import annotations

import os
from typing import Any

import numpy as np
from scipy import ndimage as ndi

from l3d.analysis.advisor import Layout
from l3d.analysis.layout import largest_rectangle
from l3d.jsonio import read_json, write_json
from l3d.storage import store

DEFAULT_RULES: dict[str, Any] = dict(min_gap_mm=None, max_height_mm=None, keepouts=[])
GRID_MM = 2.0  # cell size of the coarse grid used to find the largest free spot (fast enough for live dragging)
CROWDED = 0.45  # a zone more than this full is called crowded
ROWS = ("top", "middle", "bottom")
COLS = ("left", "center", "right")


def _path(bid: str) -> str:
    return os.path.join(store.board_dir(bid), "rules.json")


def rules(bid: str) -> dict[str, Any]:
    """The PCB's placement rules (defaults when none were set)."""
    p = _path(bid)
    saved = read_json(p) if os.path.exists(p) else {}
    return {**DEFAULT_RULES, **{k: v for k, v in saved.items() if k in DEFAULT_RULES}}


def _num(v: Any, name: str, lo: float, hi: float) -> float | None:
    if v in (None, ""):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError) as e:
        raise ValueError(f"{name} must be a number") from e
    if not lo <= f <= hi:
        raise ValueError(f"{name} must be between {lo:g} and {hi:g}")
    return f


def save_rules(bid: str, body: dict[str, Any]) -> dict[str, Any]:
    """Validate and save the placement rules. Keep-outs are ``{x, y, w, l, label}`` in mm."""
    keepouts = []
    for k in body.get("keepouts") or []:
        box = dict(
            x=_num(k.get("x"), "keep-out x", -1, 2000),
            y=_num(k.get("y"), "keep-out y", -1, 2000),
            w=_num(k.get("w"), "keep-out width", 0.5, 2000),
            l=_num(k.get("l"), "keep-out length", 0.5, 2000),
            label=str(k.get("label") or "Keep-out")[:40],
        )
        if None in (box["x"], box["y"], box["w"], box["l"]):
            raise ValueError("each keep-out needs x, y, width and length in mm")
        keepouts.append(box)
    out = dict(
        min_gap_mm=_num(body.get("min_gap_mm"), "minimum gap", 0, 50),
        max_height_mm=_num(body.get("max_height_mm"), "height limit", 0.1, 200),
        keepouts=keepouts[:20],
    )
    write_json(_path(bid), out, indent=1)
    return out


def _occupied(L: Layout, exclude: int | None = None) -> np.ndarray:
    occ = L.labels > 0
    if exclude is not None:
        occ &= L.labels != exclude
    return occ & L.region


def _largest_free_mm2(L: Layout, occupied: np.ndarray) -> float:
    """Area of the largest free rectangle on the board (coarse grid, mm²)."""
    k = max(1, int(round(GRID_MM / L.px)))
    free = L.region & ~ndi.binary_dilation(occupied, iterations=max(1, int(round(L.gap / L.px))))
    h, w = (free.shape[0] // k) * k, (free.shape[1] // k) * k
    coarse = free[:h, :w].reshape(h // k, k, w // k, k).all(axis=(1, 3))
    area_cells = largest_rectangle(coarse, 1)[0]
    return round(float(area_cells) * (k * L.px) ** 2, 1)


def usage(L: Layout, occ: np.ndarray | None = None) -> dict[str, Any]:
    """How the board's area is used: parts vs free, and how crowded each of nine zones is (``occ``: the occupied
    mask of a scenario; default the twin as it is)."""
    region = L.region
    occ = _occupied(L) if occ is None else occ
    rows, cols = np.nonzero(region)
    r0, r1, c0, c1 = rows.min(), rows.max() + 1, cols.min(), cols.max() + 1
    zones = []
    for i in range(3):
        for j in range(3):
            rs = slice(r0 + (r1 - r0) * i // 3, r0 + (r1 - r0) * (i + 1) // 3)
            cs = slice(c0 + (c1 - c0) * j // 3, c0 + (c1 - c0) * (j + 1) // 3)
            area = int(region[rs, cs].sum())
            share = float(occ[rs, cs].sum()) / area if area else 0.0
            zones.append(dict(row=ROWS[i], col=COLS[j], used=round(share, 3), crowded=share > CROWDED))
    used = float(occ.sum()) / max(int(region.sum()), 1)
    return dict(
        used_pct=round(100 * used, 1),
        free_pct=round(100 * (1 - used), 1),
        board_mm2=round(float(region.sum()) * L.px**2, 1),
        largest_free_mm2=_largest_free_mm2(L, occ),
        zones=zones,
        crowded=[f"{z['row']} {z['col']}" for z in zones if z["crowded"]],
    )


def _keepout_mask(L: Layout, k: dict[str, Any]) -> np.ndarray:
    m = np.zeros(L.region.shape, bool)
    top = L.face["bottom"] - (k["y"] + k["l"]) / L.px
    bottom = L.face["bottom"] - k["y"] / L.px
    left = L.face["left"] + k["x"] / L.px
    right = L.face["left"] + (k["x"] + k["w"]) / L.px
    m[max(0, int(top)) : max(0, int(bottom)) + 1, max(0, int(left)) : max(0, int(right)) + 1] = True
    return m


def rule_checks(L: Layout, bid: str, comp_id: int, fp: np.ndarray, height_mm: float) -> list[tuple[str, str, str]]:
    """The user's placement rules for a part whose footprint would be ``fp`` (a boolean mask)."""
    rs = rules(bid)
    out: list[tuple[str, str, str]] = []
    if not fp.any():
        return out
    for k in rs["keepouts"]:
        if (fp & _keepout_mask(L, k)).any():
            out.append(("Keep-out", "fail", f"inside the keep-out area “{k['label']}”"))
    if rs["min_gap_mm"] is not None:
        others = _occupied(L, comp_id)
        if others.any():
            gap = float(ndi.distance_transform_edt(~others)[fp].min()) * L.px
            ok = gap >= rs["min_gap_mm"]
            out.append(
                (
                    "Gap rule",
                    "ok" if ok else "fail",
                    f"{gap:.1f} mm to the nearest part (rule: {rs['min_gap_mm']:g} mm)",
                )
            )
    if rs["max_height_mm"] is not None:
        ok = height_mm <= rs["max_height_mm"]
        out.append(
            ("Height rule", "ok" if ok else "fail", f"{height_mm:.1f} mm tall (limit: {rs['max_height_mm']:g} mm)")
        )
    return out


def before_after(L: Layout, comp_id: int, fp: np.ndarray) -> dict[str, Any]:
    """What a move frees and takes: area freed where the part was, free area used where it goes, and the largest
    free spot on the board before and after."""
    own = L.labels == comp_id
    occ_now = _occupied(L)
    occ_after = (occ_now & ~own) | (fp & L.region)
    cell = L.px**2
    return dict(
        freed_mm2=round(float(own.sum()) * cell, 1),
        takes_free_mm2=round(float((fp & L.region & ~occ_now).sum()) * cell, 1),
        largest_free_before_mm2=_largest_free_mm2(L, occ_now),
        largest_free_after_mm2=_largest_free_mm2(L, occ_after),
    )
