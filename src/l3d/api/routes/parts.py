"""Single parts: uploaded 3D models of one component, used for 'where can I mount this?'."""

from __future__ import annotations

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse

from l3d import service
from l3d.api.deps import save_upload
from l3d.geometry import modelio
from l3d.storage import store

router = APIRouter(prefix="/api")


@router.post("/parts")
def upload_part(file: UploadFile = File(...), name: str = Form(None)):
    """Upload a single part's 3D model; it is measured and added to the parts catalog."""
    path = save_upload(file, modelio.MODEL_EXT)
    try:
        pid, info = service.add_part(path, name)
    except Exception as e:
        raise HTTPException(400, f"Could not read the part: {e}") from e
    return dict(id=pid, **info)


@router.get("/parts")
def list_parts():
    """Every uploaded single part."""
    return store.list_catalog()


@router.delete("/parts/{pid}")
def delete_part(pid: str):
    """Remove an uploaded part."""
    store.delete_catalog_part(pid)
    return dict(ok=True)


@router.get("/parts/{pid}/model")
def part_model(pid: str):
    """An uploaded part's 3D model file."""
    part = store.get_catalog_part(pid)
    if not part:
        raise HTTPException(404)
    return FileResponse(part["file"])
