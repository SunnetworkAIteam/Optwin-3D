"""Virtual LiDAR scanner: turns any 3D model (mesh) into a point cloud the way a real scan would.

A handheld / tripod LiDAR is moved around the object. From each scanner position it fires laser rays;
each ray returns the FIRST surface it hits (so hidden and inside parts are never captured), with:
  - range noise along the ray (the main error of real LiDAR),
  - no return at grazing angles (the beam slides off the surface),
  - the object flipped once so the bottom gets scanned too (as you would do in practice).
"""

import numpy as np


def scanner_positions(centre, radius, n_azimuth=8, elevations=(55, 15, -15, -55)):
    """Ring(s) of positions around the object, plus straight above and straight below."""
    pos = []
    for el in elevations:
        for k in range(n_azimuth):
            az = 2 * np.pi * (k + 0.5 * (abs(el) < 30)) / n_azimuth
            e = np.radians(el)
            pos.append([np.cos(e) * np.cos(az), np.cos(e) * np.sin(az), np.sin(e)])
    pos += [[0, 0, 1], [0, 0, -1]]
    return centre + radius * np.array(pos)


def virtual_scan(
    mesh,
    noise_mm=0.35,
    max_incidence_deg=80,
    max_points=400_000,
    min_voxel_mm=0.6,
    seed=0,
    units_mm=True,
    rays_per_position=None,
):
    """Scan `mesh` and return Nx3 points (same units as the mesh) plus scan info."""
    rng = np.random.default_rng(seed)
    scale = 1.0 if units_mm else 1000.0  # work in mm internally
    m = mesh.copy()
    m.apply_scale(scale)
    centre = m.bounding_box.centroid
    r_obj = np.linalg.norm(m.extents) / 2
    dist = 1.6 * r_obj + 300.0  # scanner ~0.3 m + 1.6x the object's size away
    half_angle = np.arcsin(min(0.99, 1.08 * r_obj / dist))  # cone that just covers the object
    cos_max = np.cos(np.radians(max_incidence_deg))
    # point spacing of the final scan: as fine as min_voxel_mm, but at most max_points for big objects
    voxel = max(min_voxel_mm, float(np.sqrt(m.area / max_points)))
    positions = scanner_positions(centre, dist)
    if rays_per_position is None:  # fire ~10 rays per final point: dense, then thinned evenly (as scan software does)
        rays_per_position = int(np.clip(10 * m.area / voxel**2 / len(positions), 100_000, 1_500_000))
    pts = []
    for p in positions:
        fwd = centre - p
        fwd /= np.linalg.norm(fwd)
        u = np.cross(fwd, [0, 0, 1.0])
        if np.linalg.norm(u) < 1e-6:
            u = np.cross(fwd, [0, 1.0, 0])
        u /= np.linalg.norm(u)
        v = np.cross(fwd, u)
        # random directions spread evenly over the cone (no grid pattern)
        ct = rng.uniform(np.cos(half_angle), 1.0, rays_per_position)
        st, ph = np.sqrt(1 - ct**2), rng.uniform(0, 2 * np.pi, rays_per_position)
        dirs = ct[:, None] * fwd + (st * np.cos(ph))[:, None] * u + (st * np.sin(ph))[:, None] * v
        loc, ray_idx, tri = m.ray.intersects_location(np.repeat(p[None], len(dirs), 0), dirs, multiple_hits=False)
        if not len(loc):
            continue
        d = dirs[ray_idx]
        cos_inc = np.abs(np.einsum("ij,ij->i", m.face_normals[tri], d))
        keep = cos_inc > cos_max
        loc, d = loc[keep], d[keep]
        loc = loc + d * rng.normal(0, noise_mm, len(loc))[:, None]  # range noise
        pts.append(loc)
    P = np.concatenate(pts)
    # even density: keep one point per voxel (removes clumps where several scanner positions overlap)
    key = np.floor((P - P.min(0)) / voxel).astype(np.int64)
    _, first = np.unique(key, axis=0, return_index=True)
    P = P[np.sort(first)]
    info = {
        "scanner_positions": len(positions),
        "rays_fired": int(rays_per_position * len(positions)),
        "points": len(P),
        "voxel_mm": round(voxel, 3),
        "range_noise_mm": noise_mm,
        "scanner_distance_mm": round(float(dist), 1),
    }
    return P / scale, info
