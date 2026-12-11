"""FastAPI application factory: routes, sign-in, request tracing, error handling, audit log and start-up recovery."""

from __future__ import annotations

import contextlib
import logging
import time
import uuid
from collections.abc import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from l3d import actor, config, service
from l3d.api import auth
from l3d.api.routes import admin, boards, bom, catalog, chat, comments, parts, settings, system, twin
from l3d.ops import backup
from l3d.storage import store

API_TITLE = "Optwin API"
API_VERSION = "2.0"
logger = logging.getLogger("l3d.api")


@contextlib.asynccontextmanager
async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Start-up: finish analyses a stop or crash interrupted, then start scheduled backups."""
    requeued = service.recover_interrupted()
    if requeued:
        logger.warning("re-queued %d interrupted analyses", requeued)
    backup.start_schedule()
    yield
    backup.stop_schedule()


def _install_observability(app: FastAPI) -> None:
    """Every request gets an id (returned as ``X-Request-ID``); changes are written to the audit log;
    unexpected errors become a clean JSON answer that quotes the id instead of a stack trace."""

    @app.middleware("http")
    async def trace(request: Request, call_next):
        rid = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:12]
        request.state.request_id = rid
        actor.set_current(request.headers.get("X-User-Name"), rid)  # who to credit in the audit trail
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            logger.exception("request %s %s failed (id %s)", request.method, request.url.path, rid)
            response = JSONResponse(
                {"detail": "Something went wrong on the server. Please try again.", "request_id": rid},
                status_code=500,
            )
        ms = (time.perf_counter() - started) * 1000
        response.headers["X-Request-ID"] = rid
        if request.url.path.startswith("/api") and request.method not in ("GET", "HEAD", "OPTIONS"):
            user = auth.User(actor.user(), getattr(getattr(request.state, "user", None), "role", "admin"))
            with contextlib.suppress(Exception):  # the audit log must never break a request
                store.log_audit(
                    dict(
                        t=time.time(), username=user.username, role=user.role, method=request.method,
                        path=request.url.path, status=response.status_code, ms=round(ms, 1),
                        ip=request.client.host if request.client else None, request_id=rid,
                    )
                )  # fmt: skip
        return response


def _install_no_stale_ui(app: FastAPI) -> None:
    """Make browsers re-check the page and its scripts on every load (a quick 304 when unchanged), so after an
    update nobody keeps running old JavaScript against the new server."""

    @app.middleware("http")
    async def no_stale_ui(request: Request, call_next):
        response = await call_next(request)
        path = request.url.path
        if path == "/" or (path.startswith("/static/") and not path.startswith("/static/vendor/")):
            response.headers["Cache-Control"] = "no-cache"
        return response


def create_app() -> FastAPI:
    """Build the web app: static UI, sign-in, request tracing and every API route."""
    app = FastAPI(title=API_TITLE, version=API_VERSION, lifespan=_lifespan)
    app.mount("/static", StaticFiles(directory=config.STATIC_DIR), name="static")
    auth.install(app)
    _install_no_stale_ui(app)
    _install_observability(app)  # added last = runs first, so it also times and audits the sign-in check
    for module in (system, boards, bom, comments, twin, parts, chat, catalog, settings, admin):
        app.include_router(module.router)
    return app
