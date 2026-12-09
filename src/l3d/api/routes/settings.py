"""Branding settings (product name, tagline, colours) and the logo."""

from __future__ import annotations

import os
import time

from fastapi import APIRouter, Body, File, UploadFile
from fastapi.responses import FileResponse

from l3d import config
from l3d.api.deps import LOGO_EXT, save_upload
from l3d.storage import store

router = APIRouter(prefix="/api")


@router.get("/settings")
def get_settings():
    """Branding and UI settings."""
    return store.get_settings()


@router.put("/settings")
def put_settings(body: dict = Body(...)):
    """Save branding and UI settings (unknown keys are ignored)."""
    return store.set_settings(body)


@router.post("/settings/logo")
def upload_logo(file: UploadFile = File(...)):
    """Upload a logo (SVG, PNG, JPG or WEBP)."""
    path = save_upload(file, set(LOGO_EXT))
    ext = os.path.splitext(path)[1]
    os.makedirs(store.STORE, exist_ok=True)
    os.replace(path, os.path.join(store.STORE, "logo" + ext))
    return store.set_settings(dict(logo="/api/logo?v=" + str(int(time.time()))))


@router.get("/logo")
def logo():
    """The uploaded logo, or the built-in one."""
    for ext in LOGO_EXT:
        path = os.path.join(store.STORE, "logo" + ext)
        if os.path.exists(path):
            return FileResponse(path)
    return FileResponse(os.path.join(config.STATIC_DIR, "logo.png"))
