"""2D photo -> every part found and named (based on the team's Gemini engine; now works with Claude, Gemini or Groq).

Steps for one photo:
  1. board check (quick model): is it a board? brand/model? form factor? where is the board in the photo?
  2. pass 1 (detect model): whole photo for large parts + overlapping tiles for every part
  3. pass 2: the SAME photo ROTATED 90 degrees, small-part prompt, smaller tiles (an independent second look)
  4. merge duplicates from overlapping tiles; pair up the parts both passes found
  5. confidence = model's own confidence + whether both passes found it;
     estimated total parts on the board = capture-recapture (Chapman) from how much the two passes agree
     -> coverage % (how much of the board we found) and extraction % (found AND named with confidence)
  6. close-up check: every part still below 75% is cut out, zoomed, and sent again on numbered contact
     sheets (12 parts per AI call) WITHOUT our first guess; agreement raises confidence, a clear different
     answer renames the part, a disagreement is flagged for review
Boxes are returned in 0-1 coordinates of the ORIGINAL photo.
"""

import concurrent.futures as cf
import math
import re

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

from l3d.ai import llm

MIN_CONF = 0.5
MAX_SIDE = 4000
MAX_TILES = 16
MIN_TILE_PX = 400
PASS_CFG = {1: dict(target=1000, ov=0.30, min_n=1), 2: dict(target=650, ov=0.35, min_n=2)}

# name -> library type (most specific first)
CANON = [
    (r"24[- ]?pin|atx power|main power", "24-pin atx power connector"),
    (r"cpu.*power|eps|4\+4|atx12v|\b12v\b|cpu.*(8|4)[- ]?pin", "cpu power connector"),
    (r"m\.2|nvme|\bm2\b", "m.2 slot"),
    (r"\bram\b|dimm|memory slot|ddr\d? slot|memory", "ram slot"),
    (r"cpu socket|socket|\blga\d*|\bam[345]\b|\bsp[3-6]\b", "cpu socket"),
    (r"x16|16x|pcie.*16|pci-e.*16", "pcie x16 slot"),
    (r"pcie|pci-e|pci express|\bx1\b|\bx4\b|\bx8\b", "pcie x1 slot"),
    (r"\bpci\b", "pci slot"),
    (r"sata", "sata ports"),
    (r"cmos|battery|cr2032|coin cell", "cmos battery"),
    (r"chipset|pch|southbridge|north ?bridge|south ?bridge", "chipset heatsink"),
    (r"vrm|heat ?sink|heat ?spreader|cooler", "vrm heatsink"),
    (r"mosfet|power stage|dr\.?mos", "mosfet"),
    (r"inductor|choke|coil", "choke"),
    (r"electrolytic|polymer cap|solid cap|aluminum cap", "electrolytic capacitor"),
    (r"tantalum", "tantalum capacitor"),
    (r"capacitor|\bcap\b|mlcc", "capacitor"),
    (r"resistor|\bres\b", "resistor"),
    (r"crystal|oscillator|xtal", "crystal"),
    (r"\bleds?\b", "led"),
    (r"diode", "diode"),
    (r"button|switch", "button"),
    (r"audio header|front audio|hd audio", "pin header"),
    (r"audio|codec", "audio chip"),
    (r"bios|flash chip|\bspi\b", "bios chip"),
    (r"\blan\b|ethernet|network|\bphy\b", "lan chip"),
    (r"super ?i/?o|\bec\b|embedded controller|ite|nuvoton", "super io chip"),
    (r"front panel|system panel|f_panel", "front panel header"),
    (r"usb.*header|usb3? header|internal usb", "usb header"),
    (r"usb[\s-]?c|type[\s-]?c", "usb-c connector"),
    (r"i/o|io port|back panel|rear|io shield|hdmi|displayport|usb port", "i/o ports"),
    (r"fan|pump", "fan header"),
    (r"screw|mounting", "mounting hole"),
    (r"jumper", "jumper"),
    (r"header", "pin header"),
    (r"connector|port", "connector"),
    (r"\bic\b|chip|controller|\bsoc\b|processor", "ic"),
]


def canonical(name):
    """Map an AI part name to a library type ('DDR4 DIMM slot' -> 'ram slot'), or ``None``."""
    n = (name or "").lower()
    for pat, key in CANON:
        if re.search(pat, n):
            return key
    return None


def is_unknown(n):
    """True when the AI gave no usable name ('unknown', 'component', empty...)."""
    n = (n or "").strip().lower()
    return (
        n == ""
        or n.startswith(("unknown", "unidentified", "unclear", "unrecognized"))
        or n in ("component", "part", "other", "object", "item", "n/a")
    )


# ------------------------------------------------------------------ prompts
_RULES = """Skip any part that is cut off by the crop edge (it appears in another crop). Do NOT list the bare board,
traces, silkscreen text or logos. Give every part its own entry; never group parts. For each part give:
- name: short specific name (e.g. "SMD resistor", "electrolytic capacitor", "ceramic capacitor", "choke", "MOSFET",
  "IC chip", "PCIe x16 slot", "RAM slot", "CPU socket", "VRM heatsink")
- box_2d: [ymin, xmin, ymax, xmax] normalized 0-1000 relative to THIS image (tight box)
- conf: honest confidence 0-1 that the name is right (lower when tiny, blurry or dark)
- marking: any text or part number readable on it, else ""
If you can see a component but cannot tell what it is, still list it with name "unknown component".
Return ONLY a JSON list, no other text:
[{"name": "SMD resistor", "box_2d": [120, 340, 150, 380], "conf": 0.7, "marking": ""}]"""
TILE_PROMPT = (
    """This image is a CROP (a tile) of a high-resolution photo of a circuit board (motherboard / server board).
The board may be rotated. List EVERY individual component fully or mostly (over 60%) inside this crop, large and small:
SMD resistors, capacitors (ceramic and electrolytic), chokes, MOSFETs, diodes, ICs, crystals, LEDs, buttons, jumpers,
fuses, connectors, headers, slots, sockets, battery, heatsinks, screw holes.
"""
    + _RULES
)
SMALL_PROMPT = (
    """This image is a zoomed CROP of a circuit board photo (the board may be rotated). Focus on SMALL parts,
which are easy to miss. Scan region by region and list every tiny part fully or mostly (over 60%) inside the crop:
SMD resistors, ceramic capacitors, electrolytic/polymer capacitors, chokes, MOSFETs / power stages, small ICs, diodes,
LEDs, crystals, fuses, jumpers, buttons, screw holes. Also list larger parts clearly inside the crop.
"""
    + _RULES
)
FULL_PROMPT = (
    """This is a photo of a whole circuit board (motherboard / server board; it may be rotated). List only the
LARGE components (bigger than about 3% of the image width): CPU socket, each RAM slot separately, PCIe / PCI / M.2 slots,
chipset heatsink, VRM heatsinks, I/O back panel, power connectors, SATA port blocks, large headers, CMOS battery.
"""
    + _RULES
)
CHECK_PROMPT = """Look at this image. Reply with ONLY a JSON object:
{"is_board": true/false (is it a printed circuit board such as a motherboard, server board, modem or PCB),
 "kind": "motherboard" | "server board" | "small PCB" | "other",
 "brand": "...", "model": "..." (only if readable, else ""),
 "form_factor": "ATX" | "Micro-ATX" | "Mini-ITX" | "E-ATX" | "server" | "unknown",
 "view": "top" | "angled" | "bottom" | "other",
 "board_box": [ymin, xmin, ymax, xmax] normalized 0-1000 (the board's outline in the image),
 "reason": "one short sentence"}"""


# ------------------------------------------------------------------ image helpers
def upscale_min(img, target=1024):
    """Enlarge an image so its longer side is at least ``target`` px (smaller images lose small parts)."""
    m = max(img.size)
    if m < target:
        s = target / m
        img = img.resize((max(1, int(img.width * s)), max(1, int(img.height * s))), Image.Resampling.LANCZOS)
    return img


def enhance(img, target=1280):
    """Upscale, auto-contrast and sharpen a tile so small parts are easier to read."""
    img = upscale_min(img.convert("RGB"), target)
    img = ImageOps.autocontrast(img, cutoff=1)
    img = ImageEnhance.Contrast(img).enhance(1.1)
    return img.filter(ImageFilter.UnsharpMask(radius=2, percent=120, threshold=3))


def rotate90(img):
    """Rotate an image 90° counter-clockwise (the second detection pass looks at the rotated photo)."""
    return img.transpose(Image.Transpose.ROTATE_90)  # counter-clockwise


def unrotate_box(b):
    """Box (x1, y1, x2, y2) in the 90-degree-rotated photo -> box in the original photo (all 0-1)."""
    x1, y1, x2, y2 = b
    return (1 - y2, x1, 1 - y1, x2)


# ------------------------------------------------------------------ geometry
def area(b):
    """Area of a box ``[x1, y1, x2, y2]`` (normalised units)."""
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def inter(a, b):
    """Intersection area of two boxes."""
    return max(0.0, min(a[2], b[2]) - max(a[0], b[0])) * max(0.0, min(a[3], b[3]) - max(a[1], b[1]))


def iou(a, b):
    """Intersection over union of two boxes (0 = apart, 1 = identical)."""
    i = inter(a, b)
    u = area(a) + area(b) - i
    return i / u if u > 0 else 0.0


def cover(a, b):
    """Share of box ``a`` covered by box ``b``."""
    return inter(a, b) / area(a) if area(a) > 0 else 0.0


def center_in(a, b):
    """True when the centre of ``a`` lies inside ``b``."""
    cx, cy = (a[0] + a[2]) / 2, (a[1] + a[3]) / 2
    return b[0] <= cx <= b[2] and b[1] <= cy <= b[3]


def size_ratio(a, b):
    """Smaller area over larger area of two boxes (1 = same size)."""
    x, y = area(a), area(b)
    return min(x, y) / max(x, y) if max(x, y) > 0 else 0.0


def _same_kind(p, q):
    return p["unknown"] or q["unknown"] or p["type"] == q["type"]


def is_dup(p, k):
    """True when detections ``p`` and ``k`` are the same physical part (overlap, kind and size rules)."""
    pb, kb = p["box"], k["box"]
    i = iou(pb, kb)
    if i > 0.5:
        return True
    if not _same_kind(p, k):
        return False
    if i > 0.25:
        return True
    c = max(cover(pb, kb), cover(kb, pb))
    if c > 0.8:
        if (p["unknown"] or k["unknown"]) and p["type"] != k["type"]:
            return size_ratio(pb, kb) >= 0.33
        return True
    return False


def dedupe(parts):
    """Remove duplicate detections, keeping named, complete and confident boxes first."""
    kept = []
    for p in sorted(parts, key=lambda t: (t["unknown"], t.get("clipped", False), -t["self"])):
        if not any(is_dup(p, k) for k in kept):
            kept.append(p)
    return kept


def match_passes(A, B):
    """Pair detections of pass 1 and pass 2 that are the same part (greedy, by overlap)."""
    used, pairs = set(), []
    for i, a in enumerate(A):
        best, bj = 0.0, None
        for j, b in enumerate(B):
            if j in used:
                continue
            s = iou(a["box"], b["box"])
            if s < 0.3 and (center_in(a["box"], b["box"]) or center_in(b["box"], a["box"])):
                s = 0.3
            if s > best:
                best, bj = s, j
        if bj is not None and best >= 0.25:
            used.add(bj)
            pairs.append((i, bj))
    return pairs


def adaptive_grid(W, H, target, ov, min_n=1, max_tiles=MAX_TILES):
    """Tile grid for a ``W`` x ``H`` image: tiles near ``target`` px with overlap ``ov``, capped in count."""

    def n_for(L, t):
        """Number of tiles along one side of length ``L`` for tile size ``t``."""
        n = 1 if t >= L else math.ceil((L / t - ov) / (1 - ov))
        cap = max(1, int((L / MIN_TILE_PX - ov) / (1 - ov)))
        return max(1, min(max(min_n, n), 6, cap))

    t = float(target)
    while True:
        nc, nr = n_for(W, t), n_for(H, t)
        if nc * nr <= max_tiles or t > max(W, H):
            break
        t *= 1.15

    def axis(L, n):
        """``(start, size)`` of each tile along one side."""
        if n == 1:
            return [(0, L)]
        size = L / (n - (n - 1) * ov)
        step = size * (1 - ov)
        return [(int(round(min(i * step, L - size))), int(round(size))) for i in range(n)]

    xs, ys = axis(W, nc), axis(H, nr)
    return [(x, y, min(tw, W - x), min(th, H - y)) for (y, th) in ys for (x, tw) in xs], (nc, nr)


def _to_parts(raw, x0, y0, tw, th, W, H, rotated):
    whole = tw >= W - 1 and th >= H - 1
    out = []
    for it in raw if isinstance(raw, list) else []:
        try:
            ymin, xmin, ymax, xmax = [min(max(float(v), 0.0), 1000.0) for v in it["box_2d"]]
            conf = float(it.get("conf", 0.6))
        except (KeyError, ValueError, TypeError):
            continue
        conf = conf / 100 if conf > 1 else conf
        if ymax - ymin < 1 or xmax - xmin < 1 or (ymax - ymin) * (xmax - xmin) / 1e6 > 0.6:
            continue
        # a box touching the tile edge is probably a part cut off by the crop: the complete box elsewhere wins
        clipped = (not whole) and (min(xmin, ymin) <= 3 or max(xmax, ymax) >= 997)
        box = (
            (x0 + xmin / 1000 * tw) / W,
            (y0 + ymin / 1000 * th) / H,
            (x0 + xmax / 1000 * tw) / W,
            (y0 + ymax / 1000 * th) / H,
        )
        if rotated:
            box = unrotate_box(box)
        raw_name = str(it.get("name", "")).strip()
        unk = is_unknown(raw_name)
        typ = None if unk else canonical(raw_name)
        out.append(
            dict(
                name="Unknown component" if unk else raw_name[:1].upper() + raw_name[1:],
                type=typ or "unknown",
                box=box,
                unknown=unk or typ is None,
                self=max(0.0, min(1.0, conf)),
                clipped=clipped,
                mark=str(it.get("marking") or "").strip(),
            )
        )
    return out


# ------------------------------------------------------------------ close-up check (pass 3)
VERIFY_BELOW = 0.75
VERIFY_MAX = 96
SHEET_COLS, SHEET_ROWS, CELL = 4, 3, 300

VERIFY_PROMPT = (
    """This sheet has numbered close-ups of parts on one computer motherboard / circuit board.
In each cell the RED box marks the part; the rest of the cell is only context.
For every cell, say what the part inside the red box is. Use common names such as: SMD resistor, ceramic capacitor,
electrolytic capacitor, polymer capacitor, inductor, MOSFET, VRM, IC, controller chip, crystal, LED, diode, fuse,
fan header, USB header, front panel header, audio codec, LAN controller, BIOS chip, super I/O chip, jumper, screw hole,
SATA port, M.2 slot, PCIe slot, RAM slot, heatsink, connector, test point.
If you really cannot tell, use "unknown component".
Return ONLY a JSON list, one entry per cell, nothing else:
[{"n": 1, "name": "ceramic capacitor", "conf": 0.8, "marking": ""}]
- n: the cell number
- conf: honest 0-1 confidence that the name is right
- marking: any text printed on the part you can read, else """
    ""
)


def _font(size):
    for f in ("DejaVuSans-Bold.ttf", "arialbd.ttf", "Arial Bold.ttf"):
        try:
            return ImageFont.truetype(f, size)
        except OSError:
            pass
    return ImageFont.load_default()


def contact_sheet(img, boxes):
    """Numbered close-ups (red box = the part) on one sheet; returns the sheet image."""
    W, H = img.size
    sheet = Image.new("RGB", (SHEET_COLS * CELL, SHEET_ROWS * CELL), (255, 255, 255))
    dr, font = ImageDraw.Draw(sheet), _font(26)
    for k, b in enumerate(boxes):
        x0, y0, x1, y1 = b[0] * W, b[1] * H, b[2] * W, b[3] * H
        bw, bh = max(x1 - x0, 4), max(y1 - y0, 4)
        side = max(max(bw, bh) * 1.3, min(bw, bh) * 3) + 24  # the part plus some context (less for long parts)
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        L, T = max(0, cx - side / 2), max(0, cy - side / 2)
        R, B = min(W, L + side), min(H, T + side)
        crop = img.crop((int(L), int(T), int(R), int(B)))
        s = (CELL - 36) / max(crop.size)
        crop = crop.resize((max(1, int(crop.width * s)), max(1, int(crop.height * s))), Image.Resampling.LANCZOS)
        col, row = k % SHEET_COLS, k // SHEET_COLS
        ox, oy = col * CELL + (CELL - crop.width) // 2, row * CELL + 32 + (CELL - 36 - crop.height) // 2
        sheet.paste(crop, (ox, oy))
        dr.rectangle(
            [ox + (x0 - L) * s - 2, oy + (y0 - T) * s - 2, ox + (x1 - L) * s + 2, oy + (y1 - T) * s + 2],
            outline=(230, 0, 0),
            width=3,
        )
        dr.text((col * CELL + 8, row * CELL + 2), str(k + 1), fill=(0, 0, 0), font=font)
        dr.rectangle([col * CELL, row * CELL, (col + 1) * CELL - 1, (row + 1) * CELL - 1], outline=(180, 180, 180))
    return sheet


def verify(img, parts, model, workers=3, progress=None):
    """Pass 3: a zoomed, independent second opinion on every part we are not yet sure about. Changes parts in place."""
    todo = sorted([q for q in parts if q["conf"] < VERIFY_BELOW], key=lambda q: q["conf"])[:VERIFY_MAX]
    per = SHEET_COLS * SHEET_ROWS
    groups = [todo[i : i + per] for i in range(0, len(todo), per)]
    st = dict(checked=len(todo), confirmed=0, renamed=0, disputed=0, calls=len(groups), failed=0)

    def run(g):
        """Send one contact sheet of close-ups to the model and parse its answers."""
        sheet = contact_sheet(img, [q["box"] for q in g])
        return llm.parse_json(llm.vision(model, sheet, VERIFY_PROMPT, dict(verify=[q["box"] for q in g])), list)

    done = 0
    with cf.ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        futs = {llm.submit(ex, run, g): g for g in groups}
        for f in cf.as_completed(futs):
            g = futs[f]
            done += 1
            try:
                ans = {int(a["n"]): a for a in f.result() if isinstance(a, dict) and "n" in a}
            except Exception:
                st["failed"] += 1
                ans = {}
            for k, q in enumerate(g, 1):
                a = ans.get(k)
                if not a:
                    continue
                vname = str(a.get("name", "")).strip()
                try:
                    vc = float(a.get("conf", 0.6))
                except (TypeError, ValueError):
                    vc = 0.6
                vc = max(0.0, min(1.0, vc / 100 if vc > 1 else vc))
                vunk = is_unknown(vname)
                vtyp = None if vunk else canonical(vname)
                q["verify"] = dict(name=vname, conf=round(vc, 2))
                if (a.get("marking") or "").strip() and not q.get("mark"):
                    q["mark"] = str(a["marking"]).strip()
                if vtyp and not q["unknown"] and vtyp == q["type"]:
                    # two independent looks agree on the name: as strong as being found by both passes
                    q["conf"] = max(q["conf"], 0.5 * max(q["self"], vc) + 0.5)
                    q["verified"] = "confirmed"
                    st["confirmed"] += 1
                elif vtyp and vc >= 0.7 and (q["unknown"] or q["self"] < 0.6):
                    # the close-up is clear and the first look was not: take the close-up's name
                    q.update(
                        name=vname[:1].upper() + vname[1:],
                        type=vtyp,
                        unknown=False,
                        conf=0.5 * vc + 0.3,
                        verified="renamed",
                    )
                    st["renamed"] += 1
                elif vtyp and vtyp != q["type"]:
                    q["verified"] = "disputed"
                    q["conf"] = min(q["conf"], 0.45)
                    st["disputed"] += 1
            if progress:
                progress(done, len(groups))
    return st


# ------------------------------------------------------------------ main
def check_board(img, model=None):
    """Ask the check model whether the photo is a circuit board (kind, brand, form factor, board box)."""
    model = model or llm.role_model("check")
    try:
        return llm.ask_json(model, CHECK_PROMPT, img) or {}
    except Exception as e:
        return {"error": str(e)}


def analyze(
    img,
    model=None,
    second_model=None,
    passes=2,
    workers=3,
    progress=None,
    enhance_tiles=True,
    verify_model=None,
    do_verify=True,
    verify_progress=None,
):
    """Find every part in a board photo. Returns dict(parts, stats). progress(done, total) after each call."""
    model = model or llm.role_model("detect")
    second_model = second_model or llm.role_model("second") or model
    img = ImageOps.exif_transpose(img).convert("RGB")
    img.thumbnail((MAX_SIDE, MAX_SIDE))
    jobs, grids = [], {}
    for p in range(1, passes + 1):
        src = img if p == 1 else rotate90(img)
        W, H = src.size
        cfg = PASS_CFG[p]
        tiles, grid = adaptive_grid(W, H, cfg["target"], cfg["ov"], cfg["min_n"])
        grids[p] = grid
        m = model if p == 1 else second_model
        jobs.append((p, src, m, (0, 0, W, H), FULL_PROMPT))
        for t in tiles:
            jobs.append((p, src, m, t, TILE_PROMPT if p == 1 else SMALL_PROMPT))
    total, done, errors = len(jobs), 0, []
    results = {p: [] for p in range(1, passes + 1)}

    def run(job):
        """Run one detection job (one tile of one pass) and parse the parts it returns."""
        p, src, m, (x, y, tw, th), prompt = job
        crop = src.crop((x, y, x + tw, y + th))
        crop = enhance(crop) if enhance_tiles else upscale_min(crop)
        meta = dict(pass_no=p, x0=x / src.width, y0=y / src.height, w=tw / src.width, h=th / src.height, rotated=p == 2)
        return llm.parse_json(llm.vision(m, crop, prompt, meta), list)

    with cf.ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        futs = {llm.submit(ex, run, j): j for j in jobs}
        for f in cf.as_completed(futs):
            p, src, m, (x, y, tw, th), _ = futs[f]
            done += 1
            try:
                results[p] += _to_parts(f.result(), x, y, tw, th, src.width, src.height, rotated=p == 2)
            except Exception as e:
                errors.append(str(e)[:200])
            if progress:
                progress(done, total)
    if errors and len(errors) == total:
        raise RuntimeError(errors[0])
    lists = {p: dedupe(results[p]) for p in results}
    if passes == 2:
        A, B = lists[1], lists[2]
        pairs = match_passes(A, B)
        ua, ub = {i for i, _ in pairs}, {j for _, j in pairs}
        parts = []
        for i, j in pairs:
            a, b = A[i], B[j]
            q = dict(min(a, b, key=lambda t: (t["unknown"], t.get("clipped", False), -t["self"])))
            q["self"] = (a["self"] + b["self"]) / 2
            q["mark"] = q["mark"] or a["mark"] or b["mark"]
            # box: average of the two looks (each pass sees the part from a different angle), unless one was cut off
            if a.get("clipped") == b.get("clipped"):
                q["box"] = tuple((u + v) / 2 for u, v in zip(a["box"], b["box"], strict=False))
            q["seen"] = 2
            parts.append(q)
        parts += [dict(a, seen=1) for i, a in enumerate(A) if i not in ua]
        parts += [dict(b, seen=1) for j, b in enumerate(B) if j not in ub]
        for q in parts:
            q["conf"] = 0.5 * q["self"] + 0.5 * (1.0 if q["seen"] == 2 else 0.3)
        n1, n2, m_ = len(A), len(B), len(pairs)
        n_est = max(float(len(parts)), (n1 + 1) * (n2 + 1) / (m_ + 1) - 1)  # Chapman capture-recapture estimate
    else:
        parts = [dict(a, seen=1, conf=a["self"]) for a in lists[1]]
        n1, n2, m_, n_est = len(parts), None, None, None
    pre_mean = sum(q["conf"] for q in parts) / len(parts) if parts else 0.0
    vst = None
    if do_verify and parts:
        vst = verify(img, parts, verify_model or llm.role_model("verify") or model, workers, verify_progress)
    for k, q in enumerate(sorted(parts, key=lambda q: (q["box"][1], q["box"][0])), 1):
        q["id"] = k
        q["identified"] = (not q["unknown"]) and q["conf"] >= MIN_CONF
    parts.sort(key=lambda q: q["id"])
    found, ident = len(parts), sum(q["identified"] for q in parts)
    stats = dict(
        found=found,
        identified=ident,
        unidentified=found - ident,
        passes=passes,
        calls=total + (vst["calls"] if vst else 0),
        failed=len(errors),
        n1=n1,
        n2=n2,
        matched=m_,
        n_est=round(n_est, 1) if n_est else None,
        coverage=round(found / n_est, 3) if n_est else None,
        extraction=round(ident / n_est, 3) if n_est else (round(ident / found, 3) if found else 0.0),
        reliable=bool(m_ and m_ >= 10),
        model=model,
        verify=vst,
        conf_before=round(pre_mean, 3),
        second_model=second_model if passes == 2 else None,
        mean_conf=round(sum(q["conf"] for q in parts) / found, 3) if found else 0.0,
        grids="; ".join(f"pass {p}: {c}x{r} tiles" for p, (c, r) in grids.items()),
        size=list(img.size),
        errors=errors[:5],
    )
    return dict(parts=parts, stats=stats, image=img)
