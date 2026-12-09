"""Read and write point clouds: PLY (ascii / binary), OBJ (vertices, or a mesh that gets sampled), JSON, XYZ/CSV."""

import json
import os

import numpy as np

_PLY_TYPES = {
    "float": "f4",
    "float32": "f4",
    "double": "f8",
    "float64": "f8",
    "uchar": "u1",
    "uint8": "u1",
    "char": "i1",
    "int8": "i1",
    "ushort": "u2",
    "uint16": "u2",
    "short": "i2",
    "int16": "i2",
    "uint": "u4",
    "uint32": "u4",
    "int": "i4",
    "int32": "i4",
}


def load_ply(path):
    """Read the vertices of a PLY file (ASCII or binary) as an N x 3 array."""
    with open(path, "rb") as f:
        fmt, n, props, in_vertex, n_faces = "ascii", 0, [], False, 0
        while True:
            line = f.readline()
            if not line:
                raise ValueError(f"{path}: PLY header has no end_header")
            line = line.decode("ascii", "ignore").strip()
            if line.startswith("format"):
                fmt = line.split()[1]
            elif line.startswith("element"):
                _, name, count = line.split()[:3]
                in_vertex = name == "vertex"
                if in_vertex:
                    n = int(count)
                elif name == "face":
                    n_faces = int(count)
            elif line.startswith("property") and in_vertex:
                parts = line.split()
                if parts[1] == "list":
                    raise ValueError(f"{path}: list properties on vertices are not supported")
                props.append((parts[1], parts[2]))
            elif line == "end_header":
                break
        names = [p[1] for p in props]
        if not all(k in names for k in "xyz"):
            raise ValueError(f"{path}: vertex element has no x, y, z")
        if fmt == "ascii":
            rows = [f.readline().split() for _ in range(n)]
            data = np.array(rows, dtype=float)
            pts = data[:, [names.index(k) for k in "xyz"]]
        else:
            end = "<" if fmt == "binary_little_endian" else ">"
            dt = np.dtype([(nm, end + _PLY_TYPES[t]) for t, nm in props])
            arr = np.frombuffer(f.read(n * dt.itemsize), dtype=dt, count=n)
            pts = np.stack([arr["x"], arr["y"], arr["z"]], 1)
    if n_faces:
        # meshes exported as PLY: the vertices alone are a fair point cloud for scans (dense vertices)
        pass
    return pts.astype(np.float64)


def load_obj(path, mesh_points=250_000, seed=0):
    """OBJ: 'v x y z' lines. If faces ('f') exist the surface is sampled evenly, like a scanner would."""
    V, F = [], []
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.startswith("v "):
                V.append([float(x) for x in line.split()[1:4]])
            elif line.startswith("f "):
                idx = [int(tok.split("/")[0]) for tok in line.split()[1:]]
                for k in range(1, len(idx) - 1):  # fan-triangulate polygons
                    F.append([idx[0], idx[k], idx[k + 1]])
    V = np.array(V, dtype=float)
    if not F:
        return V
    F = np.array(F) - 1
    a, b, c = V[F[:, 0]], V[F[:, 1]], V[F[:, 2]]
    area = 0.5 * np.linalg.norm(np.cross(b - a, c - a), axis=1)
    rng = np.random.default_rng(seed)
    tri = rng.choice(len(F), mesh_points, p=area / area.sum())
    r1, r2 = rng.random(mesh_points), rng.random(mesh_points)
    s = np.sqrt(r1)
    return (1 - s)[:, None] * a[tri] + (s * (1 - r2))[:, None] * b[tri] + (s * r2)[:, None] * c[tri]


def load_json(path):
    """JSON: {"points": [[x,y,z],...], "units": "m"|"mm"} or a bare list of points."""
    with open(path, encoding="utf-8") as f:
        obj = json.load(f)
    if isinstance(obj, dict):
        pts = np.array(obj.get("points") or obj.get("vertices"), dtype=float)
        units = obj.get("units", "m")
    else:
        pts, units = np.array(obj, dtype=float), "m"
    return pts[:, :3] * (0.001 if units == "mm" else 1.0)


def load_xyz(path):
    """Read an XYZ / CSV point list (first three columns) as an N x 3 array."""
    return np.loadtxt(path, delimiter="," if path.endswith(".csv") else None, usecols=(0, 1, 2), comments="#")


MESH_EXTS = (".stl", ".glb", ".gltf", ".off", ".3mf", ".dae")


def load_mesh(path, noise_mm=0.35, seed=0):
    """A 3D model (STL / GLB / glTF ...) given straight to the pipeline: scan it with the virtual LiDAR first."""
    import trimesh

    from l3d.geometry.lidar import virtual_scan

    m = trimesh.load(path, force="mesh")
    mm = m.extents.max() > 20  # CAD files are usually in mm
    P, _ = virtual_scan(m, noise_mm=noise_mm, seed=seed, units_mm=mm)
    return P


def load_points(path, units="auto"):
    """Load any supported file and return Nx3 points in metres, plus the unit decision made."""
    ext = os.path.splitext(path)[1].lower()
    loaders = {
        ".ply": load_ply,
        ".obj": load_obj,
        ".json": load_json,
        ".xyz": load_xyz,
        ".csv": load_xyz,
        ".txt": load_xyz,
    }
    loaders.update(dict.fromkeys(MESH_EXTS, load_mesh))
    if ext not in loaders:
        raise ValueError(f"Unsupported file type {ext}. Use .ply, .obj, .json, .xyz, .csv, .stl, .glb or .gltf")
    P = loaders[ext](path)
    P = P[np.isfinite(P).all(1)]
    note = "json units field" if ext == ".json" else "metres"
    if units == "mm" or (units == "auto" and ext != ".json" and np.ptp(P, 0).max() > 20):
        P, note = P / 1000.0, "millimetres (auto-detected: object larger than 20 units)"
    return P, note


def save_ply(path, P, binary=True):
    """Write points as a PLY file (binary by default)."""
    P = np.asarray(P, dtype="<f4")
    header = (
        "ply\nformat {} 1.0\ncomment simulated LiDAR scan\nelement vertex {}\n"
        "property float x\nproperty float y\nproperty float z\nend_header\n"
    ).format("binary_little_endian" if binary else "ascii", len(P))
    with open(path, "wb") as f:
        f.write(header.encode("ascii"))
        if binary:
            f.write(P.tobytes())
        else:
            np.savetxt(f, P, fmt="%.6f")


def save_obj(path, P, scale=1.0):
    """Write points as OBJ vertices (a point cloud, no faces)."""
    with open(path, "w", encoding="utf-8") as f:
        f.write("# simulated LiDAR scan, vertices only (point cloud)\n")
        np.savetxt(f, np.asarray(P) * scale, fmt="v %.6f %.6f %.6f")


def save_json(path, P, units="m"):
    """Write points as JSON in metres or millimetres."""
    k = 1000.0 if units == "mm" else 1.0
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"units": units, "points": np.round(np.asarray(P) * k, 6 if units == "m" else 3).tolist()}, f)
