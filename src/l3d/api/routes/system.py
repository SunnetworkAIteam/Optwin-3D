"""The web page, health check, app status and AI usage."""

from __future__ import annotations

import os
import time

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse

from l3d import config, service
from l3d.ai import llm
from l3d.api import auth
from l3d.geometry import modelio
from l3d.storage import store

router = APIRouter()


@router.get("/")
def home():
    """The single-page web app."""
    return FileResponse(os.path.join(config.STATIC_DIR, "index.html"), headers={"Cache-Control": "no-cache"})


@router.get("/healthz")
def health():
    """Liveness check for hosting (no login needed)."""
    return dict(ok=True, time=time.time())


@router.get("/readyz")
def ready():
    """Readiness check: the database answers and passes its integrity check, and the store is writable."""
    checks = {}
    try:
        checks["database"] = store.integrity_ok()
    except Exception as e:  # report, don't crash: this endpoint exists to say what is wrong
        checks["database"] = False
        checks["database_error"] = str(e)[:200]
    checks["store_writable"] = os.access(store.STORE, os.W_OK)
    ok = checks["database"] is True and checks["store_writable"]
    return JSONResponse(dict(ok=ok, checks=checks), status_code=200 if ok else 503)


@router.get("/api/status")
def status(request: Request):
    """Which AI models are ready, the accepted file formats, branding settings and whether login is on."""
    formats = dict(photo=sorted(service.PHOTO_EXT), model=sorted(modelio.MODEL_EXT), scan=sorted(modelio.SCAN_EXT))
    return dict(
        models=llm.status(),
        formats=formats,
        settings=store.get_settings(),
        user=dict(username=auth.current_user(request).username, role=auth.current_user(request).role),
        detect_models=llm.detect_choices(),
        version=request.app.version,
    )


@router.get("/api/usage")
def usage():
    """AI calls, tokens and cost per model and job."""
    return store.llm_usage()


@router.get("/api/metrics")
def metrics():
    """AI usage across the app: totals (cost, tokens, cache hit rate, failures, retries), per model, board and chat."""
    return service.metrics()
