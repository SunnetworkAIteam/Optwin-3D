"""Application layer: everything the app can do, in one place (used by the web API, the chat agent and scripts).

Two input routes, one analysis::

    photo (JPG/PNG/WEBP...)  -> board check -> AI part detection (2 passes + close-up check) -> scale to mm
                             -> 3D board -> analysis
    3D model / 3D scan       -> virtual LiDAR (models) -> six 2D depth views -> parts measured -> analysis

Every board is analysed by a background worker; progress is written to the store so the UI can show it.
"""

from __future__ import annotations

import contextvars
import json
import logging
import os
import shutil
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import numpy as np
from PIL import Image

from l3d import config
from l3d.ai import llm
from l3d.analysis import bom as bom_mod
from l3d.analysis import engines
from l3d.analysis import layout as layout_mod
from l3d.analysis.advisor import Layout
from l3d.analysis.advisor import answer as advisor_answer
from l3d.analysis.advisor import load as load_analysis
from l3d.analysis.layout import heat_map, load_library
from l3d.geometry import editor, modelio
from l3d.geometry.device import analyse_device, px_to_model_mm
from l3d.jsonio import read_json, write_json
from l3d.storage import store

logger = logging.getLogger(__name__)

PHOTO_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}
CATALOG_BUILTIN = config.SKU_CATALOG_FILE
STEPS = 8  # progress steps shown in the UI for one analysis
DEMO_BOARD_NAME = "Sample ATX motherboard (built-in AI)"
CROP_MIN_SIDE_PX = 360  # part close-ups are enlarged to at least this size

_pool = ThreadPoolExecutor(max_workers=config.app_config().workers)

# Part library (types and placement rules). Reloaded when the user edits it, so always read it as ``service.LIB``.
LIB: dict[str, dict[str, Any]] = {}
RULES: dict[str, Any] = {}


def _user_library_file() -> str:
    return os.path.join(store.STORE, "user_library.json")


def reload_library() -> None:
    """(Re)load the built-in part library plus the user's edits from the Library tab."""
    global LIB, RULES
    layout_mod.USER_LIB = _user_library_file()
    LIB, RULES = load_library()


reload_library()


def _board(bid: str) -> dict[str, Any]:
    """The board record; raises ``LookupError`` if there is no such board."""
    board = store.get_board(bid)
    if board is None:
        raise LookupError(f"no such PCB: {bid}")
    return board


def _version(bid: str, reason: str) -> None:
    """Save a version of the twin (the living BOM). Never fails the change that caused it."""
    from l3d.twin import history

    history.safe_snapshot(bid, reason)


def is_photo(path: str) -> bool:
    """True for photo uploads (by extension)."""
    return os.path.splitext(path)[1].lower() in PHOTO_EXT


# ------------------------------------------------------------------ analysis jobs
def _run_photo(bid: str, board: dict, folder: str, prog) -> dict:
    """Photo route: check the board, detect parts, then build the 3D board. Returns the analysis summary."""
    from l3d.photo import recon, vision

    cfg = config.app_config()
    prog(1, "Reading the capture")
    img = Image.open(board["file"])
    img.load()
    demo = board.get("note") == "demo"  # built-in demo: stand-in model, no API cost
    m_check, m_det = (
        ("fake", "fake") if demo else (llm.role_model("check"), board.get("model") or llm.role_model("detect"))
    )
    if demo:  # a re-run of the demo uses another random seed, so the two runs differ like two real models would
        _ensure_demo_stand_in(seed=7 if not board.get("run_of") else sum(map(ord, bid)) % 997)
    store.set_board_model(bid, m_det)
    prog(2, f"Validating the PCB ({m_check})")
    check = vision.check_board(img, m_check)
    if check.get("error"):
        check = {"note": "PCB validation skipped: " + check["error"][:120]}
    elif check.get("is_board") is False:
        raise modelio.NotABoard(check.get("reason") or "the AI could not identify a PCB in this capture")

    def detect_progress(done: int, total: int) -> None:
        """Progress callback for the detection passes."""
        prog(3, f"Detecting components: AI pass {done} of {total} ({m_det})")

    def verify_progress(done: int, total: int) -> None:
        """Progress callback for the close-up check."""
        prog(4, f"Verifying low-confidence components: batch {done} of {total}")

    det = vision.analyze(
        img,
        model=m_det,
        second_model="fake" if demo else None,
        progress=detect_progress,
        verify_progress=verify_progress,
        verify_model="fake" if demo else None,
        do_verify=cfg.verify_enabled,
        passes=cfg.detect_passes,
        workers=cfg.ai_parallel,
    )
    det.pop("image", None)
    if not det["parts"]:
        raise modelio.NotABoard("No components were detected in the capture.")
    prog(6, f"Generating the digital twin from {len(det['parts'])} components")
    return recon.build(img, det, check, folder, LIB, RULES, name=board["name"])


def _run(bid: str) -> None:
    """Analyse one board end to end and record the outcome (ready / rejected / failed) in the store."""
    board = _board(bid)
    folder = store.board_dir(bid)

    def prog(step: int, text: str) -> None:
        """Record analysis progress for the UI."""
        store.set_status(bid, "processing", step, text)

    started = time.time()
    try:
        with llm.tagged(board=bid, feature="extraction"):  # every AI call below is counted against this board
            if is_photo(board["file"]):
                summary = _run_photo(bid, board, folder, prog)
            else:
                summary = analyse_device(board["file"], folder, None, LIB, RULES, progress=prog)
        store.save_parts(bid, bom_mod.rows(analysis(bid)))
        save_llm_log()  # first, so the trail entry for this measurement can list its AI calls and cost
        _version(bid, "Re-run" if board.get("run_of") else "Measured")
        store.set_analysis_seconds(bid, time.time() - started)
        store.set_status(bid, "ready", STEPS, f"{summary['components']} components detected", summary=summary)
    except modelio.NotABoard as e:
        store.set_status(bid, "rejected", 0, f"Not recognized as a PCB: {e}")
    except Exception as e:
        logger.exception("analysis of board %s failed", bid)
        store.set_status(bid, "failed", 0, f"{type(e).__name__}: {e}"[:400])
    finally:
        save_llm_log()


def save_llm_log() -> list[dict]:
    """Move the AI calls logged in memory into the store (shown on the Validation tab); returns them with their ids."""
    saved = []
    for row in llm.drain_log():
        row["id"] = store.log_llm(row)
        saved.append(row)
    return saved


def add_board(
    name: str,
    path: str,
    parent: str | None = None,
    note: str | None = None,
    wait: bool = False,
    model: str | None = None,
    run_of: str | None = None,
) -> str:
    """Register an uploaded board and analyse it (in the background unless ``wait``). Returns the board id.

    ``model`` picks the detection model for a photo (default: ``ML_DETECT_MODEL``); ``run_of`` marks a re-run.
    """
    bid = store.new_board(name, path, parent, note, model=model, run_of=run_of)
    if wait:
        _run(bid)
    else:
        _pool.submit(contextvars.copy_context().run, _run, bid)  # keeps who started it
    return bid


def add_demo_board() -> str:
    """Queue the synthetic demo board, analysed by the built-in stand-in AI (no API key, no cost)."""
    from l3d.twin import accuracy

    path, truth = copy_demo_photo(tempfile.mkdtemp())
    _ensure_demo_stand_in()
    bid = store.new_board(DEMO_BOARD_NAME, path, note="demo", model="fake")
    accuracy.save_truth(bid, truth, source="sample PCB (known layout)")
    _pool.submit(contextvars.copy_context().run, _run, bid)  # keeps who started it
    return bid


def _ensure_demo_stand_in(seed: int = 7) -> None:
    """Install the built-in stand-in AI for the demo board (also after a restart, when a demo run is re-queued)."""
    from l3d.photo import demo

    _img, truth = demo.photo()
    demo.use_stand_in(truth, seed=seed)


def recover_interrupted() -> int:
    """Re-queue analyses that a stop or crash cut short. Returns how many were re-queued."""
    ids = store.interrupted_boards()
    for bid in ids:
        store.set_status(bid, "queued", 0, "re-queued after a restart")
        _pool.submit(contextvars.copy_context().run, _run, bid)  # keeps who started it
    return len(ids)


def rerun(bid: str, model: str | None = None) -> str:
    """Analyse the same input again (optionally with another detection model) as a new run. Returns the new id."""
    board = _board(bid)
    root = board.get("run_of") or bid
    root_board = _board(root)
    is_demo = root_board.get("note") == "demo"
    label = "stand-in re-run" if is_demo else model or llm.role_model("detect")
    if is_demo:
        _ensure_demo_stand_in()
    return add_board(
        f"{root_board['name']} ({label})",
        root_board["file"],
        note="demo" if is_demo else f"re-run with {label}",
        model="fake" if is_demo else model,
        run_of=root,
    )


def rebuild_photo(
    bid: str,
    parts: list[dict] | None = None,
    board_mm: list | None = None,
    scale_override: float | None = None,
    reason: str = "Edited",
) -> dict:
    """Re-make the 3D board and analysis after edits (fast: no AI calls)."""
    from l3d.photo import recon

    board = _board(bid)
    folder = store.board_dir(bid)
    det = read_json(os.path.join(folder, "detections.json"))
    if parts is not None:
        det["parts"] = parts
    det["board_mm"] = board_mm if board_mm is not None else det.get("board_mm")
    det["scale_override"] = scale_override if scale_override is not None else det.get("scale_override")
    img = Image.open(os.path.join(folder, "photo.jpg"))
    summary = recon.build(
        img,
        dict(parts=det["parts"], stats=det.get("stats", {})),
        det.get("check") or {},
        folder,
        LIB,
        RULES,
        scale_override=det["scale_override"],
        board_mm=det["board_mm"],
        name=board["name"],
    )
    store.save_parts(bid, bom_mod.rows(analysis(bid)))
    _version(bid, reason)
    shutil.rmtree(os.path.join(folder, "closeups"), ignore_errors=True)  # part boxes may have moved
    store.set_status(bid, "ready", STEPS, f"{summary['components']} parts (edited)", summary=summary)
    return summary


def analysis(bid: str) -> dict:
    """The board's full analysis (components, free space, heat, summary)."""
    return read_json(os.path.join(store.board_dir(bid), "analysis.json"))


def layout(bid: str) -> Layout:
    """The board's analysis wrapped for the engines (replace, mount, free space...)."""
    a, z = load_analysis(store.board_dir(bid))
    return Layout(a, z, LIB, RULES)


def ready(bid: str) -> bool:
    """True when the board exists and its analysis has finished."""
    board = store.get_board(bid)
    return board is not None and board["status"] == "ready"


def bom(bid: str) -> list[dict]:
    """The board's parts list (BOM rows)."""
    return bom_mod.rows(analysis(bid))


def _component(a: dict, cid: int) -> dict:
    """One component of an analysis by id (raises ``StopIteration`` if there is none)."""
    return next(c for c in a["components"] if c["id"] == cid)


# ------------------------------------------------------------------ 3D boxes for the viewer
def _box_px(a: dict, r0: float, r1: float, c0: float, c1: float, h: float) -> list:
    rows, cols, hs = [r0, r0, r1, r1] * 2, [c0, c1, c1, c0] * 2, [0.0] * 4 + [h] * 4
    return np.round(px_to_model_mm(a["frame"], rows, cols, hs), 2).tolist()


def comp_box(a: dict, c: dict) -> list:
    """The 8 corners of a component's 3D box in model coordinates (mm)."""
    r0, r1, c0, c1 = c["bbox_px"]
    return _box_px(a, r0, r1 + 1, c0, c1 + 1, max(0.2, c["height_mm"]))


def option_box(a: dict, o: dict, h: float) -> list:
    """The 8 corners of a candidate placement (``row``/``col`` centre in px, ``w_mm`` x ``h_mm``)."""
    px = a["face"]["px_mm"]
    hw, hh = o["w_mm"] / 2 / px, o["h_mm"] / 2 / px
    return _box_px(a, o["row"] - hh, o["row"] + hh, o["col"] - hw, o["col"] + hw, h)


def viewer_payload(bid: str) -> dict:
    """Everything the 3D viewer needs for one board: parts with boxes, free spots and the summary."""
    a = analysis(bid)
    rows = {r["id"]: r for r in bom_mod.rows(a) if r["id"] is not None}
    parts = []
    for c in a["components"]:
        r = rows.get(c["id"], {})
        parts.append(
            dict(
                id=c["id"],
                ref=r.get("ref"),
                name=r.get("name"),
                type=c["type"],
                pos=c["pos3d_mm"],
                box=comp_box(a, c),
                size=[c["width_mm"], c["length_mm"], round(abs(c["height_mm"]), 2)],
                temp_c=c.get("temp_est_c"),
                heat_w=c.get("heat_w"),
                shape=c["shape"],
                source=c.get("type_source"),
                kind=c["kind"],
                confidence=c.get("type_confidence"),
                identified=c.get("identified", True),
                img_box=c.get("img_box"),
            )
        )
    spots = []
    for s in a.get("free_spots", []):
        centre = dict(
            row=(s["rect_px"][0] + s["rect_px"][1]) / 2,
            col=(s["rect_px"][2] + s["rect_px"][3]) / 2,
            w_mm=s["w_mm"],
            h_mm=s["h_mm"],
        )
        spots.append(dict(s, box=option_box(a, centre, 0.15)))
    board = _board(bid)
    return dict(
        board=bid,
        name=board["name"],
        axes=board_axes(a),
        source=a["summary"].get("source", "3d"),
        viewer_file=a["summary"].get("viewer_file"),
        up=a.get("up"),
        parts=parts,
        summary=a["summary"],
        free_spots=spots,
        has_photo=os.path.exists(os.path.join(store.board_dir(bid), "photo.jpg")),
        version=board["version"],
        parent=board["parent"],
        note=board["note"],
    )


def board_axes(a: dict) -> dict:
    """How board millimetres map to model coordinates: origin (x=0, y=0 mm), +1 mm in x and in y, the face corners."""
    f = a["face"]
    px, r0, c0 = f["px_mm"], f["bottom"], f["left"]
    P = px_to_model_mm(a["frame"], [r0, r0, r0 - 1 / px], [c0, c0 + 1 / px, c0], 0.0)
    corners = None
    if f.get("width_mm") and f.get("length_mm"):
        w_px, l_px = f["width_mm"] / px, f["length_mm"] / px
        corners = np.round(
            px_to_model_mm(a["frame"], [r0, r0, r0 - l_px, r0 - l_px], [c0, c0 + w_px, c0 + w_px, c0], 0.0), 2
        ).tolist()
    return dict(
        origin=np.round(P[0], 4).tolist(),
        x=np.round(P[1] - P[0], 6).tolist(),
        y=np.round(P[2] - P[0], 6).tolist(),
        size_mm=[f.get("width_mm"), f.get("length_mm")],
        corners=corners,
    )


def with_boxes(bid: str, res: dict, part_h: float = 1.0) -> dict:
    """Add 3D boxes and positions to every placement option in an engine result."""
    a = analysis(bid)
    for o in res.get("options", []) or []:
        o["box"] = option_box(a, o, part_h)
        o["pos"] = px_to_model_mm(a["frame"], [o["row"]], [o["col"]], part_h)[0].round(2).tolist()
    return res


def part_detail(bid: str, cid: int) -> dict:
    """Everything about one part for the detail pop-up (size, height, pins, heat, neighbours, replaceability)."""
    a = analysis(bid)
    c = _component(a, cid)
    t = LIB.get(c["type"], {})
    L = layout(bid)
    neighbours = [dict(id=o["id"], ref=o.get("ref"), type=o["type"], dist_mm=dd) for o, dd in L.neighbours(c, 6)][:8]
    rows = {r["id"]: r for r in bom_mod.rows(a) if r["id"] is not None}
    r = rows.get(cid, {})
    return dict(
        id=cid,
        ref=r.get("ref"),
        name=r.get("name") or c["type"],
        type=c["type"],
        role=t.get("role"),
        source=c.get("type_source"),
        confidence=c.get("type_confidence"),
        seen=c.get("seen"),
        verified=c.get("verified"),
        verify=c.get("verify"),
        marking=c.get("marking"),
        size=[c["width_mm"], c["length_mm"], round(abs(c["height_mm"]), 2)],
        height_note=c.get("height_note"),
        shape=c["shape"],
        area_mm2=c["area_mm2"],
        x_mm=c.get("x_mm"),
        y_mm=c.get("y_mm"),
        edge_gap_mm=c.get("edge_gap_mm"),
        nearest_gap_mm=c.get("nearest_gap_mm"),
        heat_w=c.get("heat_w"),
        heat_range=t.get("heat_range"),
        temp_c=c.get("temp_est_c"),
        pins=t.get("pins"),
        mount=t.get("mount"),
        solder_joints=_solder_joints(t),
        replaceable=t.get("rep"),
        why=t.get("why"),
        neighbours=neighbours,
        box=comp_box(a, c),
        pos=c["pos3d_mm"],
        img_box=c.get("img_box"),
        has_crop=bool(c.get("img_box")) and os.path.exists(os.path.join(store.board_dir(bid), "photo.jpg")),
        alternatives=engines.count_alternatives(L, cid, catalog()),
    )


def _solder_joints(part_type: dict) -> str:
    """Plain-English solder joint count from the library's pins and mount style."""
    pins, mount_style = part_type.get("pins"), (part_type.get("mount") or "").lower()
    if not pins:
        return "none (mechanical)"
    if "socket" in mount_style or "bga" in mount_style:
        return f"{pins} contacts (BGA/socket balls)"
    if "through" in mount_style:
        return f"{pins} through-hole joints"
    return f"{pins} SMD joints"


CONTEXT_MIN_PX = 96  # a close-up shows at least this many photo pixels, so small parts keep their surroundings
CONTEXT_MAX_UPSCALE = 3.0  # enlarging further only adds blur


def crop(bid: str, cid: int, pad: float = 0.15, context: bool = False, enhanced: bool = False) -> Image.Image:
    """A close-up of one part cut from the board photo.

    ``context=False`` (3D texture): just the part plus ``pad`` on each side.
    ``context=True`` (shown to people): the part in its surroundings with a highlight frame. Small parts on
    low-resolution photos get more surroundings instead of being blown up into blur.
    ``enhanced=True`` (with ``context``): cleaned, enlarged and sharpened for viewing (see ``l3d.enhance``).
    """
    a = analysis(bid)
    c = _component(a, cid)
    img = Image.open(os.path.join(store.board_dir(bid), "photo.jpg")).convert("RGB")
    W, H = img.size
    x1, y1, x2, y2 = (c["img_box"][0] * W, c["img_box"][1] * H, c["img_box"][2] * W, c["img_box"][3] * H)
    w, h = x2 - x1, y2 - y1
    if context:
        side_w = max(w * 2.2, CONTEXT_MIN_PX, h * 1.2)
        side_h = max(h * 2.2, CONTEXT_MIN_PX * 0.75, w * 0.6)
        cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
        box = (max(0, cx - side_w / 2), max(0, cy - side_h / 2), min(W, cx + side_w / 2), min(H, cy + side_h / 2))
    else:
        box = (max(0, x1 - pad * w), max(0, y1 - pad * h), min(W, x2 + pad * w), min(H, y2 + pad * h))
    left, top, right, bottom = (int(v) for v in box)
    im = img.crop((left, top, max(right, left + 1), max(bottom, top + 1)))
    if context and enhanced:
        from PIL import ImageDraw

        from l3d.enhance import ENHANCE_MAX_INPUT_PX, enhance

        cache = os.path.join(store.board_dir(bid), "closeups", f"{cid}_enhanced.jpg")
        photo_time = os.path.getmtime(os.path.join(store.board_dir(bid), "photo.jpg"))
        if os.path.exists(cache) and os.path.getmtime(cache) >= photo_time:
            return Image.open(cache)  # made once; the photo and the part's box have not changed since
        if max(im.size) > ENHANCE_MAX_INPUT_PX:  # big parts are already sharp: shrink so the denoise stays fast
            k0 = ENHANCE_MAX_INPUT_PX / max(im.size)
            im = im.resize((round(im.width * k0), round(im.height * k0)), Image.Resampling.LANCZOS)
            x1, y1, x2, y2 = (
                left + (x1 - left) * k0,
                top + (y1 - top) * k0,
                left + (x2 - left) * k0,
                top + (y2 - top) * k0,
            )
        im, s = enhance(im)
        frame = [(x1 - left) * s - 3, (y1 - top) * s - 3, (x2 - left) * s + 3, (y2 - top) * s + 3]
        ImageDraw.Draw(im).rectangle(frame, outline=(201, 151, 63), width=max(2, round(s * 0.75)))
        os.makedirs(os.path.dirname(cache), exist_ok=True)
        im.save(cache, "JPEG", quality=90)
        return im
    k = min(CONTEXT_MAX_UPSCALE, CROP_MIN_SIDE_PX / max(1, max(im.size)))
    if k > 1:
        im = im.resize((max(1, int(im.width * k)), max(1, int(im.height * k))), Image.Resampling.BICUBIC)
    if context:
        from PIL import ImageDraw, ImageFilter

        im = im.filter(ImageFilter.UnsharpMask(radius=1.2, percent=60, threshold=2))
        s = max(k, 1.0)
        frame = [(x1 - left) * s - 3, (y1 - top) * s - 3, (x2 - left) * s + 3, (y2 - top) * s + 3]
        ImageDraw.Draw(im).rectangle(frame, outline=(201, 151, 63), width=max(2, int(s)))
    return im


def photo_resolution(bid: str, cid: int) -> dict:
    """How many photo pixels the part covers, so the app can say when a close-up is limited by the photo."""
    a = analysis(bid)
    c = _component(a, cid)
    path = os.path.join(store.board_dir(bid), "photo.jpg")
    if not c.get("img_box") or not os.path.exists(path):
        return {}
    with Image.open(path) as img:
        W, H = img.size
    px_w = (c["img_box"][2] - c["img_box"][0]) * W
    px_h = (c["img_box"][3] - c["img_box"][1]) * H
    px_per_mm = px_w / c["width_mm"] if c["width_mm"] else None
    return dict(part_px=[round(px_w), round(px_h)], px_per_mm=round(px_per_mm, 1) if px_per_mm else None,
                sharp=min(px_w, px_h) >= 24)  # fmt: skip


# ------------------------------------------------------------------ editing (photo boards)
def edit_parts(bid: str, ops: list[dict], reason: str | None = None) -> dict:
    """Apply edits from the Photo & edit tab, then rebuild the board.

    ``ops`` items::

        {"op": "rename", "id", "name", "type"}      {"op": "delete", "id"}
        {"op": "add", "box": [x1, y1, x2, y2], "name", "type"}
        {"op": "move", "id", "box"}                 {"op": "board_size", "w_mm", "l_mm"}
    """
    from l3d.twin import trail

    before = trail.part_state(bid, [o["id"] for o in ops if "id" in o])  # for the audit trail
    folder = store.board_dir(bid)
    det = read_json(os.path.join(folder, "detections.json"))
    parts = det["parts"]
    by_id = {p["id"]: p for p in parts}
    board_mm = det.get("board_mm")
    next_id = max([p["id"] for p in parts] + [0]) + 1
    for o in ops:
        kind = o.get("op")
        if kind == "rename" and o["id"] in by_id:
            p = by_id[o["id"]]
            if o.get("type"):
                p["type"] = o["type"]
            if o.get("name"):
                p["name"] = o["name"]
            p.update(unknown=False, identified=True, conf=1.0, seen=2, edited=True)
            store.add_correction(bid, o["id"], "type/name", f"{p['type']} | {p['name']}")
        elif kind == "delete" and o["id"] in by_id:
            parts.remove(by_id.pop(o["id"]))
            store.add_correction(bid, o["id"], "delete", "")
        elif kind == "add":
            typ = o.get("type") or "unknown"
            p = dict(
                id=next_id,
                name=o.get("name") or typ,
                type=typ,
                box=tuple(o["box"]),
                unknown=typ == "unknown",
                self=1.0,
                conf=1.0,
                seen=2,
                identified=typ != "unknown",
                mark="",
                edited=True,
            )
            parts.append(p)
            by_id[next_id] = p
            store.add_correction(bid, next_id, "add", f"{typ} {o['box']}")
            next_id += 1
        elif kind == "move" and o["id"] in by_id:
            by_id[o["id"]]["box"] = tuple(o["box"])
            by_id[o["id"]]["edited"] = True
        elif kind == "board_size":
            board_mm = [float(o["w_mm"]), float(o["l_mm"])]
    from l3d.twin import history

    out = rebuild_photo(bid, parts, board_mm=board_mm, reason=reason or history.describe_ops(ops))
    trail.record_part_edits(bid, ops, before)  # after the rebuild, so each entry links to the version it made
    return out


def detections(bid: str) -> dict | None:
    """The photo detections (parts, stats, board check), or ``None`` for boards made from 3D files."""
    path = os.path.join(store.board_dir(bid), "detections.json")
    return read_json(path) if os.path.exists(path) else None


# ------------------------------------------------------------------ single parts
def add_part(path: str, name: str | None = None) -> tuple[str, dict]:
    """Measure an uploaded single-part 3D model and store it. Returns ``(part id, measurements)``."""
    if is_photo(path):
        raise ValueError(
            "A single component requires a 3D model (GLB, STEP, OBJ or STL). For a 2D capture, add the component in Capture & edit instead."
        )
    info = modelio.measure_part(path, LIB)
    if name:
        info["name"] = name
    pid = store.add_catalog_part(path, info)
    return pid, info


def catalog_spec(p: dict) -> dict:
    """An uploaded part as the spec the engines expect (``w``, ``d``, ``h`` in mm, heat, shape, model file)."""
    return dict(
        name=p["name"],
        type=p["type"],
        w=p["w"],
        d=p["d"],
        h=p["h"],
        heat_w=p["heat_w"] or 0.0,
        shape="cyl" if p["shape"] in ("circle", "cyl") else "box",
        model=p["file"],
        id=p["id"],
    )


# ------------------------------------------------------------------ alternative SKUs (built-in catalog + user edits)
def _user_catalog_file() -> str:
    return os.path.join(store.STORE, "user_skus.json")


def _read_user_catalog() -> dict:
    path = _user_catalog_file()
    return read_json(path) if os.path.exists(path) else {}


def catalog() -> list[dict]:
    """All alternative SKUs: the built-in catalog with the user's additions, edits and deletions applied."""
    items = {it["id"]: it for it in engines.load_catalog(CATALOG_BUILTIN)}
    for sid, item in _read_user_catalog().items():
        if item is None:
            items.pop(sid, None)
        else:
            items[sid] = {**items.get(sid, {}), **item, "id": sid, "edited": True}
    return list(items.values())


def save_sku(item: dict) -> str:
    """Add or update a SKU in the user's catalog. Returns its id."""
    user = _read_user_catalog()
    sid = item.get("id") or store.slugify(item["name"])
    user[sid] = {k: v for k, v in item.items() if k != "id"}
    os.makedirs(store.STORE, exist_ok=True)
    write_json(_user_catalog_file(), user, indent=1)
    return sid


def delete_sku(sid: str) -> None:
    """Hide a SKU (built-in or user-added) by recording it as deleted in the user's catalog."""
    user = _read_user_catalog()
    user[sid] = None
    write_json(_user_catalog_file(), user, indent=1)


def alternatives(bid: str, cid: int) -> dict:
    """Catalog parts that could replace part ``cid``, each checked on this board."""
    return engines.alternatives(layout(bid), cid, catalog())


# ------------------------------------------------------------------ part library (built-in + user edits)
def save_type(name: str, fields: dict | None) -> None:
    """Add or update a part type in the user's library (``None`` deletes it) and reload the library."""
    path = _user_library_file()
    user = read_json(path) if os.path.exists(path) else {}
    user[name] = fields
    os.makedirs(os.path.dirname(path), exist_ok=True)
    write_json(path, user, indent=1)
    reload_library()


def delete_type(name: str) -> None:
    """Remove a part type from the user's library."""
    save_type(name, None)


# ------------------------------------------------------------------ engineering operations
def what_if(bid: str, question: str) -> tuple[dict, Layout]:
    """Answer a free-text layout question ('add a 10x10 chip near the CPU') with the advisor."""
    res, L = advisor_answer(store.board_dir(bid), question, LIB, RULES)
    t = LIB.get(res["action"].get("type") or "", {})
    return with_boxes(bid, res, abs(t.get("h", 1.0))), L


def replace(bid: str, target_id: int, new: dict) -> tuple[dict, Layout]:
    """Check replacing part ``target_id`` with ``new`` (fit, space, height, heat, rules)."""
    L = layout(bid)
    return with_boxes(bid, engines.replace(L, target_id, new), new["h"]), L


def mount(bid: str, part: dict, near: str | None = None, side: str | None = None) -> tuple[dict, Layout]:
    """Find where ``part`` can be mounted on the board."""
    L = layout(bid)
    return with_boxes(bid, engines.mount(L, part, near, side), part["h"]), L


def compare(b1: str, b2: str) -> dict:
    """Differences between two boards (parts, size, free space, heat)."""
    n1, n2 = _board(b1)["name"], _board(b2)["name"]
    return engines.compare(analysis(b1), analysis(b2), n1, n2)


def swap(b1: str, comp1: int, b2: str, comp2: int) -> tuple[dict, Layout]:
    """Check putting part ``comp2`` of board ``b2`` in place of part ``comp1`` on board ``b1``."""
    src = _component(analysis(b2), comp2)
    spec = engines.part_spec(src, LIB)
    spec["name"] = f"{src.get('ref') or '#' + str(comp2)} {src.get('name') or src['type']} from {_board(b2)['name']}"
    return replace(b1, comp1, spec)


def riser_check(bid: str, width_mm: float = 6.35) -> tuple[dict, Layout]:
    """Check whether a riser of ``width_mm`` fits around the board edge."""
    L = layout(bid)
    return engines.riser_check(L, width_mm), L


def _source_for_edit(bid: str) -> str:
    """The 3D file a new board version is made from (the generated GLB for photo boards)."""
    board = _board(bid)
    return os.path.join(store.board_dir(bid), "viewer.glb") if is_photo(board["file"]) else board["file"]


def apply_riser(bid: str, width_mm: float = 6.35, height_mm: float = 6.35) -> str:
    """Create a new board version with a riser added. Returns the new board id."""
    board = _board(bid)
    a = analysis(bid)
    src = _source_for_edit(bid)
    ext = ".ply" if modelio.is_scan(src) else ".glb"
    out = os.path.join(store.board_dir(bid), f"edit_riser{ext}")
    editor.add_riser(src, a, out, width_mm, height_mm)
    return add_board(
        f"{board['name']} + riser", out, parent=bid, note=f"riser {width_mm:g} mm wide, {height_mm:g} mm high"
    )


def apply_option(bid: str, option: dict, part: dict) -> str:
    """Create a new board version with ``part`` placed at a checked option. Returns the new board id."""
    board = _board(bid)
    a = analysis(bid)
    src = _source_for_edit(bid)
    ext = ".ply" if modelio.is_scan(src) else ".glb"
    out = os.path.join(store.board_dir(bid), f"edit_add_{len(os.listdir(store.board_dir(bid)))}{ext}")
    editor.add_part(
        src, a, option["x_mm"], option["y_mm"], part, out, w_mm=option["w_mm"], d_mm=option["h_mm"],
        model_path=part.get("model"),
    )  # fmt: skip
    return add_board(
        f"{board['name']} + {part['name']}",
        out,
        parent=bid,
        note=f"added {part['name']} at x {option['x_mm']}, y {option['y_mm']} mm",
    )


def rename(bid: str, comp_id: int, new_type: str | None = None, new_name: str | None = None) -> dict:
    """Apply a user correction ('#7 is the BIOS chip'). Photo boards are rebuilt; 3D boards are updated in place."""
    if detections(bid):
        edit_parts(bid, [dict(op="rename", id=comp_id, type=new_type, name=new_name)])
        return _component(analysis(bid), comp_id)
    folder = store.board_dir(bid)
    a = analysis(bid)
    c = _component(a, comp_id)
    old = dict(type=c["type"], name=c.get("name"))
    if new_type:
        c["type"], c["type_confidence"], c["type_source"] = new_type, 1.0, "you"
        store.add_correction(bid, comp_id, "type", new_type)
    if new_name:
        c["name"], c["type_source"] = new_name, "you"
        store.add_correction(bid, comp_id, "name", new_name)
    z = dict(np.load(os.path.join(folder, "analysis.npz")))
    res = dict(components=a["components"], face=dict(px_mm=a["face"]["px_mm"], labels=z["labels"], region=z["region"]))
    heat = heat_map(res, LIB, RULES)
    z["heat"] = heat["T"].astype(np.float32)
    a["heat"]["max_c"] = a["summary"]["max_temp_c"] = heat["max_c"]
    np.savez_compressed(os.path.join(folder, "analysis.npz"), **z)
    write_json(os.path.join(folder, "analysis.json"), a, indent=1, default=float)
    store.save_parts(bid, bom_mod.rows(a))
    _version(bid, f"Renamed #{comp_id}")
    from l3d.twin import trail

    trail.record("part.rename", f"Renamed #{comp_id} to {new_name or new_type}", bid, comp_id, old,
                 dict(type=c["type"], name=c.get("name")))  # fmt: skip
    return c


def look(bid: str, question: str, cid: int | None = None) -> str:
    """Ask the vision model about the photo (or one part's close-up) for what measurements cannot answer."""
    folder = store.board_dir(bid)
    if os.path.exists(os.path.join(folder, "photo.jpg")):
        img = crop(bid, cid) if cid else Image.open(os.path.join(folder, "photo.jpg"))
    else:
        img = Image.open(os.path.join(folder, "components.png"))
    model = llm.role_model("detect")
    prompt = (
        "You are a hardware engineer looking at a circuit board photo. Answer briefly and only from what you "
        "can see; say clearly if it cannot be seen. Question: " + question
    )
    with llm.tagged(board=bid, feature="photo question"):
        text = llm.vision(model, img, prompt, max_tokens=800, cache=True, json_out=False)
    save_llm_log()
    return text


# ------------------------------------------------------------------ AI usage and cost
def _per(total: float | None, count: float | None) -> float | None:
    return round(total / count, 5) if total is not None and count else None


def _usage_row(row: dict) -> dict:
    """Usage totals plus the derived rates the UI shows (cache hit rate, failure rate)."""
    n = row.get("n") or 0
    return dict(
        calls=n,
        cached=row.get("cached") or 0,
        errors=row.get("errors") or 0,
        retries=row.get("retries") or 0,
        tokens_in=row.get("tin") or 0,
        tokens_out=row.get("tout") or 0,
        cost_usd=round(row["cost"], 5) if row.get("cost") is not None else None,
        avg_call_sec=round(row["sec"], 2) if row.get("sec") is not None else None,
        ai_sec=round(row.get("total_sec") or 0, 1),
        cache_hit_rate=round((row.get("cached") or 0) / n, 3) if n else None,
        error_rate=round((row.get("errors") or 0) / n, 3) if n else None,
    )


def _named_parts(summary: dict | None) -> int | None:
    """Parts found and named with confidence (photo boards), or all measured parts (3D boards)."""
    if not summary:
        return None
    vision_stats = summary.get("vision") or {}
    return vision_stats.get("identified") if vision_stats else summary.get("components")


def board_metrics(bid: str) -> dict:
    """AI usage, cost and timing for one board (Validation tab)."""
    board = _board(bid)
    usage = _usage_row(store.usage_totals(board=bid))
    named = _named_parts(board["summary"])
    return dict(
        board=bid,
        analysis_sec=board.get("seconds"),
        named_parts=named,
        cost_per_named_part_usd=_per(usage["cost_usd"], named),
        **usage,
    )


def metrics() -> dict:
    """AI usage across the app: totals, per model and job, per board and per chat."""
    boards = []
    for r in store.usage_by_board():
        summary = json.loads(r["summary"]) if r.get("summary") else None
        usage = _usage_row(r)
        named = _named_parts(summary)
        boards.append(
            dict(
                board=r["board"],
                name=store.display_name(r["name"]) if r["name"] else "(deleted PCB)",
                analysis_sec=r["analysis_sec"],
                named_parts=named,
                cost_per_named_part_usd=_per(usage["cost_usd"], named),
                **usage,
            )
        )
    chats = []
    for r in store.usage_by_session():
        usage = _usage_row(r)
        chats.append(
            dict(
                session=r["session"],
                title=r["title"] or "(deleted chat)",
                answers=r["answers"],
                cost_per_answer_usd=_per(usage["cost_usd"], r["answers"]),
                **usage,
            )
        )
    totals = _usage_row(store.usage_totals())
    priced_boards = [b for b in boards if b["cost_usd"] is not None]
    return dict(
        totals=totals,
        avg_cost_per_board_usd=_per(sum(b["cost_usd"] for b in priced_boards), len(priced_boards)),
        by_model=[dict(model=r["model"], kind=r["kind"], **_usage_row(r)) for r in store.llm_usage()],
        boards=boards,
        chats=chats,
    )


def copy_demo_photo(dst_dir: str) -> tuple[str, list]:
    """Render the synthetic demo board photo into ``dst_dir``. Returns ``(path, ground-truth parts)``."""
    from l3d.photo import demo

    img, truth = demo.photo()
    os.makedirs(dst_dir, exist_ok=True)
    path = os.path.join(dst_dir, "demo_atx_board.jpg")
    img.save(path, quality=92)
    return path, truth
