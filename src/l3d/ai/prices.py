"""AI model prices: what one call costs, from ``config/model_prices.json``.

Prices change (launch discounts end, long prompts cost more), so they live in a data file the team can edit.
Each model has a list of rates; the first rate whose conditions match the call is used:

* ``until``: the rate applies up to and including this date (YYYY-MM-DD).
* ``max_prompt_tokens``: the rate applies only when the prompt (input tokens) is at most this size.
"""

from __future__ import annotations

import datetime as dt
import os
import threading
from typing import Any

from l3d import config
from l3d.jsonio import read_json

_lock = threading.Lock()
_cache: dict[str, Any] = {"mtime": None, "prices": {}}


def _prices() -> dict[str, list[dict[str, Any]]]:
    """The price table, re-read when the file changes (edits apply without a restart)."""
    path = config.MODEL_PRICES_FILE
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return {}
    with _lock:
        if _cache["mtime"] != mtime:
            table = read_json(path)
            _cache["prices"] = {k: v for k, v in table.items() if not k.startswith("_")}
            _cache["mtime"] = mtime
        return _cache["prices"]


def rate(model: str, tokens_in: int = 0, on: dt.date | None = None) -> dict[str, Any] | None:
    """The rate that applies to a call of ``model`` with ``tokens_in`` prompt tokens on date ``on`` (default today)."""
    day = (on or dt.date.today()).isoformat()
    for r in _prices().get(model, []):
        if r.get("until") and day > r["until"]:
            continue
        if r.get("max_prompt_tokens") is not None and tokens_in > r["max_prompt_tokens"]:
            continue
        return r
    return None


def cost_usd(model: str, tokens_in: int, tokens_out: int, on: dt.date | None = None) -> float | None:
    """Cost of one call in US$, or ``None`` when the model has no price in the table."""
    r = rate(model, tokens_in, on)
    if r is None:
        return None
    return (tokens_in * r["input"] + tokens_out * r["output"]) / 1e6
