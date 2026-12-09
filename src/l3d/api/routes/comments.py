"""Comments pinned to parts: add, reply, edit, resolve and delete, for team reviews of a board.

Comments are stored in the app database (so backups include them) and every change goes through the audit log
like any other request. People are shown by role only ("Admin" or "User"); only the author or an admin may edit
or delete a comment.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, HTTPException, Request

from l3d.api import auth
from l3d.api.deps import require_board
from l3d.storage import store

router = APIRouter(prefix="/api/boards/{bid}/comments")


def _role_label(role: str) -> str:
    return "Admin" if role == "admin" else "User"


def _public(c: dict[str, Any], me: auth.User) -> dict[str, Any]:
    """A comment as the app shows it: role instead of name, and whether the viewer may change it."""
    return dict(
        id=c["id"], part=c["part"], parent=c["parent"], text=c["text"], by=_role_label(c["role"]),
        created=c["created"], updated=c["updated"], resolved=bool(c["resolved"]),
        mine=c["username"] == me.username, can_edit=c["username"] == me.username or me.role == "admin",
    )  # fmt: skip


def _text(body: dict[str, Any]) -> str:
    text = str(body.get("text") or "").strip()
    if not text:
        raise HTTPException(400, "the comment is empty")
    return text


def _owned(bid: str, cid: int, me: auth.User) -> dict[str, Any]:
    c = store.get_comment(cid)
    if not c or c["board"] != bid:
        raise HTTPException(404, "no such comment")
    if c["username"] != me.username and me.role != "admin":
        raise HTTPException(403, "only the author or an admin can change this comment")
    return c


@router.get("")
def list_comments(bid: str, request: Request):
    """Every comment on the board, each with its replies, newest thread first."""
    require_board(bid)
    me = auth.current_user(request)
    rows = [_public(c, me) for c in store.list_comments(bid)]
    threads = [dict(c, replies=[]) for c in rows if c["parent"] is None]
    by_id = {t["id"]: t for t in threads}
    for c in rows:
        if c["parent"] is not None and c["parent"] in by_id:
            by_id[c["parent"]]["replies"].append(c)
    threads.sort(key=lambda t: -t["created"])
    return dict(threads=threads, open=sum(1 for t in threads if not t["resolved"]))


@router.post("")
def add_comment(bid: str, request: Request, body: dict = Body(...)):
    """Add a comment on a part: ``{"part": 12, "text": "..."}``, or a reply: ``{"parent": 3, "text": "..."}``."""
    require_board(bid)
    me = auth.current_user(request)
    parent = body.get("parent")
    part = body.get("part")
    if parent is not None:
        p = store.get_comment(int(parent))
        if not p or p["board"] != bid:
            raise HTTPException(404, "no such comment to reply to")
        part = p["part"]
    cid = store.add_comment(bid, None if part is None else int(part), _text(body), me.username, me.role,
                            None if parent is None else int(parent))  # fmt: skip
    return _public(store.get_comment(cid) or {}, me)


@router.patch("/{cid}")
def change_comment(bid: str, cid: int, request: Request, body: dict = Body(...)):
    """Edit the text (``{"text": ...}``) or resolve / reopen (``{"resolved": true}``)."""
    require_board(bid)
    me = auth.current_user(request)
    if "resolved" in body:  # anyone who can edit the board may resolve a thread
        c = store.get_comment(cid)
        if not c or c["board"] != bid:
            raise HTTPException(404, "no such comment")
    else:
        _owned(bid, cid, me)
    store.update_comment(cid, text=_text(body) if "text" in body else None,
                         resolved=bool(body["resolved"]) if "resolved" in body else None)  # fmt: skip
    return _public(store.get_comment(cid) or {}, me)


@router.delete("/{cid}")
def delete_comment(bid: str, cid: int, request: Request):
    """Delete a comment (and its replies)."""
    require_board(bid)
    _owned(bid, cid, auth.current_user(request))
    store.delete_comment(cid)
    return dict(ok=True)
