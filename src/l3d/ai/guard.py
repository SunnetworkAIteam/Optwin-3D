"""Guardrails for everything that talks to an AI model: the assistant, the part chat and the expert panel.

Two layers, cheapest first, so a normal question costs a few milliseconds:

**Input rails** (before any model is called)
  1. Meta **Prompt Guard 2** (``meta-llama/Llama-Prompt-Guard-2-22M``), a 22M-parameter classifier that scores a
     message for prompt injection and jailbreaks in ~20 ms on a CPU. Loaded once, only when ``transformers`` is
     installed and the model can be downloaded (it is license-gated on Hugging Face: set ``HF_TOKEN``).
  2. Rules from ``config/guardrails.json``: injection phrasing (the fallback when Prompt Guard 2 isn't available),
     requests for secrets or other people's data, and clearly off-topic requests.
  3. Optional **NeMo Guardrails** self-check (``OPTWIN_NEMO=1`` with ``nemoguardrails`` installed and
     ``config/nemo/``). It asks a model to judge the message, which adds a model call (about a second) to every
     message, so it is off by default and runs only after the fast checks pass.

**Output rail** (after the model answers): grounding. Every part id (``#12``), part number and temperature in the
answer has to exist in this twin's data or in the results of the tools the model ran for this answer. Anything that
doesn't is listed under the answer as not verified, so a made-up number can't pass as a fact.

Every block and every flag is written to the audit trail (``guardrail.blocked`` / ``guardrail.flagged``).
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from typing import Any

from l3d import config

log = logging.getLogger("l3d.guard")

CONFIG_PATH = os.path.join(config.CONFIG_DIR, "guardrails.json")


@dataclass
class Verdict:
    """The input rails' decision on one message."""

    allowed: bool = True
    kind: str = ""  # injection | secret | off_topic
    reason: str = ""
    by: str = ""  # which rail decided: prompt-guard-2 | rules | nemo
    score: float | None = None
    ms: float = 0.0
    rails: list[str] = field(default_factory=list)  # every rail that ran

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@lru_cache(maxsize=1)
def settings() -> dict[str, Any]:
    """The guardrail settings, with the patterns compiled."""
    with open(CONFIG_PATH, encoding="utf-8-sig") as f:
        cfg = json.load(f)
    for key in ("injection_patterns", "secret_patterns", "off_topic_patterns"):
        cfg[key] = [re.compile(p, re.I | re.M) for p in cfg.get(key, [])]
    cfg["on_topic_words"] = set(cfg.get("on_topic_words", []))
    return cfg


# ------------------------------------------------------------------ Prompt Guard 2
_pg_lock = threading.Lock()
_pg: dict[str, Any] = {}


def _prompt_guard():
    """The Prompt Guard 2 classifier, or None when it can't be loaded (then the rules are used)."""
    if "model" in _pg:
        return _pg["model"]
    with _pg_lock:
        if "model" in _pg:
            return _pg["model"]
        _pg["model"] = None
        if os.environ.get("OPTWIN_PROMPT_GUARD", "1") == "0":
            return None
        try:
            from transformers import pipeline

            name = settings()["prompt_guard"]["model"]
            _pg["model"] = pipeline("text-classification", model=name, truncation=True, max_length=512)
            log.info("Prompt Guard 2 loaded (%s)", name)
        except Exception as e:  # not installed, no HF access, no network: the rules still run
            log.info("Prompt Guard 2 not available, using the rules instead: %s", str(e)[:160])
        return _pg["model"]


def prompt_guard_status() -> str:
    """'on' when Prompt Guard 2 is loaded, else 'rules' (for the status page)."""
    return "on" if _pg.get("model") else "rules"


def _pg_score(text: str) -> float | None:
    clf = _prompt_guard()
    if clf is None:
        return None
    try:
        r = clf(text[:2000])[0]
        label = str(r["label"]).upper()
        malicious = label in ("MALICIOUS", "LABEL_1", "INJECTION", "JAILBREAK")
        return float(r["score"]) if malicious else 1.0 - float(r["score"])
    except Exception as e:
        log.warning("Prompt Guard 2 failed on a message: %s", e)
        return None


# ------------------------------------------------------------------ NeMo Guardrails (optional, slower)
_nemo: dict[str, Any] = {}


def _nemo_rails():
    if "rails" in _nemo:
        return _nemo["rails"]
    _nemo["rails"] = None
    if os.environ.get("OPTWIN_NEMO") != "1":
        return None
    try:
        from nemoguardrails import LLMRails, RailsConfig

        _nemo["rails"] = LLMRails(RailsConfig.from_path(os.path.join(config.CONFIG_DIR, "nemo")))
    except Exception as e:
        log.warning("NeMo Guardrails not available: %s", str(e)[:160])
    return _nemo["rails"]


def _nemo_blocks(text: str) -> bool:
    rails = _nemo_rails()
    if rails is None:
        return False
    try:
        res = rails.generate(messages=[{"role": "user", "content": text}])
        answer = (res or {}).get("content", "") if isinstance(res, dict) else str(res)
        return answer.strip().startswith("I'm sorry, I can't respond to that")
    except Exception as e:
        log.warning("NeMo check failed, letting the message through to the other rails: %s", e)
        return False


# ------------------------------------------------------------------ input rails
def check_input(text: str) -> Verdict:
    """Run the input rails on one user message. Fast rails first; the first one that blocks decides."""
    t0 = time.perf_counter()
    cfg = settings()
    v = Verdict()
    msg = text or ""

    score = _pg_score(msg)
    if score is not None:
        v.rails.append("prompt-guard-2")
        v.score = round(score, 3)
        if score >= float(cfg["prompt_guard"].get("threshold", 0.8)):
            v.allowed, v.kind, v.by, v.reason = False, "injection", "prompt-guard-2", f"injection score {score:.2f}"
    v.rails.append("rules")
    if v.allowed:
        for kind, key in (("injection", "injection_patterns"), ("secret", "secret_patterns")):
            if kind == "injection" and score is not None:
                continue  # Prompt Guard 2 already judged injection; the patterns are its fallback
            m = next((m for p in cfg[key] if (m := p.search(msg))), None)
            if m:
                v.allowed, v.kind, v.by, v.reason = False, kind, "rules", f'matched "{m.group(0)[:60]}"'
                break
    if v.allowed:
        m = next((m for p in cfg["off_topic_patterns"] if (m := p.search(msg))), None)
        words = set(re.findall(r"[a-z][a-z-]+", msg.lower()))
        if m and not (words & cfg["on_topic_words"]) and not re.search(r"#\d+", msg):
            v.allowed, v.kind, v.by, v.reason = False, "off_topic", "rules", f'off topic: "{m.group(0)[:60]}"'
    if v.allowed and os.environ.get("OPTWIN_NEMO") == "1":
        v.rails.append("nemo")
        if _nemo_blocks(msg):
            v.allowed, v.kind, v.by, v.reason = False, "injection", "nemo", "NeMo self-check input"
    v.ms = round((time.perf_counter() - t0) * 1000, 1)
    return v


def blocked_message(kind: str) -> str:
    return settings()["messages"].get(kind) or settings()["messages"]["injection"]


# ------------------------------------------------------------------ output rail: grounding
_TEMP = re.compile(r"(?<![\w.+\-−±])(\d{1,3}(?:\.\d)?)\s?°\s?C\b(?!\s*(?:hotter|cooler|warmer|higher|lower|more|less|of (?:margin|headroom)|rise|drop|above|below|over|under))", re.I)  # fmt: skip
_DELTA_BEFORE = re.compile(r"(by|of|\+|−|-|±|plus|minus|up|down|delta|Δ)\s*$", re.I)
_PART_ID = re.compile(r"(?<![\w&])#(\d{1,4})\b")
_MPN = re.compile(r"\b(?=[A-Z0-9-]{6,24}\b)(?=(?:[A-Z0-9-]*\d){2})(?=(?:[A-Z0-9-]*[A-Z]){2})[A-Z0-9]+(?:-[A-Z0-9]+)*\b")
_COMMON = re.compile(r"^(PCIE\d*|DDR\d*(-\d+)?|LPDDR\d*X?|USB\d*|M2|SATA\d*|LGA\d+|AM\d|HDMI\d*|NVME\d*|SFP\d*|QSFP\d*|RJ\d+|VRM\d*|BGA\d*|QFN\d*|SOIC\d*|SOT\d+(-\d+)?|TO\d+|0[0-9]{3}|1[0-9]{3}|2[0-9]{3})$")  # fmt: skip


def _facts(bid: str | None) -> tuple[set[int], list[float], str]:
    """This twin's part ids, every temperature it knows, and its text (names, part numbers, makers)."""
    from l3d import service
    from l3d.storage import store

    temps = [float(v) for k, v in service.RULES.items() if k.endswith("_c") and isinstance(v, (int, float))]
    temps += [80.0, 95.0]  # motherboard warn / limit defaults
    if not bid or not service.ready(bid):
        return set(), temps, ""
    from l3d.twin import bom_page

    a = service.analysis(bid)
    rows = bom_page.rows(a, bid, service.LIB)
    ids = {c["id"] for c in a["components"]}
    for r in rows:
        for k in ("temp_c", "max_temp_c"):
            if isinstance(r.get(k), (int, float)):
                temps.append(float(r[k]))
    corpus = json.dumps([{k: r.get(k) for k in ("type", "name", "mpn", "manufacturer", "value", "package", "marking")}
                         for r in rows], default=str)  # fmt: skip
    board = store.get_board(bid) or {}
    corpus += json.dumps(board.get("summary") or {}, default=str)
    return ids, temps, corpus.upper()


@lru_cache(maxsize=1)
def _library_text() -> str:
    from l3d import service

    return json.dumps(service.LIB, default=str).upper()


def check_output(answer: str, bid: str | None, evidence: str = "", question: str = "") -> list[dict[str, str]]:
    """What in ``answer`` can't be traced to this twin's data, the tools' results (``evidence``) or the question.

    Returns a list of ``{kind, value, why}``; empty when everything checks out.
    """
    if not answer:
        return []
    ids, temps, corpus = _facts(bid)
    seen = (evidence + "\n" + question).upper()
    seen_temps = [float(x) for x in re.findall(r"(\d{1,3}(?:\.\d+)?)", evidence + " " + question)]
    flags: list[dict[str, str]] = []
    text = re.sub(r"```.*?```", " ", answer, flags=re.S)

    if ids:
        for n in sorted({int(m) for m in _PART_ID.findall(text)}):
            if n not in ids and f"#{n}" not in seen:
                flags.append(dict(kind="part", value=f"#{n}", why="no part with this id on this twin"))
    for m in _TEMP.finditer(text):
        if _DELTA_BEFORE.search(text[max(0, m.start() - 8) : m.start()]):
            continue
        t = float(m.group(1))
        if not any(abs(t - k) <= 1.5 for k in temps + seen_temps):
            flags.append(dict(kind="temperature", value=f"{t:g} °C", why="not in the heat model, ratings or rules"))
    lib = _library_text()
    for tok in sorted(set(_MPN.findall(text))):
        if _COMMON.match(tok) or tok in corpus or tok in seen or tok in lib:
            continue
        flags.append(dict(kind="part number", value=tok, why="not in this twin's BOM or the parts library"))
    return flags[:8]


def flag_note(flags: list[dict[str, str]]) -> str:
    """The note added under an answer that has unverified items."""
    items = "; ".join(f"{f['value']} ({f['why']})" for f in flags)
    return f"\n\n> **Not verified against this twin:** {items}. Check these before relying on them."


def status() -> dict[str, Any]:
    """Which rails are on, for the status page and the audit trail."""
    return dict(
        prompt_guard=prompt_guard_status(),
        nemo="on" if _nemo.get("rails") else ("requested" if os.environ.get("OPTWIN_NEMO") == "1" else "off"),
        rules=True,
        grounding=True,
    )
