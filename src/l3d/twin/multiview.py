"""More views of a board: angled photos and short videos, used to measure real part heights.

A top photo shows width and length well but not height, so heights start as typical values for each part type.
Angled photos (or frames taken from a video) let the vision model estimate each tall part's real height against
the board's own known parts; the median of all views replaces the typical value and the twin is rebuilt.

Videos are also kept for a 3D reconstruction service (Gaussian splatting). When ``SPLAT_SERVICE_URL`` is set the
video can be sent there; without it the video waits, and the heights from its frames are still used.
"""

from __future__ import annotations

import os
import statistics
import time
from typing import Any

from PIL import Image

from l3d.ai import llm
from l3d.jsonio import read_json, write_json

PHOTO_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".webm", ".avi"}
FRAMES_PER_VIDEO = 6
MIN_HEIGHT_MM = 1.5  # parts lower than this are not worth measuring from the side
MAX_PARTS_PER_VIEW = 40

HEIGHT_PROMPT = """This photo shows a circuit board from an angle. Estimate the HEIGHT above the board surface, in
millimetres, of each listed part that you can see. Use parts of known height in the photo as your ruler
(for example a DIMM slot is about 11 mm tall, a 24-pin power connector about 13 mm, a PCIe x16 slot about 11 mm).
Parts (id, type, typical height): {parts}
Answer ONLY a JSON list, one entry per part you can see: [{{"id": 3, "height_mm": 12.5, "conf": 0.7}}].
Skip parts you cannot see. Do not guess."""


def views_dir(board_dir: str) -> str:
    """Folder holding a board's extra photos, videos and the height results."""
    path = os.path.join(board_dir, "views_extra")
    os.makedirs(path, exist_ok=True)
    return path


def list_views(board_dir: str) -> dict[str, Any]:
    """The extra views stored for a board and the latest height measurement."""
    folder = views_dir(board_dir)
    files = sorted(n for n in os.listdir(folder) if not n.startswith(".") and not n.endswith(".json"))
    result_path = os.path.join(folder, "heights.json")
    return dict(
        photos=[n for n in files if os.path.splitext(n)[1].lower() in PHOTO_EXT and not n.startswith("frame_")],
        videos=[n for n in files if os.path.splitext(n)[1].lower() in VIDEO_EXT],
        frames=[n for n in files if n.startswith("frame_")],
        heights=read_json(result_path) if os.path.exists(result_path) else None,
        splat_service=bool(os.environ.get("SPLAT_SERVICE_URL")),
    )


def extract_frames(video_path: str, out_dir: str, count: int = FRAMES_PER_VIDEO) -> list[str]:
    """Evenly spaced frames from a video, saved as JPEG. Returns their file names."""
    import cv2

    cap = cv2.VideoCapture(video_path)
    try:
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) or 0
        if total <= 0:
            return []
        stem = os.path.splitext(os.path.basename(video_path))[0]
        names = []
        for k in range(count):
            cap.set(cv2.CAP_PROP_POS_FRAMES, int((k + 0.5) * total / count))
            ok, frame = cap.read()
            if not ok:
                continue
            name = f"frame_{stem}_{k + 1}.jpg"
            Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)).save(os.path.join(out_dir, name), quality=90)
            names.append(name)
        return names
    finally:
        cap.release()


def tall_parts(components: list[dict[str, Any]], lib: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """The parts worth measuring from the side: protruding, and typically taller than ``MIN_HEIGHT_MM``."""
    out = []
    for c in components:
        typical = abs(lib.get(c["type"], {}).get("h", c["height_mm"]) or 0)
        if c["kind"] == "protrusion" and typical >= MIN_HEIGHT_MM:
            out.append(dict(id=c["id"], type=c["type"], typical_mm=round(typical, 1)))
    out.sort(key=lambda p: -p["typical_mm"])
    return out[:MAX_PARTS_PER_VIEW]


def measure_heights(image_paths: list[str], parts: list[dict[str, Any]], model: str) -> dict[int, dict[str, Any]]:
    """Ask the vision model for part heights in every view; the median per part wins. Returns ``{id: result}``."""
    listing = "; ".join(f"#{p['id']} {p['type']} (~{p['typical_mm']} mm)" for p in parts)
    prompt = HEIGHT_PROMPT.format(parts=listing)
    known = {p["id"] for p in parts}
    samples: dict[int, list[float]] = {}
    for path in image_paths:
        img = Image.open(path)
        img.load()
        answer = llm.parse_json(llm.vision(model, img, prompt, dict(height_parts=parts), max_tokens=3000), list) or []
        for a in answer:
            try:
                pid, h = int(a["id"]), float(a["height_mm"])
            except (KeyError, TypeError, ValueError):
                continue
            if pid in known and 0.2 <= h <= 120:
                samples.setdefault(pid, []).append(h)
    return {
        pid: dict(height_mm=round(statistics.median(v), 1), views=len(v), spread_mm=round(max(v) - min(v), 1))
        for pid, v in samples.items()
    }


def save_result(board_dir: str, heights: dict[int, dict[str, Any]], model: str, views: int) -> dict[str, Any]:
    """Keep the measured heights next to the views."""
    doc = dict(measured=time.time(), model=model, views=views, parts={str(k): v for k, v in heights.items()})
    write_json(os.path.join(views_dir(board_dir), "heights.json"), doc, indent=1)
    return doc
