"""Persistent store: boards (and every version of them), uploaded single parts, chats, corrections, AI usage, settings.

Layout on disk::

    <store>/app.db                 SQLite database (tables in SCHEMA below)
    <store>/boards/<board id>/     the uploaded file and every analysis output for that board
    <store>/parts/<part id>/       uploaded single-part 3D models

Only this module talks to the database, so moving to Postgres later means changing this file alone.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from l3d import config

ROOT = config.PROJECT_ROOT
STORE = config.store_dir()

# Serialises writes: SQLite allows one writer at a time and the app writes from several worker threads.
_write_lock = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS boards (id TEXT PRIMARY KEY, name TEXT, file TEXT, status TEXT, step INTEGER, message TEXT,
    created REAL, parent TEXT, version INTEGER, note TEXT, summary TEXT);
CREATE TABLE IF NOT EXISTS parts (board TEXT, no INTEGER, comp_id INTEGER, ref TEXT, name TEXT, type TEXT, w REAL, l REAL, h REAL,
    side TEXT, heat_w REAL, temp_c REAL, source TEXT);
CREATE TABLE IF NOT EXISTS catalog (id TEXT PRIMARY KEY, name TEXT, type TEXT, w REAL, d REAL, h REAL, shape TEXT, heat_w REAL,
    clearance REAL, file TEXT, created REAL, info TEXT);
CREATE TABLE IF NOT EXISTS chats (session TEXT, role TEXT, content TEXT, created REAL, meta TEXT);
CREATE TABLE IF NOT EXISTS corrections (board TEXT, comp_id INTEGER, field TEXT, value TEXT, created REAL);
CREATE INDEX IF NOT EXISTS parts_board ON parts(board);
CREATE TABLE IF NOT EXISTS llm_calls (t REAL, model TEXT, kind TEXT, seconds REAL, tokens_in INTEGER, tokens_out INTEGER,
    cost_usd REAL, cached INTEGER, error TEXT);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS comments (id INTEGER PRIMARY KEY AUTOINCREMENT, board TEXT, part INTEGER, parent INTEGER,
    text TEXT, username TEXT, role TEXT, created REAL, updated REAL, resolved INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS comments_board ON comments(board);
CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, title TEXT, board TEXT, created REAL, updated REAL);
CREATE TABLE IF NOT EXISTS users (username TEXT PRIMARY KEY, pw_hash TEXT, role TEXT, created REAL, last_login REAL);
CREATE TABLE IF NOT EXISTS audit (t REAL, username TEXT, role TEXT, method TEXT, path TEXT, status INTEGER, ms REAL,
    ip TEXT, request_id TEXT);
CREATE INDEX IF NOT EXISTS audit_t ON audit(t);
CREATE TABLE IF NOT EXISTS bom_edits (board TEXT, comp_id INTEGER, field TEXT, value TEXT, updated REAL,
    PRIMARY KEY (board, comp_id, field));
CREATE TABLE IF NOT EXISTS twin_versions (board TEXT, n INTEGER, t REAL, reason TEXT, name TEXT, digest TEXT,
    rows TEXT, stats TEXT, PRIMARY KEY (board, n));
CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY AUTOINCREMENT, t REAL, username TEXT, action TEXT,
    board TEXT, part INTEGER, summary TEXT, before TEXT, after TEXT, version INTEGER, source TEXT, request_id TEXT,
    detail TEXT);
CREATE INDEX IF NOT EXISTS events_t ON events(t);
CREATE INDEX IF NOT EXISTS events_board ON events(board, part);
"""

# Columns added after the first release. Older databases get them on first use, so saved boards keep working.
_ADDED_COLUMNS = {
    "boards": [
        ("seconds", "REAL"),  # how long the analysis took
        ("model", "TEXT"),  # the detection model used for this run (photo boards)
        ("run_of", "TEXT"),  # the board this is a re-run of (same input, another model or settings)
    ],
    # who the call was for, which feature made it, and the person behind it
    "llm_calls": [
        ("retries", "INTEGER"),
        ("board", "TEXT"),
        ("session", "TEXT"),
        ("feature", "TEXT"),
        ("username", "TEXT"),
        ("request_id", "TEXT"),
    ],
}
_migrated: set[str] = set()
BUSY_TIMEOUT_S = 15  # wait this long for a lock instead of failing at once
_migrate_lock = threading.Lock()  # separate from the write lock: _connect runs inside _write()

DEFAULT_SETTINGS: dict[str, Any] = dict(
    brand="Optwin",
    tagline="From capture to production-ready digital twin",
    accent="#17694F",
    theme="light",
    units="mm",
    show_ai_names=False,
    welcome="Extract every component, understand its role and analyze it on an interactive digital twin.",
)

# Old default values: when one of these is still saved, the current default is shown instead.
_RETIRED_DEFAULTS: dict[str, tuple[str, ...]] = {
    "brand": ("Optiq", "optiQa"),
    "tagline": ("From photo to digital twin", "From photo to 3D", "A digital twin you can feel"),
    "welcome": (
        "Drop a board photo. We map every component, measure it and build it in 3D.",
        "Extract every part, understand it and analyze it on a digital twin.",
    ),
}

# Words that mean "the part I just uploaded" in a chat question.
_LAST_PART_ALIASES = {
    "it", "this", "that", "the part", "the new part", "the one i uploaded", "uploaded part", "part b", "the uploaded part",
}  # fmt: skip
_PART_STOP_WORDS = {"the", "new", "part", "uploaded", "one"}


# ------------------------------------------------------------------ connection handling
def _connect() -> sqlite3.Connection:
    os.makedirs(STORE, exist_ok=True)
    path = os.path.join(STORE, "app.db")
    conn = sqlite3.connect(path, check_same_thread=False, timeout=BUSY_TIMEOUT_S)
    conn.row_factory = sqlite3.Row
    if path not in _migrated:
        conn.execute("PRAGMA journal_mode=WAL")  # readers never block the writer; survives crashes cleanly
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.executescript(SCHEMA)
    if path not in _migrated:
        with _migrate_lock:
            if path not in _migrated:
                _add_missing_columns(conn)
                _migrated.add(path)
    return conn


def _add_missing_columns(conn: sqlite3.Connection) -> None:
    """Add columns introduced after a database was created (SQLite ALTER TABLE ... ADD COLUMN)."""
    with conn:
        for table, columns in _ADDED_COLUMNS.items():
            have = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
            for name, sql_type in columns:
                if name not in have:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {sql_type}")


@contextmanager
def _read() -> Iterator[sqlite3.Connection]:
    """A short-lived connection for queries."""
    conn = _connect()
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def _write() -> Iterator[sqlite3.Connection]:
    """A short-lived connection for changes: serialised, committed on success, rolled back on error."""
    with _write_lock:
        conn = _connect()
        try:
            with conn:
                yield conn
        finally:
            conn.close()


def display_name(name: str) -> str:
    """A readable PCB name from a file-style one: 'gigabyte_a520m_k_v2_1' -> 'Gigabyte A520M K V2.1'.

    Names a person typed (with spaces, or without underscores) are returned unchanged.
    """
    if not name or " " in name or "_" not in name:
        return name
    text = re.sub(r"(?i)(?<![a-z0-9])v(\d+)_(\d+)(?![a-z0-9])", r"v\1.\2", name)
    words = [w for w in text.split("_") if w]
    return " ".join(w.upper() if any(ch.isdigit() for ch in w) or len(w) == 1 else w[:1].upper() + w[1:] for w in words)


def _board_row(row: sqlite3.Row) -> dict[str, Any]:
    board = dict(row)
    board["name"] = display_name(board["name"])
    board["summary"] = json.loads(board["summary"]) if board["summary"] else None
    return board


# ------------------------------------------------------------------ ids and folders
def slugify(text: str) -> str:
    """Lower-case, underscore-separated id fragment (max 40 characters)."""
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:40] or "board"


def board_dir(bid: str) -> str:
    """Folder holding a board's input file and analysis outputs."""
    return os.path.join(STORE, "boards", bid)


def part_dir(pid: str) -> str:
    """Folder holding an uploaded part's model."""
    return os.path.join(STORE, "parts", pid)


# ------------------------------------------------------------------ boards
def new_board(
    name: str,
    src_path: str,
    parent: str | None = None,
    note: str | None = None,
    model: str | None = None,
    run_of: str | None = None,
) -> str:
    """Copy the uploaded file into a new board folder and register the board as queued. Returns the board id.

    ``model`` pins the detection model for this run; ``run_of`` links a re-run to the board it repeats.
    """
    bid = slugify(name) + "_" + uuid.uuid4().hex[:6]
    folder = board_dir(bid)
    os.makedirs(folder, exist_ok=True)
    dst = os.path.join(folder, "input" + os.path.splitext(src_path)[1].lower())
    shutil.copyfile(src_path, dst)
    version = 1
    with _write() as c:
        if parent:
            row = c.execute("SELECT version FROM boards WHERE id=?", (parent,)).fetchone()
            version = (row["version"] if row else 1) + 1
        c.execute(
            "INSERT INTO boards (id, name, file, status, step, message, created, parent, version, note, summary, model, "
            "run_of) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (bid, name, dst, "queued", 0, "waiting", time.time(), parent, version, note, None, model, run_of),
        )
    return bid


def set_status(
    bid: str, status: str, step: int | None = None, message: str | None = None, summary: dict | None = None
) -> None:
    """Update a board's progress; ``None`` fields keep their current value."""
    with _write() as c:
        c.execute(
            "UPDATE boards SET status=?, step=COALESCE(?, step), message=COALESCE(?, message), "
            "summary=COALESCE(?, summary) WHERE id=?",
            (status, step, message, json.dumps(summary, default=float) if summary else None, bid),
        )


def set_analysis_seconds(bid: str, seconds: float) -> None:
    """Record how long a board's analysis took (upload to ready)."""
    with _write() as c:
        c.execute("UPDATE boards SET seconds=? WHERE id=?", (round(seconds, 1), bid))


def save_parts(bid: str, bom_rows: list[dict]) -> None:
    """Replace the board's parts list with ``bom_rows`` (rows from ``bom.rows``)."""
    with _write() as c:
        c.execute("DELETE FROM parts WHERE board=?", (bid,))
        c.executemany(
            "INSERT INTO parts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [
                (bid, r["no"], r["id"], r["ref"], r["name"], r["type"], r["w_mm"], r["l_mm"], r["h_mm"], r["side"],
                 r["heat_w"], r["temp_c"], r["source"])
                for r in bom_rows
            ],
        )  # fmt: skip


def get_board(bid: str) -> dict[str, Any] | None:
    """One board record (with its summary decoded), or ``None``."""
    with _read() as c:
        row = c.execute("SELECT * FROM boards WHERE id=?", (bid,)).fetchone()
    return _board_row(row) if row else None


def list_boards() -> list[dict[str, Any]]:
    """All boards, oldest first."""
    with _read() as c:
        rows = c.execute("SELECT * FROM boards ORDER BY created").fetchall()
    return [_board_row(r) for r in rows]


def set_board_model(bid: str, model: str) -> None:
    """Record which detection model analysed a board."""
    with _write() as c:
        c.execute("UPDATE boards SET model=? WHERE id=?", (model, bid))


def interrupted_boards() -> list[str]:
    """Boards left queued or half-analysed by a stop or crash (they are re-queued at start-up)."""
    with _read() as c:
        rows = c.execute("SELECT id FROM boards WHERE status IN ('queued', 'processing') ORDER BY created").fetchall()
    return [r["id"] for r in rows]


def runs_of(bid: str) -> list[dict[str, Any]]:
    """Every run of the same input: the original board and all its re-runs, oldest first."""
    board = get_board(bid)
    if not board:
        return []
    root = board.get("run_of") or bid
    with _read() as c:
        rows = c.execute("SELECT * FROM boards WHERE id=? OR run_of=? ORDER BY created", (root, root)).fetchall()
    return [_board_row(r) for r in rows]


def rename_board(bid: str, name: str) -> None:
    """Change a board's display name."""
    with _write() as c:
        c.execute("UPDATE boards SET name=? WHERE id=?", (name, bid))


def delete_board(bid: str) -> None:
    """Remove a board, its parts list and its folder."""
    with _write() as c:
        c.execute("DELETE FROM boards WHERE id=?", (bid,))
        c.execute("DELETE FROM parts WHERE board=?", (bid,))
        c.execute("DELETE FROM bom_edits WHERE board=?", (bid,))
        c.execute("DELETE FROM comments WHERE board=?", (bid,))
        c.execute("DELETE FROM twin_versions WHERE board=?", (bid,))
    shutil.rmtree(board_dir(bid), ignore_errors=True)


def find_board(text: str, boards: list[dict] | None = None) -> dict[str, Any] | None:
    """Resolve 'board B', 'multitech', 'v2' or an id to the best matching ready board, or ``None``."""
    boards = [b for b in (boards or list_boards()) if b["status"] == "ready"]
    query = text.lower().strip()
    if not query:
        return None
    for b in boards:
        if query == b["id"].lower() or query == b["name"].lower():
            return b
    letter = re.fullmatch(r"(?:board\s*)?([a-z])", query)  # "board B" = the 2nd ready board
    if letter:
        k = ord(letter.group(1)) - ord("a")
        if 0 <= k < len(boards):
            return boards[k]
    hits = [b for b in boards if query in b["name"].lower() or query in b["id"].lower()]
    return hits[-1] if hits else None


def board_letter(bid: str, boards: list[dict] | None = None) -> str:
    """The board's letter (A, B, C...) among ready boards, as used in chat ("compare board A and board B")."""
    boards = [b for b in (boards or list_boards()) if b["status"] == "ready"]
    for k, b in enumerate(boards):
        if b["id"] == bid:
            return chr(ord("A") + k) if k < 26 else str(k + 1)
    return "?"


# ------------------------------------------------------------------ single parts (uploaded 3D models)
def add_catalog_part(src_path: str, info: dict[str, Any]) -> str:
    """Store an uploaded part model and its measurements. Returns the part id."""
    pid = slugify(info["name"]) + "_" + uuid.uuid4().hex[:4]
    folder = part_dir(pid)
    os.makedirs(folder, exist_ok=True)
    dst = os.path.join(folder, "model" + os.path.splitext(src_path)[1].lower())
    shutil.copyfile(src_path, dst)
    with _write() as c:
        c.execute(
            "INSERT INTO catalog VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (pid, info["name"], info["type"], info["w_mm"], info["d_mm"], info["h_mm"], info["shape"], info["heat_w"],
             info["clearance_mm"], dst, time.time(), json.dumps(info)),
        )  # fmt: skip
    return pid


def list_catalog() -> list[dict[str, Any]]:
    """All uploaded single parts, oldest first."""
    with _read() as c:
        return [dict(r) for r in c.execute("SELECT * FROM catalog ORDER BY created").fetchall()]


def get_catalog_part(pid: str) -> dict[str, Any] | None:
    """One uploaded part, or ``None``."""
    with _read() as c:
        row = c.execute("SELECT * FROM catalog WHERE id=?", (pid,)).fetchone()
    return dict(row) if row else None


def delete_catalog_part(pid: str) -> None:
    """Remove an uploaded part from the catalog."""
    with _write() as c:
        c.execute("DELETE FROM catalog WHERE id=?", (pid,))


def find_catalog_part(text: str) -> dict[str, Any] | None:
    """Resolve 'the part I uploaded', a name or an id to an uploaded part, or ``None``."""
    parts = list_catalog()
    query = text.lower().strip()
    if not parts or not query:
        return None
    if query in _LAST_PART_ALIASES:
        return parts[-1]
    for p in reversed(parts):
        if query == p["id"] or query == p["name"].lower():
            return p
    words = [w for w in re.findall(r"[a-z0-9.\-]+", query) if len(w) > 2 and w not in _PART_STOP_WORDS]
    best, best_score = None, 0
    for p in reversed(parts):
        label = (p["name"] + " " + p["type"]).lower()
        score = sum(w in label for w in words)
        if score > best_score:
            best, best_score = p, score
    return best


# ------------------------------------------------------------------ chats and corrections
def log_chat(session: str, role: str, content: str, meta: dict | None = None, board: str | None = None) -> None:
    """Keep every message. A new chat is titled from its first question and remembers its board."""
    now = time.time()
    with _write() as c:
        c.execute(
            "INSERT INTO chats VALUES (?,?,?,?,?)", (session, role, content, now, json.dumps(meta or {}, default=str))
        )
        row = c.execute("SELECT title FROM sessions WHERE id=?", (session,)).fetchone()
        if row is None:
            title = (content if role == "user" else "New chat").strip().replace("\n", " ")[:60] or "New chat"
            c.execute("INSERT INTO sessions VALUES (?,?,?,?,?)", (session, title, board, now, now))
        else:
            c.execute("UPDATE sessions SET updated=?, board=COALESCE(?, board) WHERE id=?", (now, board, session))


def list_sessions(limit: int = 100) -> list[dict[str, Any]]:
    """Saved chats, most recently used first, each with its message count ``n``."""
    with _read() as c:
        rows = c.execute(
            "SELECT s.*, (SELECT COUNT(*) FROM chats WHERE session=s.id) n FROM sessions s "
            "ORDER BY updated DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [dict(r) for r in rows]


def rename_session(sid: str, title: str) -> None:
    """Change a saved chat's title (max 80 characters)."""
    with _write() as c:
        c.execute("UPDATE sessions SET title=? WHERE id=?", (title[:80], sid))


def delete_session(sid: str) -> None:
    """Delete a saved chat and all its messages."""
    with _write() as c:
        c.execute("DELETE FROM chats WHERE session=?", (sid,))
        c.execute("DELETE FROM sessions WHERE id=?", (sid,))


def history(session: str, n: int = 12) -> list[dict[str, Any]]:
    """The last ``n`` messages of a chat, oldest first."""
    with _read() as c:
        rows = c.execute(
            "SELECT role, content FROM chats WHERE session=? ORDER BY created DESC LIMIT ?", (session, n)
        ).fetchall()
    return [dict(r) for r in reversed(rows)]


def add_correction(bid: str, comp_id: int, field: str, value: str) -> None:
    """Record a user correction (kept to improve detection later)."""
    with _write() as c:
        c.execute("INSERT INTO corrections VALUES (?,?,?,?,?)", (bid, comp_id, field, value, time.time()))


# ------------------------------------------------------------------ AI usage and settings
def log_llm(entry: dict[str, Any]) -> int:
    """Persist one AI call record (see ``llm._log`` for the fields); returns its call id."""
    with _write() as c:
        cur = c.execute(
            "INSERT INTO llm_calls (t, model, kind, seconds, tokens_in, tokens_out, cost_usd, cached, error, retries, "
            "board, session, feature, username, request_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (entry["t"], entry["model"], entry["kind"], entry["seconds"], entry["tokens_in"], entry["tokens_out"],
             entry["cost_usd"], int(entry["cached"]), entry["error"], entry.get("retries", 0), entry.get("board"),
             entry.get("session"), entry.get("feature"), entry.get("username"), entry.get("request_id")),
        )  # fmt: skip
        return int(cur.lastrowid or 0)


USAGE_GROUPS = {  # how the usage panel can split the totals
    "feature": "COALESCE(feature, CASE kind WHEN 'vision' THEN 'extraction' ELSE 'assistant' END)",
    "user": "COALESCE(username, 'system')",
    "day": "date(t, 'unixepoch', 'localtime')",
    "board": "board",
    "model": "model",
}


def usage_by(group: str, board: str | None = None, limit: int = 60) -> list[dict[str, Any]]:
    """AI calls, tokens and cost split by ``feature``, ``user``, ``day``, ``board`` or ``model``."""
    col = USAGE_GROUPS[group]
    where, args = ("WHERE board=?", [board]) if board else ("", [])
    order = "key DESC" if group == "day" else "cost DESC"
    with _read() as c:
        rows = c.execute(
            f"SELECT {col} key, {_usage_columns()} FROM llm_calls {where} GROUP BY key ORDER BY {order} LIMIT ?",
            [*args, limit],
        ).fetchall()
    return [dict(r) for r in rows]


def llm_calls(
    board: str | None = None,
    session: str | None = None,
    since: float | None = None,
    ids: list[int] | None = None,
    limit: int = 500,
) -> list[dict[str, Any]]:
    """Individual AI calls (newest first) for a board, a chat, a time window or a list of call ids."""
    where, args = [], []
    for cond, val in (("board=?", board), ("session=?", session), ("t>=?", since)):
        if val is not None:
            where.append(cond)
            args.append(val)
    if ids:
        where.append(f"rowid IN ({','.join('?' * len(ids))})")
        args += ids
    sql = "SELECT rowid id, * FROM llm_calls" + (" WHERE " + " AND ".join(where) if where else "")
    with _read() as c:
        rows = c.execute(sql + " ORDER BY t DESC LIMIT ?", [*args, limit]).fetchall()
    return [dict(r) for r in rows]


def _usage_columns(t: str = "") -> str:
    """SQL for the usage totals over ``llm_calls`` (``t`` = its table alias with a dot, when joined)."""
    return (
        f"COUNT(*) n, SUM({t}cached) cached, SUM({t}error IS NOT NULL) errors, SUM(COALESCE({t}retries, 0)) retries, "
        f"SUM({t}tokens_in) tin, SUM({t}tokens_out) tout, SUM({t}cost_usd) cost, "
        f"AVG(CASE WHEN {t}cached = 0 AND {t}error IS NULL THEN {t}seconds END) sec, SUM({t}seconds) total_sec"
    )


def llm_usage() -> list[dict[str, Any]]:
    """AI calls, tokens and cost grouped by model and job."""
    with _read() as c:
        rows = c.execute(
            f"SELECT model, kind, {_usage_columns()} FROM llm_calls GROUP BY model, kind ORDER BY n DESC"
        ).fetchall()
    return [dict(r) for r in rows]


def usage_totals(board: str | None = None) -> dict[str, Any]:
    """AI usage over every call, or over one board's analysis (calls made while chatting count under the chat)."""
    where, args = ("WHERE board=? AND session IS NULL", (board,)) if board else ("", ())
    with _read() as c:
        row = c.execute(f"SELECT {_usage_columns()} FROM llm_calls {where}", args).fetchone()
    return dict(row)


def usage_cost_since(t: float) -> float:
    """AI cost (US$) of every call since time ``t``."""
    with _read() as c:
        row = c.execute("SELECT SUM(cost_usd) FROM llm_calls WHERE t >= ?", (t,)).fetchone()
    return float(row[0] or 0.0)


def recent_comments(limit: int = 20) -> list[dict[str, Any]]:
    """The newest comments and replies across all boards."""
    with _read() as c:
        rows = c.execute("SELECT * FROM comments ORDER BY created DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def price_edits() -> list[dict[str, Any]]:
    """Per board: how many parts have a price someone entered, and when the last one was set."""
    with _read() as c:
        rows = c.execute(
            "SELECT board, COUNT(*) n, MAX(updated) last FROM bom_edits WHERE field = 'unit_cost' GROUP BY board"
        ).fetchall()
    return [dict(r) for r in rows]


def usage_by_board() -> list[dict[str, Any]]:
    """AI cost of analysing each board (chat calls excluded), with name, analysis time and summary."""
    with _read() as c:
        rows = c.execute(
            f"SELECT l.board, b.name, b.seconds analysis_sec, b.summary, {_usage_columns('l.')} "
            "FROM llm_calls l LEFT JOIN boards b ON b.id = l.board WHERE l.board IS NOT NULL AND l.session IS NULL "
            "GROUP BY l.board ORDER BY cost DESC"
        ).fetchall()
    return [dict(r) for r in rows]


def usage_by_session() -> list[dict[str, Any]]:
    """AI usage per saved chat, with its title and number of answers (most expensive first)."""
    with _read() as c:
        rows = c.execute(
            f"SELECT l.session, s.title, (SELECT COUNT(*) FROM chats WHERE session=l.session AND role='assistant') "
            f"answers, {_usage_columns('l.')} FROM llm_calls l LEFT JOIN sessions s ON s.id = l.session "
            "WHERE l.session IS NOT NULL GROUP BY l.session ORDER BY cost DESC"
        ).fetchall()
    return [dict(r) for r in rows]


def get_settings() -> dict[str, Any]:
    """Branding and UI settings: defaults overlaid with what the user saved."""
    with _read() as c:
        rows = c.execute("SELECT key, value FROM settings").fetchall()
    settings = dict(DEFAULT_SETTINGS)
    saved = {r["key"]: json.loads(r["value"]) for r in rows}
    # a value saved before the product was renamed follows the new default
    settings.update({k: v for k, v in saved.items() if v not in _RETIRED_DEFAULTS.get(k, ())})
    return settings


def set_settings(values: dict[str, Any]) -> dict[str, Any]:
    """Save known settings keys (unknown keys are ignored) and return the full settings."""
    with _write() as c:
        for key, value in values.items():
            if key in DEFAULT_SETTINGS or key == "logo":
                c.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, json.dumps(value)))
    return get_settings()


# ------------------------------------------------------------------ BOM edits (part number, notes, quantity per part)
def set_bom_edit(bid: str, comp_id: int, field: str, value: Any) -> None:
    """Save one edited BOM cell; ``None`` or an empty string clears it."""
    with _write() as c:
        if value in (None, ""):
            c.execute("DELETE FROM bom_edits WHERE board=? AND comp_id=? AND field=?", (bid, comp_id, field))
        else:
            c.execute(
                "INSERT OR REPLACE INTO bom_edits VALUES (?,?,?,?,?)",
                (bid, comp_id, field, json.dumps(value), time.time()),
            )


def bom_edits(bid: str) -> dict[int, dict[str, Any]]:
    """Edited BOM cells of a board, as ``{comp_id: {field: value}}``."""
    with _read() as c:
        rows = c.execute("SELECT comp_id, field, value FROM bom_edits WHERE board=?", (bid,)).fetchall()
    out: dict[int, dict[str, Any]] = {}
    for r in rows:
        out.setdefault(r["comp_id"], {})[r["field"]] = json.loads(r["value"])
    return out


# ------------------------------------------------------------------ audit log
def log_audit(entry: dict[str, Any]) -> None:
    """Record one change made through the API (who, what, result, how long)."""
    with _write() as c:
        c.execute(
            "INSERT INTO audit VALUES (?,?,?,?,?,?,?,?,?)",
            (entry["t"], entry.get("username"), entry.get("role"), entry["method"], entry["path"], entry["status"],
             entry["ms"], entry.get("ip"), entry.get("request_id")),
        )  # fmt: skip


def audit_log(limit: int = 200, username: str | None = None) -> list[dict[str, Any]]:
    """The most recent audit entries, newest first (optionally for one user)."""
    where, args = ("WHERE username=?", (username, limit)) if username else ("", (limit,))
    with _read() as c:
        rows = c.execute(f"SELECT * FROM audit {where} ORDER BY t DESC LIMIT ?", args).fetchall()
    return [dict(r) for r in rows]


# ------------------------------------------------------------------ audit trail (what changed, by whom, why)
def add_event(e: dict[str, Any]) -> int:
    """Record one audit trail entry (see ``twin.trail.record``); returns its id."""
    dumps = lambda v: None if v is None else json.dumps(v, default=str)  # noqa: E731
    with _write() as c:
        cur = c.execute(
            "INSERT INTO events (t, username, action, board, part, summary, before, after, version, source, "
            "request_id, detail) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (e["t"], e.get("username"), e["action"], e.get("board"), e.get("part"), e.get("summary"),
             dumps(e.get("before")), dumps(e.get("after")), e.get("version"), e.get("source"), e.get("request_id"),
             dumps(e.get("detail"))),
        )  # fmt: skip
        return int(cur.lastrowid or 0)


def events(
    board: str | None = None,
    part: int | None = None,
    username: str | None = None,
    action: str | None = None,
    since: float | None = None,
    limit: int = 200,
) -> list[dict[str, Any]]:
    """Audit trail entries, newest first, filtered by board, part, person, action and time."""
    where, args = [], []
    for cond, val in (("board=?", board), ("part=?", part), ("username=?", username), ("t>=?", since)):
        if val is not None:
            where.append(cond)
            args.append(val)
    if action:
        where.append("action LIKE ?")
        args.append(action + "%")
    sql = "SELECT * FROM events" + (" WHERE " + " AND ".join(where) if where else "")
    with _read() as c:
        rows = c.execute(sql + " ORDER BY id DESC LIMIT ?", [*args, limit]).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        for k in ("before", "after", "detail"):
            d[k] = json.loads(d[k]) if d[k] else None
        out.append(d)
    return out


def event_facets() -> dict[str, list[str]]:
    """The people and actions that appear in the trail (for its filters)."""
    with _read() as c:
        users = [r[0] for r in c.execute("SELECT DISTINCT username FROM events WHERE username IS NOT NULL")]
        actions = [r[0] for r in c.execute("SELECT DISTINCT action FROM events ORDER BY action")]
    return dict(users=sorted(users), actions=actions)


def integrity_ok() -> bool:
    """True when SQLite's own integrity check passes (used by the readiness probe and after a restore)."""
    with _read() as c:
        return c.execute("PRAGMA quick_check").fetchone()[0] == "ok"


def corrections_for(bid: str, comp_id: int | None = None) -> list[dict[str, Any]]:
    """User corrections recorded for a board (or one of its parts), newest first."""
    where, args = ("WHERE board=? AND comp_id=?", (bid, comp_id)) if comp_id is not None else ("WHERE board=?", (bid,))
    with _read() as c:
        rows = c.execute(f"SELECT * FROM corrections {where} ORDER BY created DESC", args).fetchall()
    return [dict(r) for r in rows]


# ------------------------------------------------------------------ comments pinned to parts
COMMENT_MAX_CHARS = 2000


def add_comment(bid: str, part: int | None, text: str, username: str, role: str, parent: int | None = None) -> int:
    """Save a comment on a part (or a reply when ``parent`` is set) and return its id."""
    now = time.time()
    with _write() as c:
        cur = c.execute(
            "INSERT INTO comments (board, part, parent, text, username, role, created, updated, resolved) "
            "VALUES (?,?,?,?,?,?,?,?,0)",
            (bid, part, parent, text[:COMMENT_MAX_CHARS], username, role, now, now),
        )
        return int(cur.lastrowid or 0)


def get_comment(cid: int) -> dict[str, Any] | None:
    """One comment, or ``None``."""
    with _read() as c:
        row = c.execute("SELECT * FROM comments WHERE id=?", (cid,)).fetchone()
    return dict(row) if row else None


def list_comments(bid: str) -> list[dict[str, Any]]:
    """Every comment and reply on a board, oldest first."""
    with _read() as c:
        rows = c.execute("SELECT * FROM comments WHERE board=? ORDER BY created", (bid,)).fetchall()
    return [dict(r) for r in rows]


def update_comment(cid: int, text: str | None = None, resolved: bool | None = None) -> None:
    """Change a comment's text and/or its resolved state."""
    with _write() as c:
        if text is not None:
            c.execute("UPDATE comments SET text=?, updated=? WHERE id=?", (text[:COMMENT_MAX_CHARS], time.time(), cid))
        if resolved is not None:
            c.execute("UPDATE comments SET resolved=? WHERE id=?", (1 if resolved else 0, cid))


def delete_comment(cid: int) -> None:
    """Delete a comment and its replies."""
    with _write() as c:
        c.execute("DELETE FROM comments WHERE id=? OR parent=?", (cid, cid))


def open_comment_counts(bid: str | None = None) -> dict[Any, int]:
    """Open (unresolved) top-level comments: per part of one board, or per board when ``bid`` is ``None``."""
    with _read() as c:
        if bid is None:
            rows = c.execute(
                "SELECT board k, COUNT(*) n FROM comments WHERE parent IS NULL AND resolved=0 GROUP BY board"
            ).fetchall()
        else:
            rows = c.execute(
                "SELECT part k, COUNT(*) n FROM comments WHERE board=? AND parent IS NULL AND resolved=0 GROUP BY part",
                (bid,),
            ).fetchall()
    return {r["k"]: r["n"] for r in rows}


# ------------------------------------------------------------------ twin versions (the living BOM and the timeline)
def add_twin_version(bid: str, reason: str, digest: str, rows: list[dict], stats: dict) -> int | None:
    """Save a new version of a PCB's twin (its BOM lines and headline numbers). Returns its number, or ``None`` when
    nothing changed since the last version."""
    with _write() as c:
        last = c.execute("SELECT n, digest FROM twin_versions WHERE board=? ORDER BY n DESC LIMIT 1", (bid,)).fetchone()
        if last and last["digest"] == digest:
            return None
        n = (last["n"] if last else 0) + 1
        c.execute(
            "INSERT INTO twin_versions (board, n, t, reason, name, digest, rows, stats) VALUES (?,?,?,?,?,?,?,?)",
            (bid, n, time.time(), reason, None, digest, json.dumps(rows), json.dumps(stats)),
        )
    return n


def twin_versions(bid: str) -> list[dict]:
    """Every version of a PCB's twin, oldest first, without the BOM lines."""
    with _read() as c:
        rows = c.execute(
            "SELECT n, t, reason, name, stats FROM twin_versions WHERE board=? ORDER BY n", (bid,)
        ).fetchall()
    return [
        dict(n=r["n"], t=r["t"], reason=r["reason"], name=r["name"], stats=json.loads(r["stats"] or "{}")) for r in rows
    ]


def twin_version_rows(bid: str, n: int) -> list[dict] | None:
    """The BOM lines saved with one version, or ``None``."""
    with _read() as c:
        r = c.execute("SELECT rows FROM twin_versions WHERE board=? AND n=?", (bid, n)).fetchone()
    return json.loads(r["rows"]) if r else None


def name_twin_version(bid: str, n: int, name: str | None) -> bool:
    """Name a version (for example "Variant B"); an empty name clears it. False when there is no such version."""
    with _write() as c:
        cur = c.execute(
            "UPDATE twin_versions SET name=? WHERE board=? AND n=?", ((name or "").strip()[:60] or None, bid, n)
        )
    return cur.rowcount > 0


def recent_twin_versions(limit: int = 40) -> list[dict]:
    """The newest twin versions across all PCBs (for the Workspace history)."""
    with _read() as c:
        rows = c.execute(
            "SELECT board, n, t, reason, name FROM twin_versions ORDER BY t DESC LIMIT ?", (limit,)
        ).fetchall()
    return [dict(r) for r in rows]
