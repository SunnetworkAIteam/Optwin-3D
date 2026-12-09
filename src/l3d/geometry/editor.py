"""Change the 3D model itself and save it as a NEW VERSION of the board (the old one stays, so the two can be compared).

  add_riser(src, a, width_mm, height_mm, out_path)          a frame along the board edges ("add a riser")
  add_part(src, a, x_mm, y_mm, part, out_path, model=None)  mount a part at a face position (an accepted suggestion)
  recolour(src, rgb, out_path)                              board colour (the viewer can also recolour on its own)
Works for models (GLB/OBJ/STL/...; the result is a GLB with a named node for the new item) and for scans
(the new item is added as scan points).
"""

import os

import numpy as np
import trimesh

from l3d.geometry import modelio
from l3d.geometry.device import px_to_model_mm


def face_to_model(a, xyz_mm):
    """Face coordinates (x, y mm from the face's bottom-left corner, z mm above the board surface) -> model mm."""
    f = a["face"]
    p = np.atleast_2d(np.asarray(xyz_mm, float))
    rows = f["bottom"] - p[:, 1] / f["px_mm"]
    cols = f["left"] + p[:, 0] / f["px_mm"]
    return px_to_model_mm(a["frame"], rows, cols, p[:, 2])


def _to_model(mesh_face, a):
    m = mesh_face.copy()
    m.vertices = face_to_model(a, m.vertices)
    # the face frame can be mirrored relative to the model: keep the normals pointing out
    o = face_to_model(a, [[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]])
    if np.dot(np.cross(o[1] - o[0], o[2] - o[0]), o[3] - o[0]) < 0:
        m.invert()
    return m


def _paint(m, rgb):
    m.visual.face_colors = (np.array(rgb) * 255).astype(np.uint8).tolist() + [255]
    return m


def _write(src, items, out_path):
    """Original + new items -> out_path (GLB for models, PLY for scans)."""
    if modelio.is_scan(src):
        P = modelio.load_points_mm(src)
        sp = 0.15
        extra = [trimesh.sample.sample_surface_even(m, max(200, int(m.area / sp**2)))[0] for _, m in items]
        trimesh.PointCloud(np.vstack([P] + extra)).export(out_path)
        return out_path
    s = modelio.load_scene(src)
    if not isinstance(s, trimesh.Scene):
        s = trimesh.Scene(s)
    k = modelio.to_mm(modelio.flatten(s))
    if k != 1.0:
        s.apply_scale(k)
    for name, m in items:
        s.add_geometry(m, node_name=name, geom_name=name)
    s.export(out_path)
    return out_path


def add_riser(src, a, out_path, width_mm=6.35, height_mm=6.35, rgb=(0.18, 0.18, 0.2)):
    """Save a copy of the board with a riser frame (bars along every edge) added on top."""
    W, L = a["face"]["width_mm"], a["face"]["length_mm"]
    w = width_mm
    bars = [
        (W / 2, w / 2, W, w),
        (W / 2, L - w / 2, W, w),
        (w / 2, L / 2, w, L - 2 * w),
        (W - w / 2, L / 2, w, L - 2 * w),
    ]
    items = []
    for i, (cx, cy, bw, bd) in enumerate(bars):
        m = trimesh.creation.box((bw, bd, height_mm))
        m.apply_translation((cx, cy, height_mm / 2))
        items.append((f"RISER{i + 1} riser frame", _paint(_to_model(m, a), rgb)))
    return _write(src, items, out_path)


def add_part(src, a, x_mm, y_mm, part, out_path, w_mm=None, d_mm=None, model_path=None, rgb=(0.25, 0.25, 0.28)):
    """Save a copy of the board with ``part`` placed at (``x_mm``, ``y_mm``), using its own model when there is one."""
    w = w_mm or part["w"]
    d = d_mm or part["d"]
    h = part["h"]
    if model_path and os.path.exists(model_path):  # use the part's own 3D model
        m = modelio.load_mesh_mm(model_path)
        m.apply_translation(-m.bounds.mean(0) + [0, 0, m.extents[2] / 2])
        if abs(m.extents[0] - w) > abs(m.extents[1] - w):  # turn it to the chosen orientation
            m.apply_transform(trimesh.transformations.rotation_matrix(np.pi / 2, [0, 0, 1]))
        m.apply_translation((x_mm, y_mm, 0))
        if not hasattr(m.visual, "face_colors") or m.visual.kind is None:
            _paint(m, rgb)
    else:
        m = (
            trimesh.creation.cylinder(radius=w / 2, height=h, sections=40)
            if part.get("shape") == "cyl"
            else trimesh.creation.box((w, d, h))
        )
        m.apply_translation((x_mm, y_mm, h / 2))
        _paint(m, rgb)
    name = f"NEW {part.get('name') or part['type']}"
    return _write(src, [(name, _to_model(m, a))], out_path)


def recolour(src, rgb, out_path):
    """Paint the board (the biggest flat item) a new colour."""
    s = modelio.load_scene(src)
    if not isinstance(s, trimesh.Scene):
        s = trimesh.Scene(s)
    geoms = list(s.geometry.items())
    _name, g = max(geoms, key=lambda kv: kv[1].extents[0] * kv[1].extents[1] if hasattr(kv[1], "extents") else 0)
    _paint(g, rgb)
    s.export(out_path)
    return out_path
