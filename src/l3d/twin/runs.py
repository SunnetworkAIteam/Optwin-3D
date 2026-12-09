"""Compare two runs part by part: the same board analysed with two models (or on two dates), or two boards.

Two runs of the same input: parts are matched by where they sit on the board (photo boxes when both runs come from
photos, otherwise the footprint scaled to the board size), so the diff says exactly which parts were added, missed,
renamed or moved, next to each run's quality, cost and time.

Two different boards: parts sit in different places, so they are matched by type instead (a RAM slot with the
nearest RAM slot on the other board). Matched parts are the parts the boards have in common.
"""

from __future__ import annotations

from typing import Any

MATCH_MIN_IOU = 0.3
MOVED_MM = 2.0  # a centre shift above this (and above MOVED_FRACTION of the part's size) counts as moved
MOVED_FRACTION = 0.15  # two runs box the same part a few % differently; that is noise, not a move
RESIZED = 0.3  # a size change above 30 % counts as resized


def _rect(c: dict[str, Any], size: list[float]) -> tuple[float, float, float, float] | None:
    """A part's footprint as a 0–1 rectangle of the board (photo box when there is one)."""
    if c.get("img_box"):
        x1, y1, x2, y2 = c["img_box"]
        return (x1, y1, x2, y2)
    if c.get("x_mm") is None or not size[0] or not size[1]:
        return None
    hw, hl = c["width_mm"] / 2, c["length_mm"] / 2
    return (
        (c["x_mm"] - hw) / size[0],
        (c["y_mm"] - hl) / size[1],
        (c["x_mm"] + hw) / size[0],
        (c["y_mm"] + hl) / size[1],
    )


def _iou(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def match(comps_a: list[dict], comps_b: list[dict], size_a: list[float], size_b: list[float]) -> list[tuple[int, int]]:
    """Index pairs (i in A, j in B) of the same physical part, best overlaps first, each part used once."""
    rects_a = [_rect(c, size_a) for c in comps_a]
    rects_b = [_rect(c, size_b) for c in comps_b]
    scored = []
    for i, ra in enumerate(rects_a):
        if ra is None:
            continue
        for j, rb in enumerate(rects_b):
            if rb is None:
                continue
            s = _iou(ra, rb)
            if s >= MATCH_MIN_IOU:
                scored.append((s, i, j))
    pairs, used_a, used_b = [], set(), set()
    for _s, i, j in sorted(scored, reverse=True):
        if i not in used_a and j not in used_b:
            used_a.add(i)
            used_b.add(j)
            pairs.append((i, j))
    return pairs


def _centre(r: tuple[float, float, float, float]) -> tuple[float, float]:
    return (r[0] + r[2]) / 2, (r[1] + r[3]) / 2


def match_by_type(
    comps_a: list[dict], comps_b: list[dict], size_a: list[float], size_b: list[float]
) -> list[tuple[int, int]]:
    """Index pairs (i in A, j in B) of the same part type on two different boards, nearest board position first."""
    rects_a = [_rect(c, size_a) for c in comps_a]
    rects_b = [_rect(c, size_b) for c in comps_b]
    scored = []
    for i, ca in enumerate(comps_a):
        for j, cb in enumerate(comps_b):
            if ca["type"] != cb["type"]:
                continue
            ra, rb = rects_a[i], rects_b[j]
            if ra is None or rb is None:
                dist = 1.0
            else:
                (xa, ya), (xb, yb) = _centre(ra), _centre(rb)
                dist = ((xa - xb) ** 2 + (ya - yb) ** 2) ** 0.5
            scored.append((dist, i, j))
    pairs, used_a, used_b = [], set(), set()
    for _d, i, j in sorted(scored):
        if i not in used_a and j not in used_b:
            used_a.add(i)
            used_b.add(j)
            pairs.append((i, j))
    return pairs


def _brief(c: dict[str, Any]) -> dict[str, Any]:
    return dict(
        id=c["id"],
        ref=c.get("ref"),
        name=c.get("name") or c["type"],
        type=c["type"],
        size=[c["width_mm"], c["length_mm"]],
        x_mm=c.get("x_mm"),
        y_mm=c.get("y_mm"),
        confidence=c.get("type_confidence"),
    )


def _shift_and_resize(pa: dict[str, Any], pb: dict[str, Any]) -> tuple[float | None, float]:
    """How far the part moved (mm) and how much its footprint changed (fraction) between two runs.

    Runs of the same photo are compared on the photo itself, so a slightly different scale estimate in one run
    does not make every part look moved; other boards are compared in board millimetres.
    """
    ba, bb = pa.get("img_box"), pb.get("img_box")
    if ba and bb:
        wa, ha = ba[2] - ba[0], ba[3] - ba[1]
        wb, hb = bb[2] - bb[0], bb[3] - bb[1]
        mm_x = pa["width_mm"] / wa if wa else 0.0
        mm_y = pa["length_mm"] / ha if ha else 0.0
        dx = ((ba[0] + ba[2]) - (bb[0] + bb[2])) / 2 * mm_x
        dy = ((ba[1] + ba[3]) - (bb[1] + bb[3])) / 2 * mm_y
        area_a, area_b = wa * ha, wb * hb
        return round((dx**2 + dy**2) ** 0.5, 1), abs(area_b - area_a) / area_a if area_a else 0.0
    shift = None
    if pa.get("x_mm") is not None and pb.get("x_mm") is not None:
        shift = round(((pa["x_mm"] - pb["x_mm"]) ** 2 + (pa["y_mm"] - pb["y_mm"]) ** 2) ** 0.5, 1)
    area_a = pa["width_mm"] * pa["length_mm"]
    area_b = pb["width_mm"] * pb["length_mm"]
    return shift, abs(area_b - area_a) / area_a if area_a else 0.0


def diff(a: dict[str, Any], b: dict[str, Any], same_input: bool = True) -> dict[str, Any]:
    """Part-level differences between two analyses (two runs of one board, or two different boards)."""
    ca, cb = a["components"], b["components"]
    size_a, size_b = a["summary"]["face_size_mm"], b["summary"]["face_size_mm"]
    if not same_input:
        pairs = match_by_type(ca, cb, size_a, size_b)
        both = [dict(a=_brief(ca[i]), b=_brief(cb[j])) for i, j in pairs]
        only_a = [_brief(c) for k, c in enumerate(ca) if k not in {i for i, _ in pairs}]
        only_b = [_brief(c) for k, c in enumerate(cb) if k not in {j for _, j in pairs}]
        total = len(pairs) + len(only_a) + len(only_b)
        return dict(
            same=len(both), both=both, renamed=[], moved=[], only_a=only_a, only_b=only_b,
            agreement=round(len(both) / total, 3) if total else None,
            highlight=dict(
                a=dict(same=[e["a"]["id"] for e in both], missing=[p["id"] for p in only_a], renamed=[], moved=[]),
                b=dict(same=[e["b"]["id"] for e in both], added=[p["id"] for p in only_b], renamed=[], moved=[]),
            ),
        )  # fmt: skip
    pairs = match(ca, cb, size_a, size_b)
    matched_a, matched_b = {i for i, _ in pairs}, {j for _, j in pairs}
    same, renamed, moved = [], [], []
    for i, j in pairs:
        pa, pb = ca[i], cb[j]
        entry: dict[str, Any] = dict(a=_brief(pa), b=_brief(pb))
        if pa["type"] != pb["type"]:
            renamed.append(entry)
            continue
        shift, size_change = _shift_and_resize(pa, pb)
        limit = max(MOVED_MM, MOVED_FRACTION * max(pa["width_mm"], pa["length_mm"]))
        if (shift is not None and shift > limit) or size_change > RESIZED:
            entry.update(shift_mm=shift, size_change=round(size_change, 2))
            moved.append(entry)
        else:
            same.append(entry)
    only_a = [_brief(c) for k, c in enumerate(ca) if k not in matched_a]
    only_b = [_brief(c) for k, c in enumerate(cb) if k not in matched_b]
    total = len(pairs) + len(only_a) + len(only_b)
    return dict(
        same=len(same),
        both=same,
        renamed=renamed,
        moved=moved,
        only_a=only_a,
        only_b=only_b,
        agreement=round(len(same) / total, 3) if total else None,
        highlight=dict(
            a=dict(same=[e["a"]["id"] for e in same], missing=[p["id"] for p in only_a], renamed=[e["a"]["id"] for e in renamed], moved=[e["a"]["id"] for e in moved]),
            b=dict(same=[e["b"]["id"] for e in same], added=[p["id"] for p in only_b], renamed=[e["b"]["id"] for e in renamed], moved=[e["b"]["id"] for e in moved]),
        ),
    )  # fmt: skip


def run_quality(analysis: dict[str, Any]) -> dict[str, Any]:
    """The quality numbers of one run that are comparable across runs (apple to apple)."""
    comps = analysis["components"]
    s = analysis["summary"]
    vision = s.get("vision") or {}
    confs = [c["type_confidence"] for c in comps if c.get("type_confidence") is not None]
    return dict(
        parts=len(comps),
        identified=vision.get("identified", sum(1 for c in comps if c.get("identified", True))),
        coverage=vision.get("coverage"),
        extraction=vision.get("extraction"),
        avg_confidence=round(sum(confs) / len(confs), 3) if confs else None,
        low_confidence=sum(1 for v in confs if v < 0.5),
        free_pct=s.get("free_pct"),
        max_temp_c=s.get("max_temp_c"),
        size_mm=s.get("face_size_mm"),
    )
