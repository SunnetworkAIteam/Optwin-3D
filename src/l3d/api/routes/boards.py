"""Boards: upload, list, view, BOM, parts, photo detections and edits."""

from __future__ import annotations

import os

from fastapi import APIRouter, Body, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse

from l3d import service
from l3d.analysis import bom as bom_mod
from l3d.api.deps import jpeg_response, require_board, save_upload
from l3d.storage import store

router = APIRouter(prefix="/api")

BOARD_NAME_MAX = 80


@router.post("/boards")
def upload_board(file: UploadFile = File(...), name: str = Form(None), model: str = Form(None)):
    """Upload a board photo, 3D model or scan; it is analysed in the background (``model`` picks the AI for photos)."""
    path = save_upload(file)
    bid = service.add_board(name or os.path.splitext(file.filename or "board")[0], path, model=model or None)
    return dict(id=bid, status="queued")


@router.post("/demo")
def demo_board():
    """A synthetic ATX board photo analysed with the built-in stand-in model (no API key or cost)."""
    return dict(id=service.add_demo_board(), status="queued")


@router.get("/boards")
def list_boards():
    """Every board with its status, progress and headline numbers."""
    out = []
    open_comments = store.open_comment_counts()
    for b in store.list_boards():
        summary = b["summary"] or {}
        out.append(
            dict(
                id=b["id"],
                name=b["name"],
                status=b["status"],
                step=b["step"],
                steps=service.STEPS,
                message=b["message"],
                version=b["version"],
                parent=b["parent"],
                note=b["note"],
                created=b["created"],
                letter=store.board_letter(b["id"]) if b["status"] == "ready" else None,
                source=summary.get("source") or ("photo" if service.is_photo(b["file"]) else "3d"),
                parts=summary.get("components"),
                free_pct=summary.get("free_pct"),
                max_temp_c=summary.get("max_temp_c"),
                size=summary.get("face_size_mm"),
                analysis_sec=b.get("seconds"),
                model=b.get("model"),
                run_of=b.get("run_of"),
                comments=open_comments.get(b["id"], 0),
            )
        )
    return out


@router.get("/boards/{bid}")
def get_board(bid: str):
    """Everything the 3D viewer needs for one analysed board."""
    require_board(bid)
    return service.viewer_payload(bid)


@router.patch("/boards/{bid}")
def rename_board(bid: str, body: dict = Body(...)):
    """Rename a board."""
    require_board(bid, ready=False)
    store.rename_board(bid, str(body.get("name", ""))[:BOARD_NAME_MAX] or "board")
    return dict(ok=True)


@router.delete("/boards/{bid}")
def delete_board(bid: str):
    """Delete a board and its files (the audit trail keeps a record that it existed)."""
    from l3d.twin import trail

    b = store.get_board(bid) or {}
    store.delete_board(bid)
    trail.record("board.deleted", f"Deleted {b.get('name') or bid}", bid, version=None, before=dict(name=b.get("name")))
    return dict(ok=True)


@router.get("/boards/{bid}/bom")
def board_bom(bid: str):
    """The board's BOM, as rows and grouped by type."""
    require_board(bid)
    rows = service.bom(bid)
    return dict(rows=rows, grouped=bom_mod.grouped(rows))


@router.get("/boards/{bid}/bom.csv", response_class=PlainTextResponse)
def board_bom_csv(bid: str):
    """The board's BOM as a CSV download."""
    require_board(bid)
    return PlainTextResponse(
        bom_mod.as_csv(service.bom(bid)), headers={"Content-Disposition": f"attachment; filename={bid}_bom.csv"}
    )


@router.get("/boards/{bid}/model")
def board_model(bid: str):
    """The board's 3D file for the viewer (GLB or PLY)."""
    require_board(bid)
    viewer_file = service.analysis(bid)["summary"].get("viewer_file")
    if not viewer_file:
        raise HTTPException(404, "no viewer file")
    return FileResponse(os.path.join(store.board_dir(bid), viewer_file), headers={"Cache-Control": "no-cache"})


@router.get("/boards/{bid}/image/{name}")
def board_image(bid: str, name: str):
    """An image produced by the analysis (only file names inside the board folder are served)."""
    folder = store.board_dir(bid)
    safe_name = os.path.basename(name)
    for path in (os.path.join(folder, safe_name), os.path.join(folder, "views", safe_name)):
        if os.path.exists(path):
            return FileResponse(path, headers={"Cache-Control": "no-cache"})
    raise HTTPException(404)


@router.get("/boards/{bid}/parts/{pid}")
def part_detail(bid: str, pid: int):
    """Everything about one part, for the part pop-up."""
    require_board(bid)
    try:
        return service.part_detail(bid, pid)
    except StopIteration:
        raise HTTPException(404, "no such part") from None


@router.get("/boards/{bid}/parts/{pid}/crop.jpg")
def part_crop(bid: str, pid: int, context: bool = False, enhanced: bool = False):
    """A close-up of one part cut from the board photo; ``context`` adds its surroundings, ``enhanced`` sharpens."""
    require_board(bid)
    try:
        return jpeg_response(service.crop(bid, pid, context=context, enhanced=enhanced))
    except (StopIteration, FileNotFoundError, TypeError):
        raise HTTPException(404) from None


@router.get("/boards/{bid}/parts/{pid}/alternatives")
def part_alternatives(bid: str, pid: int):
    """Catalog alternatives for one part, each checked on this board."""
    require_board(bid)
    try:
        return service.alternatives(bid, pid)
    except StopIteration:
        raise HTTPException(404, "no such part") from None


@router.get("/boards/{bid}/metrics")
def board_metrics(bid: str):
    """AI calls, tokens, cost, analysis time and cost per named part for one board."""
    require_board(bid, ready=False)
    return service.board_metrics(bid)


@router.get("/boards/{bid}/detections")
def board_detections(bid: str):
    """The AI detections on the photo, for the Photo & edit tab."""
    require_board(bid)
    det = service.detections(bid)
    if not det:
        raise HTTPException(404, "This PCB was not imported from a 2D capture.")
    a = service.analysis(bid)
    components = {c["id"]: c for c in a["components"]}
    for p in det["parts"]:
        c = components.get(p["id"])
        if c:
            p["ref"] = c.get("ref")
    return dict(
        parts=det["parts"],
        stats=det.get("stats"),
        check=det.get("check"),
        board_mm=det.get("board_mm"),
        scale=a["summary"].get("scale"),
        types=sorted(service.LIB),
    )


@router.post("/boards/{bid}/edit")
def board_edit(bid: str, body: dict = Body(...)):
    """Apply Photo & edit changes (rename, add, move, delete, board size) and rebuild the board."""
    require_board(bid)
    if not service.detections(bid):
        raise HTTPException(
            400, "Only PCBs imported from a 2D capture can be edited this way; use Rename for PCBs from 3D models."
        )
    summary = service.edit_parts(bid, body.get("ops", []))
    return dict(ok=True, summary=summary)


@router.post("/boards/{bid}/rename_part")
def board_rename_part(bid: str, body: dict = Body(...)):
    """Correct one part's type and/or name."""
    require_board(bid)
    c = service.rename(bid, int(body["id"]), body.get("type"), body.get("name"))
    return dict(ok=True, part=dict(id=c["id"], type=c["type"], name=c.get("name")))
