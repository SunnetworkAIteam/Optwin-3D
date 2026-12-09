"""AI usage tracking: prices, attribution to boards and chats, failures, old databases and the metrics API."""

import concurrent.futures as cf
import datetime as dt
import os
import sqlite3
import time

import pytest
from PIL import Image


def test_prices_follow_prompt_size_and_dates():
    from l3d.ai import prices

    # Haiku 5.5 costs more once a prompt passes 100K tokens
    assert prices.cost_usd("claude-haiku-5-5", 50_000, 1_000) == pytest.approx((50_000 * 0.1 + 1_000 * 0.5) / 1e6)
    assert prices.cost_usd("claude-haiku-5-5", 150_000, 1_000) == pytest.approx((150_000 * 0.5 + 1_000 * 2.5) / 1e6)
    # Gemini 4 Argon's launch price ends on 30 November 2026
    nov, dec = dt.date(2026, 11, 30), dt.date(2026, 12, 1)
    assert prices.rate("gemini-4-argon", on=nov)["input"] == 2.0
    assert prices.rate("gemini-4-argon", on=dec)["input"] == 4.0
    assert prices.cost_usd("claude-opus-5-5", 1_000_000, 0) == pytest.approx(4.0)
    assert prices.cost_usd("no-such-model", 10, 10) is None


def test_calls_are_tagged_across_threads_and_failures_are_logged():
    from l3d.ai import llm

    def stand_in(img, prompt, meta):
        if prompt == "fail":
            raise RuntimeError("model unavailable")
        return "ok"

    llm.set_fake(vision=stand_in)
    llm.drain_log()
    img = Image.new("RGB", (8, 8))
    with llm.tagged(board="board_x"), cf.ThreadPoolExecutor(max_workers=3) as ex:
        futures = [llm.submit(ex, llm.vision, "fake", img, f"p{i}") for i in range(3)]
        assert [f.result() for f in futures] == ["ok"] * 3
        with pytest.raises(RuntimeError):
            llm.vision("fake", img, "fail")
    with llm.tagged(session="chat_1"):
        llm.vision("fake", img, "p")
    rows = llm.drain_log()
    llm.set_fake()
    assert [r["board"] for r in rows[:4]] == ["board_x"] * 4  # worker threads keep the caller's tag
    assert sum(1 for r in rows if r["error"]) == 1 and "model unavailable" in next(
        r["error"] for r in rows if r["error"]
    )
    assert rows[-1]["session"] == "chat_1" and rows[-1]["board"] is None


def test_old_database_gets_the_new_columns(tmp_path, monkeypatch):
    from l3d.storage import store

    old = sqlite3.connect(tmp_path / "app.db")
    old.executescript(
        "CREATE TABLE boards (id TEXT PRIMARY KEY, name TEXT, file TEXT, status TEXT, step INTEGER, message TEXT, "
        "created REAL, parent TEXT, version INTEGER, note TEXT, summary TEXT);"
        "CREATE TABLE llm_calls (t REAL, model TEXT, kind TEXT, seconds REAL, tokens_in INTEGER, tokens_out INTEGER, "
        "cost_usd REAL, cached INTEGER, error TEXT);"
        "INSERT INTO llm_calls VALUES (1, 'claude-opus-5-5', 'vision', 2.0, 100, 50, 0.0014, 0, NULL);"
    )
    old.commit()
    old.close()
    monkeypatch.setattr(store, "STORE", str(tmp_path))
    store.log_llm(
        dict(t=time.time(), model="claude-opus-5-5", kind="vision", seconds=1.0, tokens_in=10, tokens_out=5,
             cost_usd=0.0001, cached=False, error=None, retries=2, board="b1", session=None)
    )  # fmt: skip
    totals = store.usage_totals()
    assert totals["n"] == 2 and totals["retries"] == 2  # the old row is kept and counted
    assert store.usage_totals(board="b1")["n"] == 1
    store.log_llm(
        dict(t=time.time(), model="claude-sonnet-5-5", kind="chat", seconds=1.0, tokens_in=10, tokens_out=5,
             cost_usd=0.0001, cached=False, error=None, retries=0, board="b1", session="chat_9")
    )  # fmt: skip
    assert store.usage_totals(board="b1")["n"] == 1  # a chat about the board counts under the chat, not twice
    assert store.usage_by_session()[0]["n"] == 1


def test_metrics_api_reports_board_and_chat_costs():
    from fastapi.testclient import TestClient

    import server

    c = TestClient(server.app)
    bid = c.post("/api/demo").json()["id"]
    for _ in range(240):
        b = next(x for x in c.get("/api/boards").json() if x["id"] == bid)
        if b["status"] in ("ready", "failed", "rejected"):
            break
        time.sleep(0.5)
    assert b["status"] == "ready", b
    assert b["analysis_sec"] and b["analysis_sec"] > 0

    bm = c.get(f"/api/boards/{bid}/metrics").json()
    assert bm["calls"] > 0 and bm["analysis_sec"] > 0 and bm["named_parts"] > 0
    assert bm["cost_usd"] is None  # the demo's stand-in model is free and has no price

    c.post("/api/chat", json=dict(message="Give me the BOM", session="metrics_chat", board=bid))
    m = c.get("/api/metrics").json()
    assert any(x["board"] == bid and x["calls"] == bm["calls"] for x in m["boards"])
    assert m["totals"]["calls"] >= bm["calls"]
    assert {"cache_hit_rate", "error_rate", "retries", "tokens_in"} <= set(m["totals"])
    assert c.get("/api/boards/nope/metrics").status_code == 404
    assert os.path.exists(os.path.join(os.environ["BOARD_STORE"], "app.db"))
