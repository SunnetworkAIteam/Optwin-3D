"""Who is acting on the current request, for the audit trail and AI usage.

The app has no sign-in, so this is attribution, not authentication: the browser sends the name the person typed in
Settings (``X-User-Name``); without one the actor is ``local``. Work started by the app itself (background analysis,
scheduled backups) is ``system``. The request id ties trail entries to the request log.
"""

from __future__ import annotations

import contextvars
import re

_user: contextvars.ContextVar[str] = contextvars.ContextVar("actor_user", default="system")
_request: contextvars.ContextVar[str | None] = contextvars.ContextVar("actor_request", default=None)
NAME_MAX = 40


def clean(name: str | None) -> str:
    """A safe display name: printable, trimmed, at most ``NAME_MAX`` characters; ``local`` when empty."""
    name = re.sub(r"[^\w .@'-]", "", (name or "").strip())[:NAME_MAX].strip()
    return name or "unnamed user"


def set_current(user: str | None, request_id: str | None = None) -> None:
    """Set the actor for the rest of this request (called by the request middleware)."""
    _user.set(clean(user))
    _request.set(request_id)


def user() -> str:
    """The person (or ``system``) behind the current work."""
    return _user.get()


def request_id() -> str | None:
    """The id of the current API request, if any."""
    return _request.get()
