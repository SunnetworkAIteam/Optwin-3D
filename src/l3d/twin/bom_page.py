"""The BOM page: every part with its identity (value, part number, maker, description, package, mounting, pins),
size, placement (position, zone, rotation), cost (unit and line), heat, sound, vibration, health and flags; zone
totals; identical parts grouped into one line; exports (CSV, Excel, pick-and-place, JSON) and import of a part list.

Unit costs are typical planning prices per part type (``config/part_costs.json``) until someone enters a real
price, which then wins and is marked as yours.

Edits made on the page are stored per board and always win over detected values. Every value carries where it
came from, so nobody mistakes an estimate for a datasheet number.
"""

from __future__ import annotations

import csv
import functools
import io
import json
import os
import re
from collections import OrderedDict
from typing import Any

from l3d import config
from l3d.analysis import bom as bom_mod
from l3d.storage import store
from l3d.twin import characteristics, parts_db

EDITABLE = ("mpn", "manufacturer", "notes", "qty", "value", "package", "mounting", "pins", "rotation", "unit_cost")
INT_FIELDS = ("qty", "pins", "rotation")
MONEY_FIELDS = ("unit_cost",)
COSTS_FILE = os.path.join(config.CONFIG_DIR, "part_costs.json")
FUNCTIONS_FILE = os.path.join(config.CONFIG_DIR, "part_functions.json")
OTHER = "Other"
ZONE_ROWS = ("bottom", "middle", "top")
ZONE_COLS = ("left", "center", "right")
HOT_RATIO = 0.9  # a part running above 90 % of its rated temperature is flagged


# ------------------------------------------------------------------ identity details
# common chip-resistor / capacitor sizes (imperial code: length x width in mm)
_CHIP_SIZES = (("0201", 0.6, 0.3), ("0402", 1.0, 0.5), ("0603", 1.6, 0.8), ("0805", 2.0, 1.25), ("1206", 3.2, 1.6),
               ("1210", 3.2, 2.5), ("2512", 6.4, 3.2))  # fmt: skip
_CHIP_TYPES = ("resistor", "capacitor", "led", "diode", "ferrite bead", "fuse")
_TYPE_PACKAGES = {
    "ram slot": "DIMM slot", "pcie x16 slot": "PCIe x16 slot", "pcie x1 slot": "PCIe x1 slot", "m.2 slot": "M.2 slot",
    "cmos battery": "CR2032 holder", "24-pin atx power connector": "ATX 24-pin", "cpu power connector": "EPS 8-pin",
    "sata port": "SATA 7-pin", "cpu socket": "CPU socket", "fan header": "4-pin header",
}  # fmt: skip
_VALUE = re.compile(
    r"(\d+(?:[.,]\d+)?\s?(?:[pnuµm]?F|[kKmM]?(?:Ω|ohm)|[µum]?H|V)\b|\b\d+[RKM]\d*\b|\bR\d+\b)", re.IGNORECASE
)


def _package(type_: str, w: float | None, l_: float | None) -> tuple[str | None, str | None]:
    """A likely package and where it came from, or (None, None) when it cannot be told from the photo."""
    if type_ in _TYPE_PACKAGES:
        return _TYPE_PACKAGES[type_], "from the part type"
    if type_ in _CHIP_TYPES and w and l_:
        a, b = max(w, l_), min(w, l_)
        code, da, db = min(_CHIP_SIZES, key=lambda c: abs(c[1] - a) + abs(c[2] - b))
        if abs(da - a) <= 0.35 * da and abs(db - b) <= 0.45 * db:
            return code, "estimated from the size"
    return None, None


def _value(marking: str | None) -> str | None:
    """A component value read from its marking (100uF, 16V, 10K, 4R7), if there is one."""
    found = _VALUE.findall(marking or "")
    return " ".join(dict.fromkeys(v.replace(" ", "") for v in found)) or None


def _rotation(w: float | None, l_: float | None) -> int:
    """0° when the part's long side runs along the board's X axis, 90° when it runs along Y."""
    return 90 if w and l_ and l_ > w * 1.15 else 0


@functools.lru_cache(maxsize=1)
def _cost_table(mtime: float) -> dict[str, float]:
    with open(COSTS_FILE, encoding="utf-8") as f:
        return {k.lower(): float(v) for k, v in json.load(f).get("types", {}).items() if v is not None}


@functools.lru_cache(maxsize=1)
def _function_table(mtime: float) -> tuple[dict[str, str], tuple[str, ...]]:
    with open(FUNCTIONS_FILE, encoding="utf-8") as f:
        doc = json.load(f)
    return {k.lower(): v for k, v in doc.get("types", {}).items()}, tuple(doc.get("order", []))


def function_of(part_type: str) -> str:
    """What a part type does on the PCB (Power, Memory, Cooling, ...), from ``config/part_functions.json``."""
    try:
        return _function_table(os.path.getmtime(FUNCTIONS_FILE))[0].get((part_type or "").lower(), OTHER)
    except OSError:
        return OTHER


def function_order() -> tuple[str, ...]:
    try:
        return _function_table(os.path.getmtime(FUNCTIONS_FILE))[1]
    except OSError:
        return ()


def typical_cost(part_type: str) -> float | None:
    """The typical unit cost of a part type in US$ (a planning estimate), or ``None`` when the table has none."""
    try:
        return _cost_table(os.path.getmtime(COSTS_FILE)).get((part_type or "").lower())
    except OSError:
        return None


def _cost(edit: Any, part_type: str, kind: str) -> tuple[float | None, str | None]:
    """The unit cost and where it came from: your price wins over the typical estimate; board features cost nothing."""
    if edit not in (None, ""):
        try:
            return round(float(edit), 4), "you"
        except (TypeError, ValueError):
            pass
    if kind != "part":
        return None, None
    est = typical_cost(part_type)
    return (est, "typical estimate") if est is not None else (None, None)


def _num_or(edit: Any, detected: Any) -> Any:
    if edit in (None, ""):
        return detected
    try:
        return int(edit)
    except (TypeError, ValueError):
        return detected


def _zone(x: float | None, y: float | None, size: list[float]) -> str:
    if x is None or y is None or not size or not size[0] or not size[1]:
        return "unplaced"
    col = ZONE_COLS[min(2, max(0, int(3 * x / size[0])))]
    row = ZONE_ROWS[min(2, max(0, int(3 * y / size[1])))]
    return f"{row} {col}"


def _risks(row: dict[str, Any]) -> list[str]:
    risks = []
    if row["max_temp_c"] and row["temp_c"] and row["temp_c"] >= HOT_RATIO * row["max_temp_c"]:
        risks.append(f"runs at {row['temp_c']:g} °C, close to its {row['max_temp_c']:g} °C rating")
    if row["confidence"] is not None and row["confidence"] < 0.5 and row["source_kind"] == "ai":
        risks.append("identification uncertain: verify in Capture & edit")
    return risks


def rows(analysis: dict[str, Any], bid: str, lib: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """Full BOM rows for the page."""
    base = bom_mod.rows(analysis)
    components = {c["id"]: c for c in analysis["components"]}
    edits = store.bom_edits(bid)
    size = analysis["summary"].get("face_size_mm") or [0, 0]
    out: list[dict[str, Any]] = []
    for r in base:
        c = components.get(r["id"]) if r["id"] is not None else None
        phys = characteristics.for_component(c, lib.get(c["type"], {})) if c else {}
        ident = parts_db.identify(c.get("marking") if c else None, r["type"])
        e = edits.get(r["id"], {}) if r["id"] is not None else {}
        source = r["source"] or ""
        pkg, pkg_src = _package(r["type"], r["w_mm"], r["l_mm"])
        unit_cost, cost_source = _cost(e.get("unit_cost"), r["type"], r["kind"])
        qty = int(e.get("qty", 1))
        if c is not None and c.get("mount") in ("-", ""):
            c = {**c, "mount": None}
        row = OrderedDict(
            no=r["no"],
            id=r["id"],
            ref=r["ref"],
            name=r["name"],
            type=r["type"],
            kind=r["kind"],
            side=r["side"],
            qty=qty,
            unit_cost=unit_cost,
            ext_cost=round(unit_cost * qty, 4) if unit_cost is not None else None,
            cost_source=cost_source,
            mpn=e.get("mpn") or ident.get("mpn"),
            manufacturer=e.get("manufacturer") or ident.get("manufacturer"),
            description=ident.get("description") or (lib.get(r["type"]) or {}).get("role"),
            value=e.get("value") or _value((c or {}).get("marking")),
            package=e.get("package") or pkg,
            package_source="you" if e.get("package") else pkg_src,
            mounting=e.get("mounting") or (c or {}).get("mount") or None,
            pins=_num_or(e.get("pins"), (c or {}).get("pins")),
            rotation=_num_or(e.get("rotation"), _rotation(r["w_mm"], r["l_mm"])),
            notes=e.get("notes", ""),
            w_mm=r["w_mm"],
            l_mm=r["l_mm"],
            h_mm=r["h_mm"],
            area_mm2=r["area_mm2"],
            perimeter_mm=phys.get("perimeter_mm"),
            x_mm=r["x_mm"],
            y_mm=r["y_mm"],
            zone=_zone(r["x_mm"], r["y_mm"], size),
            function=function_of(r["type"]) if r["kind"] == "part" else None,
            heat_w=phys.get("heat_w", r["heat_w"]),
            temp_c=r["temp_c"],
            max_temp_c=phys.get("max_temp_c"),
            noise_dba=phys.get("noise_dba"),
            vibration=phys.get("vibration", "none"),
            health=(phys.get("health") or {}).get("score"),
            marking=(c or {}).get("marking") or "",
            source=source,
            source_kind="you" if source == "you" else "file" if source == "model file" else "ai",
            confidence=r["confidence"],
            edited=sorted(e),
        )
        row["risks"] = _risks(row)
        out.append(row)
    return out


def summary(bom_rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Totals for the page header and the per-zone table."""
    parts = [r for r in bom_rows if r["kind"] == "part"]
    zones: dict[str, dict[str, Any]] = {}
    for r in parts:
        z = zones.setdefault(r["zone"], dict(zone=r["zone"], parts=0, heat_w=0.0, area_mm2=0.0, risks=0))
        z["parts"] += r["qty"]
        z["heat_w"] += (r["heat_w"] or 0) * r["qty"]
        z["area_mm2"] += (r["area_mm2"] or 0) * r["qty"]
        z["risks"] += bool(r["risks"])
    for z in zones.values():
        z.update(heat_w=round(z["heat_w"], 1), area_mm2=round(z["area_mm2"]))
    at_risk = [r for r in parts if r["risks"]]
    costed = [r for r in parts if r["ext_cost"] is not None]
    order = {name: i for i, name in enumerate(function_order())}
    funcs: dict[str, dict[str, Any]] = {}
    for r in parts:
        name = r.get("function") or OTHER
        fn = funcs.setdefault(name, dict(function=name, parts=0, types=set(), heat_w=0.0, cost=0.0, risks=0))
        fn["parts"] += r["qty"]
        fn["types"].add(r["type"])
        fn["heat_w"] += (r["heat_w"] or 0) * r["qty"]
        fn["cost"] += r["ext_cost"] or 0
        fn["risks"] += bool(r["risks"])
    for fn in funcs.values():
        fn.update(types=len(fn["types"]), heat_w=round(fn["heat_w"], 1), cost=round(fn["cost"], 2))
    noisy = [r for r in parts if r["noise_dba"]]
    return dict(
        lines=len(bom_rows),
        parts=sum(r["qty"] for r in parts),
        types=len({r["type"] for r in parts}),
        total_area_mm2=round(sum((r["area_mm2"] or 0) * r["qty"] for r in parts)),
        identified_share=round(sum(1 for r in parts if r["mpn"]) / len(parts), 3) if parts else None,
        total_heat_w=round(sum((r["heat_w"] or 0) * r["qty"] for r in parts), 1),
        total_cost=round(sum(r["ext_cost"] for r in costed), 2) if costed else None,
        costed_share=round(len(costed) / len(parts), 3) if parts else None,
        priced_by_you=sum(1 for r in parts if r["cost_source"] == "you"),
        loudest=max(noisy, key=lambda r: r["noise_dba"])["ref"] if noisy else None,
        at_risk=len(at_risk),
        risk_level="high" if len(at_risk) > 5 else "medium" if at_risk else "low",
        zones=sorted(zones.values(), key=lambda z: (z["zone"] == "unplaced", -z["heat_w"])),
        functions=sorted(funcs.values(), key=lambda f: order.get(f["function"], len(order))),
    )


def _line_key(r: dict[str, Any]) -> tuple[str, str, str]:
    """A BOM line across two PCBs or runs: the same part type with the same part number (or value) and package."""
    return (r["type"], (r["mpn"] or r["value"] or "").upper(), (r["package"] or "").upper())


def bom_diff(rows_a: list[dict[str, Any]], rows_b: list[dict[str, Any]]) -> dict[str, Any]:
    """BOM changes from A to B, line by line, the way a BOM redline reads: lines added, removed, or with a different
    quantity or cost. Each line carries both sides so the page can show "4 -> 6"."""

    def lines(rows: list[dict[str, Any]]) -> dict[tuple, dict[str, Any]]:
        out: dict[tuple, dict[str, Any]] = {}
        for r in rows:
            if r["kind"] != "part":
                continue
            ln = out.setdefault(_line_key(r), dict(type=r["type"], name=r["name"], mpn=r["mpn"], value=r["value"],
                                                   package=r["package"], function=r.get("function"), qty=0,
                                                   cost=None, refs=[]))  # fmt: skip
            ln["qty"] += r["qty"]
            ln["refs"].append(r["ref"])
            if r["ext_cost"] is not None:
                ln["cost"] = round((ln["cost"] or 0) + r["ext_cost"], 4)
        return out

    la, lb = lines(rows_a), lines(rows_b)
    changes = []
    for key in sorted(set(la) | set(lb), key=lambda k: (k[0], k[1], k[2])):
        a, b = la.get(key), lb.get(key)
        base = b or a
        assert base is not None
        if a and b and a["qty"] == b["qty"] and a["cost"] == b["cost"]:
            change = "same"
        elif not a:
            change = "added"
        elif not b:
            change = "removed"
        elif a["qty"] != b["qty"]:
            change = "quantity"
        else:
            change = "cost"
        changes.append(dict(
            change=change, type=base["type"], name=base["name"], mpn=base["mpn"], value=base["value"],
            package=base["package"], function=base["function"],
            qty_a=a["qty"] if a else 0, qty_b=b["qty"] if b else 0,
            cost_a=a["cost"] if a else None, cost_b=b["cost"] if b else None,
            refs_a=", ".join(a["refs"]) if a else "", refs_b=", ".join(b["refs"]) if b else "",
        ))  # fmt: skip
    count = {k: sum(1 for c in changes if c["change"] == k) for k in ("added", "removed", "quantity", "cost", "same")}
    total = lambda rows: round(sum(r["ext_cost"] or 0 for r in rows if r["kind"] == "part"), 2)  # noqa: E731
    return dict(
        changes=changes,
        count=count,
        cost_a=total(rows_a),
        cost_b=total(rows_b),
        parts_a=sum(r["qty"] for r in rows_a if r["kind"] == "part"),
        parts_b=sum(r["qty"] for r in rows_b if r["kind"] == "part"),
    )


def save_edit(bid: str, comp_id: int, field: str, value: Any) -> None:
    """Save one edited cell (validated)."""
    if field not in EDITABLE:
        raise ValueError(f"'{field}' cannot be edited. Editable: {', '.join(EDITABLE)}")
    if field in MONEY_FIELDS and value not in (None, ""):
        value = round(float(str(value).replace("$", "").replace(",", "").strip()), 4)
        if value < 0:
            raise ValueError("a cost cannot be negative")
    if field in INT_FIELDS and value not in (None, ""):
        value = int(value)
        if field == "qty" and value < 1:
            raise ValueError("quantity must be at least 1")
        if field == "pins" and value < 0:
            raise ValueError("pins cannot be negative")
        if field == "rotation":
            value %= 360
    if isinstance(value, str):
        value = value.strip()[:200]
    store.set_bom_edit(bid, comp_id, field, value)


# ------------------------------------------------------------------ identical parts on one line
def grouped(bom_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Identical parts (same type, part number or value, and package) merged into one line with a quantity and the
    list of references, the way BOMs are usually read. Board features (holes, openings) are left out."""
    groups: OrderedDict[tuple, dict[str, Any]] = OrderedDict()
    for r in bom_rows:
        if r["kind"] != "part":
            continue
        # same type, part number, value and package; without a known package, parts within 1 mm count as the same
        size_key = None if (r["mpn"] or r["package"]) else (round(r["w_mm"] or 0), round(r["l_mm"] or 0))
        key = (r["type"], r["mpn"] or "", r["value"] or "", r["package"] or "", size_key)
        g = groups.get(key)
        if g is None:
            groups[key] = g = dict(
                type=r["type"], name=r["name"], mpn=r["mpn"], manufacturer=r["manufacturer"], value=r["value"],
                description=r["description"], package=r["package"], mounting=r["mounting"], pins=r["pins"],
                w_mm=r["w_mm"], l_mm=r["l_mm"], h_mm=r["h_mm"], qty=0, refs=[], heat_w=0.0, comments=0, flagged=0,
                unit_cost=r["unit_cost"], cost_source=r["cost_source"], ext_cost=None, ids=[],
            )  # fmt: skip
        g["qty"] += r["qty"]
        if r["ext_cost"] is not None:
            g["ext_cost"] = round((g["ext_cost"] or 0) + r["ext_cost"], 4)
        if r["cost_source"] == "you":  # a price you entered on any of the identical parts counts for the line
            g["unit_cost"], g["cost_source"] = r["unit_cost"], "you"
        g["refs"].append(r["ref"])
        g["ids"].append(r["id"])
        g["heat_w"] = round(g["heat_w"] + (r["heat_w"] or 0) * r["qty"], 2)
        g["comments"] += r.get("comments", 0)
        g["flagged"] += 1 if r["risks"] else 0
    out = sorted(groups.values(), key=lambda g: (-g["qty"], g["type"]))
    for i, g in enumerate(out, start=1):
        g["no"] = i
        g["refs"] = ", ".join(g["refs"])
    return out


_GROUP_COLUMNS = ("no", "qty", "refs", "type", "value", "mpn", "manufacturer", "description", "package", "mounting",
                  "pins", "unit_cost", "ext_cost", "cost_source", "w_mm", "l_mm", "h_mm", "heat_w", "flagged",
                  "comments")  # fmt: skip


def as_grouped_csv(bom_rows: list[dict[str, Any]]) -> str:
    """The grouped BOM (one line per identical part) as CSV."""
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(_GROUP_COLUMNS), extrasaction="ignore")
    w.writeheader()
    for g in grouped(bom_rows):
        w.writerow(g)
    return buf.getvalue()


# ------------------------------------------------------------------ exports
_EXPORT_COLUMNS = (
    "no", "ref", "name", "type", "function", "qty", "value", "mpn", "manufacturer", "description", "package", "mounting", "pins",
    "unit_cost", "ext_cost", "cost_source", "w_mm", "l_mm", "h_mm", "area_mm2", "perimeter_mm", "x_mm", "y_mm", "rotation", "zone", "side", "heat_w",
    "temp_c", "max_temp_c", "noise_dba", "vibration", "health", "marking", "source", "confidence", "notes", "risks",
    "review_notes",
)  # fmt: skip


def _flat(r: dict[str, Any]) -> dict[str, Any]:
    return {k: ("; ".join(r[k]) if isinstance(r.get(k), list) else r.get(k)) for k in _EXPORT_COLUMNS}


def as_csv(bom_rows: list[dict[str, Any]]) -> str:
    """The full BOM as CSV."""
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(_EXPORT_COLUMNS))
    w.writeheader()
    for r in bom_rows:
        w.writerow(_flat(r))
    return buf.getvalue()


def as_pick_and_place(bom_rows: list[dict[str, Any]]) -> str:
    """Component positions in the common pick-and-place (CPL) format used by KiCad and assembly houses."""
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Designator", "Val", "Package", "Mid X", "Mid Y", "Rotation", "Layer"])
    for r in bom_rows:
        if r["kind"] != "part" or r["x_mm"] is None:
            continue
        package = r["package"] or f"{r['w_mm']:g}x{r['l_mm']:g}mm"
        layer = "Top" if r["side"] != "other side" else "Bottom"
        value = r["value"] or r["mpn"] or r["name"]
        w.writerow(
            [r["ref"].rstrip("?"), value, package, f"{r['x_mm']:.2f}mm", f"{r['y_mm']:.2f}mm", r["rotation"], layer]
        )
    return buf.getvalue()


def as_xlsx(bom_rows: list[dict[str, Any]], totals: dict[str, Any], board_name: str) -> bytes:
    """The BOM as a formatted Excel workbook: BOM, Grouped, Zones and Summary sheets."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    head_font, head_fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1F2A37")
    risk_fill = PatternFill("solid", fgColor="FDECEC")

    def header(ws, names):
        ws.append(list(names))
        for cell in ws[1]:
            cell.font, cell.fill = head_font, head_fill
            cell.alignment = Alignment(vertical="center")
        ws.freeze_panes = "A2"

    ws = wb.active
    ws.title = "BOM"
    header(ws, _EXPORT_COLUMNS)
    for r in bom_rows:
        ws.append([_flat(r)[k] for k in _EXPORT_COLUMNS])
        if r["risks"]:
            for cell in ws[ws.max_row]:
                cell.fill = risk_fill
    ws.auto_filter.ref = ws.dimensions
    for i, k in enumerate(_EXPORT_COLUMNS, start=1):
        ws.column_dimensions[get_column_letter(i)].width = max(8, min(40, len(k) + 4 if k != "name" else 28))

    gs = wb.create_sheet("Grouped")
    header(gs, _GROUP_COLUMNS)
    for g in grouped(bom_rows):
        gs.append([g.get(k) for k in _GROUP_COLUMNS])
    gs.auto_filter.ref = gs.dimensions
    gs.column_dimensions["C"].width = 40

    zs = wb.create_sheet("Zones")
    header(zs, ("zone", "parts", "heat_w", "area_mm2", "parts_flagged"))
    for z in totals["zones"]:
        zs.append([z["zone"], z["parts"], z["heat_w"], z["area_mm2"], z["risks"]])

    ss = wb.create_sheet("Summary")
    for key, value in (
        ("PCB", board_name), ("Lines", totals["lines"]), ("Parts", totals["parts"]), ("Part types", totals["types"]),
        ("Total footprint (mm²)", totals["total_area_mm2"]), ("Total heat (W)", totals["total_heat_w"]),
        ("Total cost (US$)", totals["total_cost"]), ("Parts priced by you", totals["priced_by_you"]),
        ("Parts flagged", totals["at_risk"]),
        ("Note", "Unit costs, heat, sound, vibration and health are typical estimates unless edited (see cost_source); "
                 "check quotes and datasheets."),
    ):  # fmt: skip
        ss.append([key, value])
    ss.column_dimensions["A"].width, ss.column_dimensions["B"].width = 26, 70
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def as_twin_json(payload: dict[str, Any], bom_rows: list[dict[str, Any]], totals: dict[str, Any]) -> str:
    """The whole board (parts, BOM and totals) as one JSON document, for scripts and other tools."""
    doc = dict(
        format="optiq-twin",
        version=1,
        board=dict(id=payload["board"], name=payload["name"], source=payload["source"], summary=payload["summary"]),
        parts=[{k: v for k, v in p.items() if k != "box"} for p in payload["parts"]],
        bom=bom_rows,
        totals=totals,
    )
    return json.dumps(doc, indent=1, default=float)


# ------------------------------------------------------------------ import (a part list from CAD or another tool)
_IMPORT_ALIASES = {
    "ref": ("ref", "reference", "designator", "refdes"),
    "mpn": ("mpn", "part number", "manufacturer part number", "pn"),
    "manufacturer": ("manufacturer", "mfr", "maker"),
    "notes": ("notes", "comment", "comments"),
    "qty": ("qty", "quantity"),
    "value": ("value", "val"),
    "package": ("package", "footprint", "case"),
    "mounting": ("mounting", "mount", "mounting type"),
    "pins": ("pins", "pin count"),
    "rotation": ("rotation", "rot", "angle"),
    "unit_cost": ("unit cost", "unit_cost", "unit price", "price", "cost", "price each"),
}


def import_csv(bid: str, text: str, bom_rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Merge a part list CSV (Ref plus part number, manufacturer, value, unit cost, notes or quantity) by reference."""
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise ValueError("the file has no header row")
    columns: dict[str, str] = {}
    for name in reader.fieldnames:
        low = name.strip().lower()
        for field, aliases in _IMPORT_ALIASES.items():
            if low in aliases and field not in columns:
                columns[field] = name
    if "ref" not in columns:
        raise ValueError("the file needs a reference column (Ref, Reference or Designator)")
    by_ref = {r["ref"].rstrip("?").upper(): r for r in bom_rows if r["id"] is not None}
    applied, unmatched, errors = 0, [], []
    for line in reader:
        ref = (line.get(columns["ref"]) or "").strip().upper()
        row = by_ref.get(ref)
        if not row:
            if ref:
                unmatched.append(ref)
            continue
        for field, col in columns.items():
            if field == "ref":
                continue
            value = (line.get(col) or "").strip()
            if not value:
                continue
            try:
                save_edit(bid, row["id"], field, value)
                applied += 1
            except ValueError as e:
                errors.append(f"{ref} {field}: {e}")
    return dict(applied=applied, unmatched=unmatched[:50], errors=errors[:50], columns=sorted(columns))
