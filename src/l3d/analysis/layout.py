"""Board / panel layout analysis on the 2D depth views.

For one face view (e.g. the top of a board):
  1. find the surface the parts sit on (the board / panel plane)
  2. find every component: anything sticking out of that surface or going into it (or a no-return opening)
  3. measure each component: shape, width x length, height, area, perimeter, position, gaps to neighbours/edges
  4. name it: closest match in the component library (by size, height, shape)
  5. map the free white space: the surface minus components (minus a small solder gap and edge keep-out)
  6. estimate heat: each part's typical watts spread over the board -> temperature map and hotspots
All sizes in mm. Positions are measured from the face's bottom-left corner as seen in the view image.
"""

import os

import numpy as np
from scipy import ndimage as ndi

from l3d import config
from l3d.jsonio import read_json

LIB_PATH = config.COMPONENT_LIBRARY_FILE
CIRCLE_TYPES = {"u.fl connector", "mounting hole", "dc jack", "reset hole"}


MB_PATH = config.MOTHERBOARD_LIBRARY_FILE
USER_LIB: str | None = None  # set by the service: user-edited types override the built-in ones
# Every type needs these fields; a type the user adds with only a few of them gets the rest from here.
TYPE_DEFAULTS = dict(w=5.0, d=5.0, h=1.0, heat_w=0.0, clearance_mm=0.5, edge=False, near=[], avoid_near=[])


def load_library(path=LIB_PATH):
    """Small-board types + motherboard types + the user's own edits (from the app's Library tab)."""
    lib = read_json(path)
    types = dict(lib["types"])
    if os.path.exists(MB_PATH):
        types.update(read_json(MB_PATH)["types"])
    if USER_LIB and os.path.exists(USER_LIB):
        for k, v in read_json(USER_LIB).items():
            if v is None:
                types.pop(k, None)
            else:
                types[k] = {**TYPE_DEFAULTS, **types.get(k, {}), **v}
    return types, lib["rules"]


def theta(lib, typ, rules):
    """Temperature rise per watt at the part (a heatsink/cooler makes it much smaller)."""
    return lib.get(typ, {}).get("c_per_w", rules["deg_c_per_watt"])


# ------------------------------------------------------------------ 1-3: find and measure components
def ransac_plane(X, tol, iters=300, seed=0):
    """Plane with the most points within `tol` (robust to everything sticking out of it). X: N x 3."""
    rng = np.random.default_rng(seed)
    best, best_n = None, -1
    for _ in range(iters):
        a, b, c = X[rng.choice(len(X), 3, replace=False)]
        n = np.cross(b - a, c - a)
        if np.linalg.norm(n) < 1e-12:
            continue
        n = n / np.linalg.norm(n)
        cnt = (np.abs((X - a) @ n) < tol).sum()
        if cnt > best_n:
            best, best_n = (n, a), cnt
    n, a = best
    return n, a, np.abs((X - a) @ n) < tol


def surface_plane(Dm, obj, noise_mm):
    """The surface the parts sit on. Robust plane fit (RANSAC) finds the biggest flat area; if a second flat area
    almost as big lies BEHIND it (a board behind a big shield can), the one behind is the surface.
    Returns plane coefficients (depth = a*col + b*row + c, mm) and the tolerance used."""
    rows, cols = np.nonzero(obj)
    z = Dm[rows, cols]
    tol = max(0.08, 4 * noise_mm)
    rng = np.random.default_rng(1)
    pick = rng.choice(len(z), min(len(z), 30000), replace=False)
    X = np.c_[cols[pick], rows[pick], z[pick]].astype(float)
    # pixels and mm differ in scale: put columns/rows in mm-like units for the plane test
    X_mm = X.copy()
    _n1, _a1, in1 = ransac_plane(X_mm, tol)
    rest = ~in1
    choice = in1
    if rest.sum() > 100:
        _n2, _a2, in2r = ransac_plane(X_mm[rest], tol)
        in2 = np.zeros(len(X_mm), bool)
        in2[np.nonzero(rest)[0][in2r]] = True
        if in2.sum() >= 0.5 * in1.sum() and np.median(X_mm[in2, 2]) > np.median(X_mm[in1, 2]):
            choice = in2
    A = np.c_[X[choice, 0], X[choice, 1], np.ones(choice.sum())]
    coef, *_ = np.linalg.lstsq(A, X[choice, 2], rcond=None)
    r = X[choice, 2] - A @ coef
    sig = 1.4826 * np.median(np.abs(r)) + 1e-6
    return coef, max(tol, 3 * sig)


def _shape(w, h, area, blob):
    """Rectangle vs circle: a rectangle fills the corners of its bounding box, a circle leaves them empty."""
    fill = area / max(w * h, 1e-9)
    aspect = max(w, h) / max(min(w, h), 1e-9)
    H, W = blob.shape
    a, b = max(1, int(0.2 * H)), max(1, int(0.2 * W))
    corners = np.r_[blob[:a, :b].ravel(), blob[:a, -b:].ravel(), blob[-a:, :b].ravel(), blob[-a:, -b:].ravel()]
    cf = corners.mean()
    if min(H, W) < 6:  # too few pixels to judge corners
        return ("rectangle" if fill > 0.75 else "irregular"), fill
    if cf < 0.3 and aspect < 1.3 and 0.6 < fill < 0.9:
        return "circle", fill
    if cf > 0.6 and fill > 0.75:
        return "rectangle", fill
    return "irregular", fill


def _perimeter(shape, w, h, blob, px):
    if shape == "circle":
        return np.pi * (w + h) / 2
    if shape == "rectangle":
        return 2 * (w + h)
    # irregular: count pixel edges between blob and background, corrected for the staircase effect
    b = np.pad(blob, 1)
    cracks = (b[1:, :] != b[:-1, :]).sum() + (b[:, 1:] != b[:, :-1]).sum()
    return cracks * px * np.pi / 4


def match_type(lib, w, h, height, shape, kind, edge_gap=None):
    """Closest library type by size (log scale), height, shape, opening/raised, and position (parts that must sit at
    an edge, like ports, are unlikely far from it). Returns (type, confidence 0-1). Size alone cannot tell apart
    parts of the same size (e.g. a small chip vs a capacitor), so confidence is reported with every match."""
    L, S = max(w, h), min(w, h)
    best, bd = None, 1e9
    for name, t in lib.items():
        tl, ts = max(t["w"], t["d"]), min(t["w"], t["d"])
        th = t["h"]
        if (th < 0) != (kind != "protrusion"):
            continue
        d = abs(np.log(L / tl)) + abs(np.log(S / ts)) + 0.6 * abs(abs(height) - abs(th)) / max(1.0, abs(th))
        if (name in CIRCLE_TYPES) != (shape == "circle"):
            d += 0.5
        if t.get("edge") and edge_gap is not None and edge_gap > 3.0 + min(tl, ts):
            d += 0.8
        if d < bd:
            best, bd = name, d
    return best, float(np.exp(-bd))


def analyse_face(depth, g, noise_m, lib, min_height_mm=0.15, min_area_mm2=0.15, spacing_m=None):
    """Find and measure components on one face view. Returns dict with components, masks and face info."""
    px = g["px"] * 1000  # mm per pixel
    Dm = depth * 1000
    obj = np.isfinite(Dm)
    if obj.sum() < 500:
        return None
    coef, tol = surface_plane(Dm, obj, noise_m * 1000)
    rr, cc = np.mgrid[0 : Dm.shape[0], 0 : Dm.shape[1]]
    plane = coef[0] * cc + coef[1] * rr + coef[2]
    resid = np.where(obj, plane - Dm, 0.0)  # + = sticks out towards the viewer
    r_close = max(1, int(np.ceil(1.0 / px)))
    region = ndi.binary_fill_holes(ndi.binary_closing(obj, iterations=r_close))  # the object's outline in this view
    lab, n = ndi.label(region)
    if n == 0:
        return None
    region = lab == (np.argmax(np.bincount(lab.ravel())[1:]) + 1)
    # keep the solid main face: drop thin strips attached to it (an antenna or cable seen side-on). A square opening keeps
    # rectangular faces exact and removes anything narrower than ~1/4 of the face.
    fr, fc = np.nonzero(region)
    s_px = int(0.25 * min(np.ptp(fr), np.ptp(fc))) | 1
    if s_px >= 5:
        opened = ndi.maximum_filter(ndi.minimum_filter(region.astype(np.uint8), size=s_px), size=s_px).astype(bool)
        lab2, n2 = ndi.label(opened)
        if n2:
            region = lab2 == (np.argmax(np.bincount(lab2.ravel())[1:]) + 1)
            region = ndi.binary_fill_holes(region)
    border = ndi.binary_dilation(region & ~ndi.binary_erosion(region), iterations=2)
    thr = max(min_height_mm, 4 * noise_m * 1000, tol)
    hole = region & ~obj  # no return inside the face = opening
    raised = region & obj & (resid > thr)
    sunk = region & obj & (resid < -thr)
    grow = (g["splat"] - 1) // 2  # the splat window widens raised parts
    raised = ndi.binary_opening(raised)
    if grow:
        raised = ndi.binary_erosion(raised, iterations=grow)
    openings = ndi.binary_closing(hole | sunk, iterations=1) & region
    # shadows: spots next to tall parts that no scanner position could see. They have no data like a hole,
    # but a hole is round/clean and goes through; a shadow hugs the tall part. Not reported as openings.
    tall = raised & (resid > 3.0)
    near_tall = ndi.binary_dilation(tall, iterations=max(1, int(round(1.5 / px)))) if tall.any() else tall
    comps, labels = [], np.zeros(Dm.shape, int)
    k = 0
    for kind, mask in (("protrusion", raised), ("recess", openings)):
        lab, n = ndi.label(mask)
        for i, sl in enumerate(ndi.find_objects(lab), start=1):
            blob = lab[sl] == i
            r0, c0 = sl[0].start, sl[1].start
            br, bc = np.nonzero(blob)
            touches = border[r0 + br, c0 + bc].any()
            if kind == "recess" and touches and obj[r0 + br, c0 + bc].mean() > 0.5:
                region[r0 + br, c0 + bc] = False  # a step down at the outline (or a part behind), not an opening
                continue
            if (
                kind == "recess"
                and near_tall[r0 + br, c0 + bc].any()
                and _shape((np.ptp(bc) + 1) * px, (np.ptp(br) + 1) * px, blob.sum() * px * px, blob)[0] != "circle"
            ):
                continue
            area = blob.sum() * px * px
            min_a = (
                min_area_mm2
                if kind == "protrusion" or spacing_m is None
                else max(min_area_mm2, (5 * spacing_m * 1000) ** 2)
            )
            if area < min_a:
                continue
            corr = 0.0 if kind == "protrusion" else 2 * grow * px  # openings come out smaller by the same window
            w = (bc.max() - bc.min() + 1) * px + corr
            h = (br.max() - br.min() + 1) * px + corr
            area = area + corr * (w + h) / 2
            shape, fill = _shape(w, h, area, blob)
            res = resid[r0 + br, c0 + bc]
            data = obj[r0 + br, c0 + bc]
            if kind == "protrusion":
                height, height_note = float(np.percentile(res, 90)), ""
            else:
                no_ret = 1 - data.mean()
                height = -float(np.percentile(-res[data], 90)) if data.any() else -thr
                height_note = (
                    f"at least {abs(height):.1f} mm deep (beam got no return from {100 * no_ret:.0f}% of it)"
                    if no_ret > 0.3
                    else ""
                )
            k += 1
            labels[r0 + br, c0 + bc] = k
            rc, ccn = br.mean() + r0, bc.mean() + c0
            comps.append(
                dict(
                    id=k,
                    kind=kind,
                    type=None,
                    type_confidence=None,
                    shape=shape,
                    width_mm=round(w, 2),
                    length_mm=round(h, 2),
                    height_mm=round(height, 2),
                    height_note=height_note,
                    area_mm2=round(area, 2),
                    perimeter_mm=round(_perimeter(shape, w, h, blob, px), 2),
                    fill_ratio=round(fill, 2),
                    row=float(rc),
                    col=float(ccn),
                    bbox_px=[int(r0 + br.min()), int(r0 + br.max()), int(c0 + bc.min()), int(c0 + bc.max())],
                )
            )
    # face-frame coordinates: mm from the face's bottom-left corner
    fr, fc = np.nonzero(region)
    left, bottom = fc.min(), fr.max()
    for c in comps:
        c["x_mm"] = round((c["col"] - left) * px, 2)
        c["y_mm"] = round((bottom - c["row"]) * px, 2)
    face = dict(
        px_mm=px,
        region=region,
        labels=labels,
        plane=coef,
        resid=resid,
        threshold_mm=thr,
        width_mm=round((fc.max() - fc.min() + 1) * px, 2),
        length_mm=round((fr.max() - fr.min() + 1) * px, 2),
        area_mm2=round(region.sum() * px * px, 1),
        left=int(left),
        bottom=int(bottom),
    )
    _gaps(comps, labels, region, px)
    for c in comps:
        c["type"], c["type_confidence"] = match_type(
            lib, c["width_mm"], c["length_mm"], c["height_mm"], c["shape"], c["kind"], c["edge_gap_mm"]
        )
    return dict(components=comps, face=face)


def _gaps(comps, labels, region, px):
    """Gap from each component to its nearest neighbour and to the face edge (mm)."""
    edge_dist = ndi.distance_transform_edt(region) * px
    for c in comps:
        me = labels == c["id"]
        others = (labels > 0) & ~me
        if others.any():
            dt, ind = ndi.distance_transform_edt(~others, return_indices=True)
            d = dt[me]
            j = np.argmin(d)
            rr, cc = np.nonzero(me)
            nb = labels[ind[0][rr[j], cc[j]], ind[1][rr[j], cc[j]]]
            c["nearest_gap_mm"] = round(float(d[j] * px), 2)
            c["nearest_id"] = int(nb)
        else:
            c["nearest_gap_mm"], c["nearest_id"] = None, None
        c["edge_gap_mm"] = round(float(edge_dist[me].min()), 2)


# ------------------------------------------------------------------ 5: free white space
def largest_rectangle(mask, min_side=1):
    """Largest axis-aligned all-True rectangle with both sides >= min_side cells (histogram method).
    Returns (area_cells, r0, r1, c0, c1)."""
    H, W = mask.shape
    heights = np.zeros(W, int)
    best = (0, 0, 0, 0, 0)
    for r in range(H):
        heights = np.where(mask[r], heights + 1, 0)
        stack = []
        for c in range(W + 1):
            hc = heights[c] if c < W else 0
            start = c
            while stack and stack[-1][1] >= hc:
                s, hs = stack.pop()
                if hs * (c - s) > best[0] and hs >= min_side and (c - s) >= min_side:
                    best = (hs * (c - s), r - hs + 1, r, s, c - 1)
                start = s
            stack.append((start, hc))
    return best


def free_space(res, lib, rules, is_board):
    """Free white space = face minus components (each grown by the solder gap) minus an edge keep-out."""
    f = res["face"]
    px = f["px_mm"]
    gap = rules["solder_gap_mm_board"] if is_board else rules["solder_gap_mm_panel"]
    keep = rules["board_edge_keepout_mm"] if is_board else rules["panel_edge_keepout_mm"]
    occupied = f["labels"] > 0
    blocked = ndi.binary_dilation(occupied, iterations=max(1, int(round(gap / px))))
    usable_face = ndi.binary_erosion(f["region"], iterations=max(1, int(round(keep / px))))
    free = usable_face & ~blocked
    k = max(1, int(round((0.1 if is_board else 0.5) / px)))  # coarser grid for the rectangle search
    lab, _n = ndi.label(free)
    regions = []
    min_area = 1.0 if is_board else 25.0
    for i, sl in enumerate(ndi.find_objects(lab), start=1):
        m = lab[sl] == i
        area = m.sum() * px * px
        if area < min_area:
            continue
        a, r0, r1, c0, c1 = largest_rectangle(m[::k, ::k])
        rw, rh = (c1 - c0 + 1) * k * px, (r1 - r0 + 1) * k * px
        R0, C0 = sl[0].start + r0 * k, sl[1].start + c0 * k
        fits = []
        for name, t in lib.items():
            if (t["h"] > 0) != is_board or name in ("mounting hole", "header pin", "vent", "shield can"):
                continue
            need_w, need_d = t["w"] + 2 * t["clearance_mm"], t["d"] + 2 * t["clearance_mm"]
            if (need_w <= rw and need_d <= rh) or (need_d <= rw and need_w <= rh):
                fits.append(name)
        rr, cc = np.nonzero(m)
        regions.append(
            dict(
                id=len(regions) + 1,
                area_mm2=round(area, 2),
                x_mm=round((sl[1].start + cc.mean() - f["left"]) * px, 2),
                y_mm=round((f["bottom"] - sl[0].start - rr.mean()) * px, 2),
                largest_rect_mm=[round(rw, 2), round(rh, 2)],
                largest_rect_px=[int(R0), int(R0 + (r1 - r0 + 1) * k - 1), int(C0), int(C0 + (c1 - c0 + 1) * k - 1)],
                fits=fits,
            )
        )
    regions.sort(key=lambda r: -r["area_mm2"])
    # free spots: the biggest empty rectangle, then the next biggest in what is left, and so on
    spots, left_over = [], free[::k, ::k].copy()
    min_side = 1.5 if is_board else 8.0
    for _ in range(8):
        a, r0, r1, c0, c1 = largest_rectangle(left_over, min_side=max(1, int(np.ceil(min_side / (k * px)))))
        rw, rh = (c1 - c0 + 1) * k * px, (r1 - r0 + 1) * k * px
        if a == 0 or min(rw, rh) < min_side:
            break
        left_over[r0 : r1 + 1, c0 : c1 + 1] = False
        R0, R1, C0, C1 = r0 * k, (r1 + 1) * k - 1, c0 * k, (c1 + 1) * k - 1
        fits = []
        for name, t in lib.items():
            if (t["h"] > 0) != is_board or name in ("mounting hole", "header pin", "vent"):
                continue
            nw, nd = t["w"] + 2 * t["clearance_mm"], t["d"] + 2 * t["clearance_mm"]
            if (nw <= rw and nd <= rh) or (nd <= rw and nw <= rh):
                fits.append(name)
        spots.append(
            dict(
                id=len(spots) + 1,
                w_mm=round(rw, 2),
                h_mm=round(rh, 2),
                area_mm2=round(rw * rh, 1),
                x_mm=round(((C0 + C1) / 2 - f["left"]) * px, 2),
                y_mm=round((f["bottom"] - (R0 + R1) / 2) * px, 2),
                rect_px=[int(R0), int(R1), int(C0), int(C1)],
                fits=fits,
            )
        )
    for i, r in enumerate(regions, 1):
        r["id"] = i
    total = sum(r["area_mm2"] for r in regions)
    return dict(
        mask=free,
        regions=regions,
        spots=spots,
        free_area_mm2=round(total, 1),
        free_pct=round(100 * total / max(f["area_mm2"], 1e-9), 1),
        solder_gap_mm=gap,
        edge_keepout_mm=keep,
    )


# ------------------------------------------------------------------ 6: heat
def heat_map(res, lib, rules):
    """Rough temperature estimate: each part adds (watts x deg_c_per_watt) at its footprint, fading with distance
    (heat_spread_mm). Not a thermal simulation; good for spotting hotspots and comparing options."""
    f = res["face"]
    px = f["px_mm"]
    k = max(1, int(round(0.25 / px)))
    grid = f["region"][::k, ::k]
    T = np.zeros(grid.shape)
    for c in res["components"]:
        P = lib.get(c["type"], {}).get("heat_w", 0.0)
        c["heat_w"] = P
        c["heat_density_w_cm2"] = round(P / max(c["area_mm2"] / 100, 1e-6), 3) if P else 0.0
        if P <= 0:
            continue
        me = (f["labels"] == c["id"])[::k, ::k]
        if not me.any():
            continue
        d = ndi.distance_transform_edt(~me) * px * k
        t = lib.get(c["type"], {})
        T += (
            P
            * t.get("c_per_w", rules["deg_c_per_watt"])
            * np.exp(-0.5 * (d / t.get("spread_mm", rules["heat_spread_mm"])) ** 2)
        )
    T = rules["ambient_c"] + T
    T[~grid] = np.nan
    for c in res["components"]:
        me = (f["labels"] == c["id"])[::k, ::k]
        c["temp_est_c"] = (
            round(float(np.nanmax(np.where(me, T, np.nan))), 1) if me.any() and np.isfinite(T[me]).any() else None
        )
    hot = [c for c in res["components"] if c.get("temp_est_c") and c["temp_est_c"] >= rules["warn_temp_c"]]
    return dict(T=T, step=k, max_c=round(float(np.nanmax(T)), 1), hotspots=[c["id"] for c in hot])


def temp_at(heat, r, c):
    """Estimated temperature (°C) at a pixel from a heat map; the coolest value where there is no data."""
    k = heat["step"]
    T = heat["T"]
    rr, cc = min(T.shape[0] - 1, int(r // k)), min(T.shape[1] - 1, int(c // k))
    v = T[rr, cc]
    return float(v) if np.isfinite(v) else float(np.nanmin(T))
