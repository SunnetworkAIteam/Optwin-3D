"""Physical characteristics of each part: heat, sound, vibration, thermal margin, expected life and a health score.

Values come from ``config/characteristics.json`` (typical values per part type) combined with the board's own
analysis (estimated temperature, heat). They are planning estimates, and every number says where it came from.
"""

from __future__ import annotations

import functools
import math
import os
from typing import Any

from l3d import config
from l3d.jsonio import read_json

CHARACTERISTICS_FILE = os.path.join(config.CONFIG_DIR, "characteristics.json")
HOURS_PER_YEAR = 24 * 365
LIFE_DOUBLING_C = 10.0  # Arrhenius rule of thumb: every 10 °C cooler doubles an electrolytic capacitor's life


@functools.lru_cache(maxsize=1)
def _table(mtime: float) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    data = read_json(CHARACTERISTICS_FILE)
    return data.get("_default", {}), data.get("types", {})


def of_type(part_type: str) -> dict[str, Any]:
    """Typical characteristics of a part type (defaults filled in)."""
    default, types = _table(os.path.getmtime(CHARACTERISTICS_FILE))
    return {**default, **types.get(part_type, {})}


def expected_life_years(char: dict[str, Any], temp_c: float | None) -> float | None:
    """Years of continuous running before wear-out, for parts that age with heat (else ``None``)."""
    hours, rated_c = char.get("life_hours"), char.get("life_rated_c")
    if not hours or rated_c is None or temp_c is None:
        return None
    return round(hours * 2 ** ((rated_c - temp_c) / LIFE_DOUBLING_C) / HOURS_PER_YEAR, 1)


def health(char: dict[str, Any], temp_c: float | None, confidence: float | None) -> dict[str, Any]:
    """A 0–100 health score with the reasons behind it.

    Starts at 100 and loses points for a small thermal margin, a short expected life and an uncertain
    identification (which makes every other number less trustworthy).
    """
    score, reasons = 100.0, []
    limit = char.get("max_temp_c")
    margin = None
    if limit is not None and temp_c is not None:
        margin = round(limit - temp_c, 1)
        if margin < 0:
            score -= 60
            reasons.append(f"runs {abs(margin):g} °C above its {limit:g} °C rating")
        elif margin < 10:
            score -= 30
            reasons.append(f"only {margin:g} °C below its {limit:g} °C rating")
        elif margin < 20:
            score -= 10
            reasons.append(f"{margin:g} °C thermal margin")
    life = expected_life_years(char, temp_c)
    if life is not None:
        if life < 3:
            score -= 30
            reasons.append(f"expected life about {life:g} years at this temperature")
        elif life < 7:
            score -= 12
            reasons.append(f"expected life about {life:g} years")
    if confidence is not None and confidence < 0.6:
        score -= 10
        reasons.append("identification is uncertain")
    score = max(0.0, min(100.0, score))
    level = "good" if score >= 80 else "watch" if score >= 55 else "risk"
    return dict(score=round(score), level=level, reasons=reasons, thermal_margin_c=margin, life_years=life)


def for_component(c: dict[str, Any], lib_type: dict[str, Any]) -> dict[str, Any]:
    """Everything physical about one analysed component, ready for the part page and the BOM."""
    char = of_type(c["type"])
    temp = c.get("temp_est_c")
    w, d = c["width_mm"], c["length_mm"]
    perimeter = c.get("perimeter_mm") or round(math.pi * (w + d) / 2 if c.get("shape") == "circle" else 2 * (w + d), 2)
    heat_w = c.get("heat_w") if c.get("heat_w") is not None else lib_type.get("heat_w", 0.0)
    return dict(
        heat_w=heat_w,
        heat_range_w=lib_type.get("heat_range"),
        heat_density_w_cm2=c.get("heat_density_w_cm2"),
        temp_c=temp,
        max_temp_c=char.get("max_temp_c"),
        noise_dba=char.get("noise_dba"),
        noise_source=char.get("noise_source"),
        vibration=char.get("vibration", "none"),
        vibration_source=char.get("vibration_source"),
        sensitive_to=char.get("sensitive_to", []),
        perimeter_mm=perimeter,
        footprint_mm2=c.get("area_mm2"),
        health=health(char, temp, c.get("type_confidence")),
        source="typical values for this component type (config/characteristics.json) + this PCB's thermal estimate",
    )
