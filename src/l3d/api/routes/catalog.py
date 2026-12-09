"""Editable reference data: the part library (Library tab) and the alternative SKU catalog."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, HTTPException

from l3d import service

router = APIRouter(prefix="/api")

LIBRARY_NUMBER_FIELDS = ("w", "d", "h", "heat_w", "clearance_mm", "c_per_w", "spread_mm", "pins", "ref_len_mm")
LIBRARY_LIST_FIELDS = ("near", "avoid_near")
LIBRARY_TEXT_FIELDS = ("role", "rep", "why", "mount", "shape")
SKU_NUMBER_FIELDS = ("w", "d", "h", "heat_w", "pins", "c_per_w")


def _clean_library_fields(body: dict[str, Any]) -> dict[str, Any]:
    """Coerce a Library form submission to the stored types; unknown fields are dropped."""
    clean: dict[str, Any] = {}
    for key, value in body.items():
        if key in LIBRARY_NUMBER_FIELDS and value not in (None, ""):
            clean[key] = float(value)
        elif key == "edge":
            clean[key] = bool(value)
        elif key in LIBRARY_LIST_FIELDS:
            items = value if isinstance(value, list) else str(value).split(",")
            clean[key] = [x.strip() for x in items if x.strip()]
        elif key in LIBRARY_TEXT_FIELDS:
            clean[key] = str(value)
    return clean


@router.get("/library")
def library():
    """The part library: every type with its size, heat and placement rules."""
    return service.LIB


@router.put("/library/{name}")
def library_put(name: str, body: dict = Body(...)):
    """Add or update a part type from the Library tab."""
    clean = _clean_library_fields(body)
    for dim in ("w", "d", "h"):
        clean.setdefault(dim, service.LIB.get(name, {}).get(dim, 1.0))
    key = name.strip().lower()
    service.save_type(key, clean)
    return service.LIB.get(key)


@router.delete("/library/{name}")
def library_delete(name: str):
    """Remove a part type from the library."""
    service.delete_type(name)
    return dict(ok=True)


@router.get("/skus")
def skus():
    """The alternative SKU catalog."""
    return service.catalog()


@router.put("/skus")
def sku_put(body: dict = Body(...)):
    """Add or update an alternative SKU."""
    for key in SKU_NUMBER_FIELDS:
        if body.get(key) not in (None, ""):
            body[key] = float(body[key])
    if not body.get("name") or not body.get("type"):
        raise HTTPException(400, "name and type are required")
    return dict(id=service.save_sku(body))


@router.delete("/skus/{sid}")
def sku_delete(sid: str):
    """Remove an alternative SKU."""
    service.delete_sku(sid)
    return dict(ok=True)
