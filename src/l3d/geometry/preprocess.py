"""Clean, straighten (align) and smooth a point cloud, and measure its spacing and noise."""

import numpy as np
from scipy.spatial import cKDTree


def clean(P, k=8, std_ratio=2.5):
    """Statistical outlier removal: drop points whose neighbours are unusually far away. Returns a keep mask."""
    d, _ = cKDTree(P).query(P, k + 1)
    m = d[:, 1:].mean(1)
    return m < m.mean() + std_ratio * m.std()


def point_spacing(P):
    """Typical distance between neighbouring scan points (same units as P)."""
    d, _ = cKDTree(P).query(P[:: max(1, len(P) // 20000)], 2)
    return float(np.median(d[:, 1]))


def noise_sigma(P, k=20):
    """Scanner noise: how far points scatter off a local plane (PCA on small neighbourhoods)."""
    S = P[:: max(1, len(P) // 4000)]
    _, idx = cKDTree(P).query(S, k)
    nb = P[idx] - P[idx].mean(1, keepdims=True)
    ev = np.linalg.eigvalsh(np.einsum("nki,nkj->nij", nb, nb) / k)
    return float(np.median(np.sqrt(np.clip(ev[:, 0], 0, None))))


def denoise(P, k=16, chunk=50000, edge_factor=6.0):
    """Edge-aware smoothing: move each point onto the plane through its neighbours, along the normal only.
    Points where the surface bends (edges, corners, thin walls between ports) are left where they are,
    so narrow features are not blurred. Cuts scanner noise on flat areas ~3x."""
    _, idx = cKDTree(P).query(P, k)
    out = P.copy()
    curv = np.empty(len(P))
    shift = np.empty_like(P)
    for s in range(0, len(P), chunk):
        nb = P[idx[s : s + chunk]]
        c = nb.mean(1)
        d = nb - c[:, None]
        ev, vec = np.linalg.eigh(np.einsum("nki,nkj->nij", d, d))
        n = vec[:, :, 0]
        curv[s : s + chunk] = ev[:, 0] / np.clip(ev.sum(1), 1e-18, None)  # 0 = perfectly flat
        p = P[s : s + chunk]
        shift[s : s + chunk] = -np.einsum("ni,ni->n", p - c, n)[:, None] * n
    flat = curv < edge_factor * np.median(curv)
    out[flat] += shift[flat]
    return out


def _rot(axis, th):
    c, s = np.cos(th), np.sin(th)
    i, j = [(1, 2), (0, 2), (0, 1)][axis]
    R = np.eye(3)
    R[i, i], R[i, j], R[j, i], R[j, j] = c, -s, s, c
    return R


def _best_angle(Q, axis):
    """Rotation about one axis that gives the tightest bounding box (faces line up with the axes)."""
    i, j = [(1, 2), (0, 2), (0, 1)][axis]
    x, y = Q[:, i], Q[:, j]
    best = 0.0
    for span, step in ((np.radians(45), np.radians(1)), (np.radians(1.2), np.radians(0.05))):
        th = best + np.arange(-span, span + 1e-9, step)
        c, s = np.cos(th)[:, None], np.sin(th)[:, None]
        u, v = c * x - s * y, s * x + c * y
        lo_u, hi_u = np.percentile(u, [0.2, 99.8], axis=1)
        lo_v, hi_v = np.percentile(v, [0.2, 99.8], axis=1)
        best = th[np.argmin((hi_u - lo_u) * (hi_v - lo_v))]
    return best


def align(P):
    """Put the object in a standard pose: centred, faces parallel to the axes,
    X = longest side (width), Y = middle (depth), Z = shortest (height).
    Returns aligned points and the transform, so other data (e.g. ground truth) can be moved the same way."""
    c0 = P.mean(0)
    Q = P - c0
    _, _, Vt = np.linalg.svd(Q[:: max(1, len(Q) // 60000)], full_matrices=False)
    R = Vt.copy()
    if np.linalg.det(R) < 0:
        R[2] *= -1
    S = Q[:: max(1, len(Q) // 20000)]
    for _ in range(2):  # PCA is only approximate for boxes: refine
        for axis in (2, 1, 0):
            R = _rot(axis, _best_angle(S @ R.T, axis)) @ R
    ext = np.ptp(Q @ R.T, 0)
    order = np.argsort(-ext)
    R = R[order]
    if np.linalg.det(R) < 0:
        R[2] *= -1
    A = Q @ R.T
    lo, hi = np.percentile(A, [0.05, 99.95], axis=0)
    centre = (lo + hi) / 2
    return A - centre, {"c0": c0, "R": R, "centre": centre}


def apply_transform(X, T):
    """Apply the cleaning transform (centre, rotation, recentre) to points."""
    return (np.asarray(X) - T["c0"]) @ T["R"].T - T["centre"]


def extents(A):
    """Object size along X, Y, Z, ignoring the noisiest 0.1% at each end."""
    lo, hi = np.percentile(A, [0.1, 99.9], axis=0)
    return hi - lo
