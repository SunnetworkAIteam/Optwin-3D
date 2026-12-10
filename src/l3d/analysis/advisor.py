"""AI layout advisor: answers what-if questions about a scanned board or panel, only when asked.

    python scripts/ask.py multitech_a "Can I add a USB-C connector?"

Steps:
  1. understand the question -> an action: free (where is space?), add, move, resize (smaller/bigger/swap), remove
     (Groq turns free text into the action when GROQ_API_KEY is set; otherwise a built-in keyword reader is used)
  2. try every position / size option on the measured layout (components, free space, heat map from the analysis)
  3. check each option: space, solder gap, heat (now and after), cooling, placement rules (edge, near/away from parts)
  4. rank the options and explain the best ones with reasons (Groq writes the explanation when available)
Heat numbers are rough estimates from typical part heat, good for comparing options, not a thermal simulation.
"""

import os
import re

import numpy as np
from scipy import ndimage as ndi

from l3d.analysis.layout import largest_rectangle, load_library, theta
from l3d.jsonio import read_json

SYNONYMS = [
    (r"ethernet phy|\bphy\b|clock generator|clock buffer|\bldo\b|regulator|\bpmic\b", "ic"),
    (r"rj45 jack|magjack|ethernet jack|rj45 connector", "rj45 jack"),
    (r"electrolytic|e-?cap\b", "electrolytic capacitor"),
    (r"\bsoc\b|processor|\bcpu\b|\bapu\b", "soc"),
    (r"\bddr\d?\b|dram|\bram\b|memory chip", "memory chip"),
    (r"mosfet|transistor|\bfet\b", "mosfet"),
    (r"transformer", "transformer"),
    (r"button|switch", "button"),
    (r"usb[\s-]?c|type[\s-]?c", "usb-c connector"),
    (r"u\.?fl|antenna connector|rf connector|antenna port", "u.fl connector"),
    (r"\bsim\b|sim card|sim holder", "sim holder"),
    (r"tantalum", "tantalum capacitor"),
    (r"capacitor|\bcap\b", "capacitor"),
    (r"\bled\b|status light|light", "led"),
    (r"heat ?sink", "heatsink"),
    (r"crystal|oscillator|clock", "crystal"),
    (r"inductor|coil", "inductor"),
    (r"shield|lte module|radio module|modem chip|cellular module|wifi module", "shield can"),
    (r"rj45|ethernet|lan port|network port|internet port|wan port", "rj45 port"),
    (r"usb[\s-]?a|usb port", "usb-a port"),
    (r"power jack|dc jack|barrel|power input", "dc jack"),
    (r"reset", "reset hole"),
    (r"diode", "diode"),
    (r"resistor", "resistor"),
    (r"vent", "vent"),
    (r"pin connector|box connector|fan connector|fan header|board connector|\bconnector\b", "connector"),
    (r"\bpins?\b|header", "header pin"),
    (r"\bchip\b|\bic\b|regulator|controller|pmic|microcontroller|\bphy\b|clock|flash|generator|\bldo\b", "ic"),
]
SIDES = ["left", "right", "top", "bottom", "centre", "center", "corner", "edge"]
HEAT_SENSITIVE = {"capacitor", "tantalum capacitor", "crystal", "led", "sim holder"}
NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "a": 1, "an": 1, "another": 1}


# ------------------------------------------------------------------ load
def load(out_dir):
    """Read a board's ``analysis.json`` and the arrays in ``analysis.npz`` from its output folder."""
    a = read_json(os.path.join(out_dir, "analysis.json"))
    z = np.load(os.path.join(out_dir, "analysis.npz"))
    return a, {k: z[k] for k in z.files}


# ------------------------------------------------------------------ 1. question -> action
MB_FIRST = [
    (r"24[- ]?pin|atx power|main power", "24-pin atx power connector"),
    (r"cpu.*power|\beps\b|atx12v|cpu.*(8|4)[- ]?pin", "cpu power connector"),
    (r"m\.2|nvme|\bm2\b", "m.2 slot"),
    (r"\bram slot|dimm|memory slot|ddr\d? slot", "ram slot"),
    (r"cpu socket|\bsocket|\blga\d*|\bam[345]\b", "cpu socket"),
    (r"x16|pcie.*16", "pcie x16 slot"),
    (r"pcie|pci-e|\bx1 slot|\bx4 slot", "pcie x1 slot"),
    (r"\bpci slot", "pci slot"),
    (r"sata", "sata ports"),
    (r"cmos|cr2032|coin cell", "cmos battery"),
    (r"chipset", "chipset heatsink"),
    (r"vrm", "vrm heatsink"),
    (r"\bchoke", "choke"),
    (r"fan header|fan connector|\bfan\b", "fan header"),
    (r"usb\s*\d?\s*header|internal usb", "usb header"),
    (r"front panel", "front panel header"),
    (r"bios", "bios chip"),
    (r"super ?i/?o", "super io chip"),
    (r"audio codec|audio chip", "audio chip"),
    (r"lan chip|ethernet controller|\bphy\b", "lan chip"),
    (r"rear i/o|i/o ports|back panel", "i/o ports"),
    (r"jumper", "jumper"),
]


def find_type(text):
    """Map free text ('the CPU', 'M.2', 'cmos battery') to a library part type, or ``None``."""
    for pat, typ in MB_FIRST:
        if re.search(pat, text):
            return typ
    for pat, typ in SYNONYMS:
        if re.search(pat, text):
            return typ
    return None


def parse(question, comps):
    """Rule-based parse of a layout question into an action dict (used when no AI model is available)."""
    q = question.lower()
    act = dict(
        question=question,
        action="add",
        type=None,
        target=None,
        scale=None,
        new_size=None,
        near=None,
        side=None,
        count=1,
    )
    if re.search(r"free space|white space|empty space|where.*(space|room)|how much (space|room)", q) and not re.search(
        r"\badd|place|put|fit", q
    ):
        act["action"] = "free"
    elif re.search(r"remove|delete|take out|get rid", q):
        act["action"] = "remove"
    elif re.search(r"\bmove|relocate|shift|reposition", q):
        act["action"] = "move"
    elif re.search(r"smaller|shrink|reduce|bigger|larger|enlarge|increase|resize|swap|replace", q):
        act["action"] = "resize"
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:mm)?\s*[x×*]\s*(\d+(?:\.\d+)?)", q)
    if m:
        act["new_size"] = [float(m.group(1)), float(m.group(2))]
    p = re.search(r"by\s*(\d+(?:\.\d+)?)\s*%", q) or re.search(r"(\d+(?:\.\d+)?)\s*%", q)
    if act["action"] == "resize" and not act["new_size"]:
        pct = float(p.group(1)) / 100 if p else 0.25
        act["scale"] = 1 + pct if re.search(r"bigger|larger|enlarge|increase", q) else 1 - pct
    near = re.search(r"(?:near|next to|beside|close to|by) (?:the )?([a-z0-9 .\-]+?)(?:\?|$|,| on | at | and )", q)
    if near:
        act["near"] = find_type(near.group(1))
    for s in SIDES:
        if re.search(rf"\b{s}\b", q):
            act["side"] = "centre" if s == "center" else s
            break
    cnt = re.search(
        r"\b(\d|one|two|three|four|another|a|an)\b\s+(?:more\s+)?(?:usb|antenna|sim|cap|led|heat|crystal|inductor|chip|ic|rj45|ethernet|port|connector|resistor|diode)",
        q,
    )
    if cnt and act["action"] == "add":
        v = cnt.group(1)
        act["count"] = int(v) if v.isdigit() else NUM.get(v, 1)
    # target component: "#5", "component 5", or a type name
    idm = re.search(r"(?:#|component |part |no\.? ?)(\d+)", q)
    q_wo_near = q[: near.start()] if near else q
    typ = find_type(q_wo_near)
    if act["action"] in ("move", "resize", "remove"):
        if idm:
            act["target"] = int(idm.group(1))
        elif typ:
            same = [c for c in comps if c["type"] == typ]
            if same:
                act["target"] = max(same, key=lambda c: (c.get("heat_w", 0), c["area_mm2"]))["id"]
        if act["target"]:
            act["type"] = next(c["type"] for c in comps if c["id"] == act["target"])
    else:
        act["type"] = typ
    return act


def parse_with_groq(question, comps, lib):
    """Free-text question -> action. Groq reads it when a key is available; the keyword reader is the fallback."""
    from l3d.ai import groq_ai

    base = parse(question, comps)
    base["parsed_by"] = "keywords"
    if not groq_ai.available():
        return base
    try:
        g, mdl = groq_ai.understand(question, comps, lib.keys())
        ids = {c["id"] for c in comps}
        for k in ("action", "type", "target", "scale", "new_size", "near", "side", "count"):
            v = g.get(k)
            if v in (None, "", []):
                continue
            if k == "action" and v not in ("free", "add", "move", "resize", "remove"):
                continue
            if k == "type" and v not in lib:
                continue
            if k == "target" and v not in ids:
                continue
            base[k] = v
        if base.get("target") and base["action"] in ("move", "resize", "remove"):
            base["type"] = next(c["type"] for c in comps if c["id"] == base["target"])
        base["parsed_by"] = f"Groq ({mdl})"
    except Exception as e:  # never block on the LLM
        base["parsed_by"] = f"keywords (Groq failed: {e})"
    return base


# ------------------------------------------------------------------ 2-3. options and checks
class Layout:
    """One analysed board face prepared for the engines: components, label map, free space and heat lookups."""

    def __init__(self, a, z, lib, rules):
        rules = dict(rules)
        if max(a["face"]["width_mm"], a["face"]["length_mm"]) > 150:  # motherboard / server board: higher-rated parts
            rules.update(warn_temp_c=rules.get("mb_warn_temp_c", 80), max_board_temp_c=rules.get("mb_max_temp_c", 95))
        self.a, self.lib, self.rules = a, lib, rules
        self.s, self.face = a["summary"], a["face"]
        self.px = self.face["px_mm"]
        self.comps = a["components"]
        self.region, self.labels, self.T = z["region"], z["labels"], z["heat"]
        self.k = a["heat"]["step"]
        self.board = self.s["is_board"]
        self.gap = self.face["solder_gap_mm"]
        self.keep = self.face["edge_keepout_mm"]
        self.edge_dist = (
            ndi.distance_transform_edt(np.pad(self.region, 1))[1:-1, 1:-1] * self.px
        )  # pad: the board edge counts as edge
        self.dg = max(1, int(round((0.2 if self.board else 1.0) / self.px)))  # search grid step (pixels)

    def mm(self, r, c):
        """Pixel (row, col) to board millimetres (x from the left edge, y from the bottom edge)."""
        return round((c - self.face["left"]) * self.px, 1), round((self.face["bottom"] - r) * self.px, 1)

    def temp(self, r, c):
        """Estimated temperature (°C) at a pixel; ambient where there is no heat data."""
        T = self.T
        rr, cc = min(T.shape[0] - 1, int(r // self.k)), min(T.shape[1] - 1, int(c // self.k))
        v = T[rr, cc]
        return float(v) if np.isfinite(v) else self.rules["ambient_c"]

    def comp(self, cid):
        """The component with id ``cid`` (raises ``StopIteration`` if there is none)."""
        return next(c for c in self.comps if c["id"] == cid)

    def dist_to_type(self, r, c, types, exclude=None):
        """Distance (mm) from a point to the nearest part of one of ``types``, or ``None`` if there is none."""
        best = None
        for o in self.comps:
            if o["type"] in types and o["id"] != exclude:
                d = np.hypot(o["row"] - r, o["col"] - c) * self.px - max(o["width_mm"], o["length_mm"]) / 2
                best = d if best is None else min(best, d)
        return None if best is None else max(0.0, best)

    def place(self, w, h, typ, exclude=None, near=None, side=None, n_best=3, heat_w=None, away_from=None):
        """Every position where a w x h part (plus its clearance) fits; scored; best few returned with checks."""
        t = self.lib.get(typ, {})
        clear = max(t.get("clearance_mm", 0.5), self.gap)
        heat_w = t.get("heat_w", 0.0) if heat_w is None else heat_w
        occ = self.labels > 0
        if exclude:
            occ &= self.labels != exclude
        blocked = ndi.binary_dilation(occ, iterations=max(1, int(round(clear / self.px))))
        allowed = ndi.binary_erosion(self.region, iterations=max(1, int(round(self.keep / self.px)))) & ~blocked
        g = self.dg
        A = allowed[::g, ::g]
        cands = []
        turns = {(w, h), (h, w)} if self.board else {(w, h)}  # ports on a panel keep their orientation
        for ww, hh in turns:
            cw, ch = max(1, int(np.ceil(ww / (self.px * g)))), max(1, int(np.ceil(hh / (self.px * g))))
            ok = ndi.minimum_filter(A.astype(np.uint8), size=(ch | 1, cw | 1), mode="constant", cval=0).astype(bool)
            rr, cc = np.nonzero(ok)
            for r_, c_ in zip(rr * g, cc * g, strict=False):
                cands.append((r_, c_, ww, hh))
        if not cands:
            return [], dict(clearance_mm=clear, heat_w=heat_w)
        cands = np.array(cands, float)
        if away_from is not None:  # a move must actually go somewhere else
            r0_, c0_, dmin = away_from
            far = np.hypot(cands[:, 0] - r0_, cands[:, 1] - c0_) * self.px > dmin
            if not far.any():
                return [], dict(clearance_mm=clear, heat_w=heat_w, candidates=0)
            cands = cands[far]
        R, C, WW, HH = cands.T
        edge = self.edge_dist[R.astype(int), C.astype(int)]
        if t.get("edge"):
            keep = edge <= np.maximum(WW, HH) / 2 + self.keep + 1.5
            if keep.any():
                cands, R, C, WW, HH, edge = cands[keep], R[keep], C[keep], WW[keep], HH[keep], edge[keep]
        Tn = np.array([self.temp(r, c) for r, c in zip(R, C, strict=False)])
        own = heat_w * theta(self.lib, typ, self.rules)
        Tafter = Tn + own
        limit, amb = self.rules["max_board_temp_c"], self.rules["ambient_c"]
        heat_s = np.clip((limit - Tafter) / (limit - amb), 0, 1) * (1.5 if typ in HEAT_SENSITIVE else 1.0)
        near_types = [near] if near else t.get("near", [])
        dn = np.array(
            [self.dist_to_type(r, c, near_types, exclude) if near_types else None for r, c in zip(R, C, strict=False)],
            dtype=object,
        )
        near_s = np.array([np.exp(-d / 8) if d is not None else 0.5 for d in dn])
        far_p = np.array(
            [min(1.0, (d - 10) / 20) if d is not None and d > 10 else 0 for d in dn]
        )  # electrical: related parts within ~10 mm
        avoid = t.get("avoid_near", [])
        da = np.array(
            [self.dist_to_type(r, c, avoid, exclude) if avoid else None for r, c in zip(R, C, strict=False)],
            dtype=object,
        )
        avoid_p = np.array([max(0, (6 - d) / 6) if d is not None else 0 for d in da])
        snug = np.exp(-np.minimum(edge, 30) / 6)  # close to an edge keeps the big free areas whole
        if heat_w > 0.2:  # a heat source: keep away from other heat sources
            hot = [o["type"] for o in self.comps if o.get("heat_w", 0) > 0.2]
            dh = np.array([self.dist_to_type(r, c, hot, exclude) or 30 for r, c in zip(R, C, strict=False)])
            spread = 1 - np.exp(-dh / 10)
        else:
            spread = np.zeros(len(R))
        side_s = np.zeros(len(R))
        if side in ("left", "right", "top", "bottom", "centre", "corner", "edge"):
            fr, fc = np.nonzero(self.region)
            u = (C - fc.min()) / max(1, np.ptp(fc))
            v = (R - fr.min()) / max(1, np.ptp(fr))
            side_s = {
                "left": 1 - u,
                "right": u,
                "top": 1 - v,
                "bottom": v,
                "centre": 1 - 2 * np.hypot(u - 0.5, v - 0.5),
                "corner": 2 * np.maximum(np.abs(u - 0.5), np.abs(v - 0.5)),
                "edge": np.exp(-edge / 3),
            }[side]
        score = (
            0.3 * heat_s
            + 0.35 * near_s
            + 0.1 * snug
            + 0.15 * spread
            + (0.4 * side_s if side else 0)
            - 0.4 * avoid_p
            - 0.5 * far_p
        )
        order = np.argsort(-score)
        picks = []
        for i in order:
            if all(np.hypot(R[i] - R[j], C[i] - C[j]) * self.px > max(WW[i], HH[i]) for j in picks):
                picks.append(i)
            if len(picks) == n_best:
                break
        opts = []
        for rank, i in enumerate(picks, 1):
            opts.append(
                self.checks(
                    rank,
                    R[i],
                    C[i],
                    WW[i],
                    HH[i],
                    typ,
                    clear,
                    heat_w,
                    Tn[i],
                    Tafter[i],
                    exclude,
                    near_types,
                    dn[i],
                    avoid,
                    da[i],
                    edge[i],
                    score[i],
                )
            )
        return opts, dict(clearance_mm=clear, heat_w=heat_w, candidates=len(R))

    def footprint(self, r, c, w, h):
        """Boolean mask of a ``w`` x ``h`` mm rectangle centred on (r, c)."""
        m = np.zeros(self.region.shape, bool)
        hw, hh = w / 2 / self.px, h / 2 / self.px
        m[max(0, int(r - hh)) : int(r + hh) + 1, max(0, int(c - hw)) : int(c + hw) + 1] = True
        return m

    def checks(
        self, rank, r, c, w, h, typ, clear, heat_w, Tnow, Tafter, exclude, near_types, dn, avoid, da, edge, score
    ):
        """Every check for one candidate placement (gap, edge, heat now / after, nearby parts, rules) as one option dict."""
        t = self.lib.get(typ, {})
        fp = self.footprint(r, c, w, h)
        occ = (self.labels > 0) & (self.labels != (exclude or -1))
        gap = float(ndi.distance_transform_edt(~occ)[fp].min() * self.px) if occ.any() else 99.0
        x, y = self.mm(r, c)
        limit, warn = self.rules["max_board_temp_c"], self.rules["warn_temp_c"]
        C = []
        C.append(("Space", "ok", f"{w:.1f} × {h:.1f} mm part + {clear} mm clearance fits here"))
        C.append(
            (
                "Solder gap",
                "ok" if gap >= self.gap else "warn",
                f"{gap:.1f} mm to the nearest part (minimum {self.gap} mm)",
            )
        )
        st = "ok" if Tafter < warn else ("warn" if Tafter < limit else "fail")
        hs = " (this part is heat-sensitive)" if typ in HEAT_SENSITIVE else ""
        C.append(
            (
                "Heat",
                st,
                f"spot is about {Tnow:.0f} °C now; this part adds about {Tafter - Tnow:.0f} °C → {Tafter:.0f} °C "
                f"(warning {warn} °C, max {limit} °C){hs}",
            )
        )
        C.append(
            (
                "Cooling",
                "ok" if edge < 6 or heat_w < 0.2 else "warn",
                f"{edge:.1f} mm from the {'board' if self.board else 'panel'} edge"
                + (" (heat escapes better near an edge / airflow)" if heat_w >= 0.2 else ""),
            )
        )
        if t.get("edge"):
            C.append(
                (
                    "Placement rule",
                    "ok" if edge <= max(w, h) / 2 + self.keep + 1.5 else "fail",
                    "must sit at an edge (plug or card goes in from outside)",
                )
            )
        if near_types and dn is not None:
            C.append(
                (
                    "Close to related parts",
                    "ok" if dn < 10 else "warn",
                    f"{dn:.1f} mm from the nearest {', '.join(near_types)} (short connection wanted, ≤ 10 mm)",
                )
            )
        if avoid and da is not None:
            C.append(
                (
                    "Away from parts it disturbs",
                    "ok" if da >= 6 else "warn",
                    f"{da:.1f} mm from the nearest {', '.join(avoid)} (want ≥ 6 mm)",
                )
            )
        lost = w * h
        C.append(
            (
                "Free space used",
                "info",
                f"{lost:.0f} mm² of {self.s['free_area_mm2']:.0f} mm² free ({100 * lost / max(self.s['free_area_mm2'], 1):.0f}%)",
            )
        )
        return dict(
            rank=rank,
            x_mm=x,
            y_mm=y,
            w_mm=round(w, 1),
            h_mm=round(h, 1),
            row=float(r),
            col=float(c),
            temp_now_c=round(Tnow, 1),
            temp_after_c=round(Tafter, 1),
            gap_mm=round(gap, 2),
            edge_mm=round(edge, 1),
            score=round(float(score), 3),
            checks=C,
        )

    def neighbours(self, comp, within_mm=5.0):
        """Parts within ``within_mm`` of ``comp`` as ``[(part, gap_mm)]``, nearest first."""
        me = self.labels == comp["id"]
        dt = ndi.distance_transform_edt(~me) * self.px
        out = []
        for o in self.comps:
            if o["id"] == comp["id"]:
                continue
            d = float(dt[self.labels == o["id"]].min())
            if d <= within_mm:
                out.append((o, round(d, 1)))
        return sorted(out, key=lambda x: x[1])


# ------------------------------------------------------------------ actions
def answer(out_dir, question, lib=None, rules=None):
    """Answer a layout question on an analysed board: parse it, run the matching engine, add an explanation."""
    lib, rules = (lib, rules) if lib else load_library()
    a, z = load(out_dir)
    L = Layout(a, z, lib, rules)
    act = parse_with_groq(question, L.comps, lib)
    res = dict(question=question, action=act, device=a["summary"]["device"], face=a["summary"]["main_face"])
    fn = {"free": _free, "add": _add, "move": _move, "resize": _resize, "remove": _remove}[act["action"]]
    res.update(fn(L, act))
    return res, L


def _free(L, act):
    spots = L.a["free_spots"]
    rows = []
    for s in spots:
        r0, r1, c0, c1 = s["rect_px"]
        t = L.temp((r0 + r1) / 2, (c0 + c1) / 2)
        rows.append(dict(s, temp_c=round(t, 1)))
    cool = sorted(rows, key=lambda s: s["temp_c"])
    best = max(rows, key=lambda s: s["area_mm2"]) if rows else None
    lines = [
        f"{L.s['free_pct']}% of the {L.s['main_face']} face is free ({L.s['free_area_mm2']} mm²) after a {L.gap} mm solder gap "
        f"and {L.keep} mm edge keep-out."
    ]
    if best:
        lines.append(
            f"Biggest free spot: S{best['id']}, {best['w_mm']} × {best['h_mm']} mm at x {best['x_mm']}, y {best['y_mm']} mm "
            f"(about {best['temp_c']} °C). Fits: {', '.join(best['fits'][:10]) or 'only very small parts'}"
            + (" …" if len(best["fits"]) > 10 else "")
            + "."
        )
    if cool:
        lines.append(
            f"Coolest free spot: S{cool[0]['id']} (~{cool[0]['temp_c']} °C), best for heat-sensitive parts (capacitors, crystal, SIM)."
        )
    hot = [s for s in rows if s["temp_c"] >= L.rules["warn_temp_c"]]
    if hot:
        lines.append(
            f"Spots {', '.join('S' + str(s['id']) for s in hot)} are free but hot (≥ {L.rules['warn_temp_c']} °C): "
            f"that space is cooling room around the hot parts. Put only heat-tolerant parts there, or leave it empty."
        )
    return dict(verdict=lines[0], spots=rows, reasons=lines[1:], options=[])


def _heatsink(L, act):
    """A heatsink goes ON the hot part. Pick the target (asked, or the hottest part) and estimate the effect."""
    t = L.lib["heatsink"]
    hot = [c for c in L.comps if c.get("heat_w", 0) > 0]
    if not hot:
        return dict(verdict="No part here gives off enough heat to need a heatsink.", options=[], reasons=[])
    c = L.comp(act["target"]) if act.get("target") else max(hot, key=lambda c: c.get("temp_est_c") or 0)
    P = c.get("heat_w", 0)
    T0 = c.get("temp_est_c") or L.rules["ambient_c"]
    sw, sh = min(t["w"], c["width_mm"]), min(t["d"], c["length_mm"])
    cut = 0.5 if (sw * sh) >= 0.8 * t["w"] * t["d"] else 0.5 * (sw * sh) / (t["w"] * t["d"])
    T1 = T0 - P * theta(L.lib, c["type"], L.rules) * cut  # a small passive heatsink roughly halves the part's own rise
    top = c["height_mm"] + t["h"]
    verdict = (
        f"Yes: put it on top of #{c['id']} ({c['type']}, {c['width_mm']} × {c['length_mm']} mm), the hottest part. "
        f"Estimated {T0:.0f} → {T1:.0f} °C."
    )
    reasons = [
        f"A {t['w']} × {t['d']} × {t['h']} mm heatsink mounts on the component, so it requires no additional PCB area"
        + (f"; it covers {sw:.0f} × {sh:.0f} mm of the part's top" if (sw, sh) != (t["w"], t["d"]) else "")
        + ".",
        f"Total height becomes about {top:.1f} mm above the PCB surface: confirm the enclosure has sufficient clearance.",
        f"It works best with airflow over it or a thermal pad to the case; keep the area around #{c['id']} open for air.",
    ]
    return dict(verdict=verdict, options=[], reasons=reasons, resize=None)


def _add(L, act):
    typ = act["type"]
    if typ == "heatsink":
        return _heatsink(L, act)
    if typ not in L.lib:
        return dict(
            verdict=f"I couldn't tell which part to add from the question. Known parts: {', '.join(L.lib)}.",
            options=[],
            reasons=[],
        )
    t = L.lib[typ]
    opts, info = L.place(t["w"], t["d"], typ, near=act["near"], side=act["side"], n_best=max(3, act["count"]))
    reasons = [
        f"A {typ} is about {t['w']} × {t['d']} mm, needs {info['clearance_mm']} mm clearance, gives off about {info['heat_w']} W"
        f"{', and must sit at an edge' if t.get('edge') else ''}. Role: {t.get('role', '')}."
    ]
    if not opts:
        need = (t["w"] + 2 * info["clearance_mm"], t["d"] + 2 * info["clearance_mm"])
        big = max(L.a["free_spots"], key=lambda s: s["area_mm2"]) if L.a["free_spots"] else None
        verdict = (
            f"No: there is no free spot of {need[0]:.1f} × {need[1]:.1f} mm{' at an edge' if t.get('edge') else ''}."
        )
        if big:
            reasons.append(f"The biggest free spot is {big['w_mm']} × {big['h_mm']} mm (S{big['id']}).")
        reasons += make_room_ideas(L, need)
        return dict(verdict=verdict, options=[], reasons=reasons)
    o = opts[0]
    n = act["count"]
    many = f" ({n} wanted: {len(opts)} separate positions found)" if n > 1 else ""
    verdict = (
        f"Yes{many}. Best position: x {o['x_mm']}, y {o['y_mm']} mm "
        f"({o['w_mm']} × {o['h_mm']} mm). Estimated {o['temp_after_c']} °C there after adding it."
    )
    worst = [c for c in o["checks"] if c[1] in ("warn", "fail")]
    if worst:
        verdict += " Watch: " + "; ".join(f"{c[0].lower()}: {c[2]}" for c in worst) + "."
    reasons.append(
        f"{info.get('candidates', 0)} possible positions checked; ranked on heat, distance to related parts, keeping big free areas whole"
        f"{', and your requested side (' + act['side'] + ')' if act['side'] else ''}."
    )
    return dict(verdict=verdict, options=opts, reasons=reasons)


def make_room_ideas(L, need):
    """When something doesn't fit: which single part, if moved or shrunk, would open a big enough spot."""
    ideas = []
    for c in sorted(L.comps, key=lambda c: -c["area_mm2"])[:6]:
        if c["kind"] != "protrusion" or c["type"] in ("mounting hole",):
            continue
        lab = L.labels.copy()
        lab[lab == c["id"]] = 0
        occ = ndi.binary_dilation(lab > 0, iterations=max(1, int(round(L.gap / L.px))))
        free = ndi.binary_erosion(L.region, iterations=max(1, int(round(L.keep / L.px)))) & ~occ
        k = max(1, int(round((0.25 if L.board else 1.0) / L.px)))
        _area, r0, r1, c0, c1 = largest_rectangle(free[::k, ::k])
        w, h = (c1 - c0 + 1) * k * L.px, (r1 - r0 + 1) * k * L.px
        if (w >= need[0] and h >= need[1]) or (h >= need[0] and w >= need[1]):
            ideas.append(
                f"Moving or shrinking component {c['id']} ({c['type']}, {c['width_mm']} × {c['length_mm']} mm) would open a "
                f'{w:.1f} × {h:.1f} mm spot — ask: "move #{c["id"]}" or "make #{c["id"]} smaller".'
            )
    return ideas[:3] or [
        "No single component frees enough area; consider the other side of the PCB or a smaller variant of the component."
    ]


def _move(L, act):
    if not act["target"]:
        return dict(
            verdict='Which component? Use its number from components.png, e.g. "move #7".', options=[], reasons=[]
        )
    c = L.comp(act["target"])
    opts, _info = L.place(
        c["width_mm"],
        c["length_mm"],
        c["type"],
        exclude=c["id"],
        near=act["near"],
        side=act["side"],
        heat_w=c.get("heat_w"),
        away_from=(c["row"], c["col"], max(c["width_mm"], c["length_mm"])),
    )
    now_t = c.get("temp_est_c")
    reasons = [
        f"Component {c['id']} ({c['type']}) is {c['width_mm']} × {c['length_mm']} mm at x {c['x_mm']}, y {c['y_mm']} mm, "
        f"about {now_t} °C now, {c.get('heat_w', 0)} W."
    ]
    if not opts:
        return dict(verdict="No other position fits it with the needed clearance.", options=[], reasons=reasons)
    o = opts[0]
    gain = (now_t or 0) - o["temp_after_c"]
    bad = [ch for ch in o["checks"] if ch[1] in ("warn", "fail")]
    if bad:
        verdict = (
            f"Not recommended. The best free position (x {o['x_mm']}, y {o['y_mm']} mm) would be "
            f"{'cooler' if gain > 0 else 'warmer'} by {abs(gain):.0f} °C, but: "
            + "; ".join(f"{ch[0].lower()} — {ch[2]}" for ch in bad)
            + ". Keeping it where it is is the safer choice."
        )
    else:
        verdict = (
            f"Best new position: x {o['x_mm']}, y {o['y_mm']} mm. Estimated {o['temp_after_c']} °C there "
            f"({'cooler' if gain > 0 else 'warmer'} by {abs(gain):.0f} °C than now), all checks pass."
        )
    nb = L.neighbours(c)
    if nb:
        reasons.append(
            "Parts within 5 mm of its current place (they gain room or lose heat when it moves): "
            + ", ".join(f"#{o_['id']} {o_['type']} ({d} mm)" for o_, d in nb[:5])
            + "."
        )
    reasons.append("Moving it also moves its solder pads and traces: check the routing to the parts it connects to.")
    return dict(verdict=verdict, options=opts, reasons=reasons)


def _resize(L, act):
    if not act["target"]:
        return dict(
            verdict='Which component? Use its number from components.png, e.g. "make #3 smaller by 30%".',
            options=[],
            reasons=[],
        )
    c = L.comp(act["target"])
    w0, h0 = c["width_mm"], c["length_mm"]
    if act["new_size"]:
        w1, h1 = act["new_size"]
    else:
        s = act["scale"] or 0.75
        w1, h1 = w0 * s, h0 * s
    A0, A1 = w0 * h0, w1 * h1
    P = c.get("heat_w", 0.0)
    T0 = c.get("temp_est_c") or L.rules["ambient_c"]
    own0 = P * theta(L.lib, c["type"], L.rules)
    own1 = own0 * np.sqrt(A0 / A1)  # same heat through a smaller area: the spreading resistance rises ~1/sqrt(area)
    T1 = T0 - own0 + own1
    d0, d1 = (P / (A0 / 100), P / (A1 / 100)) if P else (0, 0)
    reasons = [
        f"Component {c['id']} ({c['type']}): {w0} × {h0} mm → {w1:.1f} × {h1:.1f} mm "
        f"({'saves' if A1 < A0 else 'needs'} {abs(A0 - A1):.0f} mm²)."
    ]
    warn, limit = L.rules["warn_temp_c"], L.rules["max_board_temp_c"]
    opts = []
    if P:
        reasons.append(
            f"Heat stays about {P} W, so heat per area goes from {d0:.2f} to {d1:.2f} W/cm² "
            f"({100 * (d1 / d0 - 1):+.0f}%); estimated part temperature {T0:.0f} → {T1:.0f} °C."
        )
    lab = L.labels.copy()
    lab[lab == c["id"]] = 0
    occ_wo = lab > 0
    new_fp = L.footprint(c["row"], c["col"], w1, h1)
    clear = max(L.lib.get(c["type"], {}).get("clearance_mm", 0.5), L.gap)
    if A1 > A0:
        hit = ndi.binary_dilation(new_fp, iterations=max(1, int(round(clear / L.px)))) & occ_wo
        blockers = sorted(set(lab[hit].ravel()) - {0})
        out = (new_fp & ~L.region).any()
        if blockers or out:
            verdict = f"Not in place: the bigger part would hit {', '.join('#' + str(b) + ' ' + L.comp(b)['type'] for b in blockers) or 'the PCB edge'}."
            opts, _ = L.place(w1, h1, c["type"], exclude=c["id"], heat_w=P)
            if opts:
                verdict += f" It fits if moved to x {opts[0]['x_mm']}, y {opts[0]['y_mm']} mm."
        else:
            verdict = (
                f"Yes, it fits in place. It runs cooler (about {T1:.0f} °C) because the heat spreads over more area."
            )
        return dict(
            verdict=verdict,
            options=opts,
            reasons=reasons,
            resize=dict(old=[w0, h0], new=[round(w1, 1), round(h1, 1)], T_old=T0, T_new=round(T1, 1)),
        )
    # smaller: what fits in the freed space (around the part)
    occ_new = occ_wo | new_fp
    blocked = ndi.binary_dilation(occ_new, iterations=max(1, int(round(L.gap / L.px))))
    free = ndi.binary_erosion(L.region, iterations=max(1, int(round(L.keep / L.px)))) & ~blocked
    r0, r1, c0, c1 = c["bbox_px"]
    pad = int(max(r1 - r0, c1 - c0) * 0.6)
    win = np.zeros_like(free)
    win[max(0, r0 - pad) : r1 + pad, max(0, c0 - pad) : c1 + pad] = True
    k = max(1, int(round((0.2 if L.board else 1.0) / L.px)))
    _area, q0, q1, p0, p1 = largest_rectangle((free & win)[::k, ::k])
    fw, fh = (p1 - p0 + 1) * k * L.px, (q1 - q0 + 1) * k * L.px
    fits = [
        n
        for n, t in L.lib.items()
        if t["h"] > 0
        and n not in ("header pin",)
        and (
            (t["w"] + 2 * t["clearance_mm"] <= fw and t["d"] + 2 * t["clearance_mm"] <= fh)
            or (t["d"] + 2 * t["clearance_mm"] <= fw and t["w"] + 2 * t["clearance_mm"] <= fh)
        )
    ]
    reasons.append(
        f"Biggest free spot next to it afterwards: {fw:.1f} × {fh:.1f} mm, enough for: {', '.join(fits) or 'only small passives'}."
    )
    if warn <= T1:
        sens = [(o, d) for o, d in L.neighbours(c, 6) if o["type"] in HEAT_SENSITIVE]
        need_w = P * (warn - (T0 - own0)) / max(own1, 1e-9) if own1 else P
        ideas = [
            "add a heatsink on top (≈14 × 14 mm, needs height clearance) or thermal pads to the case",
            "keep a ring of at least 2 mm around it free of other parts (copper/vias there spread the heat)",
            f"use a lower-power variant: to stay under {warn} °C it should give off at most about {max(0, need_w):.1f} W",
        ]
        if sens:
            ideas.append(
                "move heat-sensitive neighbours further away: "
                + ", ".join(f"#{o['id']} {o['type']} ({d} mm)" for o, d in sens)
            )
        verdict = (
            f"Possible, but it gets hotter: about {T1:.0f} °C (warning {warn} °C{', max ' + str(limit) + ' °C' if limit <= T1 else ''}). "
            f"It frees {A0 - A1:.0f} mm²."
        )
        reasons.append("To make it safe: " + "; ".join(ideas) + ".")
    else:
        verdict = f"Yes. It frees {A0 - A1:.0f} mm² and stays at about {T1:.0f} °C (under the {warn} °C warning)."
    return dict(
        verdict=verdict,
        options=opts,
        reasons=reasons,
        resize=dict(old=[w0, h0], new=[round(w1, 1), round(h1, 1)], T_old=T0, T_new=round(T1, 1)),
    )


def _remove(L, act):
    if not act["target"]:
        return dict(
            verdict='Which component? Use its number from components.png, e.g. "remove #4".', options=[], reasons=[]
        )
    c = L.comp(act["target"])
    act2 = dict(act, new_size=[0.01, 0.01], scale=None)
    r = _resize(L, act2)
    freed = c["width_mm"] * c["length_mm"]
    cool = c.get("heat_w", 0) * theta(L.lib, c["type"], L.rules)
    verdict = f"Removing #{c['id']} ({c['type']}) frees about {freed:.0f} mm²" + (
        f" and lowers the area around it by up to {cool:.0f} °C." if cool else "."
    )
    return dict(verdict=verdict, options=[], reasons=[x for x in r["reasons"] if x.startswith("Biggest free spot")])


# ------------------------------------------------------------------ 4. explanation
def reason_with_groq(res, L):
    """Groq reviews the measured facts and the calculated options and gives its engineering reasoning (None without a key)."""
    from l3d.ai import groq_ai

    if not groq_ai.available():
        return None
    try:
        return groq_ai.reason(res, L)
    except Exception as e:
        return {"error": str(e)}
