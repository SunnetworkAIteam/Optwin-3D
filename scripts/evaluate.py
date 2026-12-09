"""Validation on hand-labelled photos: how many parts does the AI find, and are they named right?

Label a photo once in the app (upload it, fix every box in "Photo & edit", save), then export its labels:
    python scripts/evaluate.py export <board_id>            -> labels/<board_id>.json  (the truth)
Run the detection again (any model) and score it against the truth:
    python scripts/evaluate.py score data/input/hp_prodesk_1.jpg labels/<board_id>.json [--model claude-opus-5-5]
Prints precision (detections that are real), recall (real parts found) and naming accuracy. Run it for 15-20 boards and
two or three models to choose the best model on YOUR boards.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from PIL import Image  # noqa: E402  (after the src path above)

from l3d import service  # noqa: E402
from l3d.jsonio import read_json, write_json  # noqa: E402
from l3d.photo import demo, vision  # noqa: E402

LABELS_DIR = os.path.join(ROOT, "labels")


def export_labels(board_id: str) -> None:
    """Save a corrected board's parts as ground truth."""
    det = service.detections(board_id)
    truth = [dict(type=p["type"], box=p["box"], name=p["name"]) for p in det["parts"]]
    os.makedirs(LABELS_DIR, exist_ok=True)
    out = os.path.join(LABELS_DIR, board_id + ".json")
    write_json(out, truth, indent=1)
    print(f"{len(truth)} labelled parts -> {out}")


def score_photo(photo: str, labels: str, model: str | None, passes: int) -> None:
    """Detect parts on ``photo`` and print precision, recall and naming accuracy against ``labels``."""
    truth = read_json(labels)
    det = vision.analyze(Image.open(photo), model=model, passes=passes)
    result = dict(
        model=det["stats"]["model"], **demo.score(det["parts"], truth), coverage_estimate=det["stats"]["coverage"]
    )
    print(json.dumps(result, indent=1))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="cmd", required=True)
    export = commands.add_parser("export", help="save a corrected board's parts as ground truth")
    export.add_argument("board")
    score = commands.add_parser("score", help="detect parts on a photo and score them against labels")
    score.add_argument("photo")
    score.add_argument("labels")
    score.add_argument("--model")
    score.add_argument("--passes", type=int, default=2)
    args = parser.parse_args()
    if args.cmd == "export":
        export_labels(args.board)
    else:
        score_photo(args.photo, args.labels, args.model, args.passes)


if __name__ == "__main__":
    main()
