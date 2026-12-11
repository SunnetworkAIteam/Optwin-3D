"""Twin application services: what the twin pages and the API ask for, built from the board analysis
(``l3d.service``), the store and the twin modules. Routes stay thin; all the logic is here.
"""

from __future__ import annotations

import json
import os
import shutil
import statistics
from typing import Any

import numpy as np
from PIL import Image

from l3d import config, service
from l3d.ai import llm
from l3d.analysis.advisor import load as load_analysis
from l3d.storage import store
from l3d.twin import (
    accuracy,
    bom_page,
    characteristics,
    inspection,
    jobs,
    layers,
    multiview,
    parts_db,
    personas,
    runs,
    simulate,
)


# ------------------------------------------------------------------ part page
def part_page(bid: str, cid: int) -> dict[str, Any]:
    """Everything for one part's dashboard: the part pop-up data plus physics, identity, BOM edits and history."""
    detail = service.part_detail(bid, cid)
    a = service.analysis(bid)
    c = service._component(a, cid)
    lib_type = service.LIB.get(c["type"], {})
    identity = parts_db.identify(c.get("marking"), c["type"])
    edits = store.bom_edits(bid).get(cid, {})
    detail.update(
        physics=characteristics.for_component(c, lib_type),
        identity=identity,
        bom=dict(
            mpn=edits.get("mpn") or identity.get("mpn"),
            manufacturer=edits.get("manufacturer") or identity.get("manufacturer"),
            notes=edits.get("notes", ""),
        ),
        comments=store.open_comment_counts(bid).get(cid, 0),
        history=store.corrections_for(bid, cid)[:20],
        photo=service.photo_resolution(bid, cid),
        board_name=(store.get_board(bid) or {}).get("name", bid),
        part_count=len(a["components"]),
        ids=[x["id"] for x in a["components"]],
    )
    return detail


# ------------------------------------------------------------------ BOM page
def _bom_rows(bid: str) -> list[dict[str, Any]]:
    """BOM rows with each part's open comments: the count, and the text for the exports' review notes."""
    rows = bom_page.rows(service.analysis(bid), bid, service.LIB)
    notes: dict[int, list[str]] = {}
    for c in store.list_comments(bid):
        if c["parent"] is None and not c["resolved"] and c["part"] is not None:
            notes.setdefault(c["part"], []).append(c["text"])
    for r in rows:
        mine = notes.get(r["id"], []) if r["id"] is not None else []
        r["comments"] = len(mine)
        r["review_notes"] = " | ".join(mine)
    return rows


def bom(bid: str) -> dict[str, Any]:
    """The BOM page: full rows, identical parts grouped, and totals."""
    rows = _bom_rows(bid)
    return dict(
        rows=rows,
        grouped=bom_page.grouped(rows),
        summary=bom_page.summary(rows),
        editable=bom_page.EDITABLE,
        board_map=board_map(bid),
    )


def board_map(bid: str) -> dict[str, Any]:
    """What the BOM page needs to show where each part sits: the PCB's size, its photo (when it has one) and each
    part's box on that photo (fractions of the image) or its position in mm (bottom-left origin)."""
    a = service.analysis(bid)
    folder = store.board_dir(bid)
    photo = os.path.exists(os.path.join(folder, "photo.jpg"))
    parts = {
        c["id"]: dict(
            box=c.get("img_box") if photo else None,
            x=c.get("x_mm"),
            y=c.get("y_mm"),
            w=c.get("width_mm"),
            l=c.get("length_mm"),
        )
        for c in a["components"]
    }
    return dict(
        size=a["summary"]["face_size_mm"],
        picture=f"/api/boards/{bid}/image/photo.jpg" if photo else None,
        parts=parts,
    )


def bom_export(bid: str, fmt: str) -> tuple[bytes | str, str, str]:
    """A BOM export: ``(content, media type, file name)`` for csv, xlsx, cpl (pick and place) or json (twin)."""
    board = store.get_board(bid) or {}
    rows = _bom_rows(bid)
    totals = bom_page.summary(rows)
    stem = store.slugify(board.get("name", bid))
    if fmt == "csv":
        return bom_page.as_csv(rows), "text/csv", f"{stem}_bom.csv"
    if fmt == "xlsx":
        media = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        return bom_page.as_xlsx(rows, totals, board.get("name", bid)), media, f"{stem}_bom.xlsx"
    if fmt == "grouped":
        return bom_page.as_grouped_csv(rows), "text/csv", f"{stem}_bom_grouped.csv"
    if fmt == "cpl":
        return bom_page.as_pick_and_place(rows), "text/csv", f"{stem}_pick_and_place.csv"
    if fmt == "json":
        payload = service.viewer_payload(bid)
        return bom_page.as_twin_json(payload, rows, totals), "application/json", f"{stem}_twin.json"
    raise ValueError(f"unknown export format: {fmt}")


# ------------------------------------------------------------------ runs, accuracy and metrics
def _model_label(board: dict[str, Any]) -> str | None:
    """How a run's model is shown: the model name, "demo stand-in" or "3D measurement" for 3D files."""
    if (board["summary"] or {}).get("source") != "photo":
        return "3D measurement"
    model = board.get("model")
    return "demo stand-in" if model == "fake" else model


def _run_row(board: dict[str, Any]) -> dict[str, Any]:
    a = service.analysis(board["id"])
    usage = service._usage_row(store.usage_totals(board=board["id"]))
    return dict(
        id=board["id"],
        name=board["name"],
        model=_model_label(board),
        created=board["created"],
        analysis_sec=board.get("seconds"),
        run_of=board.get("run_of"),
        quality=runs.run_quality(a),
        accuracy=accuracy.evaluate(board["id"], a),
        cost_usd=usage["cost_usd"],
        calls=usage["calls"],
        tokens_in=usage["tokens_in"],
        tokens_out=usage["tokens_out"],
    )


def runs_of(bid: str) -> list[dict[str, Any]]:
    """Every finished run of this board's input, with comparable quality, accuracy, cost and time."""
    return [_run_row(b) for b in store.runs_of(bid) if b["status"] == "ready"]


def compare_runs(a: str, b: str) -> dict[str, Any]:
    """Part-by-part diff of two runs or boards, with both runs' numbers side by side."""
    analysis_a, analysis_b = service.analysis(a), service.analysis(b)
    board_a, board_b = store.get_board(a) or {}, store.get_board(b) or {}
    same_input = (board_a.get("run_of") or a) == (board_b.get("run_of") or b)
    return dict(
        a=_run_row(board_a),
        b=_run_row(board_b),
        same_input=same_input,
        diff=runs.diff(analysis_a, analysis_b, same_input),
        bom_diff=bom_page.bom_diff(_bom_rows(a), _bom_rows(b)),
        summary=service.compare(a, b),
    )


def save_truth(bid: str) -> dict[str, Any]:
    """Save the board's current (checked and corrected) parts as the answer key for every run of its input."""
    det = service.detections(bid)
    if not det:
        raise ValueError("Ground truth requires a PCB imported from a 2D capture.")
    return accuracy.save_truth(bid, det["parts"], source="verified in Capture & edit")


def metrics_overview() -> dict[str, Any]:
    """The metrics page: app usage plus every run's quality, accuracy, cost and time, and averages per model."""
    usage = service.metrics()
    rows = [_run_row(b) for b in store.list_boards() if b["status"] == "ready"]
    by_model: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        by_model.setdefault(r["model"] or "unknown", []).append(r)

    def avg(values: list[float | None]) -> float | None:
        vals = [v for v in values if v is not None]
        return round(statistics.mean(vals), 4) if vals else None

    models = [
        dict(
            model=m,
            runs=len(rs),
            avg_parts=avg([r["quality"]["parts"] for r in rs]),
            avg_confidence=avg([r["quality"]["avg_confidence"] for r in rs]),
            avg_coverage=avg([r["quality"]["coverage"] for r in rs]),
            avg_f1=avg([(r["accuracy"] or {}).get("f1") for r in rs]),
            avg_cost_usd=avg([r["cost_usd"] for r in rs]),
            avg_sec=avg([r["analysis_sec"] for r in rs]),
        )
        for m, rs in sorted(by_model.items())
    ]
    return dict(usage=usage, runs=sorted(rows, key=lambda r: r["created"]), models=models)


# ------------------------------------------------------------------ layers, fits, what-if
def _arrays(bid: str) -> tuple[dict[str, Any], dict[str, np.ndarray]]:
    return load_analysis(store.board_dir(bid))


def layer_png(bid: str, name: str) -> bytes:
    """A layer as a transparent PNG over the board face."""
    a, z = _arrays(bid)
    return layers.render(name, a, z)


def layer_info(bid: str, name: str) -> dict[str, Any]:
    """A layer's legend, per-part colours and the 3D corners of the board face it covers."""
    a, z = _arrays(bid)
    height, width = z["labels"].shape
    info = layers.describe(name, a)
    surface = a["summary"].get("source") == "photo"
    lift = 1.65 if surface else 0.2  # just above the board surface (photo boards are 1.6 mm thick)
    corners = service._box_px(a, 0, height, 0, width, lift)[4:]
    info.update(corners=corners, image=f"/api/boards/{bid}/layers/{name}.png")
    return info


def fits(bid: str, cid: int) -> dict[str, Any]:
    """Where else the part fits and which alternatives fit in its place, with 3D boxes for the twin."""
    L = service.layout(bid)
    res = simulate.fits_here(L, cid, service.catalog())
    a = service.analysis(bid)
    c = service._component(a, cid)
    h = max(0.3, abs(c["height_mm"]))
    for s in res["spots"]:
        s["box"] = service.option_box(a, s, h)
    return res


def whatif_check(bid: str, cid: int, x_mm: float, y_mm: float, new_type: str | None, rotate: bool) -> dict[str, Any]:
    """Check moving (or swapping) a part at a new position; includes the 3D box of the result."""
    L = service.layout(bid)
    res = simulate.check_move(L, cid, x_mm, y_mm, new_type, rotate, bid=bid)
    a = service.analysis(bid)
    h = max(0.3, abs(service._component(a, cid)["height_mm"]))
    res["box"] = service.option_box(a, dict(row=res["row"], col=res["col"], w_mm=res["w_mm"], h_mm=res["h_mm"]), h)
    return res


def whatif_apply(bid: str, cid: int, x_mm: float, y_mm: float) -> dict[str, Any]:
    """Move a part on a photo board for real (the 3D twin, BOM and analysis are rebuilt)."""
    return edit_ops(bid, [move_op(bid, cid, x_mm, y_mm)], reason=f"Moved #{cid} (what-if)")


def edit_ops(bid: str, ops: list[dict[str, Any]], reason: str) -> dict[str, Any]:
    """Apply Photo & edit operations as one change (one new version)."""
    return service.edit_parts(bid, ops, reason=reason)


def move_op(bid: str, cid: int, x_mm: float, y_mm: float) -> dict[str, Any]:
    """The Photo & edit operation that moves part ``cid`` so its center is at ``x_mm, y_mm``."""
    det = service.detections(bid)
    if not det:
        raise ValueError(
            "Applying a placement is available for PCBs imported from a 2D capture; for 3D models it is simulation only."
        )
    a = service.analysis(bid)
    c = service._component(a, cid)
    box = c.get("img_box")
    if not box:
        raise ValueError("This component has no position in the capture.")
    bw, bh = box[2] - box[0], box[3] - box[1]
    dx = (x_mm - c["x_mm"]) * bw / max(c["width_mm"], 1e-6)
    dy = -(y_mm - c["y_mm"]) * bh / max(c["length_mm"], 1e-6)  # photo y grows downwards
    new_box = [box[0] + dx, box[1] + dy, box[2] + dx, box[3] + dy]
    return dict(op="move", id=cid, box=new_box)


def placement_info(bid: str) -> dict[str, Any]:
    """Board use, crowded zones and the placement rules, with 3D boxes for the keep-outs and crowded zones."""
    from l3d.twin import placement

    L = service.layout(bid)
    a = service.analysis(bid)
    use = placement.usage(L)
    rs = placement.rules(bid)
    for k in rs["keepouts"]:
        r, c = simulate._to_px(L, k["x"] + k["w"] / 2, k["y"] + k["l"] / 2)
        k["box"] = service.option_box(a, dict(row=r, col=c, w_mm=k["w"], h_mm=k["l"]), 0.4)
    return dict(usage=use, rules=rs)


def save_placement_rules(bid: str, body: dict[str, Any]) -> dict[str, Any]:
    """Save the PCB's placement rules and return the updated placement info."""
    from l3d.twin import placement

    placement.save_rules(bid, body)
    return placement_info(bid)


# ------------------------------------------------------------------ inspection
def _inspection_photo_path(bid: str, jid: str) -> str:
    return os.path.join(store.board_dir(bid), "inspections", f"{jid}.jpg")


def start_inspection(bid: str, photo_path: str, mode: str = "quick", planted: list | None = None) -> str:
    """Inspect a new photo of the board against its twin in the background. Returns the job id."""
    folder = store.board_dir(bid)
    if not os.path.exists(os.path.join(folder, "photo.jpg")):
        raise ValueError("Inspection requires a twin generated from a 2D capture.")
    os.makedirs(os.path.join(folder, "inspections"), exist_ok=True)
    board = store.get_board(bid) or {}
    jid = jobs.new_id("inspection")

    def work(progress) -> dict[str, Any]:
        progress("Aligning the new capture to the twin")
        twin_photo = Image.open(os.path.join(folder, "photo.jpg"))
        new = Image.open(photo_path)
        new.load()
        a = service.analysis(bid)
        detections = None
        if mode == "full":
            from l3d.photo import vision

            model = "fake" if board.get("note") == "demo" else (board.get("model") or llm.role_model("detect"))
            progress(f"Detecting components in the new capture ({model})")
            if model == "fake":
                service._ensure_demo_stand_in()
            det = vision.analyze(new, model=model, do_verify=False, passes=1, workers=config.app_config().ai_parallel)
            detections = [
                dict(box=list(p["box"]), type=p["type"], name=p.get("name"), conf=p.get("conf", 1))
                for p in det["parts"]
            ]
        progress("comparing every part")
        size = a["summary"]["face_size_mm"]
        result = inspection.inspect(twin_photo, new, a["components"], detections, (size[0], size[1]))
        warped = result.pop("warped")
        with open(_inspection_photo_path(bid, jid), "wb") as fh:
            fh.write(inspection.annotate(warped, result["findings"]))
        result.update(mode=mode, planted=planted, image=f"/api/boards/{bid}/inspections/{jid}.jpg")
        return result

    return jobs.submit(service._pool, bid, "inspection", work, jid=jid, mode=mode)


def demo_defect_photo(bid: str) -> tuple[str, list[dict]]:
    """A copy of the board's photo with planted defects, saved for an inspection test run."""
    folder = store.board_dir(bid)
    a = service.analysis(bid)
    img, planted = inspection.defect_photo(Image.open(os.path.join(folder, "photo.jpg")), a["components"])
    os.makedirs(os.path.join(folder, "inspections"), exist_ok=True)
    path = os.path.join(folder, "inspections", "test_defects.jpg")
    img.save(path, quality=92)
    return path, planted


# ------------------------------------------------------------------ extra views and heights
def add_view(bid: str, upload_path: str, filename: str) -> dict[str, Any]:
    """Store an extra angled photo or a video of the board (video frames are extracted for measuring)."""
    folder = multiview.views_dir(store.board_dir(bid))
    ext = os.path.splitext(filename)[1].lower()
    if ext not in multiview.PHOTO_EXT | multiview.VIDEO_EXT:
        raise ValueError("Add a capture (JPG, PNG, WEBP) or a video (MP4, MOV, WEBM).")
    stem = store.slugify(os.path.splitext(os.path.basename(filename))[0])
    dst = os.path.join(folder, f"{stem}{ext}")
    k = 1
    while os.path.exists(dst):
        k += 1
        dst = os.path.join(folder, f"{stem}_{k}{ext}")
    shutil.copyfile(upload_path, dst)
    frames = multiview.extract_frames(dst, folder) if ext in multiview.VIDEO_EXT else []
    return dict(saved=os.path.basename(dst), frames=frames, views=multiview.list_views(store.board_dir(bid)))


def start_height_refine(bid: str) -> str:
    """Measure real part heights from the extra views and rebuild the twin with them. Returns the job id."""
    board = store.get_board(bid) or {}
    det = service.detections(bid)
    if not det:
        raise ValueError(
            "Height measurement applies to PCBs imported from a 2D capture; 3D models already include exact heights."
        )
    folder = store.board_dir(bid)
    views = multiview.list_views(folder)
    images = [os.path.join(multiview.views_dir(folder), n) for n in views["photos"] + views["frames"]]
    if not images:
        raise ValueError("Add at least one angled capture or a video first.")

    def work(progress) -> dict[str, Any]:
        a = service.analysis(bid)
        parts = multiview.tall_parts(a["components"], service.LIB)
        model = "fake" if board.get("note") == "demo" else (board.get("model") or llm.role_model("detect"))
        if model == "fake":
            service._ensure_demo_stand_in()
        progress(f"measuring {len(parts)} tall parts in {len(images)} views ({model})")
        heights = multiview.measure_heights(images, parts, model)
        doc = multiview.save_result(folder, heights, model, len(images))
        progress("rebuilding the twin with the measured heights")
        current = service.detections(bid) or {"parts": []}
        for p in current["parts"]:
            if p["id"] in heights:
                p["h_mm"] = heights[p["id"]]["height_mm"]
                p["height_source"] = "measured from extra views"
        service.rebuild_photo(bid, current["parts"])
        return dict(updated=len(heights), measured=doc)

    return jobs.submit(service._pool, bid, "heights", work)


# ------------------------------------------------------------------ expert panel
def ask_panel(bid: str, question: str, which: list[str] | None = None) -> dict[str, Any]:
    """Ask the expert personas about this board."""
    a = service.analysis(bid)
    rows = bom_page.rows(a, bid, service.LIB)
    f = personas.facts(rows, bom_page.summary(rows), a["summary"])
    board = store.get_board(bid) or {}
    model = None if board.get("note") == "demo" else llm.role_model("chat")
    from l3d.ai import guard
    from l3d.twin import trail

    verdict = guard.check_input(question)
    if not verdict.allowed:
        trail.record("guardrail.blocked", f"Blocked in the expert panel: {verdict.kind.replace('_', ' ')} ({verdict.by})",
                     bid, after=dict(message=question[:500]), source=verdict.by, detail=dict(verdict=verdict.as_dict()))  # fmt: skip
        return dict(
            question=question,
            answers=[],
            by="Optwin safety rules",
            combined=guard.blocked_message(verdict.kind),
            blocked=True,
            guard=verdict.as_dict(),
        )
    with llm.tagged(board=bid, feature="expert panel"):
        result = personas.panel(question, f, which, model)
    calls = service.save_llm_log()
    flags = []
    for ans in (result.get("answers") or []) if calls else []:  # only AI-written answers need checking
        found = guard.check_output(ans.get("answer") or "", bid, json.dumps(f, default=str), question)
        if found:
            ans["answer"] = (ans.get("answer") or "") + guard.flag_note(found)
            flags += found
    result["guard"] = dict(checked=True, input_ms=verdict.ms, rails=verdict.rails, flags=flags)
    if calls:
        cost = sum(c.get("cost_usd") or 0 for c in calls)
        toks = sum((c.get("tokens_in") or 0) + (c.get("tokens_out") or 0) for c in calls)
        trail.record("ai.answer", f"Expert panel answered: {toks:,} tokens, ${cost:.4f}", bid, source="expert panel",
                     detail=dict(question=question[:500], calls=[c["id"] for c in calls], tokens=toks, cost_usd=round(cost, 5)))  # fmt: skip
    if flags:
        trail.record("guardrail.flagged", f"{len(flags)} unverified item(s) marked in the expert panel", bid,
                     after=dict(flags=flags), source="grounding")  # fmt: skip
    return result
