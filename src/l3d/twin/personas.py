"""Expert personas: ask a question about the board and hear from a thermal engineer, a manufacturing engineer and a
reliability engineer, each looking only at the facts of their own field, then a short combined view.

Every persona answers from facts computed on the board (temperatures, gaps, heights, health). With a chat model
configured, the model writes each answer from those facts; without one, a rule-based answer is built from the same
facts, so the feature always works and never invents numbers.
"""

from __future__ import annotations

import concurrent.futures as cf
import json
from typing import Any

from l3d.ai import llm

PERSONAS: dict[str, dict[str, str]] = {
    "thermal": dict(
        title="Thermal engineer",
        focus="temperatures, heat sources, hot spots, airflow and cooling",
        icon="🌡",
    ),
    "manufacturing": dict(
        title="Manufacturing engineer",
        focus="assembly, spacing between parts, part heights, edge parts and rework",
        icon="🛠",
    ),
    "reliability": dict(
        title="Reliability engineer",
        focus="thermal margins, expected life, parts at risk and uncertain identifications",
        icon="🛡",
    ),
}

SYSTEM = (
    "You are the {title} on a hardware review panel looking at a 3D model of a circuit board. Your field: "
    "{focus}. Answer the question ONLY from the facts given, in 3–5 short sentences: your verdict first, then the "
    "key numbers, then one concrete recommendation. Never invent numbers. Say when a value is an estimate."
)


def facts(bom_rows: list[dict[str, Any]], totals: dict[str, Any], summary: dict[str, Any]) -> dict[str, dict]:
    """The facts each persona works from, computed from the board."""
    parts = [r for r in bom_rows if r["kind"] == "part"]
    hot = sorted((r for r in parts if r["temp_c"] is not None), key=lambda r: -(r["temp_c"] or 0))[:6]
    tight = sorted((r for r in parts if r["max_temp_c"] and r["temp_c"]), key=lambda r: r["max_temp_c"] - r["temp_c"])
    tall = sorted(parts, key=lambda r: -(r["h_mm"] or 0))[:5]
    weak = sorted((r for r in parts if r["health"] is not None), key=lambda r: r["health"])[:6]

    def brief(r: dict[str, Any], *keys: str) -> dict[str, Any]:
        return {"ref": r["ref"], "name": r["name"], **{k: r[k] for k in keys}}

    return dict(
        thermal=dict(
            hottest=[brief(r, "temp_c", "max_temp_c", "heat_w") for r in hot],
            smallest_margin=[brief(r, "temp_c", "max_temp_c") for r in tight[:4]],
            total_heat_w=totals["total_heat_w"],
            board_max_temp_c=summary.get("max_temp_c"),
            free_space_pct=summary.get("free_pct"),
            noisy=[brief(r, "noise_dba", "vibration") for r in parts if r["noise_dba"]][:5],
        ),
        manufacturing=dict(
            parts=totals["parts"],
            part_types=totals["types"],
            board_size_mm=summary.get("face_size_mm"),
            tallest=[brief(r, "h_mm") for r in tall],
            smallest_parts=sorted({f"{r['w_mm']:g}×{r['l_mm']:g} mm" for r in parts if (r["area_mm2"] or 99) < 4})[:5],
            free_space_pct=summary.get("free_pct"),
        ),
        reliability=dict(
            weakest=[brief(r, "health", "temp_c", "max_temp_c") for r in weak],
            at_risk=totals["at_risk"],
            uncertain_parts=sum(1 for r in parts if (r["confidence"] or 1) < 0.5 and r["source_kind"] == "ai"),
        ),
    )


def _rule_based(key: str, f: dict[str, Any]) -> str:
    """An answer built from the facts alone (no AI model needed)."""
    if key == "thermal":
        if not f["hottest"]:
            return "No temperature estimates available for this PCB."
        h = f["hottest"][0]
        tight = f["smallest_margin"][0] if f["smallest_margin"] else None
        tight_txt = (
            f" Smallest margin: {tight['ref']} {tight['name']} at {tight['temp_c']:g} °C against a {tight['max_temp_c']:g} °C rating."
            if tight
            else ""
        )
        return (
            f"Hottest part: {h['ref']} {h['name']} at about {h['temp_c']:g} °C; the PCB dissipates about "
            f"{f['total_heat_w']:g} W in total (estimates).{tight_txt} Keep airflow over the hottest zone and avoid "
            "placing heat-sensitive parts next to it."
        )
    if key == "manufacturing":
        tall = f["tallest"][0] if f["tallest"] else None
        return (
            f"{f['parts']} parts of {f['part_types']} types on a "
            f"{f['board_size_mm'][0]:g} × {f['board_size_mm'][1]:g} mm PCB, {f['free_space_pct']}% available area."
            + (
                f" Tallest: {tall['ref']} {tall['name']} at {tall['h_mm']:g} mm, so check case clearance."
                if tall
                else ""
            )
            + (
                f" Smallest footprints: {', '.join(f['smallest_parts'])}: fine-pitch placement."
                if f["smallest_parts"]
                else ""
            )
        )
    weak = f["weakest"][0] if f["weakest"] else None
    return (
        f"{f['at_risk']} part(s) flagged at risk."
        + (f" Weakest: {weak['ref']} {weak['name']} with health {weak['health']}/100." if weak else "")
        + (
            f" {f['uncertain_parts']} parts are uncertain identifications: confirm them before relying on their numbers."
            if f["uncertain_parts"]
            else ""
        )
    )


def _ask_model(model: str, key: str, question: str, f: dict[str, Any]) -> str:
    persona = PERSONAS[key]
    system = SYSTEM.format(title=persona["title"], focus=persona["focus"])
    user = f"Facts (JSON): {json.dumps(f, default=float)}\n\nQuestion: {question}"
    text = llm.ask_text(model, system, user, kind="persona")
    return text.strip() or _rule_based(key, f)


def panel(
    question: str, f: dict[str, dict], which: list[str] | None = None, model: str | None = None
) -> dict[str, Any]:
    """Every chosen persona's answer to ``question`` plus a combined view."""
    keys = [k for k in (which or list(PERSONAS)) if k in PERSONAS]
    use_model = model if model and llm.available(model) and llm.provider(model) != "fake" else None
    answers: dict[str, str] = {}
    if use_model:
        with cf.ThreadPoolExecutor(max_workers=len(keys) or 1) as ex:
            futures = {k: llm.submit(ex, _ask_model, use_model, k, question, f[k]) for k in keys}
            for k, fut in futures.items():
                try:
                    answers[k] = fut.result()
                except Exception:  # one persona failing must not sink the panel
                    answers[k] = _rule_based(k, f[k])
    else:
        answers = {k: _rule_based(k, f[k]) for k in keys}
    out = [dict(key=k, title=PERSONAS[k]["title"], icon=PERSONAS[k]["icon"], answer=answers[k]) for k in keys]
    return dict(
        question=question,
        answers=out,
        by=use_model or "built-in rules (no chat model configured)",
        combined=_combine(f, keys),
    )


def _combine(f: dict[str, dict], keys: list[str]) -> str:
    """One line per field that needs action, most urgent first."""
    actions = []
    th = f["thermal"]
    if "thermal" in keys and th["smallest_margin"]:
        t = th["smallest_margin"][0]
        if t["max_temp_c"] - t["temp_c"] < 15:
            actions.append(f"Cool {t['ref']} ({t['max_temp_c'] - t['temp_c']:.0f} °C margin)")
    if "reliability" in keys and f["reliability"]["uncertain_parts"]:
        actions.append(f"Confirm {f['reliability']['uncertain_parts']} uncertain parts")
    return "; ".join(actions) + "." if actions else "No urgent actions from the panel."
