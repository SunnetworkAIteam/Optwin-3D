"""The PCB pages: part pages, layers, fits-here, what-if, runs and accuracy, metrics, inspection, extra views, the
Workspace summary, the PCB report and the expert panel."""

from __future__ import annotations

import os

from fastapi import APIRouter, Body, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, Response

from l3d import service
from l3d.api.deps import require_board, save_upload
from l3d.storage import store
from l3d.twin import home, jobs, layers, multiview, personas, report
from l3d.twin import service as twin

router = APIRouter(prefix="/api")

QUESTION_MAX_CHARS = 1000


def _part_or_404(fn, *args):
    try:
        return fn(*args)
    except StopIteration:
        raise HTTPException(404, "no such part") from None


# ------------------------------------------------------------------ the PCB report
@router.get("/boards/{bid}/report", response_class=HTMLResponse)
def pcb_report(bid: str):
    """A printable report of one PCB (picture, overview, functions, BOM with cost, heat, flags, comments)."""
    require_board(bid)
    return HTMLResponse(report.build(bid))


# ------------------------------------------------------------------ the Boards page
@router.get("/home")
def boards_home():
    """The Boards page summary: card extras, this month's numbers, recent activity and what needs attention."""
    return home.overview()


# ------------------------------------------------------------------ part page
@router.get("/boards/{bid}/parts/{pid}/provenance")
def part_provenance(bid: str, pid: int):
    """Where each of a part's numbers comes from: capture, scale, AI run (tokens, cost), heat model, your edits."""
    require_board(bid, ready=True)
    from l3d.twin import trail

    try:
        return trail.provenance(bid, pid)
    except StopIteration:
        raise HTTPException(404, "no such part") from None


@router.get("/boards/{bid}/parts/{pid}/page")
def part_page(bid: str, pid: int):
    """Everything for one part's dashboard."""
    require_board(bid)
    return _part_or_404(twin.part_page, bid, pid)


@router.get("/boards/{bid}/parts/{pid}/fits")
def part_fits(bid: str, pid: int):
    """Where else this part fits, which alternatives fit in its place and the room around it."""
    require_board(bid)
    return _part_or_404(twin.fits, bid, pid)


# ------------------------------------------------------------------ layers
@router.get("/layers")
def list_layers():
    """The overlay layers the twin can show."""
    return [layers.legend(name) for name in layers.LAYERS]


@router.get("/boards/{bid}/layers/{name}.png")
def layer_png(bid: str, name: str):
    """A layer as a transparent PNG."""
    require_board(bid)
    if name not in layers.LAYERS:
        raise HTTPException(404, "no such layer")
    return Response(twin.layer_png(bid, name), media_type="image/png", headers={"Cache-Control": "no-cache"})


@router.get("/boards/{bid}/layers/{name}")
def layer_info(bid: str, name: str):
    """A layer's legend, per-part colours and where it sits in 3D."""
    require_board(bid)
    if name not in layers.LAYERS:
        raise HTTPException(404, "no such layer")
    return twin.layer_info(bid, name)


# ------------------------------------------------------------------ what-if
@router.post("/boards/{bid}/whatif/check")
def whatif_check(bid: str, body: dict = Body(...)):
    """Check a part at a new position (``part``, ``x_mm``, ``y_mm``; optional ``type`` to swap, ``rotate``)."""
    require_board(bid)
    try:
        return twin.whatif_check(
            bid, int(body["part"]), float(body["x_mm"]), float(body["y_mm"]), body.get("type"), bool(body.get("rotate"))
        )
    except StopIteration:
        raise HTTPException(404, "no such part") from None
    except (KeyError, TypeError, ValueError) as e:
        raise HTTPException(400, f"send part, x_mm and y_mm ({e})") from e


# ------------------------------------------------------------------ live scorecard and scenarios
def _moves(body: dict) -> list[dict]:
    moves = body.get("moves")
    if not isinstance(moves, list):
        raise HTTPException(400, "send moves: [{id, x_mm, y_mm}]")
    return moves


@router.post("/boards/{bid}/whatif/score")
def whatif_score(bid: str, body: dict = Body(...)):
    """The live scorecard: the twin now vs with ``moves`` (hottest point, parts over rating, free area, violations)."""
    require_board(bid, ready=True)
    from l3d.twin import assess

    try:
        return assess.scorecard(bid, _moves(body))
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.get("/boards/{bid}/scenarios")
def list_scenarios(bid: str):
    """Saved scenarios, newest first, each scored against the twin as it is now."""
    require_board(bid, ready=True)
    from l3d.twin import scenarios

    return scenarios.list_all(bid)


@router.post("/boards/{bid}/scenarios")
def save_scenario(bid: str, body: dict = Body(...)):
    """Save moves as a named scenario: ``{name, moves, note?}``."""
    require_board(bid, ready=True)
    from l3d.twin import scenarios

    try:
        return scenarios.save(bid, str(body.get("name") or ""), _moves(body), str(body.get("note") or ""))
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.delete("/boards/{bid}/scenarios/{sid}")
def delete_scenario(bid: str, sid: str):
    require_board(bid)
    from l3d.twin import scenarios

    try:
        scenarios.delete(bid, sid)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    return dict(ok=True)


@router.post("/boards/{bid}/scenarios/compare")
def compare_scenarios(bid: str, body: dict = Body(...)):
    """The twin now and up to four scenarios side by side: ``{ids: [...]}``."""
    require_board(bid, ready=True)
    from l3d.twin import scenarios

    try:
        return scenarios.compare(bid, [str(i) for i in body.get("ids") or []])
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.post("/boards/{bid}/scenarios/{sid}/apply")
def apply_scenario(bid: str, sid: str):
    """Make a scenario's moves for real (one new version)."""
    require_board(bid, ready=True)
    from l3d.twin import scenarios

    try:
        return scenarios.apply(bid, sid)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


# ------------------------------------------------------------------ virtual validation
@router.post("/boards/{bid}/validation")
def run_validation(bid: str, body: dict | None = Body(None)):
    """Run every check on the twin: findings, computed causes, fixes tested on the twin and a summary."""
    require_board(bid, ready=True)
    from l3d.twin import validate

    return validate.run(bid, explain=(body or {}).get("explain", True) is not False)


@router.get("/boards/{bid}/validation")
def last_validation(bid: str):
    """The last validation run, or ``null``."""
    require_board(bid)
    from l3d.twin import validate

    return validate.last(bid)


@router.get("/boards/{bid}/validation/report", response_class=HTMLResponse)
def validation_report(bid: str):
    """The last validation as a printable page."""
    require_board(bid)
    from l3d.twin import validate

    try:
        return validate.report_html(bid)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e


@router.get("/boards/{bid}/placement")
def placement(bid: str):
    """How the board's area is used (parts vs free, crowded zones) and the placement rules you set."""
    require_board(bid, ready=True)
    return twin.placement_info(bid)


@router.put("/boards/{bid}/placement")
def save_placement(bid: str, body: dict = Body(...)):
    """Save placement rules: ``min_gap_mm``, ``max_height_mm`` and ``keepouts`` (``x``, ``y``, ``w``, ``l`` in mm)."""
    require_board(bid, ready=True)
    from l3d.twin import placement, trail

    old = placement.rules(bid)
    try:
        out = twin.save_placement_rules(bid, body)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    new = out["rules"]
    trail.record("rules.changed", "Placement rules changed: gap {} → {} mm, height limit {} → {} mm, {} → {} keep-outs".format(
        old["min_gap_mm"], new["min_gap_mm"], old["max_height_mm"], new["max_height_mm"], len(old["keepouts"]),
        len(new["keepouts"])), bid, before=old, after=dict(new))  # fmt: skip
    return out


@router.post("/boards/{bid}/whatif/apply")
def whatif_apply(bid: str, body: dict = Body(...)):
    """Move the part for real (photo boards): the twin, BOM and analysis are rebuilt."""
    require_board(bid)
    try:
        summary = twin.whatif_apply(bid, int(body["part"]), float(body["x_mm"]), float(body["y_mm"]))
    except StopIteration:
        raise HTTPException(404, "no such part") from None
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return dict(ok=True, summary=summary)


# ------------------------------------------------------------------ runs, accuracy, metrics
@router.get("/boards/{bid}/runs")
def board_runs(bid: str):
    """Every run of this board's input (models, dates) with comparable numbers."""
    require_board(bid, ready=False)
    return twin.runs_of(bid)


@router.post("/boards/{bid}/rerun")
def rerun(bid: str, body: dict = Body(default={})):
    """Analyse the same input again, optionally with another detection model (``{"model": "gemini-4-argon"}``)."""
    require_board(bid, ready=False)
    return dict(id=service.rerun(bid, body.get("model") or None), status="queued")


@router.post("/runs/compare")
def compare_runs(body: dict = Body(...)):
    """Part-by-part comparison of two runs or boards (``{"a": id, "b": id}``)."""
    a, b = body.get("a"), body.get("b")
    if not a or not b:
        raise HTTPException(400, "send two PCB ids: a and b")
    require_board(a)
    require_board(b)
    return twin.compare_runs(a, b)


@router.post("/boards/{bid}/truth")
def save_truth(bid: str):
    """Save this board's current (checked) parts as the answer key used to score every run."""
    require_board(bid)
    try:
        truth = twin.save_truth(bid)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return dict(ok=True, parts=len(truth["parts"]))


@router.get("/metrics/overview")
def metrics_overview():
    """Usage, every run's quality / accuracy / cost / time, and averages per model."""
    return twin.metrics_overview()


# ------------------------------------------------------------------ inspection
@router.post("/boards/{bid}/inspections")
def start_inspection(
    bid: str, file: UploadFile | None = File(None), mode: str = Form("quick"), test: bool = Form(False)
):
    """Inspect a new photo of the board against the twin (``mode`` quick = no AI, full = AI too).

    ``test=true`` makes a test photo with planted defects instead of an upload.
    """
    require_board(bid)
    if mode not in ("quick", "full"):
        raise HTTPException(400, "mode is quick or full")
    planted = None
    if test:
        path, planted = twin.demo_defect_photo(bid)
    elif file is not None:
        path = save_upload(file, service.PHOTO_EXT)
    else:
        raise HTTPException(400, "Add a capture, or try the sample with simulated defects.")
    try:
        jid = twin.start_inspection(bid, path, mode, planted)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return dict(id=jid, status="queued")


@router.get("/boards/{bid}/inspections")
def list_inspections(bid: str):
    """Past inspections of this board, newest first."""
    require_board(bid, ready=False)
    return jobs.list_jobs(bid, "inspection")


@router.get("/boards/{bid}/jobs/{jid}")
def job_status(bid: str, jid: str):
    """A background job's status and, when done, its result."""
    job = jobs.get(bid, jid)
    if not job:
        raise HTTPException(404, "no such job")
    return job


@router.get("/boards/{bid}/inspections/{jid}.jpg")
def inspection_image(bid: str, jid: str):
    """The aligned new photo with the findings marked."""
    path = os.path.join(store.board_dir(bid), "inspections", os.path.basename(jid) + ".jpg")
    if not os.path.exists(path):
        raise HTTPException(404)
    return FileResponse(path, headers={"Cache-Control": "no-cache"})


# ------------------------------------------------------------------ extra views (angled photos, video)
@router.get("/boards/{bid}/views")
def list_views(bid: str):
    """Extra photos, videos and frames stored for the board, and the latest height measurement."""
    require_board(bid)
    return multiview.list_views(store.board_dir(bid))


@router.post("/boards/{bid}/views")
def add_view(bid: str, file: UploadFile = File(...)):
    """Add an angled photo or a short video of the board."""
    require_board(bid)
    path = save_upload(file, multiview.PHOTO_EXT | multiview.VIDEO_EXT)
    try:
        return twin.add_view(bid, path, file.filename or os.path.basename(path))
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.get("/boards/{bid}/views/{name}")
def view_file(bid: str, name: str):
    """One stored view (photo, frame or video)."""
    path = os.path.join(multiview.views_dir(store.board_dir(bid)), os.path.basename(name))
    if not os.path.exists(path):
        raise HTTPException(404)
    return FileResponse(path)


@router.post("/boards/{bid}/heights")
def refine_heights(bid: str):
    """Measure real part heights from the extra views and rebuild the twin."""
    require_board(bid)
    try:
        return dict(id=twin.start_height_refine(bid), status="queued")
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


# ------------------------------------------------------------------ expert panel
@router.get("/personas")
def list_personas():
    """The experts on the panel."""
    return [dict(key=k, **v) for k, v in personas.PERSONAS.items()]


@router.post("/boards/{bid}/personas")
def ask_personas(bid: str, body: dict = Body(...)):
    """Ask the expert panel a question about this board (``question``, optional ``personas`` list)."""
    require_board(bid)
    question = str(body.get("question", "")).strip()[:QUESTION_MAX_CHARS]
    if not question:
        raise HTTPException(400, "ask a question")
    return twin.ask_panel(bid, question, body.get("personas"))
