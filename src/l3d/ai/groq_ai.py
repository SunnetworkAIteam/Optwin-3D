"""Groq (LLM) part of the advisor.

Two jobs:
  understand(question)  free text -> action JSON (add / move / resize / remove / free, part, target, size, side, near)
  reason(result)        reads ALL the measured facts (components, free spots, heat, every checked option) and gives
                        an engineer's answer: yes/no, best option and why, risks, fixes. It must use only the numbers
                        it is given, and it says whether it agrees with the calculated result.
The checks themselves (space, gap, heat, rules) are always calculated by advisor.py; Groq never invents them.

Key: set GROQ_API_KEY in the environment, or put a line GROQ_API_KEY=... in a file called .env in the project folder.
Model: openai/gpt-oss-120b by default (set GROQ_MODEL to change, e.g. llama-3.3-70b-versatile).
"""

import json
import os
import re

from l3d import config

DEFAULT_MODEL = "openai/gpt-oss-120b"
FALLBACK_MODEL = "llama-3.3-70b-versatile"
_client = None


def available():
    """True when a Groq key is configured."""
    config.load_env()
    return bool(os.environ.get("GROQ_API_KEY"))


def client():
    """The Groq client (or a test stand-in set with set_client)."""
    global _client
    if _client is None:
        from groq import Groq

        _client = Groq(api_key=os.environ["GROQ_API_KEY"])
    return _client


def set_client(c):
    """Use a stand-in client (tests)."""
    global _client
    _client = c


def model():
    """The Groq model to use (``GROQ_MODEL`` or the default)."""
    return os.environ.get("GROQ_MODEL", DEFAULT_MODEL)


def chat_json(system, user, temperature=0.1):
    """Ask for a JSON answer; retry on the fallback model; pull JSON out of the text if needed."""
    last = None
    for mdl in dict.fromkeys([model(), FALLBACK_MODEL]):
        try:
            r = client().chat.completions.create(
                model=mdl,
                temperature=temperature,
                messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                response_format={"type": "json_object"},
            )
            text = r.choices[0].message.content
            try:
                return json.loads(text), mdl
            except json.JSONDecodeError:
                m = re.search(r"\{.*\}", text, re.S)
                if m:
                    return json.loads(m.group(0)), mdl
                raise
        except Exception as e:  # try the next model, then give up
            last = e
    raise RuntimeError(f"Groq call failed: {type(last).__name__}: {last}")


# ------------------------------------------------------------------ 1. understand the question
def understand(question, comps, lib_types):
    """Turn a free-text layout question into an action dict, using only the board's component ids and known types."""
    system = (
        "You turn a hardware layout question about a scanned circuit board into a JSON action. "
        "Use ONLY the component ids and part types given. Reply with JSON only."
    )
    listing = [
        {
            "id": c["id"],
            "type": c["type"],
            "size_mm": [c["width_mm"], c["length_mm"]],
            "x_mm": c["x_mm"],
            "y_mm": c["y_mm"],
        }
        for c in comps
    ]
    user = (
        f"Question: {question!r}\nComponents on the board: {json.dumps(listing)}\nPart types that can be added: {list(lib_types)}\n"
        "Return JSON with keys: action (one of free, add, move, resize, remove), type (part type or null), "
        "target (component id or null; for move/resize/remove pick the component the user means), "
        "scale (e.g. 0.7 for 30% smaller, 1.2 for 20% bigger, or null), new_size ([w, h] in mm or null), "
        "near (part type or null), side (left, right, top, bottom, centre, corner, edge or null), count (integer, default 1). "
        "'replace X with a smaller one' = resize with scale 0.7 unless a size is given."
    )
    out, mdl = chat_json(system, user, temperature=0)
    return out, mdl


# ------------------------------------------------------------------ 2. reason over the measured facts
def facts(res, L):
    """Everything Groq is allowed to use: measured, calculated, and the rules."""
    comps = [
        {
            k: c.get(k)
            for k in (
                "id",
                "type",
                "shape",
                "width_mm",
                "length_mm",
                "height_mm",
                "area_mm2",
                "x_mm",
                "y_mm",
                "nearest_gap_mm",
                "edge_gap_mm",
                "heat_w",
                "temp_est_c",
            )
        }
        for c in L.comps
    ]
    spots = [
        {k: s.get(k) for k in ("id", "w_mm", "h_mm", "x_mm", "y_mm", "fits")}
        | {"temp_c": round(L.temp((s["rect_px"][0] + s["rect_px"][1]) / 2, (s["rect_px"][2] + s["rect_px"][3]) / 2), 1)}
        for s in L.a.get("free_spots", [])
    ]
    opts = [
        {
            "rank": o["rank"],
            "x_mm": o["x_mm"],
            "y_mm": o["y_mm"],
            "size_mm": [o["w_mm"], o["h_mm"]],
            "temp_now_c": o["temp_now_c"],
            "temp_after_c": o["temp_after_c"],
            "gap_mm": o["gap_mm"],
            "edge_mm": o["edge_mm"],
            "checks": [{"check": c[0], "result": c[1], "detail": c[2]} for c in o["checks"]],
        }
        for o in res.get("options", [])
    ]
    s = L.s
    return {
        "device": s["device"],
        "face": s["main_face"],
        "face_size_mm": s["face_size_mm"],
        "free_space_pct": s["free_pct"],
        "free_area_mm2": s["free_area_mm2"],
        "rules": {
            k: L.rules[k]
            for k in ("warn_temp_c", "max_board_temp_c", "ambient_c", "solder_gap_mm_board", "board_edge_keepout_mm")
        },
        "components": comps,
        "free_spots": spots,
        "question": res["question"],
        "understood_as": res["action"],
        "calculated_result": {
            "verdict": res["verdict"],
            "reasons": res.get("reasons", []),
            "options": opts,
            "resize": res.get("resize"),
        },
    }


def reason(res, L):
    """An engineer's written answer from the measured facts of a checked result (never invents numbers)."""
    system = (
        "You are a senior PCB layout and thermal engineer reviewing a board that was measured from a 3D scan. "
        "Answer the user's question using ONLY the numbers in the facts (components, free spots, estimated temperatures, "
        "checked options, rules). Never invent parts, sizes or temperatures. Temperatures are rough estimates. "
        "Think through: space and clearance, heat (now and after; smaller parts with the same power run hotter), "
        "cooling (edges, airflow, heatsink), electrical placement (ports/SIM at an edge, decoupling capacitors near chips, "
        "antenna connectors near the radio and away from inductors, hot parts away from heat-sensitive ones), "
        "and assembly (solder gaps). Reply with JSON only."
    )
    user = (
        "Facts:\n"
        + json.dumps(facts(res, L), default=str)
        + "\n\nReturn JSON with keys: answer (yes | no | possible with changes), recommendation (one or two sentences), "
        "best_option (rank number or null), reasoning (list of short points, each naming the numbers it uses: "
        "space, heat, cooling, electrical, assembly), risks (list), fixes (list of concrete actions), "
        "agrees_with_calculation (true/false), disagreement (why, or null)."
    )
    out, mdl = chat_json(system, user, temperature=0.1)
    out["model"] = mdl
    return out
