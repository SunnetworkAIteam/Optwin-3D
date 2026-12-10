"""Live what-if checks on the twin: drag a part to a new spot (or swap it for another type) and see at once whether
it fits, how hot it runs there and what it disturbs; and "fits here" zones for a selected part.

Uses the same layout model and checks as the assistant's engines, so the twin and the chat never disagree.
"""

from __future__ import annotations

from typing import Any

import numpy as np
from scipy import ndimage as ndi

from l3d.analysis import engines
from l3d.analysis.advisor import Layout
from l3d.analysis.layout import theta

STATUS_ORDER = {"ok": 0, "info": 0, "warn": 1, "fail": 2}


def _to_px(L: Layout, x_mm: float, y_mm: float) -> tuple[float, float]:
    """Board millimetres (x from the left, y from the bottom) to pixel row/column of the layout grid."""
    return L.face["bottom"] - y_mm / L.px, L.face["left"] + x_mm / L.px


def check_move(
    L: Layout,
    comp_id: int,
    x_mm: float,
    y_mm: float,
    new_type: str | None = None,
    rotate: bool = False,
    bid: str | None = None,
) -> dict[str, Any]:
    """Every check for putting part ``comp_id`` (or a ``new_type`` part in its place) centred at ``x_mm, y_mm``."""
    c = L.comp(comp_id)
    typ = new_type or c["type"]
    t = L.lib.get(typ, {})
    if new_type and new_type != c["type"]:
        w, h, heat_w = float(t.get("w", c["width_mm"])), float(t.get("d", c["length_mm"])), float(t.get("heat_w", 0))
    else:
        w, h, heat_w = c["width_mm"], c["length_mm"], float(c.get("heat_w") or t.get("heat_w", 0.0))
    if rotate:
        w, h = h, w
    r, col = _to_px(L, x_mm, y_mm)
    rows, cols = L.region.shape
    half_r, half_c = h / 2 / L.px, w / 2 / L.px
    inside = r - half_r >= 0 and r + half_r < rows and col - half_c >= 0 and col + half_c < cols
    fp = L.footprint(r, col, w, h) if inside else np.zeros_like(L.region)
    on_board = inside and bool(fp.any()) and bool(L.region[fp].all())
    occupied = (L.labels > 0) & (L.labels != comp_id)
    hits = sorted(set(np.unique(L.labels[fp & occupied]).tolist()) - {0})
    in_r = float(np.clip(r, 0, L.region.shape[0] - 1))
    in_c = float(np.clip(col, 0, L.region.shape[1] - 1))
    t_now = L.temp(in_r, in_c)
    t_after = t_now + heat_w * theta(L.lib, typ, L.rules)
    if not on_board:
        checks = [("Space", "fail", "outside the PCB: move it inside the PCB outline")]
    else:
        clear = max(t.get("clearance_mm", 0.5), L.gap)
        edge = float(L.edge_dist[int(in_r), int(in_c)])
        near_types = t.get("near", [])
        dn = L.dist_to_type(r, col, near_types, comp_id) if near_types else None
        avoid = t.get("avoid_near", [])
        da = L.dist_to_type(r, col, avoid, comp_id) if avoid else None
        option = L.checks(
            1, r, col, w, h, typ, clear, heat_w, t_now, t_after, comp_id, near_types, dn, avoid, da, edge, 0.0
        )
        checks = list(option["checks"])
        checks[0] = (
            "Space",
            "fail" if hits else "ok",
            "overlaps " + ", ".join(f"#{h_}" for h_ in hits[:6]) if hits else f"{w:.1f} × {h:.1f} mm fits here",
        )
        if hits:
            checks = [ch for ch in checks if ch[0] != "Solder gap"]
    area = None
    if bid is not None:  # the PCB's own placement rules, and what the move frees and takes
        from l3d.twin import placement

        height = abs(float(c.get("height_mm") or t.get("h") or 0))
        checks += placement.rule_checks(L, bid, comp_id, fp, height)
        area = placement.before_after(L, comp_id, fp) if on_board else None
    worst = max((STATUS_ORDER.get(ch[1], 0) for ch in checks), default=0)
    verdict = ("fits", "fits with warnings", "does not fit")[worst]
    moved = round(float(np.hypot(x_mm - (c.get("x_mm") or 0), y_mm - (c.get("y_mm") or 0))), 1)
    return dict(
        part=comp_id,
        type=typ,
        x_mm=round(x_mm, 1),
        y_mm=round(y_mm, 1),
        w_mm=round(w, 1),
        h_mm=round(h, 1),
        moved_mm=moved,
        temp_now_c=round(t_now, 1),
        temp_after_c=round(t_after, 1),
        temp_before_c=c.get("temp_est_c"),
        overlaps=hits,
        on_board=on_board,
        verdict=verdict,
        status=("ok", "warn", "fail")[worst],
        checks=[dict(name=n, status=s, text=txt) for n, s, txt in checks],
        area=area,
        row=float(r),
        col=float(col),
    )


def fits_here(L: Layout, comp_id: int, catalog: list[dict[str, Any]], n_best: int = 5) -> dict[str, Any]:
    """Where else this part fits on the board, and which catalogue alternatives fit in its current spot."""
    c = L.comp(comp_id)
    spots, info = L.place(
        c["width_mm"], c["length_mm"], c["type"], exclude=comp_id, n_best=n_best, heat_w=c.get("heat_w"),
        away_from=(c["row"], c["col"], max(c["width_mm"], c["length_mm"]) / 2),
    )  # fmt: skip
    for s in spots:
        s["status"] = max((ch[1] for ch in s["checks"]), key=lambda st: STATUS_ORDER.get(st, 0))
    alts = engines.alternatives(L, comp_id, catalog) if engines.FUNCTION_OF.get(c["type"]) else None
    room = _room_around(L, c)
    return dict(
        part=comp_id,
        spots=spots,
        candidates=info.get("candidates", 0),
        swaps=[a for a in (alts or {}).get("rows", []) if a["fits"]],
        swaps_total=(alts or {}).get("total", 0),
        room=room,
    )


def _room_around(L: Layout, c: dict[str, Any]) -> dict[str, Any]:
    """How far the part could grow in each direction before touching a neighbour or the board edge (mm)."""
    r0, r1, c0, c1 = c["bbox_px"]
    blocked = ((L.labels > 0) & (L.labels != c["id"])) | ~L.region
    rows, cols = slice(r0, r1 + 1), slice(c0, c1 + 1)
    left = np.nonzero(blocked[rows, :c0].any(axis=0))[0]
    right = np.nonzero(blocked[rows, c1 + 1 :].any(axis=0))[0]
    up = np.nonzero(blocked[:r0, cols].any(axis=1))[0]
    down = np.nonzero(blocked[r1 + 1 :, cols].any(axis=1))[0]
    height, width = blocked.shape
    gaps = dict(
        left=(c0 - 1 - left.max()) if len(left) else c0,
        right=right.min() if len(right) else width - 1 - c1,
        up=(r0 - 1 - up.max()) if len(up) else r0,
        down=down.min() if len(down) else height - 1 - r1,
    )
    near = ndi.distance_transform_edt(L.labels != c["id"]) * L.px <= 10
    out: dict[str, Any] = {k: round(float(v) * L.px, 1) for k, v in gaps.items()}
    out["free_mm2_within_10mm"] = round(float((near & ~blocked & (L.labels == 0)).sum() * L.px**2), 1)
    return out
