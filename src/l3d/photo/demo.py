"""Offline demo + tests: a synthetic ATX motherboard photo with a known answer key, and a stand-in "vision model"
that reports what is in each crop (with realistic misses), so the whole photo -> 3D -> analysis flow runs without API keys.

    from l3d.photo import demo; img, truth = demo.photo(); demo.use_stand_in(truth)
"""

import io
import random

from PIL import Image, ImageDraw, ImageFilter

from l3d.ai import llm

PX_PER_MM = 7.0
BOARD = (305.0, 244.0)  # ATX
MARGIN = 60  # background around the board (px)
COL = dict(
    pcb=(28, 38, 32),
    slot=(40, 40, 44),
    slot2=(200, 200, 205),
    metal=(170, 172, 176),
    black=(18, 18, 20),
    cap=(60, 60, 64),
    gold=(210, 170, 70),
    tan=(180, 140, 90),
    white=(225, 225, 220),
    blue=(40, 90, 170),
)


# Part numbers printed on the demo's chips (read back by the stand-in model, matched in the parts database).
MARKINGS = {
    "LAN controller": "RTL8125BG",
    "Audio codec": "ALC897",
    "BIOS flash chip": "W25Q256JV",
    "Super I/O chip": "NCT6798D",
    "CMOS battery": "CR2032",
}


def layout():
    """(name, type, x_mm, y_mm, w_mm, d_mm, colour, shape) from the board's top-left corner (image coordinates)."""
    P = []
    a = P.append
    a(("CPU socket AM5", "cpu socket", 150, 70, 75, 70, "metal", "box"))
    for i in range(4):
        a((f"DDR5 RAM slot {i + 1}", "ram slot", 215 + i * 11, 95, 7.5, 145, "slot", "box"))
    a(("VRM heatsink (top)", "vrm heatsink", 150, 20, 90, 20, "metal", "box"))
    a(("VRM heatsink (left)", "vrm heatsink", 95, 70, 20, 70, "metal", "box"))
    a(("Chipset heatsink", "chipset heatsink", 190, 190, 42, 42, "metal", "box"))
    a(("PCIe x16 slot", "pcie x16 slot", 120, 150, 89, 7.5, "slot2", "box"))
    a(("PCIe x16 slot", "pcie x16 slot", 120, 210, 89, 7.5, "slot", "box"))
    a(("PCIe x1 slot", "pcie x1 slot", 90, 180, 25, 7.5, "slot", "box"))
    a(("M.2 slot", "m.2 slot", 135, 125, 80, 22, "black", "box"))
    a(("24-pin ATX power connector", "24-pin atx power connector", 296, 120, 15, 52, "black", "box"))
    a(("8-pin CPU power connector", "cpu power connector", 60, 12, 18.5, 15, "black", "box"))
    a(("SATA ports", "sata ports", 293, 200, 11, 30, "black", "box"))
    a(("CMOS battery", "cmos battery", 250, 225, 20, 20, "metal", "cyl"))
    a(("Rear I/O ports", "i/o ports", 22, 90, 30, 150, "metal", "box"))
    for i, (x, y) in enumerate([(70, 40), (260, 15), (290, 60), (150, 237)]):
        a((f"Fan header {i + 1}", "fan header", x, y, 10, 5, "white", "box"))
    a(("USB 3 header", "usb header", 285, 160, 9, 22, "black", "box"))
    a(("Front panel header", "front panel header", 270, 238, 13, 5, "black", "box"))
    a(("LAN controller", "lan chip", 55, 175, 8, 8, "black", "box"))
    a(("Audio codec", "audio chip", 45, 215, 7, 7, "black", "box"))
    a(("BIOS flash chip", "bios chip", 230, 205, 6, 5, "black", "box"))
    a(("Super I/O chip", "super io chip", 255, 175, 14, 14, "black", "box"))
    for i in range(6):
        a((f"Choke {i + 1}", "choke", 115 + i * 13, 40, 10, 10, "cap", "box"))
    for i in range(6):
        a((f"Power MOSFET {i + 1}", "mosfet", 115 + i * 13, 52, 5, 6, "black", "box"))
    for i in range(10):
        a(
            (
                f"Polymer capacitor {i + 1}",
                "electrolytic capacitor",
                75 + (i % 2) * 9,
                115 + (i // 2) * 9,
                7,
                7,
                "cap",
                "cyl",
            )
        )
    for i in range(14):
        a((f"Ceramic capacitor {i + 1}", "capacitor", 118 + (i % 7) * 10, 108 + (i // 7) * 3, 2.0, 1.25, "tan", "box"))
    for i in range(16):
        a((f"SMD resistor {i + 1}", "resistor", 170 + (i % 8) * 4, 228 + (i // 8) * 3, 1.6, 0.8, "black", "box"))
    a(("Crystal", "crystal", 242, 190, 3.2, 2.5, "metal", "box"))
    for i in range(3):
        a((f"Status LED {i + 1}", "led", 300, 15 + i * 4, 1.6, 0.8, "white", "box"))
    for i, (x, y) in enumerate([(6, 6), (299, 6), (6, 238), (299, 238), (165, 238)]):
        a((f"Screw hole {i + 1}", "mounting hole", x, y, 4, 4, "gold", "cyl"))
    return P


def photo():
    """The synthetic photo + truth boxes (0-1 of the photo)."""
    W, H = int(BOARD[0] * PX_PER_MM) + 2 * MARGIN, int(BOARD[1] * PX_PER_MM) + 2 * MARGIN
    img = Image.new("RGB", (W, H), (205, 208, 212))
    d = ImageDraw.Draw(img)
    d.rectangle([MARGIN, MARGIN, W - MARGIN, H - MARGIN], fill=COL["pcb"])
    rng = random.Random(1)
    for _ in range(400):  # traces
        x, y = rng.randint(MARGIN, W - MARGIN), rng.randint(MARGIN, H - MARGIN)
        d.line([x, y, x + rng.randint(-120, 120), y], fill=(36, 50, 42), width=2)
    truth = []
    for i, (name, typ, x, y, w, h, col, shape) in enumerate(layout(), 1):
        x1, y1 = MARGIN + (x - w / 2) * PX_PER_MM, MARGIN + (y - h / 2) * PX_PER_MM
        x2, y2 = MARGIN + (x + w / 2) * PX_PER_MM, MARGIN + (y + h / 2) * PX_PER_MM
        c = COL[col]
        if shape == "cyl":
            d.ellipse(
                [x1, y1, x2, y2],
                fill=c,
                outline=(230, 230, 230) if typ != "mounting hole" else (240, 210, 120),
                width=2,
            )
            if typ == "mounting hole":
                d.ellipse([x1 + 6, y1 + 6, x2 - 6, y2 - 6], fill=(205, 208, 212))
        else:
            d.rectangle([x1, y1, x2, y2], fill=c, outline=(90, 90, 95), width=2)
            if typ in ("ram slot", "pcie x16 slot", "pcie x1 slot"):
                d.line(
                    [
                        (x1 + x2) / 2 if h > w else x1 + 4,
                        y1 + 4 if h > w else (y1 + y2) / 2,
                        (x1 + x2) / 2 if h > w else x2 - 4,
                        y2 - 4 if h > w else (y1 + y2) / 2,
                    ],
                    fill=(10, 10, 10),
                    width=3,
                )
            if typ in ("vrm heatsink", "chipset heatsink"):
                for k in range(1, 8):
                    if w > h:
                        d.line([x1 + k * (x2 - x1) / 8, y1, x1 + k * (x2 - x1) / 8, y2], fill=(130, 132, 136), width=3)
                    else:
                        d.line([x1, y1 + k * (y2 - y1) / 8, x2, y1 + k * (y2 - y1) / 8], fill=(130, 132, 136), width=3)
        truth.append(
            dict(
                id=i, name=name, type=typ, box=(x1 / W, y1 / H, x2 / W, y2 / H), w_mm=w, d_mm=h,
                marking=MARKINGS.get(name, ""),
            )
        )  # fmt: skip
    img = img.filter(ImageFilter.GaussianBlur(0.6))
    return img, truth


def _rot(b):
    """Box in the original photo -> box in the photo rotated 90 degrees counter-clockwise."""
    x1, y1, x2, y2 = b
    return (y1, 1 - x2, y2, 1 - x1)


def _iou(a, b):
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))
    u = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - ix
    return ix / u if u > 0 else 0.0


def use_stand_in(truth, miss=0.12, seed=7):
    """Install the stand-in vision model (provider 'fake')."""
    big = {
        "cpu socket",
        "ram slot",
        "vrm heatsink",
        "chipset heatsink",
        "pcie x16 slot",
        "pcie x1 slot",
        "m.2 slot",
        "24-pin atx power connector",
        "cpu power connector",
        "sata ports",
        "cmos battery",
        "i/o ports",
    }

    def vision(img, prompt, meta):
        """Stand-in vision model: answers the board check, detection tiles and close-up sheets from the ground truth."""
        if '"is_board"' in prompt:
            return (
                '{"is_board": true, "kind": "motherboard", "brand": "Demo", "model": "ATX demo board", "form_factor": "ATX", '
                f'"view": "top", "board_box": [{1000 * MARGIN / (BOARD[1] * PX_PER_MM + 2 * MARGIN):.1f}, '
                f"{1000 * MARGIN / (BOARD[0] * PX_PER_MM + 2 * MARGIN):.1f}, "
                f"{1000 - 1000 * MARGIN / (BOARD[1] * PX_PER_MM + 2 * MARGIN):.1f}, {1000 - 1000 * MARGIN / (BOARD[0] * PX_PER_MM + 2 * MARGIN):.1f}], "
                '"reason": "a motherboard seen from the top"}'
            )
        if meta.get("height_parts"):  # side view: heights of the listed parts, a little off the typical value
            import json

            rng_h = random.Random(len(meta["height_parts"]))
            return json.dumps(
                [
                    {"id": p["id"], "height_mm": round(p["typical_mm"] * rng_h.uniform(0.9, 1.15), 1), "conf": 0.8}
                    for p in meta["height_parts"]
                ]
            )
        if meta.get("verify"):  # close-up sheet: name each boxed part (the truth part it overlaps most)
            import json

            ans = []
            for n, vb in enumerate(meta["verify"], 1):
                best = max(truth, key=lambda t: _iou(t["box"], vb))
                if _iou(best["box"], vb) < 0.2:
                    ans.append({"n": n, "name": "unknown component", "conf": 0.3})
                    continue
                nm = {"resistor": "SMD resistor", "capacitor": "ceramic capacitor"}.get(
                    best["type"], best["name"].split(" (")[0]
                )
                ans.append({"n": n, "name": nm, "conf": 0.85})
            return json.dumps(ans)
        rng = random.Random(hash((seed, meta.get("pass_no"), round(meta.get("x0", 0), 3), round(meta.get("y0", 0), 3))))
        x0, y0, w, h = meta.get("x0", 0), meta.get("y0", 0), meta.get("w", 1), meta.get("h", 1)
        full = w > 0.99 and h > 0.99
        out = []
        for t in truth:
            b = _rot(t["box"]) if meta.get("rotated") else t["box"]
            ix = max(0, min(b[2], x0 + w) - max(b[0], x0)) * max(0, min(b[3], y0 + h) - max(b[1], y0))
            ar = (b[2] - b[0]) * (b[3] - b[1])
            if ar <= 0 or ix / ar < 0.6:
                continue
            if full and t["type"] not in big:
                continue
            small = t["w_mm"] * t["d_mm"] < 12
            if rng.random() < (miss * (2.5 if small else 0.4)):
                continue
            sx, sy = 0.03 * (b[2] - b[0]), 0.03 * (b[3] - b[1])  # ~3% of the part's own size
            bx = [
                (b[1] + rng.gauss(0, sy) - y0) / h * 1000,
                (b[0] + rng.gauss(0, sx) - x0) / w * 1000,
                (b[3] + rng.gauss(0, sy) - y0) / h * 1000,
                (b[2] + rng.gauss(0, sx) - x0) / w * 1000,
            ]
            conf = 0.92 if not small else rng.uniform(0.45, 0.85)
            name = t["name"].split(" (")[0]
            name = {"resistor": "SMD resistor", "capacitor": "ceramic capacitor"}.get(t["type"], name)
            if small and rng.random() < 0.06:
                name = "unknown component"
            out.append(
                {
                    "name": name,
                    "box_2d": [round(v, 1) for v in bx],
                    "conf": round(conf, 2),
                    "marking": t.get("marking", ""),
                }
            )
        import json

        return json.dumps(out)

    def chat(system, messages, tools):
        """Stand-in chat model: no tool calls, just echoes the question."""
        q = messages[-1]["content"] if isinstance(messages[-1]["content"], str) else ""
        return {"text": f"(stand-in model) Here is what the tools found for: {q}", "calls": []}

    llm.set_fake(vision=vision, chat=chat)
    return vision


def photo_bytes():
    """The demo photo as JPEG bytes plus its ground-truth parts."""
    img, truth = photo()
    b = io.BytesIO()
    img.save(b, "JPEG", quality=92)
    return b.getvalue(), truth


def score(parts, truth, iou_min=0.5):
    """Precision / recall / naming accuracy of detections against the truth (all boxes 0-1 of the photo)."""
    from l3d.photo.vision import iou

    used, tp, named = set(), 0, 0
    for p in parts:
        best, bj = 0, None
        for j, t in enumerate(truth):
            if j in used:
                continue
            s = iou(p["box"], t["box"])
            if s > best:
                best, bj = s, j
        if bj is not None and best >= iou_min:
            used.add(bj)
            tp += 1
            named += p.get("type") == truth[bj]["type"]
    return dict(
        truth=len(truth),
        found=len(parts),
        matched=tp,
        precision=round(tp / max(1, len(parts)), 3),
        recall=round(tp / max(1, len(truth)), 3),
        naming=round(named / max(1, tp), 3),
    )
