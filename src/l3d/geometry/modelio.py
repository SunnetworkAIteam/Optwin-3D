"""Reading any 3D input, and what can be learned from the file itself (before scanning).

load_mesh_mm(path)        any 3D model -> one mesh in mm (GLB/GLTF/OBJ/STL/PLY/OFF, STEP/IGES if cascadio is installed)
load_points_mm(path)      any scan -> N x 3 points in mm (PLY/OBJ/XYZ/CSV/JSON, E57 if pye57, LAS/LAZ if laspy)
is_scan(path)             True if the file is a point cloud (a real scan), not a model
read_named_parts(path)    part list from the file's scene tree, when it has named parts (CAD / ECAD exports do:
                          "U3 regulator", "C12", ...). None for plain STL / scans / single-mesh files.
check_board_shape(ext)    is this a circuit board at all? (a thin flat plate) -> (ok, reason)
measure_part(path)        a single part's 3D model -> size, height, shape, likely type (for "where do I mount this?")
write_viewer_file(...)    the file the web viewer shows (GLB for models, PLY for scans), in mm
"""

import os
import re

import numpy as np
import trimesh

from l3d.jsonio import read_json

SCAN_EXT = {".xyz", ".csv", ".json", ".e57", ".las", ".laz", ".pts"}
CAD_EXT = {".step", ".stp", ".iges", ".igs"}
MODEL_EXT = {".glb", ".gltf", ".obj", ".stl", ".ply", ".off", ".3mf", ".dae", ".fbx"} | CAD_EXT
REF_RE = re.compile(r"^[A-Z]{1,3}\d{1,4}[A-Z]?$")
PREFIX_TYPE = {
    "U": "ic",
    "IC": "ic",
    "C": "capacitor",
    "R": "resistor",
    "L": "inductor",
    "D": "diode",
    "LED": "led",
    "J": "connector",
    "P": "header pin",
    "CN": "connector",
    "Y": "crystal",
    "X": "crystal",
    "Q": "mosfet",
    "SW": "button",
    "T": "transformer",
    "H": "mounting hole",
    "FB": "inductor",
    "F": "resistor",
}


class NotABoard(ValueError):
    """Raised when an upload is not a circuit board (or no parts can be found on it)."""

    pass


def flatten(s):
    """Scene -> one mesh (keeps colours)."""
    if not isinstance(s, trimesh.Scene):
        return s
    return s.to_mesh() if hasattr(s, "to_mesh") else s.dump(concatenate=True)


def _fill_xy(P, w, d):
    """Footprint area / bounding box area (a cylinder is ~0.785, a box ~1)."""
    from scipy.spatial import ConvexHull

    try:
        return ConvexHull(np.asarray(P)[:, :2]).volume / max(w * d, 1e-9)
    except Exception:
        return 1.0


# ------------------------------------------------------------------ loading
def to_mm(m):
    """Models come in metres, mm, or arbitrary units. A circuit board is 10-600 mm: scale into that range."""
    size = float(np.max(m.extents if hasattr(m, "extents") else np.ptp(m, 0)))
    if size < 1.0:  # metres
        return 1000.0
    if size < 5.0:  # decimetres / inches-ish (a 3 inch board): treat as inches
        return 25.4
    return 1.0


def _load_cad(path):
    try:
        import cascadio  # pip install cascadio  (OpenCascade -> GLB)
    except ImportError as e:
        raise ValueError("STEP/IGES needs the 'cascadio' package: pip install cascadio") from e
    out = path + ".glb"
    cascadio.step_to_glb(path, out)
    return trimesh.load(out)


def load_scene(path):
    """Load a 3D file as a trimesh scene or mesh (STEP / IGES go through the CAD loader)."""
    ext = os.path.splitext(path)[1].lower()
    if ext in CAD_EXT:
        return _load_cad(path)
    return trimesh.load(path)


def load_mesh_mm(path):
    """Load a 3D file as one mesh in millimetres; raises if it has no surfaces (a point cloud)."""
    s = load_scene(path)
    m = flatten(s)
    if not hasattr(m, "faces") or not len(m.faces):
        raise ValueError("This file has no surfaces (it looks like a point cloud: upload it as a scan).")
    m = m.copy()
    m.apply_scale(to_mm(m))
    return m


def is_scan(path):
    """True when the file is a scan (point cloud) rather than a model with surfaces."""
    ext = os.path.splitext(path)[1].lower()
    if ext in SCAN_EXT:
        return True
    if ext in (".ply", ".obj"):
        try:
            m = trimesh.load(path)
            return not (hasattr(m, "faces") and len(m.faces))
        except Exception:
            return True
    return False


def load_points_mm(path):
    """Read a scan file (E57, LAS/LAZ, PLY, XYZ...) as an N x 3 array in millimetres."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".e57":
        import pye57  # pip install pye57

        e = pye57.E57(path)
        P = np.concatenate(
            [
                np.c_[d["cartesianX"], d["cartesianY"], d["cartesianZ"]]
                for d in (e.read_scan(i, ignore_missing_fields=True) for i in range(e.scan_count))
            ]
        )
    elif ext in (".las", ".laz"):
        import laspy  # pip install laspy

        f = laspy.read(path)
        P = np.c_[f.x, f.y, f.z]
    elif ext in (".xyz", ".pts", ".csv"):
        P = np.loadtxt(
            path, delimiter="," if ext == ".csv" else None, usecols=(0, 1, 2), skiprows=0, comments="#", ndmin=2
        )
    elif ext == ".json":
        d = read_json(path)
        P = np.asarray(d["points"] if isinstance(d, dict) else d, float)[:, :3]
    else:
        m = trimesh.load(path)
        P = np.asarray(m.vertices if hasattr(m, "vertices") else m, float)
    P = np.asarray(P, float)
    return P * to_mm(P)


# ------------------------------------------------------------------ is it a board?
def check_board_shape(ext_mm):
    """A circuit board is a thin, flat plate: much thinner than it is wide (parts on it included)."""
    e = np.sort(np.asarray(ext_mm, float))
    if e[2] < 5:
        return False, f"It is only {e[2]:.1f} mm across: too small to be a circuit board."
    if e[2] > 700:
        return False, f"It is {e[2]:.0f} mm across: bigger than any circuit board (max ~600 mm)."
    if e[0] / e[1] > 0.4:
        return False, (
            f"It is {e[0]:.0f} × {e[1]:.0f} × {e[2]:.0f} mm: not a thin flat plate, so it does not look like a "
            f"circuit board (a board is much thinner than it is wide)."
        )
    return True, ""


# ------------------------------------------------------------------ names from the file
def _part_type(name, lib_types):
    """Type from the designator (U3 -> ic) and words in the name ("power inductor" -> inductor)."""
    from l3d.analysis.advisor import find_type

    t = find_type(name.lower())
    if t and t in lib_types:
        return t
    tok = name.split()[0] if name.split() else ""
    m = re.match(r"^([A-Z]{1,3})\d", tok)
    if m:
        for k in (m.group(1), m.group(1)[:1]):
            if k in PREFIX_TYPE and PREFIX_TYPE[k] in lib_types:
                return PREFIX_TYPE[k]
    return None


def read_named_parts(path, lib_types=()):
    """Parts listed in the file's scene tree. Needs several named geometry nodes (one per part), as CAD/ECAD exports
    have. Generic artist names ("Object_23", "Cylinder.012") give no type, so the scan's guess is used for those."""
    if os.path.splitext(path)[1].lower() not in MODEL_EXT:
        return None
    try:
        s = load_scene(path)
    except Exception:
        return None
    if not isinstance(s, trimesh.Scene) or len(s.graph.nodes_geometry) < 3:
        return None
    meshes = []
    for node in s.graph.nodes_geometry:
        T, gname = s.graph[node]
        g = s.geometry[gname]
        if not hasattr(g, "faces") or not len(g.faces):
            continue
        m = g.copy()
        m.apply_transform(T)
        meshes.append((str(node), m))
    allm = trimesh.util.concatenate([m for _, m in meshes])
    k = to_mm(allm)
    for _, m in meshes:
        m.apply_scale(k)

    # the board = the node named PCB/board, else the biggest flat one
    def area_xy(m):
        """Footprint area (x * y extent) of a mesh."""
        e = m.extents
        return e[0] * e[1]

    big = max((m for _, m in meshes), key=area_xy)
    board = next(
        (
            m
            for n, m in meshes
            if re.fullmatch(r"(pcb|board|substrate|pcb[_ .-]?\w*)", n.lower().strip())
            and area_xy(m) >= 0.5 * area_xy(big)
        ),
        big,
    )
    zc = board.bounds.mean(0)[2]
    top, bot = board.bounds[1][2], board.bounds[0][2]
    parts, generic = [], 0
    for n, m in meshes:
        if m is board:
            continue
        lo, hi = m.bounds
        w, d, h = hi - lo
        c = (lo + hi) / 2
        face = "top" if c[2] >= zc else "bottom"
        # shape from the footprint: a cylinder covers ~pi/4 of its bounding box
        fill = _fill_xy(m.vertices, w, d)
        shape = "cyl" if 0.68 < fill < 0.86 and max(w, d) / max(min(w, d), 1e-9) < 1.25 else "box"
        typ = _part_type(n, lib_types)
        named = bool(REF_RE.match(n.split()[0])) or typ is not None
        generic += not named
        ref = n.split()[0] if REF_RE.match(n.split()[0]) else None
        parts.append(
            dict(
                name=n,
                ref=ref,
                type=typ or "unknown",
                face=face,
                shape=shape,
                kind="protrusion",
                w=round(float(w), 3),
                d=round(float(d), 3),
                h=round(float(h), 3),
                centre_mm=[float(c[0]), float(c[1]), float(top if face == "top" else bot)],
                named=named,
            )
        )
    if not parts or generic > 0.7 * len(parts):  # names carry no meaning: don't pretend
        return None
    return parts


# ------------------------------------------------------------------ a single part
def measure_part(path, lib):
    """Size, height and shape of one part (its own 3D model), measured with the same virtual scanner as the boards."""
    from l3d.analysis.layout import match_type
    from l3d.geometry.lidar import virtual_scan

    m = load_mesh_mm(path)
    P, _ = virtual_scan(m, noise_mm=0.02, min_voxel_mm=0.05, max_points=200_000)
    lo, hi = np.percentile(P, [0.5, 99.5], axis=0)
    w, d, h = hi - lo
    if h > max(w, d) * 3:  # lying on its side? keep z as height anyway (CAD convention)
        pass
    fill = _fill_xy(P, w, d)
    shape = "circle" if 0.68 < fill < 0.86 and max(w, d) / max(min(w, d), 1e-9) < 1.25 else "rectangle"
    name = os.path.splitext(os.path.basename(path))[0]
    try:
        s = load_scene(path)
        if isinstance(s, trimesh.Scene) and s.graph.nodes_geometry:
            name = str(next(iter(s.graph.nodes_geometry)))
    except Exception:
        pass
    typ = _part_type(name, lib.keys())
    conf = 1.0
    if not typ:
        typ, conf = match_type(lib, w, d, h, shape, "protrusion")
    t = lib.get(typ, {})
    return dict(
        name=name,
        type=typ,
        type_confidence=round(conf, 2),
        shape=shape,
        w_mm=round(float(w), 2),
        d_mm=round(float(d), 2),
        h_mm=round(float(h), 2),
        heat_w=t.get("heat_w", 0.0),
        clearance_mm=t.get("clearance_mm", 0.5),
    )


# ------------------------------------------------------------------ viewer file
def write_viewer_file(src, out_dir):
    """GLB (models, colours kept, mm) or PLY (scans) for the web viewer. Returns the file name."""
    if is_scan(src):
        P = load_points_mm(src)
        if len(P) > 1_500_000:
            P = P[np.random.default_rng(0).choice(len(P), 1_500_000, replace=False)]
        trimesh.PointCloud(P).export(os.path.join(out_dir, "viewer.ply"))
        return "viewer.ply"
    s = load_scene(src)
    if not isinstance(s, trimesh.Scene):
        s = trimesh.Scene(s)
    k = to_mm(flatten(s))
    if k != 1.0:
        s.apply_scale(k)
    s.export(os.path.join(out_dir, "viewer.glb"))
    return "viewer.glb"
