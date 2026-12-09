"""Who is making a request.

There is no sign-in: the app runs open, and every request is made by the local admin. Comments and the audit log still
record each change (what, when, on which PCB, with a request id); they cannot tell people apart. Put the app behind
your own network or proxy access control when it is hosted.
"""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import APIRouter, FastAPI, Request

ROLES = ("viewer", "engineer", "admin")


@dataclass(frozen=True)
class User:
    """The person making a request."""

    username: str
    role: str

    def can(self, role: str) -> bool:
        """True when this user has at least ``role``."""
        return ROLES.index(self.role) >= ROLES.index(role)


OPEN_USER = User("local", "admin")


def current_user(request: Request) -> User:
    """The user making the request: always the local admin."""
    return getattr(request.state, "user", OPEN_USER)


def install(app: FastAPI) -> None:
    """Add ``/api/me`` and mark every request as made by the local admin."""
    router = APIRouter()

    @router.get("/api/me")
    def me(request: Request):
        """Who is making requests."""
        user = current_user(request)
        return dict(username=user.username, role=user.role)

    app.include_router(router)

    @app.middleware("http")
    async def open_user(request: Request, call_next):
        request.state.user = OPEN_USER
        return await call_next(request)
