"""Accuracy against a hand-checked answer key ("ground truth").

For a photo board, the parts after you have checked and corrected them in Photo & edit are saved as its truth. Every
run of that board (any model, any date) is then scored: precision (found parts that are real), recall (real parts
that were found), F1 and naming accuracy. The demo board ships with its truth, so accuracy shows from the start.
"""

from __future__ import annotations

import os
import time
from typing import Any

from l3d.jsonio import read_json, write_json
from l3d.storage import store

IOU_MIN = 0.5
TRUTH_FILE = "truth.json"


def _root(bid: str) -> str:
    board = store.get_board(bid) or {}
    return board.get("run_of") or bid


def truth_path(bid: str) -> str:
    """Where the truth for a board (and all its re-runs) is kept."""
    return os.path.join(store.board_dir(_root(bid)), TRUTH_FILE)


def get_truth(bid: str) -> dict[str, Any] | None:
    """The saved truth for this board's input, or ``None``."""
    path = truth_path(bid)
    return read_json(path) if os.path.exists(path) else None


def save_truth(bid: str, parts: list[dict[str, Any]], source: str) -> dict[str, Any]:
    """Save ``parts`` (each with a 0–1 photo ``box`` and a ``type``) as the truth for this board's input."""
    truth = dict(
        source=source,
        saved=time.time(),
        parts=[dict(box=list(p["box"]), type=p["type"], name=p.get("name")) for p in parts if p.get("box")],
    )
    os.makedirs(os.path.dirname(truth_path(bid)), exist_ok=True)
    write_json(truth_path(bid), truth, indent=1)
    return truth


def _iou(a: list[float], b: list[float]) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def score(found: list[dict[str, Any]], truth: list[dict[str, Any]]) -> dict[str, Any]:
    """Precision, recall, F1 and naming accuracy of ``found`` against ``truth`` (boxes overlapping ≥ 50 %)."""
    pairs = sorted(
        ((_iou(p["box"], t["box"]), i, j) for i, p in enumerate(found) for j, t in enumerate(truth)), reverse=True
    )
    used_f, used_t, matched, named = set(), set(), 0, 0
    for s, i, j in pairs:
        if s < IOU_MIN:
            break
        if i in used_f or j in used_t:
            continue
        used_f.add(i)
        used_t.add(j)
        matched += 1
        named += found[i]["type"] == truth[j]["type"]
    precision = matched / len(found) if found else 0.0
    recall = matched / len(truth) if truth else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return dict(
        truth=len(truth),
        found=len(found),
        matched=matched,
        precision=round(precision, 3),
        recall=round(recall, 3),
        f1=round(f1, 3),
        naming=round(named / matched, 3) if matched else None,
    )


def evaluate(bid: str, analysis: dict[str, Any]) -> dict[str, Any] | None:
    """Score a board's run against its truth, or ``None`` when no truth has been saved."""
    truth = get_truth(bid)
    if not truth:
        return None
    found = [dict(box=c["img_box"], type=c["type"]) for c in analysis["components"] if c.get("img_box")]
    return dict(score(found, truth["parts"]), truth_source=truth["source"], truth_saved=truth["saved"])
