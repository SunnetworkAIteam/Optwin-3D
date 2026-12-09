"""Request bodies for the JSON endpoints."""

from __future__ import annotations

from pydantic import BaseModel


class ChatIn(BaseModel):
    """One chat message, its saved-chat id and the board on screen."""

    message: str
    session: str = "default"
    board: str | None = None
    part: int | None = None  # the part selected on the twin ("this part" in the question)
    layer: str | None = None  # the overlay layer on screen (heat, noise, ...)
    compare: list[str] | None = None  # the two run ids open on the Compare page


class CompareIn(BaseModel):
    """Two board ids to compare."""

    a: str
    b: str
