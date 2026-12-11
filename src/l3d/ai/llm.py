"""One AI layer for the whole app. Models are chosen by name; the provider follows from the name.

  claude-*  -> Anthropic (ANTHROPIC_API_KEY)      gemini-* -> Google (GEMINI_API_KEY)
  anything else -> Groq (GROQ_API_KEY)            fake     -> built-in stand-in (tests / offline demo)

Roles (override in .env):
  ML_DETECT_MODEL  finds and names parts in board photos      default claude-opus-5-5
  ML_CHECK_MODEL   quick checks ("is this a board?")           default claude-haiku-5-5
  ML_CHAT_MODEL    chat agent with tools                       default claude-sonnet-5-5
  ML_SECOND_MODEL  optional second opinion for validation      default (none)
Every call is retried on rate limits, cached (same image + prompt + model = no second bill) and logged
(model, tokens, seconds) so cost and speed are visible in the app.
"""

import base64
import concurrent.futures as cf
import contextvars
import functools
import hashlib
import io
import json
import os
import re
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from l3d import actor, config
from l3d.ai import prices
from l3d.jsonio import read_json, write_json

_lock = threading.Lock()
_clients: dict[str, Any] = {}
_fake = {"vision": None, "chat": None}
LOG: list[dict[str, Any]] = []  # recent calls (also written to the store by service.py)


def role_model(role):
    """The model configured for a job (``detect``, ``check``, ``chat``, ``second``, ``verify``); env vars override."""
    d = {
        "detect": "claude-opus-5-5",
        "check": "claude-haiku-5-5",
        "chat": "claude-sonnet-5-5",
        "second": "",
        "verify": "",
    }
    return os.environ.get(f"ML_{role.upper()}_MODEL", d[role])


def provider(model):
    """Which provider serves a model name: ``anthropic``, ``gemini``, ``groq`` or ``fake`` (stand-in)."""
    m = (model or "").lower()
    if m == "fake":
        return "fake"
    if m.startswith("claude"):
        return "anthropic"
    if m.startswith("gemini") or m.startswith("models/gemini"):
        return "gemini"
    return "groq"


KEY = {"anthropic": "ANTHROPIC_API_KEY", "gemini": "GEMINI_API_KEY", "groq": "GROQ_API_KEY"}


def available(model):
    """True when the model's provider has a key (or, for ``fake``, a stand-in is installed)."""
    p = provider(model)
    if p == "fake":
        return _fake["vision"] is not None or _fake["chat"] is not None
    return bool(os.environ.get(KEY[p]))


def status():
    """Per job: model name, provider and whether it is ready to use (shown at start-up and in the app)."""
    out = {}
    for role in ("detect", "check", "chat", "second"):
        m = role_model(role)
        out[role] = dict(model=m or None, provider=provider(m) if m else None, ready=bool(m) and available(m))
    return out


# Detection models offered per run in the upload and re-run menus (any other name can still be set in .env).
DETECT_CHOICES = (
    ("claude-opus-5-5", "Claude Opus 5.5 · most accurate"),
    ("claude-sonnet-5-5", "Claude Sonnet 5.5 · faster, cheaper"),
    ("gemini-4-argon", "Gemini 4 Argon · strong on visual inputs"),
    ("gemini-3.8-flash", "Gemini 3.8 Flash · fastest"),
)


def detect_choices():
    """Detection models the user can pick per run, each with whether its API key is set."""
    default = role_model("detect")
    names = [m for m, _ in DETECT_CHOICES]
    rows = [dict(model=m, label=label, ready=available(m), default=m == default) for m, label in DETECT_CHOICES]
    if default not in names:
        rows.insert(0, dict(model=default, label=default, ready=available(default), default=True))
    return rows


def set_fake(vision=None, chat=None):
    """Tests / offline demo: vision(image, prompt, meta) -> text ; chat(system, messages, tools) -> dict."""
    _fake["vision"], _fake["chat"] = vision, chat


def _client(p):
    with _lock:
        if p not in _clients:
            if p == "anthropic":
                import anthropic

                _clients[p] = anthropic.Anthropic(api_key=os.environ[KEY[p]], max_retries=2)
            elif p == "gemini":
                from google import genai

                _clients[p] = genai.Client(api_key=os.environ[KEY[p]])
            else:
                from groq import Groq

                _clients[p] = Groq(api_key=os.environ[KEY[p]])
        return _clients[p]


# ------------------------------------------------------------------ usage tracking
# Every call is logged with tokens, cost, time, retries and errors, and tagged with the board or chat it was for,
# so the app can show cost per board, cost per chat answer, cache hit rate and failure rate.
_tag: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar("llm_tag", default=None)
_tls = threading.local()  # retries counted on this thread since the last logged call


@contextmanager
def tagged(**labels: Any) -> Iterator[None]:
    """Attribute every AI call made inside the block to a board, a chat and the feature that made it
    (``board=``, ``session=``, ``feature=``: extraction, assistant, expert panel, validation, guardrail, ...)."""
    current = dict(_tag.get() or {})
    current.update({k: v for k, v in labels.items() if v is not None})
    token = _tag.set(current)
    try:
        yield
    finally:
        _tag.reset(token)


def submit(executor: cf.Executor, fn: Callable[..., Any], *args: Any) -> cf.Future:
    """``executor.submit`` that keeps the caller's tags, so AI calls made in worker threads are attributed too."""
    return executor.submit(contextvars.copy_context().run, fn, *args)


def _log(model, t0, tin=0, tout=0, kind="", cached=False, error=None):
    retries, _tls.retries = getattr(_tls, "retries", 0), 0
    tags = _tag.get() or {}
    if cached or error:  # no tokens billed; 0 for priced models so totals add up
        cost = 0.0 if prices.rate(model) is not None else None
    else:
        cost = prices.cost_usd(model, tin, tout)
    e = dict(
        t=time.time(),
        model=model,
        kind=kind,
        seconds=round(time.time() - t0, 2),
        tokens_in=tin,
        tokens_out=tout,
        cost_usd=round(cost, 5) if cost is not None else None,
        cached=cached,
        error=error,
        retries=retries,
        board=tags.get("board"),
        session=tags.get("session"),
        feature=tags.get("feature") or ("extraction" if kind == "vision" else "assistant"),
        username=actor.user(),
        request_id=actor.request_id(),
    )
    with _lock:
        LOG.append(e)
        del LOG[:-500]
    return e


def drain_log():
    """Return the AI calls logged since the last drain and clear the in-memory log."""
    with _lock:
        rows, LOG[:] = list(LOG), []
    return rows


def _retry(fn, tries=5):
    for i in range(tries):
        try:
            return fn()
        except Exception as e:
            s = str(e).lower()
            busy = any(
                k in s
                for k in ("429", "rate", "overloaded", "529", "503", "500", "timeout", "timed out", "unavailable")
            )
            if i < tries - 1 and busy and "per day" not in s:
                _tls.retries = getattr(_tls, "retries", 0) + 1
                time.sleep(min(60, 4 * 2**i))
                continue
            raise


def _jpeg(img, max_side=1568):
    im = img.convert("RGB").copy()
    im.thumbnail((max_side, max_side))
    b = io.BytesIO()
    im.save(b, "JPEG", quality=90)
    return b.getvalue()


def _cache_path(key):
    d = os.path.join(config.store_dir(), "llm_cache")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, key + ".json")


def _log_failures(kind: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Decorator: a call that raises is logged with its error (and no cost) before the error is passed on."""

    def wrap(fn: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(fn)
        def call(model, *args, **kwargs):
            t0 = time.time()
            try:
                return fn(model, *args, **kwargs)
            except Exception as e:
                _log(model, t0, kind=kind, error=f"{type(e).__name__}: {e}"[:300])
                raise

        return call

    return wrap


# ------------------------------------------------------------------ vision: image + prompt -> text
@_log_failures("vision")
def vision(model, img, prompt, meta=None, max_tokens=16000, cache=True, json_out=True):
    """Ask a vision model about an image. Retried on rate limits, cached by image + prompt + model, and logged.

    ``meta`` is passed only to the stand-in model (tests / demo). ``json_out=False`` asks Gemini for plain text
    (it is told to answer in JSON otherwise). Returns the model's text.
    """
    p = provider(model)
    t0 = time.time()
    if p == "fake":
        if not _fake["vision"]:
            raise RuntimeError("no stand-in vision model set")
        out = _fake["vision"](img, prompt, meta or {})
        _log(model, t0, kind="vision")
        return out
    if not available(model):
        raise RuntimeError(f"{KEY[p]} is not set (needed for {model}). Put it in the .env file.")
    data = _jpeg(img)
    key = hashlib.sha256(data + prompt.encode() + model.encode()).hexdigest()[:32]
    cp = _cache_path(key)
    if cache and os.path.exists(cp):
        _log(model, t0, kind="vision", cached=True)
        return read_json(cp)["text"]
    if p == "anthropic":
        c = _client(p)
        r = _retry(
            lambda: c.messages.create(
                model=model,
                max_tokens=max_tokens,
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "image",
                                "source": {
                                    "type": "base64",
                                    "media_type": "image/jpeg",
                                    "data": base64.b64encode(data).decode(),
                                },
                            },
                            {"type": "text", "text": prompt},
                        ],
                    }
                ],
            )
        )
        text = "".join(b.text for b in r.content if getattr(b, "type", "") == "text")
        _log(model, t0, r.usage.input_tokens, r.usage.output_tokens, "vision")
    elif p == "gemini":
        from google.genai import types

        c = _client(p)
        r = _retry(
            lambda: c.models.generate_content(
                model=model,
                contents=[types.Part.from_bytes(data=data, mime_type="image/jpeg"), prompt],
                config=types.GenerateContentConfig(
                    response_mime_type="application/json" if json_out else "text/plain",
                    temperature=0.2,
                    max_output_tokens=max_tokens,
                ),
            )
        )
        text = r.text or ""
        u = getattr(r, "usage_metadata", None)
        _log(
            model, t0, getattr(u, "prompt_token_count", 0) or 0, getattr(u, "candidates_token_count", 0) or 0, "vision"
        )
    else:
        c = _client(p)
        r = _retry(
            lambda: c.chat.completions.create(
                model=model,
                temperature=0.2,
                max_tokens=min(max_tokens, 8000),
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
                            {
                                "type": "image_url",
                                "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(data).decode()},
                            },
                        ],
                    }
                ],
            )
        )
        text = r.choices[0].message.content or ""
        _log(model, t0, r.usage.prompt_tokens, r.usage.completion_tokens, "vision")
    if cache:
        write_json(cp, {"model": model, "text": text})
    return text


def parse_json(text, want=list):
    """Pull a JSON list/object out of model text (also repairs output that was cut off)."""
    text = text or ""
    if want is list:
        m = re.search(r"\[.*", text, re.S)
        if not m:
            return []
        s = m.group(0)
        try:
            return json.loads(s[: s.rfind("]") + 1])
        except Exception:
            pass
        k = s.rfind("}")
        while k != -1:
            try:
                return json.loads(s[: k + 1] + "]")
            except Exception:
                k = s.rfind("}", 0, k)
        return []
    m = re.search(r"\{.*\}", text, re.S)
    try:
        return json.loads(m.group(0)) if m else {}
    except Exception:
        return {}


# ------------------------------------------------------------------ agent: tool-calling chat
@_log_failures("chat")
def run_agent(model, system, history, user_msg, tools, execute, max_steps=5, image=None):
    """tools: [(name, description, json-schema properties, required)]; execute(name, args) -> text.
    Returns (final_text, [tool results text]). Works with Claude (Anthropic tools) and Groq (OpenAI tools)."""
    p = provider(model)
    results = []
    t0 = time.time()
    if p == "fake":
        out = _fake["chat"](system, history + [{"role": "user", "content": user_msg}], tools)
        for name, args in out.get("calls", []):
            results.append(execute(name, args))
        _log(model, t0, kind="chat")
        return out.get("text", ""), results
    if not available(model):
        raise RuntimeError(f"{KEY[p]} is not set")
    c = _client(p)
    if p == "anthropic":
        tdefs = [
            {"name": n, "description": d, "input_schema": {"type": "object", "properties": pr, "required": rq}}
            for n, d, pr, rq in tools
        ]
        first = [{"type": "text", "text": user_msg}]
        if image is not None:
            first.insert(
                0,
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": "image/jpeg",
                        "data": base64.b64encode(_jpeg(image, 1200)).decode(),
                    },
                },
            )
        msgs = [{"role": h["role"], "content": h["content"]} for h in history] + [{"role": "user", "content": first}]
        tin = tout = 0
        for _ in range(max_steps):
            r = _retry(
                lambda: c.messages.create(model=model, max_tokens=2500, system=system, tools=tdefs, messages=msgs)
            )
            tin += r.usage.input_tokens
            tout += r.usage.output_tokens
            calls = [b for b in r.content if b.type == "tool_use"]
            if not calls:
                _log(model, t0, tin, tout, "chat")
                return "".join(b.text for b in r.content if b.type == "text"), results
            msgs.append(
                {
                    "role": "assistant",
                    "content": [
                        {"type": "text", "text": b.text}
                        if b.type == "text"
                        else {"type": "tool_use", "id": b.id, "name": b.name, "input": b.input or {}}
                        for b in r.content
                        if b.type in ("text", "tool_use")
                    ],
                }
            )
            outs = []
            for b in calls:
                res = execute(b.name, b.input or {})
                results.append(res)
                outs.append({"type": "tool_result", "tool_use_id": b.id, "content": res[:8000]})
            msgs.append({"role": "user", "content": outs})
        _log(model, t0, tin, tout, "chat")
        return "", results
    # Groq / OpenAI-style
    tdefs = [
        {
            "type": "function",
            "function": {
                "name": n,
                "description": d,
                "parameters": {"type": "object", "properties": pr, "required": rq},
            },
        }
        for n, d, pr, rq in tools
    ]
    msgs = [{"role": "system", "content": system}] + history + [{"role": "user", "content": user_msg}]
    tin = tout = 0
    for _ in range(max_steps):
        r = _retry(
            lambda: c.chat.completions.create(
                model=model, messages=msgs, tools=tdefs, tool_choice="auto", temperature=0.1
            )
        )
        usage = getattr(r, "usage", None)
        tin += getattr(usage, "prompt_tokens", 0) or 0
        tout += getattr(usage, "completion_tokens", 0) or 0
        m = r.choices[0].message
        if not m.tool_calls:
            _log(model, t0, tin, tout, "chat")
            return m.content or "", results
        msgs.append(
            {
                "role": "assistant",
                "content": m.content or "",
                "tool_calls": [
                    {
                        "id": t.id,
                        "type": "function",
                        "function": {"name": t.function.name, "arguments": t.function.arguments},
                    }
                    for t in m.tool_calls
                ],
            }
        )
        for t in m.tool_calls:
            try:
                args = json.loads(t.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {}
            res = execute(t.function.name, args)
            results.append(res)
            msgs.append({"role": "tool", "tool_call_id": t.id, "content": res[:8000]})
    _log(model, t0, tin, tout, "chat")
    return "", results


@_log_failures("text")
def ask_text(model, system, user, max_tokens=700, kind="text"):
    """A plain text answer (no tools, no image) from any provider. Retried, logged and costed like every call."""
    p = provider(model)
    t0 = time.time()
    if p == "fake":
        out = _fake["chat"](system, [{"role": "user", "content": user}], []) if _fake["chat"] else {"text": ""}
        _log(model, t0, kind=kind)
        return out.get("text", "")
    if not available(model):
        raise RuntimeError(f"{KEY[p]} is not set")
    c = _client(p)
    if p == "anthropic":
        r = _retry(
            lambda: c.messages.create(
                model=model, max_tokens=max_tokens, system=system, messages=[{"role": "user", "content": user}]
            )
        )
        _log(model, t0, r.usage.input_tokens, r.usage.output_tokens, kind)
        return "".join(b.text for b in r.content if b.type == "text")
    if p == "gemini":
        from google.genai import types

        r = _retry(
            lambda: c.models.generate_content(
                model=model,
                contents=[user],
                config=types.GenerateContentConfig(system_instruction=system, max_output_tokens=max_tokens),
            )
        )
        u = getattr(r, "usage_metadata", None)
        _log(model, t0, getattr(u, "prompt_token_count", 0) or 0, getattr(u, "candidates_token_count", 0) or 0, kind)
        return r.text or ""
    r = _retry(
        lambda: c.chat.completions.create(
            model=model,
            max_tokens=max_tokens,
            temperature=0.2,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
        )
    )
    usage = getattr(r, "usage", None)
    _log(model, t0, getattr(usage, "prompt_tokens", 0) or 0, getattr(usage, "completion_tokens", 0) or 0, kind)
    return r.choices[0].message.content or ""


def ask_json(model, prompt, img=None):
    """A short question that must come back as a JSON object (quick checks)."""
    if img is not None:
        return parse_json(vision(model, img, prompt, max_tokens=600), dict)
    return _ask_text_json(model, prompt)


@_log_failures("check")
def _ask_text_json(model, prompt):
    p = provider(model)
    t0 = time.time()
    if p == "anthropic":
        r = _retry(
            lambda: _client(p).messages.create(
                model=model, max_tokens=600, messages=[{"role": "user", "content": prompt}]
            )
        )
        _log(model, t0, r.usage.input_tokens, r.usage.output_tokens, "check")
        return parse_json("".join(b.text for b in r.content if b.type == "text"), dict)
    raise RuntimeError("ask_json without an image needs a Claude model")
