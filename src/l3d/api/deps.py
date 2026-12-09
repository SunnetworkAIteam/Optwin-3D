"""Helpers shared by the route modules: upload handling, board lookup, image responses."""

from __future__ import annotations

import io
import os
import tempfile
from typing import Any

from fastapi import HTTPException, UploadFile
from fastapi.responses import Response
from PIL import Image

from l3d import config, service
from l3d.geometry import modelio
from l3d.storage import store

BOARD_UPLOAD_EXT = modelio.MODEL_EXT | modelio.SCAN_EXT | service.PHOTO_EXT
LOGO_EXT = (".svg", ".png", ".jpg", ".jpeg", ".webp")
_CHUNK = 1 << 20  # read uploads 1 MB at a time


def save_upload(upload: UploadFile, allowed: set[str] | frozenset[str] = BOARD_UPLOAD_EXT) -> str:
    """Stream an upload to a temporary file, checking its extension and size. Returns the file path."""
    ext = os.path.splitext(upload.filename or "")[1].lower()
    if ext not in allowed:
        raise HTTPException(400, f"'{ext or 'no extension'}' is not supported. Use: {', '.join(sorted(allowed))}")
    max_mb = config.app_config().max_upload_mb
    fd, path = tempfile.mkstemp(suffix=ext)
    size = 0
    with os.fdopen(fd, "wb") as out:
        while chunk := upload.file.read(_CHUNK):
            size += len(chunk)
            if size > max_mb * 1e6:
                raise HTTPException(413, f"File is larger than {max_mb:g} MB")
            out.write(chunk)
    return path


def require_board(bid: str, ready: bool = True) -> dict[str, Any]:
    """The board record, or 404 if it does not exist / 409 if it is not analysed yet (when ``ready``)."""
    board = store.get_board(bid)
    if not board:
        raise HTTPException(404, "no such PCB")
    if ready and board["status"] != "ready":
        raise HTTPException(409, f"this PCB is {board['status']}: {board['message']}")
    return board


def jpeg_response(img: Image.Image, quality: int = 90) -> Response:
    """An image as a JPEG HTTP response."""
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=quality)
    return Response(buf.getvalue(), media_type="image/jpeg")
