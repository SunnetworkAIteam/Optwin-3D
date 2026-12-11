"""2D photo -> 3D board ("2.5D reconstruction") -> the same analysis files a 3D scan produces.

1. where is the board in the photo (board check box, else the parts' extent)
2. SCALE (mm per pixel) from parts of standard size: RAM slot ~145 mm, PCIe x16 ~89 mm, 24-pin ATX ~52 mm,
   CMOS battery 20 mm ... (median of all of them), cross-checked with the form factor (ATX 305 x 244 mm ...)
3. every detected part -> a block on the board: footprint from the photo, height from the part library
4. 3D model (GLB): the board textured with the photo itself, parts extruded on top (also textured)
5. analysis.json / analysis.npz in the same format as the 3D-scan route, so every engine works on it:
   BOM, free space, heat, replace, alternatives, mount, compare, riser
"""

import os
import time

import numpy as np
import trimesh
from PIL import ImageDraw

from l3d.analysis.bom import PREFIX
from l3d.analysis.layout import free_space, heat_map, load_library
from l3d.jsonio import write_json

FORM_FACTORS = {
    "ATX": (305, 244),
    "Micro-ATX": (244, 244),
    "Mini-ITX": (170, 170),
    "E-ATX": (305, 330),
    "EEB": (305, 330),
}
DEFAULT_H = 2.0
ATX_LONG_SIDE_MM = 305.0  # assumed board length when no reference part or form factor gives the scale


def _board_box(parts, check, W, H):
    b = (check or {}).get("board_box")
    if b and len(b) == 4:
        ymin, xmin, ymax, xmax = [min(max(float(v), 0), 1000) / 1000 for v in b]
        if (xmax - xmin) > 0.3 and (ymax - ymin) > 0.3:
            return xmin * W, ymin * H, xmax * W, ymax * H
    if not parts:
        return 0, 0, W, H
    xs = [p["box"][0] for p in parts] + [p["box"][2] for p in parts]
    ys = [p["box"][1] for p in parts] + [p["box"][3] for p in parts]
    mx, my = 0.02 * (max(xs) - min(xs)), 0.02 * (max(ys) - min(ys))
    return (
        max(0, (min(xs) - mx) * W),
        max(0, (min(ys) - my) * H),
        min(W, (max(xs) + mx) * W),
        min(H, (max(ys) + my) * H),
    )


def estimate_scale(parts, lib, W, H, bbox, check=None, override=None):
    """mm per pixel + how it was found."""
    if override:
        return float(override), "set by you", []
    cands = []
    for p in parts:
        t = lib.get(p["type"], {})
        ref = t.get("ref_len_mm")
        if not ref or not p.get("identified") or p["conf"] < 0.55:
            continue
        x1, y1, x2, y2 = p["box"]
        long_px = max((x2 - x1) * W, (y2 - y1) * H)
        if long_px > 8:
            cands.append((ref / long_px, p["type"]))
    bw, bh = bbox[2] - bbox[0], bbox[3] - bbox[1]
    ff = (check or {}).get("form_factor")
    ff_scale = None
    if ff in FORM_FACTORS:
        a, b = sorted(FORM_FACTORS[ff], reverse=True)
        ff_scale = (a / max(bw, bh) + b / min(bw, bh)) / 2
    if cands:
        vals = np.array([c[0] for c in cands])
        med = float(np.median(vals))
        keep = [c for c in cands if abs(c[0] / med - 1) < 0.25]
        s = float(np.median([c[0] for c in keep])) if keep else med
        if ff_scale and abs(s / ff_scale - 1) > 0.3:
            return ff_scale, f"{ff} PCB size (reference components disagreed: {s:.3f} vs {ff_scale:.3f} mm/px)", cands
        names = sorted({c[1] for c in keep})
        return s, f"{len(keep)} reference parts ({', '.join(names)})", cands
    if ff_scale:
        return ff_scale, f"{ff} PCB size", cands
    return (
        ATX_LONG_SIDE_MM / max(bw, bh),
        "assumed a 305 mm (ATX) long side: no reference components found. Set the PCB size for exact dimensions.",
        cands,
    )


def _refs(parts):
    used, count = set(), {}
    for p in parts:
        pre = PREFIX.get(
            p["type"],
            {
                "cpu socket": "CPU",
                "ram slot": "DIMM",
                "pcie x16 slot": "PCIE",
                "pcie x1 slot": "PCIE",
                "pci slot": "PCI",
                "m.2 slot": "M2",
                "sata ports": "SATA",
                "24-pin atx power connector": "PWR",
                "cpu power connector": "PWR",
                "fan header": "FAN",
                "usb header": "USB",
                "front panel header": "JFP",
                "pin header": "J",
                "cmos battery": "BAT",
                "chipset heatsink": "HS",
                "vrm heatsink": "HS",
                "choke": "L",
                "audio chip": "U",
                "bios chip": "U",
                "lan chip": "U",
                "super io chip": "U",
                "i/o ports": "IO",
                "jumper": "JP",
            }.get(p["type"], "X"),
        )
        k = count.get(pre, 0) + 1
        while f"{pre}{k}" in used:
            k += 1
        count[pre] = k
        p["ref"] = f"{pre}{k}"
        used.add(p["ref"])


def _textured_box(w, d, h, cx, cy, z0, uv_of, img, cyl=False):
    m = trimesh.creation.cylinder(radius=w / 2, height=h, sections=28) if cyl else trimesh.creation.box((w, d, h))
    m.apply_translation((cx, cy, z0 + h / 2))
    if cyl and abs(d - w) > 0.01:
        m.vertices[:, 1] = cy + (m.vertices[:, 1] - cy) * d / w
    m.visual = trimesh.visual.TextureVisuals(uv=uv_of(m.vertices), image=img)
    return m


def build(photo, det, check, out_dir, lib=None, rules=None, scale_override=None, board_mm=None, name="board"):
    """photo: PIL image; det: vision result dict(parts, stats). Writes viewer.glb, photo.jpg, analysis.json/.npz."""
    t0 = time.time()
    lib, rules = (lib, rules) if lib else load_library()
    os.makedirs(out_dir, exist_ok=True)
    W, H = photo.size
    parts = [dict(p) for p in det["parts"]]
    bx1, by1, bx2, by2 = _board_box(parts, check, W, H)
    if board_mm:  # user gave the real board size
        s = (board_mm[0] / (bx2 - bx1) + board_mm[1] / (by2 - by1)) / 2
        how, cands = f"PCB size set manually ({board_mm[0]:g} × {board_mm[1]:g} mm)", []
    else:
        s, how, cands = estimate_scale(parts, lib, W, H, (bx1, by1, bx2, by2), check, scale_override)
    Wmm, Lmm = (bx2 - bx1) * s, (by2 - by1) * s
    T = 1.6
    rules = dict(rules)
    if max(Wmm, Lmm) > 150:  # motherboard / server board: higher-rated parts
        rules.update(warn_temp_c=rules.get("mb_warn_temp_c", 80), max_board_temp_c=rules.get("mb_max_temp_c", 95))
    # keep parts whose centre is on the board
    keep = []
    for p in parts:
        x1, y1, x2, y2 = p["box"]
        cx, cy = (x1 + x2) / 2 * W, (y1 + y2) / 2 * H
        if bx1 <= cx <= bx2 and by1 <= cy <= by2:
            keep.append(p)
    parts = keep
    _refs(parts)
    # ---- parts in board mm (x right, y up from the board's bottom-left corner)
    for p in parts:
        x1, y1, x2, y2 = p["box"]
        X1, X2 = (x1 * W - bx1) * s, (x2 * W - bx1) * s
        Y1, Y2 = (by2 - y2 * H) * s, (by2 - y1 * H) * s
        t = lib.get(p["type"], {})
        p.update(x0=max(0, X1), x1=min(Wmm, X2), y0=max(0, Y1), y1=min(Lmm, Y2))
        p["w_mm"], p["d_mm"] = p["x1"] - p["x0"], p["y1"] - p["y0"]
        p["h_mm"] = float(p.get("h_mm") or (abs(t["h"]) if t.get("h") else DEFAULT_H))
        p["kind"] = "recess" if t.get("h", 1) < 0 or p["type"] == "mounting hole" else "protrusion"
        p["cyl"] = (
            t.get("shape") == "cyl"
            or p["type"] in ("electrolytic capacitor", "cmos battery")
            or (p["type"] == "mounting hole")
        )
    # ---- 3D model: photo-textured board + extruded parts
    tex = photo.crop((int(bx1), int(by1), int(bx2), int(by2))).convert("RGB")
    tex.thumbnail((2048, 2048))

    def uv_of(v):
        """Texture coordinates (0-1) of mesh vertices on the board photo."""
        return np.c_[np.clip(v[:, 0] / Wmm, 0, 1), np.clip(v[:, 1] / Lmm, 0, 1)]

    board = _textured_box(Wmm, Lmm, T, Wmm / 2, Lmm / 2, 0, uv_of, tex)
    blocks = [
        _textured_box(
            max(p["w_mm"], 0.3),
            max(p["d_mm"], 0.3),
            max(p["h_mm"], 0.2),
            (p["x0"] + p["x1"]) / 2,
            (p["y0"] + p["y1"]) / 2,
            T - 0.02,
            uv_of,
            tex,
            cyl=p["cyl"],
        )
        for p in parts
        if p["kind"] == "protrusion"
    ]
    scene = trimesh.Scene()
    scene.add_geometry(board, node_name="PCB", geom_name="PCB")
    if blocks:
        scene.add_geometry(trimesh.util.concatenate(blocks), node_name="parts", geom_name="parts")
    scene.export(os.path.join(out_dir, "viewer.glb"))
    photo.convert("RGB").save(os.path.join(out_dir, "photo.jpg"), quality=92)
    # ---- rasterise: the same face data a 3D scan produces
    px = float(np.clip(max(Wmm, Lmm) / 1200, 0.1, 0.5))
    Wp, Hp = int(np.ceil(Wmm / px)), int(np.ceil(Lmm / px))
    region = np.ones((Hp, Wp), bool)
    labels = np.zeros((Hp, Wp), np.int32)
    resid = np.zeros((Hp, Wp), np.float32)
    order = sorted(parts, key=lambda p: -(p["w_mm"] * p["d_mm"]))  # small parts painted last (stay visible)
    for p in order:
        c0, c1 = int(p["x0"] / px), max(int(p["x0"] / px) + 1, int(np.ceil(p["x1"] / px)))
        r0, r1 = int((Lmm - p["y1"]) / px), max(int((Lmm - p["y1"]) / px) + 1, int(np.ceil((Lmm - p["y0"]) / px)))
        r0, r1, c0, c1 = max(0, r0), min(Hp, r1), max(0, c0), min(Wp, c1)
        if p["cyl"]:
            rr, cc = np.mgrid[r0:r1, c0:c1]
            ry, rx = max(1e-6, (r1 - r0) / 2), max(1e-6, (c1 - c0) / 2)
            m = ((rr + 0.5 - (r0 + r1) / 2) / ry) ** 2 + ((cc + 0.5 - (c0 + c1) / 2) / rx) ** 2 <= 1
            labels[r0:r1, c0:c1][m] = p["id"]
            resid[r0:r1, c0:c1][m] = p["h_mm"] * (1 if p["kind"] == "protrusion" else -1)
        else:
            labels[r0:r1, c0:c1] = p["id"]
            resid[r0:r1, c0:c1] = p["h_mm"] * (1 if p["kind"] == "protrusion" else -1)
        p["bbox_px"] = [r0, r1 - 1, c0, c1 - 1]
        p["row"], p["col"] = (r0 + r1 - 1) / 2, (c0 + c1 - 1) / 2
    present = set(np.unique(labels)) - {0}
    comps = []
    for p in parts:
        t = lib.get(p["type"], {})
        w, d = round(p["w_mm"], 2), round(p["d_mm"], 2)
        comps.append(
            dict(
                id=p["id"],
                ref=p["ref"],
                name=p["name"],
                kind=p["kind"],
                type=p["type"] if p["type"] in lib else "unknown",
                type_confidence=round(p["conf"], 2),
                type_source="capture AI"
                + (" (both passes)" if p.get("seen") == 2 else "")
                + (" + close-up" if p.get("verified") in ("confirmed", "renamed") else ""),
                shape="circle" if p["cyl"] else "rectangle",
                width_mm=w,
                length_mm=d,
                height_mm=round(p["h_mm"] * (1 if p["kind"] == "protrusion" else -1), 2),
                height_note=p.get("height_source") or "typical height for this part type",
                area_mm2=round(w * d * (np.pi / 4 if p["cyl"] else 1), 2),
                perimeter_mm=round(np.pi * (w + d) / 2 if p["cyl"] else 2 * (w + d), 2),
                fill_ratio=1.0,
                row=float(p["row"]),
                col=float(p["col"]),
                bbox_px=p["bbox_px"],
                x_mm=round((p["x0"] + p["x1"]) / 2, 2),
                y_mm=round((p["y0"] + p["y1"]) / 2, 2),
                marking=p.get("mark", ""),
                seen=p.get("seen", 1),
                verified=p.get("verified"),
                verify=p.get("verify"),
                identified=bool(p.get("identified")),
                unknown=bool(p.get("unknown")),
                img_box=[round(v, 5) for v in p["box"]],
                hidden=p["id"] not in present,
                pins=t.get("pins"),
                mount=t.get("mount"),
                replaceable=t.get("rep"),
                why=t.get("why"),
            )
        )
    _fast_gaps(comps, Wmm, Lmm)
    face = dict(
        px_mm=px,
        region=region,
        labels=labels,
        plane=np.array([0.0, 0.0, -T]),
        resid=resid,
        threshold_mm=0.1,
        width_mm=round(Wmm, 2),
        length_mm=round(Lmm, 2),
        area_mm2=round(Wmm * Lmm, 1),
        left=0,
        bottom=Hp - 1,
    )
    res = dict(components=comps, face=face)
    fs = free_space(res, lib, rules, True)
    heat = heat_map(res, lib, rules)
    frame = dict(
        T=dict(c0=[0, 0, 0], R=np.eye(3).tolist(), centre=[0, 0, 0]),
        g=dict(R=[[1, 0, 0], [0, 1, 0], [0, 0, -1]], lo=[0.0, 0.0], px=px / 1000, pad=0, H=Hp, W=Wp),
        plane=[0.0, 0.0, -T],
    )
    for c in comps:
        c["pos3d_mm"] = [c["x_mm"], c["y_mm"], round(T + max(0.0, c["height_mm"]), 2)]
    vs = det.get("stats", {})
    summary = dict(
        device=name,
        model="photo",
        source="photo",
        scanner=f"capture AI ({vs.get('model', '?')})",
        points=None,
        pixel_mm=round(px, 3),
        main_face="top",
        is_board=True,
        face_size_mm=[round(Wmm, 1), round(Lmm, 1)],
        face_area_mm2=round(Wmm * Lmm, 1),
        components=len(comps),
        other_side_components=0,
        named_parts_in_file=0,
        names_from_file=0,
        free_pct=fs["free_pct"],
        free_area_mm2=fs["free_area_mm2"],
        free_regions=len(fs["regions"]),
        max_temp_c=heat["max_c"],
        hotspots=heat["hotspots"],
        other_faces={},
        score=None,
        viewer_file="viewer.glb",
        seconds=round(time.time() - t0, 1),
        scale=dict(
            mm_per_px=round(s, 4),
            how=how,
            references=len(cands),
            board_px=[round(bx1), round(by1), round(bx2), round(by2)],
        ),
        vision=vs,
        check={k: v for k, v in (check or {}).items() if k != "board_box"},
    )
    write_json(
        os.path.join(out_dir, "analysis.json"),
        dict(
            summary=summary,
            components=comps,
            other_side=[],
            listed_not_seen=[],
            free_regions=fs["regions"],
            free_spots=fs["spots"],
            frame=frame,
            up=[0, 0, 1],
            face=dict(
                px_mm=px,
                left=0,
                bottom=Hp - 1,
                width_mm=face["width_mm"],
                length_mm=face["length_mm"],
                area_mm2=face["area_mm2"],
                solder_gap_mm=fs["solder_gap_mm"],
                edge_keepout_mm=fs["edge_keepout_mm"],
            ),
            heat=dict(step=heat["step"], max_c=heat["max_c"]),
        ),
        indent=1,
        default=float,
    )
    np.savez_compressed(
        os.path.join(out_dir, "analysis.npz"),
        region=region,
        labels=labels,
        free=fs["mask"],
        resid=resid,
        heat=heat["T"].astype(np.float32),
    )
    write_json(
        os.path.join(out_dir, "detections.json"),
        dict(parts=det["parts"], stats=vs, check=check, scale_override=scale_override, board_mm=board_mm),
        indent=1,
        default=float,
    )
    _draw(photo, comps, os.path.join(out_dir, "components.png"))
    from l3d.geometry.device import draw_free, draw_heat

    draw_free(res, fs, os.path.join(out_dir, "free_space.png"), f"{name}: available area (from the capture)")
    draw_heat(res, heat, os.path.join(out_dir, "heat_map.png"), f"{name}: estimated heat")
    return summary


def _fast_gaps(comps, Wmm, Lmm):
    """Gap to the nearest part and to the board edge, from the rectangles (fast for hundreds of parts)."""
    if not comps:
        return
    B = np.array(
        [
            [
                c["x_mm"] - c["width_mm"] / 2,
                c["y_mm"] - c["length_mm"] / 2,
                c["x_mm"] + c["width_mm"] / 2,
                c["y_mm"] + c["length_mm"] / 2,
            ]
            for c in comps
        ]
    )
    dx = np.maximum(0, np.maximum(B[:, None, 0] - B[None, :, 2], B[None, :, 0] - B[:, None, 2]))
    dy = np.maximum(0, np.maximum(B[:, None, 1] - B[None, :, 3], B[None, :, 1] - B[:, None, 3]))
    D = np.hypot(dx, dy)
    np.fill_diagonal(D, np.inf)
    for i, c in enumerate(comps):
        j = int(np.argmin(D[i])) if len(comps) > 1 else None
        c["nearest_gap_mm"] = round(float(D[i, j]), 2) if j is not None and np.isfinite(D[i, j]) else None
        c["nearest_id"] = comps[j]["id"] if j is not None else None
        c["edge_gap_mm"] = round(float(max(0, min(B[i, 0], B[i, 1], Wmm - B[i, 2], Lmm - B[i, 3]))), 2)


def _draw(photo, comps, path):
    im = photo.convert("RGB").copy()
    im.thumbnail((2200, 2200))
    W, H = im.size
    d = ImageDraw.Draw(im)
    lw = max(2, W // 700)
    for c in comps:
        x1, y1, x2, y2 = c["img_box"]
        col = (220, 0, 0) if not c["identified"] else ((0, 170, 0) if c["type_confidence"] >= 0.75 else (255, 140, 0))
        d.rectangle([x1 * W, y1 * H, x2 * W, y2 * H], outline=col, width=lw)
        d.text((x2 * W + 2, y1 * H), str(c["id"]), fill=col)
    im.save(path)
