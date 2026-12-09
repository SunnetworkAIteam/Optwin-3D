"""Rotate a point cloud to a view and flatten it into a 2D depth image (and back)."""

import itertools

import numpy as np
from scipy import ndimage as ndi

FACES = {  # name: (direction the camera looks, image "up")
    "front": ((0, 1, 0), (0, 0, 1)),
    "back": ((0, -1, 0), (0, 0, 1)),
    "left": ((1, 0, 0), (0, 0, 1)),
    "right": ((-1, 0, 0), (0, 0, 1)),
    "top": ((0, 0, -1), (0, 1, 0)),
    "bottom": ((0, 0, 1), (0, -1, 0)),
}


def view_set(n):
    """6 = the faces; 14 = + 8 corner views; 26 = + 12 edge views (all looking at the object's centre)."""
    vs = dict(FACES)
    combos = []
    if n >= 14:
        combos += list(itertools.product((-1, 1), repeat=3))
    if n >= 26:
        combos += [c for c in itertools.product((-1, 0, 1), repeat=3) if sum(map(abs, c)) == 2]
    for c in combos:
        d = -np.array(c, float)
        d /= np.linalg.norm(d)
        up = (0, 0, 1) if abs(d[2]) < 0.9 else (0, 1, 0)
        vs["angle_" + "".join("n0p"[k + 1] for k in c)] = (tuple(d), up)
    return vs


def rotation(view, views):
    """Rotation matrix for a named view: rows are image right, image up and depth (away from the camera)."""
    f, u = (np.array(v, float) for v in views[view])
    f /= np.linalg.norm(f)
    u = u - (u @ f) * f
    u /= np.linalg.norm(u)
    return np.stack([np.cross(f, u), u, f])  # rows: image right, image up, depth (away from camera)


def project(P, view, views, px, spacing, thick, pad=6, thick_vis=None, splat=1.5, see_through=True):
    """Orthographic projection with a z-buffer; one pixel = px metres (same for every view).

    Scan points are sparse, so each point blocks the pixels around it (splat window k), otherwise hidden
    surfaces show through the gaps. Points within `thick` of the nearest surface count as that surface
    (scanner noise). Returns depth image (m, NaN = no data), visibility per point, and the geometry."""
    R = rotation(view, views)
    Q = P @ R.T
    lo, hi = Q[:, :2].min(0), Q[:, :2].max(0)
    W = int(np.ceil((hi[0] - lo[0]) / px)) + 2 * pad
    H = int(np.ceil((hi[1] - lo[1]) / px)) + 2 * pad
    ix = np.clip(((Q[:, 0] - lo[0]) / px).astype(int) + pad, 0, W - 1)
    iy = np.clip(((Q[:, 1] - lo[1]) / px).astype(int) + pad, 0, H - 1)
    flat = (H - 1 - iy) * W + ix
    zb = np.full(W * H, np.inf)
    np.minimum.at(zb, flat, Q[:, 2])
    zb = zb.reshape(H, W)
    k = 2 * int(np.ceil(splat * spacing / px)) + 1  # splat window, from point density
    filled = np.isfinite(zb)
    occ = ndi.minimum_filter(zb, size=k, mode="constant", cval=np.inf)
    inside = ndi.binary_fill_holes(ndi.binary_closing(filled, iterations=k))
    depth = np.where(filled & (zb <= occ + thick), zb, np.where(inside & np.isfinite(occ), occ, np.inf))
    kl = 2 * int(np.ceil(4 * spacing / px)) + 1
    wide = ndi.minimum_filter(np.where(np.isinf(depth), np.inf, depth), size=kl, mode="constant", cval=np.inf)
    # Seeing the far side through an opening means nothing was returned from inside it (a deep port, or a
    # scan gap): mark it "no data" rather than showing the wrong surface. Enclosed no-data holes = openings.
    gap = np.isfinite(depth) & (depth > wide + 0.6 * np.ptp(Q[:, 2]))
    if not see_through:  # a board: the far side is never seen through it (tall parts must not grow into the board)
        gap[:] = False
    # small see-through specks are just gaps between scan points: fill them with the nearby surface
    r = max(1, int(np.ceil(1.0e-3 / px)))
    big = ndi.binary_opening(gap, iterations=r)
    lab, _ = ndi.label(big)
    sz = np.bincount(lab.ravel())
    sz[0] = 0
    big &= (sz >= (2.5e-3 / px) ** 2)[lab]
    depth[gap & ~big] = wide[gap & ~big]
    depth[big] = np.inf
    depth[np.isinf(depth)] = np.nan
    visible = Q[:, 2] <= occ.ravel()[flat] + (thick if thick_vis is None else thick_vis)
    return depth, visible, dict(R=R, px=px, lo=lo, pad=pad, W=W, H=H, splat=k, thickness=float(np.ptp(Q[:, 2])))


def back_project(depth, g, rows=None, cols=None):
    """Pixels of a depth image -> 3D points (aligned object frame)."""
    if rows is None:
        rows, cols = np.nonzero(~np.isnan(depth))
    u = (cols - g["pad"] + 0.5) * g["px"] + g["lo"][0]
    v = ((g["H"] - 1 - rows) - g["pad"] + 0.5) * g["px"] + g["lo"][1]
    return np.stack([u, v, depth[rows, cols]], 1) @ g["R"]
