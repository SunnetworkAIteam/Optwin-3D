"""The BOM page: full parts list with characteristics, cell edits, exports and part-list import."""

from __future__ import annotations

from fastapi import APIRouter, Body, File, HTTPException, UploadFile
from fastapi.responses import Response

from l3d.api.deps import require_board
from l3d.twin import bom_page, history, trail
from l3d.twin import service as twin

router = APIRouter(prefix="/api/boards/{bid}/bom-page")

EXPORT_FORMATS = ("csv", "grouped", "xlsx", "cpl", "json")
IMPORT_MAX_BYTES = 5_000_000


@router.get("")
def get_bom(bid: str):
    """Every part with dimensions, physics, part number and flags, plus zone totals."""
    require_board(bid)
    return twin.bom(bid)


@router.patch("/{comp_id}")
def edit_cell(bid: str, comp_id: int, body: dict = Body(...)):
    """Edit one cell: ``{"field": "notes", "value": "check height"}`` (an empty value clears it)."""
    require_board(bid)
    field = str(body.get("field"))
    old = next((r.get(field) for r in twin.bom(bid)["rows"] if r.get("id") == comp_id), None)
    try:
        bom_page.save_edit(bid, comp_id, field, body.get("value"))
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e)) from e
    history.safe_snapshot(bid, f"BOM edited: {field} of #{comp_id}")
    new = next((r.get(field) for r in twin.bom(bid)["rows"] if r.get("id") == comp_id), None)
    trail.record("bom.edit", f"{field} of #{comp_id}: {old if old not in (None, '') else 'empty'} → "
                 f"{new if new not in (None, '') else 'empty'}", bid, comp_id, {field: old}, {field: new})  # fmt: skip
    return dict(ok=True)


@router.get("/export/{fmt}")
def export(bid: str, fmt: str):
    """Download the BOM: csv, grouped (one line per identical part), xlsx (Excel), cpl (pick-and-place) or json."""
    require_board(bid)
    if fmt not in EXPORT_FORMATS:
        raise HTTPException(400, f"format must be one of: {', '.join(EXPORT_FORMATS)}")
    content, media, filename = twin.bom_export(bid, fmt)
    return Response(content, media_type=media, headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.post("/import")
def import_sheet(bid: str, file: UploadFile = File(...)):
    """Merge a part list CSV (Ref plus any of MPN, Manufacturer, Notes, Qty)."""
    require_board(bid)
    raw = file.file.read(IMPORT_MAX_BYTES + 1)
    if len(raw) > IMPORT_MAX_BYTES:
        raise HTTPException(413, "the file is larger than 5 MB")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    try:
        result = bom_page.import_csv(bid, text, twin.bom(bid)["rows"])
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    history.safe_snapshot(bid, "Part list imported")
    trail.record("bom.import", f"Part list imported: {file.filename}", bid, detail=dict(file=file.filename))
    return result


# ------------------------------------------------------------------ the living BOM: versions, what changed, variants
@router.get("/versions")
def list_versions(bid: str):
    """Every version of this PCB's twin with its headline numbers (the timeline), oldest first."""
    require_board(bid)
    if not history.versions(bid):  # a PCB measured before versions existed starts its history now
        history.safe_snapshot(bid, "First saved version")
    return history.versions(bid)


@router.get("/versions/{n}/diff")
def version_diff(bid: str, n: int, base: int | None = None):
    """What changed in version ``n`` against ``base`` (default: the version before it)."""
    require_board(bid)
    try:
        return history.diff(bid, n, base)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e


@router.patch("/versions/{n}")
def name_version(bid: str, n: int, body: dict = Body(...)):
    """Name a version, for example ``{"name": "Variant B"}``; an empty name clears it."""
    require_board(bid)
    try:
        history.name_version(bid, n, body.get("name"))
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    trail.record("version.named", f"Version {n} named {body.get('name') or '(cleared)'}", bid, version=n,
                 after=dict(name=body.get("name")))  # fmt: skip
    return dict(ok=True)
