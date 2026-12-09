"""Chat assistant, saved chats and board comparison."""

from __future__ import annotations

from fastapi import APIRouter, Body

from l3d import service
from l3d.ai import agent
from l3d.api.deps import require_board
from l3d.api.schemas import ChatIn, CompareIn
from l3d.storage import store

router = APIRouter(prefix="/api")

MESSAGE_MAX_CHARS = 4000
HISTORY_LIMIT = 200


@router.post("/chat")
def chat(m: ChatIn):
    """Send a message to the assistant; the answer can include a viewer update for the 3D view."""
    if m.compare:
        for bid in m.compare:
            require_board(bid)
    return agent.chat(m.message[:MESSAGE_MAX_CHARS], m.session, m.board, part=m.part, layer=m.layer, compare=m.compare)


@router.get("/chat/{session}")
def chat_history(session: str):
    """A saved chat's messages."""
    return store.history(session, HISTORY_LIMIT)


@router.get("/sessions")
def list_sessions():
    """Saved chats, most recent first."""
    return store.list_sessions()


@router.patch("/sessions/{sid}")
def rename_session(sid: str, body: dict = Body(...)):
    """Rename a saved chat."""
    store.rename_session(sid, str(body.get("title", "")) or "Chat")
    return dict(ok=True)


@router.delete("/sessions/{sid}")
def delete_session(sid: str):
    """Delete a saved chat."""
    store.delete_session(sid)
    return dict(ok=True)


@router.post("/compare")
def compare(c: CompareIn):
    """Compare two analysed boards."""
    require_board(c.a)
    require_board(c.b)
    return service.compare(c.a, c.b)
