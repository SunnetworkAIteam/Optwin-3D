"""What-if engines that work on any stored board. Every number here is calculated; the AI only explains it.

replace(L, target_id, new)     swap a part for another (a type, a size, an uploaded part, or a part from another board):
                               fit, space freed/needed, heat of the part and of its neighbours, height, placement rules,
                               electrical notes, and a verdict
mount(L, part, near, side)     where to put a new (uploaded) part: top options with full checks
compare(a, b)                  two boards side by side: size, parts per type, free space, heat, what is different
riser_check(L, width_mm)       what a riser frame on the board edges would hit, and the space it takes
"""

import numpy as np
from scipy import ndimage as ndi

from l3d.analysis import bom as bom_mod
from l3d.analysis.advisor import HEAT_SENSITIVE, make_room_ideas
from l3d.analysis.layout import largest_rectangle, theta
from l3d.jsonio import read_json


def part_spec(src, lib):
    """A part description from a catalog part, a board component, or a library type."""
    if "width_mm" in src:  # a component of a board
        return dict(
            name=src.get("name") or src["type"],
            type=src["type"],
            w=src["width_mm"],
            d=src["length_mm"],
            h=abs(src["height_mm"]),
            heat_w=src.get("heat_w", lib.get(src["type"], {}).get("heat_w", 0.0)),
            shape="cyl" if src.get("shape") == "circle" else "box",
        )
    if "w_mm" in src or ("w" in src and "d" in src and "clearance" in src):  # catalog part
        return dict(
            name=src["name"],
            type=src["type"],
            w=src.get("w_mm", src.get("w")),
            d=src.get("d_mm", src.get("d")),
            h=src.get("h_mm", src.get("h")),
            heat_w=src.get("heat_w") or 0.0,
            shape="cyl" if src.get("shape") in ("circle", "cyl") else "box",
        )
    t = lib[src["type"]]
    return dict(
        name=src["type"],
        type=src["type"],
        w=src.get("w", t["w"]),
        d=src.get("d", t["d"]),
        h=src.get("h", t["h"]),
        heat_w=src.get("heat_w", t["heat_w"]),
        shape="box",
    )


def _neighbour_heat(L, c, dP, within=15.0):
    """Temperature change at each neighbour when this part's heat changes by dP watts."""
    out = []
    for o, d in L.neighbours(c, within):
        t = L.lib.get(c["type"], {})
        dT = (
            dP
            * theta(L.lib, c["type"], L.rules)
            * np.exp(-0.5 * (d / t.get("spread_mm", L.rules["heat_spread_mm"])) ** 2)
        )
        T0 = o.get("temp_est_c") or L.rules["ambient_c"]
        out.append(
            dict(id=o["id"], type=o["type"], ref=o.get("ref"), dist_mm=d, T0=T0, T1=round(T0 + dT, 1), dT=round(dT, 1))
        )
    return out


def replace(L, target_id, new):
    """Check replacing component ``target_id`` with part spec ``new``: fit, freed space, height, heat and rules.

    Returns a verdict (yes / with changes / no), the reasons and the numbers behind them.
    """
    c = L.comp(target_id)
    lib, rules = L.lib, L.rules
    warn, limit = rules["warn_temp_c"], rules["max_board_temp_c"]
    w0, d0, h0 = c["width_mm"], c["length_mm"], abs(c["height_mm"])
    w1, d1, h1 = float(new["w"]), float(new["d"]), float(abs(new["h"]))
    # keep the orientation that fits the old footprint best
    if (w1 - w0) ** 2 + (d1 - d0) ** 2 > (d1 - w0) ** 2 + (w1 - d0) ** 2:
        w1, d1 = d1, w1
    A0, A1 = w0 * d0, w1 * d1
    P0 = c.get("heat_w", 0.0) or 0.0
    P1 = float(new.get("heat_w") or 0.0)
    T0 = c.get("temp_est_c") or rules["ambient_c"]
    own0 = P0 * theta(lib, c["type"], rules)
    th1 = new.get("c_per_w") or theta(lib, new["type"], rules)
    own1 = P1 * th1 * np.sqrt(A0 / max(A1, 1e-6)) if P1 else 0.0  # same heat in less area runs hotter (~1/sqrt(area))
    T1 = T0 - own0 + own1
    t_new = lib.get(new["type"], {})
    clear = max(t_new.get("clearance_mm", 0.5), L.gap)
    who = f"#{c['id']}" + (f" {c['ref']}" if c.get("ref") else "") + f" ({c.get('name') or c['type']})"
    checks, reasons, fixes = [], [], []
    reasons.append(f"{who}: {w0:g} × {d0:g} × {h0:g} mm, {P0:g} W, about {T0:.0f} °C now.")
    reasons.append(f"New part {new['name']} ({new['type']}): {w1:g} × {d1:g} × {h1:g} mm, {P1:g} W.")
    # ---- space
    lab = L.labels.copy()
    lab[lab == c["id"]] = 0
    occ_wo = lab > 0
    fp = L.footprint(c["row"], c["col"], w1, d1)
    hit = ndi.binary_dilation(fp, iterations=max(1, int(round(clear / L.px)))) & occ_wo
    # parts that already sit on/under the old part (e.g. chokes under a heatsink) are not new conflicts
    old_fp = ndi.binary_dilation(L.labels == c["id"], iterations=max(1, int(round(clear / L.px))))
    already = set(np.unique(lab[old_fp & occ_wo])) - {0}
    blockers = sorted(set(lab[hit].ravel()) - {0} - already)
    off_board = (fp & ~ndi.binary_erosion(L.region, iterations=max(1, int(round(L.keep / L.px))))).any()
    fits = not blockers and not off_board
    alt = []
    if fits:
        msg = (
            f"fits in the same place ({'frees' if A1 < A0 else 'needs'} {abs(A0 - A1):.0f} mm²)"
            if abs(A1 - A0) > 0.5
            else "same footprint"
        )
        checks.append(("Space", "ok", msg + f", {clear} mm clearance kept"))
    else:
        names = ", ".join(f"#{b} {L.comp(b).get('ref') or L.comp(b)['type']}" for b in blockers[:5])
        checks.append(("Space", "fail", f"needs {A1 - A0:+.0f} mm²; in place it would hit {names or 'the PCB edge'}"))
        alt, _ = L.place(w1, d1, new["type"], exclude=c["id"], heat_w=P1)
        if alt:
            reasons.append(
                f"It fits elsewhere: best spot x {alt[0]['x_mm']}, y {alt[0]['y_mm']} mm (about {alt[0]['temp_after_c']:.0f} °C)."
            )
        else:
            reasons += make_room_ideas(L, (w1 + 2 * clear, d1 + 2 * clear))
    if A1 < A0:  # what the freed space can hold
        occ_new = occ_wo | fp
        free = ndi.binary_erosion(L.region, iterations=max(1, int(round(L.keep / L.px)))) & ~ndi.binary_dilation(
            occ_new, iterations=max(1, int(round(L.gap / L.px)))
        )
        r0, r1, c0, c1 = c["bbox_px"]
        pad = int(max(r1 - r0, c1 - c0) * 0.6)
        win = np.zeros_like(free)
        win[max(0, r0 - pad) : r1 + pad, max(0, c0 - pad) : c1 + pad] = True
        kk = max(1, int(round(0.2 / L.px)))
        _, q0, q1, p0, p1 = largest_rectangle((free & win)[::kk, ::kk])
        fw, fh = (p1 - p0 + 1) * kk * L.px, (q1 - q0 + 1) * kk * L.px
        can = [
            n
            for n, t in lib.items()
            if t["h"] > 0
            and n != "header pin"
            and (
                (t["w"] + 2 * t["clearance_mm"] <= fw and t["d"] + 2 * t["clearance_mm"] <= fh)
                or (t["d"] + 2 * t["clearance_mm"] <= fw and t["w"] + 2 * t["clearance_mm"] <= fh)
            )
        ]
        reasons.append(
            f"Free spot next to it afterwards: {fw:.1f} × {fh:.1f} mm, enough for: {', '.join(can[:8]) or 'only small passives'}."
        )
    # ---- heat
    st = "ok" if warn > T1 else ("warn" if limit > T1 else "fail")
    checks.append(
        (
            "Heat (the part)",
            st,
            f"{T0:.0f} → {T1:.0f} °C (warning {warn}, max {limit} °C)"
            + (f"; heat per area {P1 / (A1 / 100):.2f} W/cm²" if P1 else ""),
        )
    )
    nb = _neighbour_heat(L, c, P1 - P0)
    sens = [n for n in nb if n["type"] in HEAT_SENSITIVE and n["T1"] >= warn]
    hot = [n for n in nb if n["T1"] >= limit]
    if nb and abs(P1 - P0) > 0.05:
        worst = max(nb, key=lambda n: n["T1"])
        checks.append(
            (
                "Heat (neighbours)",
                "fail" if hot else ("warn" if sens else "ok"),
                f"{len(nb)} parts within 15 mm change by up to {max(abs(n['dT']) for n in nb):.0f} °C; warmest "
                f"#{worst['id']} {worst['type']} → {worst['T1']:.0f} °C",
            )
        )
    if warn <= T1:
        need = P1 * (warn - (T0 - own0)) / max(own1, 1e-9) if own1 else P1
        fixes += [
            f"add a heatsink or thermal pad to the case (≈{min(w1, 14):.0f} × {min(d1, 14):.0f} mm on top)",
            "keep a 2 mm ring around it free of other parts (copper and vias there spread the heat)",
            f"choose a lower-power variant: at most about {max(0, need):.1f} W to stay under {warn} °C",
        ]
    if sens:
        fixes.append(
            "move heat-sensitive neighbours away: "
            + ", ".join(f"#{n['id']} {n['type']} ({n['T1']:.0f} °C)" for n in sens[:4])
        )
    # ---- height
    tallest = max((abs(o["height_mm"]) for o in L.comps if o["kind"] == "protrusion"), default=0)
    if h1 > max(h0 + 2.0, tallest):
        checks.append(
            (
                "Height",
                "warn",
                f"{h0:g} → {h1:g} mm, taller than any current component on the PCB ({tallest:g} mm): "
                "check the enclosure lid, airflow and heatsink clearance",
            )
        )
    else:
        checks.append(("Height", "ok", f"{h0:g} → {h1:g} mm (tallest component on the PCB {tallest:g} mm)"))
    # ---- placement / electrical rules at this position
    edge = float(L.edge_dist[int(c["row"]), int(c["col"])]) if fits else (alt[0]["edge_mm"] if alt else None)
    if t_new.get("edge") and edge is not None:
        ok = edge <= max(w1, d1) / 2 + L.keep + 1.5
        checks.append(
            ("Placement rule", "ok" if ok else "fail", f"a {new['type']} must sit at an edge; {edge:.1f} mm from it")
        )
    near, avoid = t_new.get("near", []), t_new.get("avoid_near", [])
    if near:
        dn = L.dist_to_type(c["row"], c["col"], near, c["id"])
        if dn is not None:
            checks.append(
                (
                    "Close to related parts",
                    "ok" if dn < 10 else "warn",
                    f"{dn:.1f} mm to the nearest {', '.join(near)} (want ≤ 10)",
                )
            )
    if avoid:
        da = L.dist_to_type(c["row"], c["col"], avoid, c["id"])
        if da is not None:
            checks.append(
                (
                    "Away from noisy parts",
                    "ok" if da >= 6 else "warn",
                    f"{da:.1f} mm to the nearest {', '.join(avoid)} (want ≥ 6)",
                )
            )
    if new["type"] == c["type"]:
        checks.append(
            (
                "Electrical",
                "info",
                "same kind of part: check the footprint/pad pattern and pin-out match, and the power rail",
            )
        )
    else:
        checks.append(
            (
                "Electrical",
                "warn",
                f"different kind of part ({c['type']} → {new['type']}): it does a different job; "
                "the schematic, pads and connections must change",
            )
        )
    bad = [ch for ch in checks if ch[1] == "fail"]
    warn_ = [ch for ch in checks if ch[1] == "warn"]
    if bad and not fits and not alt:
        verdict = f"No: {bad[0][2]}."
        answer = "no"
    elif bad or warn_:
        answer = "possible with changes"
        verdict = (
            "Possible with changes. "
            + ("It fits in place" if fits else "It does not fit in place but fits elsewhere")
            + f"; the part runs at about {T1:.0f} °C."
            + (f" Watch: {'; '.join(ch[0].lower() for ch in bad + warn_)}." if bad + warn_ else "")
        )
    else:
        answer = "yes"
        verdict = f"Yes. It fits in place and runs at about {T1:.0f} °C; all checks pass."
    return dict(
        verdict=verdict,
        answer=answer,
        checks=checks,
        reasons=reasons,
        fixes=fixes,
        options=alt,
        neighbours=nb[:8],
        target=c["id"],
        summary=dict(
            old=[w0, d0, h0],
            new=[w1, d1, h1],
            T_old=round(T0, 1),
            T_new=round(T1, 1),
            area_change_mm2=round(A1 - A0, 1),
            fits_in_place=fits,
        ),
    )


def mount(L, part, near=None, side=None, n_best=3):
    """Where can this (uploaded) part go? Top options with the full check table."""
    opts, info = L.place(
        part["w"], part["d"], part["type"], near=near, side=side, n_best=n_best, heat_w=part.get("heat_w", 0.0)
    )
    reasons = [
        f"{part['name']} ({part['type']}): {part['w']:g} × {part['d']:g} × {part['h']:g} mm, {part.get('heat_w', 0):g} W, "
        f"needs {info['clearance_mm']} mm clearance."
    ]
    if not opts:
        need = (part["w"] + 2 * info["clearance_mm"], part["d"] + 2 * info["clearance_mm"])
        reasons += make_room_ideas(L, need)
        return dict(
            verdict=f"No available area of {need[0]:.1f} × {need[1]:.1f} mm on this PCB.",
            options=[],
            reasons=reasons,
            answer="no",
        )
    o = opts[0]
    bad = [c for c in o["checks"] if c[1] in ("warn", "fail")]
    reasons.append(
        f"{info.get('candidates', 0)} positions checked; ranked on heat, closeness to related parts, keeping big free areas "
        f"whole{', and your side (' + side + ')' if side else ''}."
    )
    if near:
        reasons.append(f"Asked to be near: {near}.")
    verdict = (
        f"Best place: option 1 at x {o['x_mm']}, y {o['y_mm']} mm, about {o['temp_after_c']:.0f} °C after mounting."
        + (" Watch: " + "; ".join(f"{c[0].lower()}: {c[2]}" for c in bad) + "." if bad else " All checks pass.")
    )
    return dict(verdict=verdict, options=opts, reasons=reasons, answer="yes" if not bad else "possible with changes")


def compare(a, b, name_a="A", name_b="B"):
    """Side-by-side comparison of two analysed boards: size, parts, free space, heat and per-type differences."""
    ra, rb = bom_mod.rows(a), bom_mod.rows(b)
    ga = {g["type"]: g for g in bom_mod.grouped(ra)}
    gb = {g["type"]: g for g in bom_mod.grouped(rb)}
    sa, sb = a["summary"], b["summary"]
    table = [
        (
            "Size (mm)",
            f"{sa['face_size_mm'][0]:.1f} × {sa['face_size_mm'][1]:.1f}",
            f"{sb['face_size_mm'][0]:.1f} × {sb['face_size_mm'][1]:.1f}",
        ),
        (
            "Parts (main side + other side)",
            f"{len(a['components'])} + {len(a.get('other_side', []))}",
            f"{len(b['components'])} + {len(b.get('other_side', []))}",
        ),
        (
            "Free space",
            f"{sa['free_pct']}% ({sa['free_area_mm2']:.0f} mm²)",
            f"{sb['free_pct']}% ({sb['free_area_mm2']:.0f} mm²)",
        ),
        ("Hottest point (est.)", f"{sa['max_temp_c']} °C", f"{sb['max_temp_c']} °C"),
        (
            "Total heat (W)",
            f"{sum(c.get('heat_w', 0) or 0 for c in a['components']):.1f}",
            f"{sum(c.get('heat_w', 0) or 0 for c in b['components']):.1f}",
        ),
    ]
    types = sorted(set(ga) | set(gb), key=lambda t: -(ga.get(t, {}).get("qty", 0) + gb.get(t, {}).get("qty", 0)))
    per_type = [
        (
            t,
            ga.get(t, {}).get("qty", 0),
            gb.get(t, {}).get("qty", 0),
            ga.get(t, {}).get("typical_size_mm", "-"),
            gb.get(t, {}).get("typical_size_mm", "-"),
        )
        for t in types
    ]
    only_a = [t for t in types if t in ga and t not in gb]
    only_b = [t for t in types if t in gb and t not in ga]
    # the same kind of part in both, but a different size
    diff_size = []
    for t in types:
        if t in ga and t in gb and ga[t]["typical_size_mm"] != gb[t]["typical_size_mm"]:
            diff_size.append(f"{t}: {ga[t]['typical_size_mm']} vs {gb[t]['typical_size_mm']}")
    notes = []
    if only_a:
        notes.append(f"Only on {name_a}: " + ", ".join(only_a) + ".")
    if only_b:
        notes.append(f"Only on {name_b}: " + ", ".join(only_b) + ".")
    if diff_size:
        notes.append("Same part type, different size: " + "; ".join(diff_size[:6]) + ".")
    fa, fb = sa["free_area_mm2"], sb["free_area_mm2"]
    notes.append(
        f"{name_a if fa > fb else name_b} has more free space ({max(fa, fb):.0f} vs {min(fa, fb):.0f} mm²); "
        f"{name_a if sa['max_temp_c'] > sb['max_temp_c'] else name_b} runs hotter."
    )
    md = [f"| | {name_a} | {name_b} |", "|---|---|---|"] + [f"| {r[0]} | {r[1]} | {r[2]} |" for r in table]
    md += ["", f"| Part type | {name_a} qty | {name_b} qty | {name_a} size | {name_b} size |", "|---|---|---|---|---|"]
    md += [f"| {t} | {qa} | {qb} | {za} | {zb} |" for t, qa, qb, za, zb in per_type]
    return dict(table=table, per_type=per_type, only_a=only_a, only_b=only_b, notes=notes, markdown="\n".join(md))


def riser_check(L, width_mm=6.35):
    """A riser = a frame along the board edges (a quarter inch = 6.35 mm). What would it hit?"""
    band = L.region & (L.edge_dist < width_mm)
    lost = float(band.sum() * L.px * L.px)
    hits = []
    for c in L.comps:
        if c["kind"] != "protrusion":
            continue
        if (band & (L.labels == c["id"])).any():
            hits.append(c)
    holes = [c for c in L.comps if c["kind"] == "recess" and (band & (L.labels == c["id"])).any()]
    free_after = max(
        0.0,
        L.s["free_area_mm2"] - float((band & (ndi.binary_dilation(L.labels > 0, iterations=1) == 0)).sum() * L.px**2),
    )
    reasons = [
        f"A {width_mm:g} mm riser frame on all edges covers {lost:.0f} mm² of the PCB edge band.",
        f"Free space drops from about {L.s['free_area_mm2']:.0f} to {free_after:.0f} mm².",
    ]
    if hits:
        reasons.append(
            "Parts inside the riser band (must move inwards or the riser needs cut-outs): "
            + ", ".join(f"#{c['id']} {c.get('ref') or ''} {c['type']}".replace("  ", " ") for c in hits[:12])
            + (f" … +{len(hits) - 12}" if len(hits) > 12 else "")
            + "."
        )
    if holes:
        reasons.append(
            f"{len(holes)} mounting holes/openings sit under the riser: the riser can use them for its screws."
        )
    edge_parts = [c for c in hits if L.lib.get(c["type"], {}).get("edge")]
    if edge_parts:
        reasons.append(
            "Edge parts (ports, LEDs, buttons) need cut-outs in the riser: "
            + ", ".join(f"#{c['id']} {c['type']}" for c in edge_parts[:8])
            + "."
        )
    verdict = (
        f"Possible: the riser hits {len(hits)} parts" if hits else "Yes: nothing sits in the edge band"
    ) + f"; it uses {lost:.0f} mm² of edge space."
    return dict(
        verdict=verdict,
        reasons=reasons,
        hits=[c["id"] for c in hits],
        answer="possible with changes" if hits else "yes",
        options=[],
        width_mm=width_mm,
    )


# ------------------------------------------------------------------ alternative SKUs
FUNCTION_OF = {
    "cpu socket": "CPU socket",
    "soc": "CPU socket",
    "ram slot": "Memory",
    "memory chip": "Memory",
    "pcie x16 slot": "Expansion slot",
    "pcie x1 slot": "Expansion slot",
    "pci slot": "Expansion slot",
    "m.2 slot": "Storage",
    "mosfet": "VRM",
    "choke": "Choke",
    "inductor": "Choke",
    "electrolytic capacitor": "Bulk capacitor",
    "capacitor": "Bulk capacitor",
    "tantalum capacitor": "Bulk capacitor",
    "24-pin atx power connector": "Power connector",
    "cpu power connector": "Power connector",
    "cmos battery": "CMOS battery",
    "chipset heatsink": "Chipset cooling",
    "vrm heatsink": "Chipset cooling",
}


def load_catalog(path):
    """The alternative SKUs listed in a catalog JSON file."""
    return read_json(path)["items"]


def _candidates(c, catalog):
    cands = [it for it in catalog if it.get("type") == c["type"]]  # same kind of part first
    if len(cands) < 2:
        fn = FUNCTION_OF.get(c["type"])
        cands = [it for it in catalog if it.get("function") == fn or it.get("type") == c["type"]]
    return cands


def count_alternatives(L, target_id, catalog):
    """How many catalog parts could stand in for this one (cheap: no fit / heat simulation)."""
    c = L.comp(target_id)
    return len(_candidates(c, catalog)) if FUNCTION_OF.get(c["type"]) else 0


def alternatives(L, target_id, catalog, limit=8):
    """Every catalog part that does the same job as this one: space saved, height, heat, fits in place, verdict."""
    c = L.comp(target_id)
    fn = FUNCTION_OF.get(c["type"])
    cands = _candidates(c, catalog)
    rows = []
    A0 = c["width_mm"] * c["length_mm"]
    for it in cands:
        spec = dict(
            name=it["name"],
            type=it["type"],
            w=it["w"],
            d=it["d"],
            h=it["h"],
            heat_w=it.get("heat_w", 0) or 0,
            c_per_w=it.get("c_per_w"),
            shape="cyl" if it["type"] in ("electrolytic capacitor", "cmos battery") else "box",
        )
        r = replace(L, target_id, spec)
        s = r["summary"]
        rows.append(
            dict(
                id=it["id"],
                name=it["name"],
                vendor=it.get("vendor", ""),
                size=f"{it['w']:g} × {it['d']:g} × {it['h']:g}",
                area_saved_mm2=round(A0 - it["w"] * it["d"], 1),
                height_change_mm=round(it["h"] - abs(c["height_mm"]), 1),
                heat_w=it.get("heat_w", 0),
                T_new=s["T_new"],
                T_old=s["T_old"],
                fits=s["fits_in_place"],
                answer=r["answer"],
                pins=it.get("pins"),
                notes=it.get("notes", ""),
                problems=[f"{ch[0]}: {ch[2]}" for ch in r["checks"] if ch[1] in ("warn", "fail")][:3],
            )
        )
    order = {"yes": 0, "possible with changes": 1, "no": 2}
    rows.sort(key=lambda r: (order.get(r["answer"], 3), -r["area_saved_mm2"]))
    return dict(
        target=target_id,
        function=fn,
        current=dict(
            type=c["type"],
            size=f"{c['width_mm']:g} × {c['length_mm']:g} × {abs(c['height_mm']):g}",
            temp_c=c.get("temp_est_c"),
        ),
        rows=rows[:limit],
        total=len(rows),
    )
