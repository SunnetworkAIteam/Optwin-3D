"""Overlay layers drawn on top of the 3D twin (like the projected data on MIT's city table).

Each layer is a transparent PNG covering the board face plus a colour per part, so the viewer can paint both the
board surface and the part blocks. Layers:

    heat     estimated temperature (°C)           height   how tall each part stands (mm)
    free     free board space, by distance to the nearest part (mm)
    noise    estimated sound level from fans, chokes and coils (dBA)
    health   each part's health score (0–100)
"""

from __future__ import annotations

import io
from collections.abc import Callable
from typing import Any

import numpy as np
from matplotlib import colormaps
from PIL import Image
from scipy import ndimage as ndi

from l3d.twin import characteristics

MAX_SIDE_PX = 640
ALPHA = 170  # layer opacity on the board surface (0–255)
NOISE_REF_M = 0.3  # characteristics give dBA at 30 cm

LAYERS: dict[str, dict[str, Any]] = {
    "heat": dict(title="Heat", unit="°C", cmap="turbo", range=(25.0, 95.0), note="estimated, not a thermal simulation"),
    "height": dict(title="Height", unit="mm", cmap="viridis", range=(0.0, 40.0), note="part heights"),
    "free": dict(title="Free space", unit="mm to nearest part", cmap="Greens", range=(0.0, 15.0), note="room to place parts"),
    "noise": dict(title="Sound", unit="dBA", cmap="magma", range=(0.0, 45.0), note="estimated from typical part noise"),
    "health": dict(title="Health", unit="score", cmap="RdYlGn", range=(0.0, 100.0), note="thermal margin, life, certainty"),
}  # fmt: skip


def _hex(rgba: Any) -> str:
    return "#{:02x}{:02x}{:02x}".format(*(int(round(v * 255)) for v in rgba[:3]))


def _colour_fn(name: str) -> Callable[[float | None], str | None]:
    spec = LAYERS[name]
    cmap = colormaps[spec["cmap"]]
    lo, hi = spec["range"]

    def colour(v: float | None) -> str | None:
        if v is None:
            return None
        return _hex(cmap(float(np.clip((v - lo) / (hi - lo), 0, 1))))

    return colour


def legend(name: str) -> dict[str, Any]:
    """Title, unit, value range and gradient stops of a layer, for the on-screen legend."""
    spec = LAYERS[name]
    cmap = colormaps[spec["cmap"]]
    return dict(
        name=name,
        title=spec["title"],
        unit=spec["unit"],
        range=list(spec["range"]),
        note=spec["note"],
        stops=[_hex(cmap(x)) for x in np.linspace(0, 1, 7)],
    )


def _grid(name: str, a: dict[str, Any], z: dict[str, np.ndarray]) -> np.ndarray:
    """The layer's values on the board grid (NaN = nothing to draw)."""
    labels, region = z["labels"], z["region"]
    px = a["face"]["px_mm"]
    comps = a["components"]
    if name == "heat":
        k = a["heat"]["step"]
        T = np.asarray(z["heat"], float)
        grid = np.kron(T, np.ones((k, k)))[: labels.shape[0], : labels.shape[1]]
        pad = np.full(labels.shape, np.nan)
        pad[: grid.shape[0], : grid.shape[1]] = grid
        return pad
    if name == "height":
        lut = np.zeros(int(labels.max()) + 1)
        for c in comps:
            lut[c["id"]] = max(0.0, c["height_mm"])
        grid = lut[labels]
        grid[labels == 0] = np.nan
        return grid
    if name == "free":
        dist = ndi.distance_transform_edt(labels == 0) * px
        dist[(labels > 0) | ~region] = np.nan
        return dist
    if name == "noise":
        energy = np.zeros(labels.shape)
        rr, cc = np.mgrid[0 : labels.shape[0], 0 : labels.shape[1]]
        for c in comps:
            level = characteristics.of_type(c["type"]).get("noise_dba")
            if not level:
                continue
            d_m = np.maximum(np.hypot(rr - c["row"], cc - c["col"]) * px / 1000, 0.01)
            energy += 10 ** ((level + 20 * np.log10(NOISE_REF_M / np.maximum(d_m, NOISE_REF_M / 4))) / 10)
        grid = np.where(energy > 0, 10 * np.log10(np.maximum(energy, 1e-12)), np.nan)
        grid[~region] = np.nan
        return grid
    if name == "health":
        lut = np.full(int(labels.max()) + 1, np.nan)
        for c in comps:
            char = characteristics.of_type(c["type"])
            lut[c["id"]] = characteristics.health(char, c.get("temp_est_c"), c.get("type_confidence"))["score"]
        lut[0] = np.nan
        return lut[labels]
    raise KeyError(name)


def part_values(name: str, a: dict[str, Any]) -> dict[int, float | None]:
    """The layer's value for every part (used to colour the part blocks and in hover labels)."""
    out: dict[int, float | None] = {}
    for c in a["components"]:
        char = characteristics.of_type(c["type"])
        if name == "heat":
            out[c["id"]] = c.get("temp_est_c")
        elif name == "height":
            out[c["id"]] = round(max(0.0, c["height_mm"]), 2)
        elif name == "noise":
            out[c["id"]] = char.get("noise_dba")
        elif name == "health":
            out[c["id"]] = characteristics.health(char, c.get("temp_est_c"), c.get("type_confidence"))["score"]
        else:
            out[c["id"]] = c.get("nearest_gap_mm")
    return out


def render(name: str, a: dict[str, Any], z: dict[str, np.ndarray]) -> bytes:
    """The layer as a transparent PNG covering the whole board face (row 0 = top of the face)."""
    spec = LAYERS[name]
    grid = _grid(name, a, z)
    lo, hi = spec["range"]
    step = max(1, int(np.ceil(max(grid.shape) / MAX_SIDE_PX)))
    small = grid[::step, ::step]
    rgba = (colormaps[spec["cmap"]](np.clip((np.nan_to_num(small, nan=lo) - lo) / (hi - lo), 0, 1)) * 255).astype(
        np.uint8
    )
    rgba[..., 3] = np.where(np.isfinite(small), ALPHA, 0)
    buf = io.BytesIO()
    Image.fromarray(rgba, "RGBA").save(buf, "PNG", optimize=True)
    return buf.getvalue()


def describe(name: str, a: dict[str, Any]) -> dict[str, Any]:
    """Legend plus the per-part values and colours of a layer."""
    colour = _colour_fn(name)
    values = part_values(name, a)
    return dict(
        legend(name),
        parts={str(k): dict(value=v, colour=colour(v)) for k, v in values.items()},
    )
