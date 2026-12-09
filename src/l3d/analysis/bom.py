"""Bill of materials (BOM) of an analysed board: every part, from both sides, with where its name came from.

  rows(a)        one row per part: ref, name, type, size, height, shape, side, position, heat, temperature, source
  grouped(rows)  per type: quantity, refs, typical size
  as_markdown / as_csv
Sources: "model file" = the name is in the 3D file (CAD export), "shape match" = recognised from size/height/shape
(with a confidence), "you" = corrected by the user, "listed in file, not seen" = in the file but hidden from the scan.
"""

import csv
import io
from collections import OrderedDict

PREFIX = {
    "shield can": "U",
    "ic": "U",
    "soc": "U",
    "memory chip": "U",
    "inductor": "L",
    "transformer": "T",
    "capacitor": "C",
    "tantalum capacitor": "C",
    "electrolytic capacitor": "C",
    "resistor": "R",
    "led": "D",
    "diode": "D",
    "u.fl connector": "J",
    "sim holder": "J",
    "usb-c connector": "J",
    "connector": "J",
    "rj45 jack": "J",
    "crystal": "Y",
    "mosfet": "Q",
    "button": "SW",
    "mounting hole": "H",
    "header pin": "P",
    "heatsink": "HS",
}


def rows(a):
    """One BOM row per component (reference, name, type, size, side, heat, position, source), in board order."""
    out = []
    used = {c.get("ref") for c in a["components"] + a.get("other_side", []) if c.get("ref")}
    count = {}

    def auto_ref(t):
        """Next free reference designator for a type (R1, C2, U3...), skipping ones already used."""
        p = PREFIX.get(t, "X")
        k = count.get(p, 0)
        while True:
            k += 1
            if f"{p}{k}" not in used:
                break
        count[p] = k
        used.add(f"{p}{k}")
        return f"{p}{k}?"  # "?" = given by us, not from the file

    for side_name, items in (("main", a["components"]), ("other", a.get("other_side", []))):
        for c in items:
            out.append(
                OrderedDict(
                    no=len(out) + 1,
                    id=c["id"] if side_name == "main" else None,
                    ref=c.get("ref") or auto_ref(c["type"]),
                    name=c.get("name") or c["type"],
                    type=c["type"],
                    side=a["summary"]["main_face"] if side_name == "main" else "other side",
                    kind="opening" if c["kind"] == "recess" else "part",
                    shape=c["shape"],
                    w_mm=c["width_mm"],
                    l_mm=c["length_mm"],
                    h_mm=round(abs(c["height_mm"]), 2),
                    area_mm2=c["area_mm2"],
                    x_mm=c.get("x_mm"),
                    y_mm=c.get("y_mm"),
                    pos3d_mm=c.get("pos3d_mm"),
                    heat_w=c.get("heat_w", 0.0),
                    temp_c=c.get("temp_est_c"),
                    source=c.get("type_source", "shape match"),
                    confidence=c.get("type_confidence"),
                )
            )
    for p in a.get("listed_not_seen", []):
        out.append(
            OrderedDict(
                no=len(out) + 1,
                id=None,
                ref=p.get("ref") or auto_ref(p["type"]),
                name=p["name"],
                type=p["type"],
                side=p.get("side"),
                kind="part",
                shape="?",
                w_mm=p["w"],
                l_mm=p["d"],
                h_mm=p["h"],
                area_mm2=round(p["w"] * p["d"], 2),
                x_mm=None,
                y_mm=None,
                pos3d_mm=p.get("pos3d_mm"),
                heat_w=None,
                temp_c=None,
                source="listed in file, not seen",
                confidence=None,
            )
        )
    return out


def grouped(rs):
    """BOM rows grouped by type with quantity, references and typical size."""
    g = OrderedDict()
    for r in rs:
        if r["kind"] == "opening" and r["type"] in ("vent", "reset hole"):
            key = "opening"
        else:
            key = r["type"]
        e = g.setdefault(key, dict(type=key, qty=0, refs=[], sizes=[]))
        e["qty"] += 1
        e["refs"].append(r["ref"])
        e["sizes"].append(f"{r['w_mm']:g}×{r['l_mm']:g}×{r['h_mm']:g}")
    out = []
    for e in sorted(g.values(), key=lambda e: -e["qty"]):
        sizes = sorted(set(e["sizes"]), key=e["sizes"].count, reverse=True)
        out.append(dict(type=e["type"], qty=e["qty"], refs=e["refs"], typical_size_mm=sizes[0], sizes=len(sizes)))
    return out


def as_markdown(rs, limit=None, title=None):
    """The BOM as a Markdown table (optionally the first ``limit`` rows) for chat answers."""
    named = sum(1 for r in rs if r["source"] in ("model file", "you"))
    L = [
        f"**{title}**" if title else "",
        f"{len(rs)} items · {named} named from the file / by you · "
        f"{sum(1 for r in rs if r['source'] == 'shape match')} recognised by shape",
        "",
    ]
    L += [
        "| # | Ref | Name | Type | Size W×L×H (mm) | Shape | Side | Est. °C | Source |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rs[:limit] if limit else rs:
        conf = f" ({r['confidence']:.0%})" if r["source"] == "shape match" and r["confidence"] is not None else ""
        L.append(
            f"| {r['no']} | {r['ref']} | {r['name']} | {r['type']} | {r['w_mm']:g} × {r['l_mm']:g} × {r['h_mm']:g} | {r['shape']} | "
            f"{r['side']} | {r['temp_c'] if r['temp_c'] is not None else '-'} | {r['source']}{conf} |"
        )
    if limit and len(rs) > limit:
        L.append(f"| … | | {len(rs) - limit} more (see the BOM tab / CSV) | | | | | | |")
    return "\n".join(L)


def grouped_markdown(gs):
    """Grouped BOM rows as a Markdown table."""
    L = ["| Type | Qty | Typical size (mm) | Refs |", "|---|---|---|---|"]
    for g in gs:
        refs = ", ".join(g["refs"][:8]) + (f" … (+{len(g['refs']) - 8})" if len(g["refs"]) > 8 else "")
        L.append(f"| {g['type']} | {g['qty']} | {g['typical_size_mm']} | {refs} |")
    return "\n".join(L)


def as_csv(rs):
    """The BOM as CSV text (download from the Parts tab)."""
    buf = io.StringIO()
    keys = [k for k in rs[0] if k != "pos3d_mm"] + ["pos3d_mm"] if rs else []
    w = csv.DictWriter(buf, fieldnames=keys, extrasaction="ignore")
    w.writeheader()
    for r in rs:
        w.writerow(dict(r, pos3d_mm=" ".join(f"{v:g}" for v in (r["pos3d_mm"] or []))))
    return buf.getvalue()
