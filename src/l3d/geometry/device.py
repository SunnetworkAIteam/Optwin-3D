"""One device end to end: 3D model -> virtual LiDAR scan -> six 2D views -> components, free space, heat -> report.

Output folder (output_layout/<device>/):
  scan.ply              the LiDAR point cloud made from the 3D model
  views/*.png           the six 2D depth views          contact_sheet.png  all six in one image
  components.png        main face with every component outlined and numbered
  free_space.png        free white space (green) with the largest free rectangle of each area
  heat_map.png          estimated temperature over the face
  components.csv        shape, size, height, area, perimeter, position, gaps, type, heat of each component
  free_space.csv        every free area: size, position, largest rectangle, what fits
  analysis.json/.npz    everything above, used by the question step (scripts/ask.py)
  report.md             summary + scores against the answer key (parts.json), when available
"""

import csv
import logging
import os
import time

import matplotlib
import numpy as np
import trimesh

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
from matplotlib.path import Path

from l3d.analysis.layout import analyse_face, free_space, heat_map, load_library
from l3d.geometry import io
from l3d.geometry import preprocess as pp
from l3d.geometry.lidar import virtual_scan
from l3d.geometry.project import FACES, project, rotation
from l3d.geometry.report import contact_sheet, save_view
from l3d.jsonio import read_json, write_json

INK, MUTED = "#1F2A33", "#5B6770"
KIND_COLOUR = {"protrusion": "#2A6FDB", "recess": "#E8590C"}

logger = logging.getLogger(__name__)


def scanner_for(mesh_mm):
    """Small boards need a precise scanner (structured-light / metrology class); cases use a normal LiDAR."""
    # boards need a precision scanner; big boards get more points so 1 x 0.5 mm resistors are still seen
    mp = int(np.clip(mesh_mm.area / 0.11**2, 600_000, 1_500_000))
    return dict(name="precision 3D scanner (0.03 mm noise)", noise_mm=0.03, min_voxel_mm=0.12, max_points=mp)


def is_point_cloud(path):
    """A .ply/.json/.xyz/.csv with no triangles (or an .obj with only vertices) is a scan; anything else is a model."""
    ext = os.path.splitext(path)[1].lower()
    if ext in (".json", ".xyz", ".csv"):
        return True
    if ext in (".ply", ".obj"):
        try:
            m = trimesh.load(path)
            return not (hasattr(m, "faces") and len(m.faces))
        except Exception:
            return True
    return False


def load_model_mm(path):
    """Load a 3D model as one mesh in millimetres (models smaller than 1 unit are taken to be in metres)."""
    m = trimesh.load(path, force="mesh")
    if m.extents.max() < 1.0:  # model in metres -> mm
        m.apply_scale(1000.0)
    return m


# ------------------------------------------------------------------ scoring against parts.json
def _gt_on_view(parts, T, R, g, view_dir):
    """Ground-truth parts that face this view, as pixel footprints (polygon) and centres."""
    out = []
    normals = {
        "top": (0, 0, 1),
        "bottom": (0, 0, -1),
        "back": (0, 1, 0),
        "front": (0, -1, 0),
        "right": (1, 0, 0),
        "left": (-1, 0, 0),
    }

    def to_px(pts_mm):
        """Model points (mm) to view pixels (row, col)."""
        q = pp.apply_transform(np.asarray(pts_mm) / 1000.0, T) @ R.T
        col = (q[:, 0] - g["lo"][0]) / g["px"] + g["pad"] - 0.5
        row = g["H"] - 1 - ((q[:, 1] - g["lo"][1]) / g["px"] + g["pad"] - 0.5)
        return np.c_[row, col]

    for p in parts:
        if p["type"] in ("antenna",) or p["face"] not in normals:
            continue
        n_al = np.asarray(normals[p["face"]], float) @ T["R"].T
        if np.dot(n_al, -np.asarray(view_dir)) < 0.9:
            continue
        x, y, z = p["centre_mm"]
        w, d = p["w"], p["d"]
        t = np.linspace(0, 2 * np.pi, 24, endpoint=False)
        if p["shape"] == "cyl":
            a, b = w / 2 * np.cos(t), d / 2 * np.sin(t)
        else:
            a, b = np.array([-w, w, w, -w]) / 2, np.array([-d, -d, d, d]) / 2
        if p["face"] in ("top", "bottom"):
            pts = np.c_[x + a, y + b, np.full(len(a), z)]
        else:
            pts = np.c_[x + a, np.full(len(a), y), z + b]
        poly = to_px(pts)
        out.append(dict(part=p, poly=poly, centre=to_px([p["centre_mm"]])[0]))
    return out


def _poly_mask(poly, shape):
    r0, c0 = np.floor(poly.min(0)).astype(int)
    r1, c1 = np.ceil(poly.max(0)).astype(int)
    r0, c0 = max(r0, 0), max(c0, 0)
    r1, c1 = min(r1, shape[0] - 1), min(c1, shape[1] - 1)
    m = np.zeros(shape, bool)
    if r1 < r0 or c1 < c0:
        return m
    rr, cc = np.mgrid[r0 : r1 + 1, c0 : c1 + 1]
    inside = Path(poly[:, ::-1]).contains_points(np.c_[cc.ravel() + 0.5, rr.ravel() + 0.5])
    m[r0 : r1 + 1, c0 : c1 + 1] = inside.reshape(rr.shape)
    return m


def _same_type(det, gt):
    a, b = det.lower(), gt.lower()
    return a == b or a in b or b in a or ({a, b} <= {"ic", "level shifter", "microcontroller"})


def score(res, fs, gts, is_board, rules):
    """Score measured components against ground-truth parts (demo / test models): matches, size error, shape and type."""
    from scipy import ndimage as ndi

    f = res["face"]
    px = f["px_mm"]
    comps = res["components"]
    pairs = []
    for gi, gt in enumerate(gts):
        gk = "protrusion" if gt["part"]["kind"] == "protrusion" else "recess"
        lim = max(1.0, 0.5 * max(gt["part"]["w"], gt["part"]["d"]))
        for ci, c in enumerate(comps):
            if c["kind"] != gk:
                continue
            dmm = px * np.hypot(c["row"] - gt["centre"][0], c["col"] - gt["centre"][1])
            if dmm <= lim:
                pairs.append((dmm, gi, ci))
    pairs.sort()
    ug, uc, matches = set(), set(), []
    for _dist_mm, gi, ci in pairs:
        if gi in ug or ci in uc:
            continue
        ug.add(gi)
        uc.add(ci)
        matches.append((gi, ci, dmm))
    size_err, shape_ok, type_ok = [], [], []
    for gi, ci, _dist_mm in matches:
        p, c = gts[gi]["part"], comps[ci]
        gs, cs = sorted([p["w"], p["d"]]), sorted([c["width_mm"], c["length_mm"]])
        size_err.append(np.mean([abs(a - b) / b for a, b in zip(cs, gs, strict=False)]))
        shape_ok.append((c["shape"] == "circle") == (p["shape"] == "cyl"))
        type_ok.append(_same_type(c.get("type_guess", c["type"]), p["type"]))
        c["true_name"], c["true_type"] = p["name"], p["type"]
    # free space against the true layout
    occ = np.zeros(f["region"].shape, bool)
    for gt in gts:
        occ |= _poly_mask(gt["poly"], occ.shape)
    gap = fs["solder_gap_mm"]
    true_blocked = ndi.binary_dilation(occ, iterations=max(1, int(round(gap / px))))
    usable = ndi.binary_erosion(f["region"], iterations=max(1, int(round(fs["edge_keepout_mm"] / px))))
    true_free = usable & ~true_blocked
    inter, union = (fs["mask"] & true_free).sum(), (fs["mask"] | true_free).sum()
    n_gt, n_det, n_m = len(gts), len(comps), len(matches)
    return dict(
        parts_on_face=n_gt,
        found=n_m,
        detections=n_det,
        recall_pct=round(100 * n_m / n_gt, 1) if n_gt else None,
        precision_pct=round(100 * n_m / n_det, 1) if n_det else None,
        size_error_pct=round(100 * float(np.mean(size_err)), 1) if size_err else None,
        position_error_mm=round(float(np.mean([m[2] for m in matches])), 2) if matches else None,
        shape_accuracy_pct=round(100 * float(np.mean(shape_ok)), 1) if shape_ok else None,
        type_accuracy_pct=round(100 * float(np.mean(type_ok)), 1) if type_ok else None,
        free_space_iou_pct=round(100 * inter / max(union, 1), 1),
        true_free_pct=round(100 * true_free.sum() * px * px / f["area_mm2"], 1),
        missed=[gts[i]["part"]["name"] for i in range(n_gt) if i not in ug],
    )


# ------------------------------------------------------------------ pictures
def _base(ax, res, title):
    f = res["face"]
    h = np.where(f["region"], f["resid"], np.nan)
    ax.imshow(h, cmap="Greys_r", vmin=np.nanpercentile(h, 1), vmax=np.nanpercentile(h, 99.5), interpolation="nearest")
    ax.set_xticks([])
    ax.set_yticks([])
    for s in ax.spines.values():
        s.set_visible(False)
    ax.set_title(title, loc="left", color=INK, fontsize=12, fontweight="bold")


def _fig(res):
    H, W = res["face"]["region"].shape
    fw = 11
    return plt.figure(figsize=(fw, fw * H / W * 0.92 + 0.9), dpi=120)


def draw_components(res, path, title):
    """Save an image of the face with every component outlined and numbered."""
    fig = _fig(res)
    ax = fig.add_axes([0.01, 0.01, 0.98, 0.9])
    _base(ax, res, title)
    for c in res["components"]:
        r0, r1, c0, c1 = c["bbox_px"]
        col = KIND_COLOUR[c["kind"]]
        if c["shape"] == "circle":
            ax.add_patch(plt.Circle((c["col"], c["row"]), (c1 - c0) / 2 + 1, fill=False, ec=col, lw=1.4))
        else:
            ax.add_patch(Rectangle((c0 - 0.5, r0 - 0.5), c1 - c0 + 1, r1 - r0 + 1, fill=False, ec=col, lw=1.4))
        ax.text(c1 + 2, r0, f"{c['id']}", color=col, fontsize=8, fontweight="bold", va="top")
    fig.text(
        0.01,
        0.005,
        "blue = raised part   orange = opening/hole   numbers match components.csv",
        color=MUTED,
        fontsize=8,
    )
    fig.savefig(path, facecolor="white")
    plt.close(fig)


def draw_free(res, fs, path, title):
    """Save an image of the face with the free space and the largest free spots."""
    fig = _fig(res)
    ax = fig.add_axes([0.01, 0.01, 0.98, 0.9])
    _base(ax, res, title)
    ov = np.zeros(fs["mask"].shape + (4,))
    ov[fs["mask"]] = (0.20, 0.68, 0.33, 0.45)
    ax.imshow(ov, interpolation="nearest")
    for r in fs["spots"]:
        r0, r1, c0, c1 = r["rect_px"]
        ax.add_patch(
            Rectangle((c0 - 0.5, r0 - 0.5), c1 - c0 + 1, r1 - r0 + 1, fill=False, ec="#0B3D17", lw=1.4, ls="--")
        )
        ax.text(
            (c0 + c1) / 2,
            (r0 + r1) / 2,
            f"S{r['id']}\n{r['w_mm']:.1f}×{r['h_mm']:.1f}",
            color="#0B3D17",
            fontsize=8,
            ha="center",
            va="center",
            fontweight="bold",
        )
    fig.text(
        0.01,
        0.005,
        f"green = free white space ({fs['free_pct']}% of the face)   dashed S1, S2... = biggest free spots (mm), see free_space.csv",
        color=MUTED,
        fontsize=8,
    )
    fig.savefig(path, facecolor="white")
    plt.close(fig)


def draw_heat(res, heat, path, title):
    """Save an image of the estimated temperature map with the hottest parts marked."""
    fig = _fig(res)
    ax = fig.add_axes([0.01, 0.01, 0.86, 0.9])
    _base(ax, res, title)
    f = res["face"]
    k = heat["step"]
    T = np.kron(np.nan_to_num(heat["T"], nan=np.nan), np.ones((k, k)))[: f["region"].shape[0], : f["region"].shape[1]]
    T = np.where(f["region"][: T.shape[0], : T.shape[1]], T, np.nan)
    im = ax.imshow(T, cmap="inferno", alpha=0.72, vmin=25, vmax=max(60, heat["max_c"]), interpolation="bilinear")
    for c in res["components"]:
        if c.get("heat_w", 0) > 0:
            r0, r1, c0, c1 = c["bbox_px"]
            ax.add_patch(Rectangle((c0 - 0.5, r0 - 0.5), c1 - c0 + 1, r1 - r0 + 1, fill=False, ec="white", lw=1))
            ax.text(
                c1 + 2,
                r0,
                f"{c['id']}: {c['temp_est_c']:.0f}°C",
                color="white",
                fontsize=8,
                va="top",
                fontweight="bold",
            )
    cax = fig.add_axes([0.89, 0.08, 0.02, 0.78])
    cb = fig.colorbar(im, cax=cax)
    cb.set_label("estimated °C", fontsize=8)
    fig.text(
        0.01,
        0.005,
        "rough estimate from typical part heat (component_library.json), not a thermal simulation",
        color=MUTED,
        fontsize=8,
    )
    fig.savefig(path, facecolor="white")
    plt.close(fig)


def level_main_surface(A, T, max_tilt_deg=10):
    """Fine straightening: the biggest flat surface (the board, or the case top) is made exactly level with an axis.
    Fixes a small tilt left by the box-fitting step (e.g. a pin header on one side of a board)."""
    from l3d.analysis.layout import ransac_plane

    rng = np.random.default_rng(0)
    S = A[rng.choice(len(A), min(len(A), 40000), replace=False)]
    sp = pp.point_spacing(S)
    n, _, _ = ransac_plane(S, tol=max(3 * sp, 1e-4), iters=400)
    k = int(np.argmax(np.abs(n)))
    target = np.zeros(3)
    target[k] = np.sign(n[k])
    ang = np.degrees(np.arccos(np.clip(abs(n[k]), -1, 1)))
    if ang < 1e-3 or ang > max_tilt_deg:
        return A, T
    v = np.cross(n, target)
    s_ = np.linalg.norm(v)
    c = np.dot(n, target)
    vx = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])
    Rf = np.eye(3) + vx + vx @ vx * ((1 - c) / s_**2)
    A2 = A @ Rf.T
    lo, hi = np.percentile(A2, [0.05, 99.95], axis=0)
    shift = (lo + hi) / 2
    T2 = dict(c0=T["c0"], R=Rf @ T["R"], centre=T["centre"] @ Rf.T + shift)
    return A2 - shift, T2


# ------------------------------------------------------------------ frames: pixels <-> model mm
def frame_info(T, g, plane):
    """The projection frame (transform, grid, board plane) as JSON, to map view pixels back to model mm."""
    return dict(
        T={k: np.asarray(v).tolist() for k, v in T.items()},
        g=dict(
            R=np.asarray(g["R"]).tolist(), lo=np.asarray(g["lo"]).tolist(), px=g["px"], pad=g["pad"], H=g["H"], W=g["W"]
        ),
        plane=[float(x) for x in plane],
    )


def px_to_model_mm(frame, rows, cols, height_mm=0.0):
    """Face pixels (+ height above the board surface) -> 3D point in the ORIGINAL model's coordinates, mm.
    Used for the viewer's part markers and for adding parts to the 3D model."""
    rows, cols = np.atleast_1d(np.asarray(rows, float)), np.atleast_1d(np.asarray(cols, float))
    hmm = np.broadcast_to(np.asarray(height_mm, float), rows.shape)
    g, T, pl = frame["g"], frame["T"], frame["plane"]
    depth_mm = pl[0] * cols + pl[1] * rows + pl[2] - hmm
    u = (cols - g["pad"] + 0.5) * g["px"] + g["lo"][0]
    v = ((g["H"] - 1 - rows) - g["pad"] + 0.5) * g["px"] + g["lo"][1]
    A = np.stack([u, v, depth_mm / 1000.0], 1) @ np.asarray(g["R"])  # aligned frame, metres
    X = (A + np.asarray(T["centre"])) @ np.asarray(T["R"]) + np.asarray(T["c0"])
    return X * 1000.0


def model_up(frame):
    """Unit vector pointing away from the main face (the direction 'up' for parts on it), in model coordinates."""
    g, T = frame["g"], frame["T"]
    away = -np.asarray(g["R"])[2]  # depth axis points away from the camera; parts stick out towards it
    return away @ np.asarray(T["R"])


def _name_from_file(comps, named, T, R, g, view_dir, lib):
    """Give detected parts their real names from the file (matched by position). Returns parts listed but not seen."""
    gts = _gt_on_view(named, T, R, g, view_dir)
    pairs = []
    for gi, gt in enumerate(gts):
        lim = max(1.0, 0.5 * max(gt["part"]["w"], gt["part"]["d"]))
        for ci, c in enumerate(comps):
            if c["kind"] != "protrusion":
                continue
            dmm = g["px"] * 1000 * np.hypot(c["row"] - gt["centre"][0], c["col"] - gt["centre"][1])
            if dmm <= lim:
                pairs.append((dmm, gi, ci))
    pairs.sort()
    ug, uc = set(), set()
    for _dist_mm, gi, ci in pairs:
        if gi in ug or ci in uc:
            continue
        ug.add(gi)
        uc.add(ci)
        p, c = gts[gi]["part"], comps[ci]
        c["ref"], c["name"] = p.get("ref"), p["name"]
        if p["type"] in lib:
            c["type"], c["type_confidence"], c["type_source"] = p["type"], 1.0, "model file"
    return [gts[i]["part"] for i in range(len(gts)) if i not in ug]


def _comp_rows(res, frame, side):
    """Components of one face as BOM-ready rows with 3D positions."""
    out = []
    for c in res["components"]:
        h = max(0.0, c["height_mm"])
        pos = px_to_model_mm(frame, [c["row"]], [c["col"]], h)[0]
        out.append(dict(c, side=side, pos3d_mm=[round(float(x), 2) for x in pos]))
    return out


def analyse_device(model_path, out_dir, parts_json=None, lib=None, rules=None, progress=None):
    """Full analysis of one board. progress(step, text) is called along the way (for the web app)."""
    from l3d.geometry import modelio

    say = progress or (lambda *_: None)
    t0 = time.time()
    lib, rules = (lib, rules) if lib else load_library()
    os.makedirs(os.path.join(out_dir, "views"), exist_ok=True)
    name = os.path.basename(out_dir.rstrip("/\\"))
    named = None
    say(1, "Reading the 3D model")
    if modelio.is_scan(model_path):  # already a LiDAR / 3D scan: use it as it is
        P_mm = modelio.load_points_mm(model_path)
        ext = np.ptp(P_mm, 0)
        ok, why = modelio.check_board_shape(ext)
        if not ok:
            raise modelio.NotABoard(why)
        sc = dict(name="your 3D scan (used as given)")
        info = dict(points=len(P_mm))
        is_board = True
    else:  # 3D model: scan it with the virtual LiDAR first
        mesh = modelio.load_mesh_mm(model_path)
        ok, why = modelio.check_board_shape(mesh.extents)
        if not ok:
            raise modelio.NotABoard(why)
        is_board = True
        named = modelio.read_named_parts(model_path, lib.keys())
        sc = scanner_for(mesh)
        say(2, f"Running virtual 3D scan ({sc['name']})")
        P_mm, info = virtual_scan(
            mesh, noise_mm=sc["noise_mm"], min_voxel_mm=sc["min_voxel_mm"], max_points=sc["max_points"]
        )
    io.save_ply(os.path.join(out_dir, "scan.ply"), P_mm / 1000.0)
    say(3, f"Cleaning and aligning {len(P_mm):,} points")
    P = P_mm / 1000.0
    P = P[pp.clean(P)]
    A, T = pp.align(P)
    A, T = level_main_surface(A, T)
    sp, nz = pp.point_spacing(A), pp.noise_sigma(A)
    Aw = pp.denoise(A)
    px = max(0.6 * sp, pp.extents(A).max() / 1600)
    say(4, "Generating six 2D depth views")
    depths, geoms, faces = {}, {}, {}
    for v in FACES:
        d, _, g = project(Aw, v, FACES, px, sp, max(2.5 * sp, 5 * nz), see_through=not is_board)
        depths[v], geoms[v] = d, g
        save_view(
            d,
            f"{name} · {v} view",
            f"1 px = {px * 1000:.3f} mm · darker = closer",
            os.path.join(out_dir, "views", f"{v}.png"),
        )
        r = analyse_face(d, g, nz, lib, spacing_m=sp)
        if r:
            faces[v] = r
    contact_sheet(
        depths, f"{name}: six 2D depth views made from the 3D scan", os.path.join(out_dir, "contact_sheet.png")
    )
    say(5, "Detecting and measuring components")

    def comp_area(r):
        """Total part area on a face (ignoring header pins and face-sized blobs), to pick the main face."""
        fa = r["face"]["area_mm2"]
        return sum(c["area_mm2"] for c in r["components"] if c["type"] != "header pin" and c["area_mm2"] < 0.5 * fa)

    biggest = max(r["face"]["area_mm2"] for r in faces.values())
    candidates = [v for v in faces if faces[v]["face"]["area_mm2"] >= 0.5 * biggest]  # a board: its two big sides
    main = max(candidates, key=lambda v: comp_area(faces[v]))
    other = {"top": "bottom", "bottom": "top", "front": "back", "back": "front", "left": "right", "right": "left"}[main]
    res = faces[main]
    for c in res["components"]:
        c["type_guess"], c["type_source"] = c["type"], "shape match"
    unseen = []
    if named:
        say(5, f"Matching {len(named)} named components from file metadata")
        R = rotation(main, FACES)
        unseen = _name_from_file(res["components"], named, T, R, geoms[main], R[2], lib)
    fs = free_space(res, lib, rules, is_board)
    say(6, "Computing clearance and thermal data")
    heat = heat_map(res, lib, rules)
    sc_res = None
    if parts_json and os.path.exists(parts_json):
        parts = read_json(parts_json)["parts"]
        gts = _gt_on_view(parts, T, rotation(main, FACES), geoms[main], rotation(main, FACES)[2])
        sc_res = score(res, fs, gts, is_board, rules)
    frame = frame_info(T, geoms[main], res["face"]["plane"])
    rows_main = _comp_rows(res, frame, "main")
    rows_other = []
    if other in faces:
        fo = faces[other]
        fr_o = frame_info(T, geoms[other], fo["face"]["plane"])
        # through-holes are seen from both sides: list them once (main side)
        rows_other = [
            r
            for r in _comp_rows(fo, fr_o, "other")
            if r["area_mm2"] < 0.5 * fo["face"]["area_mm2"] and r["kind"] == "protrusion"
        ]
        for r_ in rows_other:
            r_["type_source"] = "shape match"
    say(7, "Saving results and generating the twin")
    draw_components(
        res, os.path.join(out_dir, "components.png"), f"{name}: {len(res['components'])} components on the {main} face"
    )
    draw_free(res, fs, os.path.join(out_dir, "free_space.png"), f"{name}: free white space on the {main} face")
    draw_heat(res, heat, os.path.join(out_dir, "heat_map.png"), f"{name}: estimated heat on the {main} face")
    cols = [
        "id",
        "ref",
        "name",
        "type",
        "type_confidence",
        "type_source",
        "kind",
        "shape",
        "width_mm",
        "length_mm",
        "height_mm",
        "height_note",
        "area_mm2",
        "perimeter_mm",
        "x_mm",
        "y_mm",
        "nearest_gap_mm",
        "nearest_id",
        "edge_gap_mm",
        "heat_w",
        "heat_density_w_cm2",
        "temp_est_c",
        "true_name",
        "true_type",
    ]
    with open(os.path.join(out_dir, "components.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(res["components"])
    with open(os.path.join(out_dir, "free_space.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["spot", "width_mm", "height_mm", "area_mm2", "centre_x_mm", "centre_y_mm", "what_fits"])
        for r in fs["spots"]:
            w.writerow([f"S{r['id']}", r["w_mm"], r["h_mm"], r["area_mm2"], r["x_mm"], r["y_mm"], "; ".join(r["fits"])])
    f = res["face"]
    try:
        viewer = modelio.write_viewer_file(model_path, out_dir)
    except Exception as e:  # the analysis is still valid without the viewer file
        viewer = None
        logger.warning("viewer file not written: %s", e)
    if not res["components"]:
        raise modelio.NotABoard("No components were detected, so this does not appear to be a populated PCB.")
    summary = dict(
        device=name,
        model=os.path.basename(model_path),
        scanner=sc["name"],
        points=info["points"],
        point_spacing_mm=round(sp * 1000, 3),
        noise_mm=round(nz * 1000, 3),
        pixel_mm=round(px * 1000, 3),
        main_face=main,
        is_board=is_board,
        face_size_mm=[f["width_mm"], f["length_mm"]],
        face_area_mm2=f["area_mm2"],
        components=len(res["components"]),
        other_side_components=len(rows_other),
        named_parts_in_file=len(named or []),
        names_from_file=sum(1 for c in res["components"] if c.get("type_source") == "model file"),
        free_pct=fs["free_pct"],
        free_area_mm2=fs["free_area_mm2"],
        free_regions=len(fs["regions"]),
        max_temp_c=heat["max_c"],
        hotspots=heat["hotspots"],
        other_faces={v: len(r["components"]) for v, r in faces.items() if v != main},
        score=sc_res,
        viewer_file=viewer,
        seconds=round(time.time() - t0, 1),
    )
    up = model_up(frame)
    clean = [dict(c.items()) for c in rows_main]
    write_json(
        os.path.join(out_dir, "analysis.json"),
        dict(
            summary=summary,
            components=clean,
            other_side=rows_other,
            listed_not_seen=[
                dict(
                    name=p["name"],
                    ref=p.get("ref"),
                    type=p["type"],
                    w=p["w"],
                    d=p["d"],
                    h=p["h"],
                    side=p["face"],
                    pos3d_mm=[round(float(x), 2) for x in p["centre_mm"]],
                )
                for p in unseen
            ],
            free_regions=fs["regions"],
            free_spots=fs["spots"],
            frame=frame,
            up=up.tolist(),
            face=dict(
                px_mm=f["px_mm"],
                left=f["left"],
                bottom=f["bottom"],
                width_mm=f["width_mm"],
                length_mm=f["length_mm"],
                area_mm2=f["area_mm2"],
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
        region=f["region"],
        labels=f["labels"],
        free=fs["mask"],
        resid=f["resid"].astype(np.float32),
        heat=heat["T"].astype(np.float32),
    )
    write_report(out_dir, summary, res, fs, heat)
    say(8, "Complete")
    return summary


def write_report(out_dir, s, res, fs, heat):
    """Write ``report.md``: summary, components, free spots and heat for one analysed device."""
    L = [
        f"# {s['device']}: layout analysis",
        "",
        f"Input `{s['model']}` → {s['scanner']}, {s['points']:,} points (spacing {s['point_spacing_mm']} mm) → six 2D views "
        f"(1 px = {s['pixel_mm']} mm). Main face: **{s['main_face']}**, {s['face_size_mm'][0]} × {s['face_size_mm'][1]} mm.",
        "",
        "## Summary",
        "",
        "| Measure | Result |",
        "|---|---|",
        f"| Components found | {s['components']} |",
        f"| Free white space | {s['free_pct']}% ({s['free_area_mm2']} mm² in {s['free_regions']} areas) |",
        f"| Hottest point (estimate) | {s['max_temp_c']} °C |",
    ]
    if s["score"]:
        q = s["score"]
        L += [
            f"| Components matched to the answer key | {q['found']} of {q['parts_on_face']} = **{q['recall_pct']}%** |",
            f"| Detections that are real parts | {q['precision_pct']}% |",
            f"| Size error / position error | {q['size_error_pct']}% / {q['position_error_mm']} mm |",
            f"| Shape right (circle vs rectangle) | {q['shape_accuracy_pct']}% |",
            f"| Type named right | {q['type_accuracy_pct']}% |",
            f"| Free space match (overlap with the true free space) | {q['free_space_iou_pct']}% (true free {q['true_free_pct']}%) |",
        ]
        if q["missed"]:
            L.append(f"| Missed | {', '.join(q['missed'])} |")
    L += [
        "",
        "## Components",
        "",
        "| # | Type (confidence) | Shape | W × L (mm) | Height (mm) | Area (mm²) | Perimeter (mm) | Position x, y (mm) | Gap to nearest (mm) | Heat (W) | Est. °C |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for c in res["components"]:
        L.append(
            f"| {c['id']} | {c['type']} ({c['type_confidence']}) | {c['shape']} | {c['width_mm']} × {c['length_mm']} | {c['height_mm']} | "
            f"{c['area_mm2']} | {c['perimeter_mm']} | {c['x_mm']}, {c['y_mm']} | {c['nearest_gap_mm']} | {c.get('heat_w', 0)} | {c.get('temp_est_c')} |"
        )
    L += [
        "",
        "## Free white space",
        "",
        f"{fs['free_pct']}% of the face is free ({fs['free_area_mm2']} mm²), after keeping a "
        f"{fs['solder_gap_mm']} mm solder gap around parts and {fs['edge_keepout_mm']} mm from the edge. Biggest free spots:",
        "",
        "| Spot | Size (mm) | Area (mm²) | Centre x, y (mm) | What fits there |",
        "|---|---|---|---|---|",
    ]
    for r in fs["spots"]:
        L.append(
            f"| S{r['id']} | {r['w_mm']} × {r['h_mm']} | {r['area_mm2']} | {r['x_mm']}, {r['y_mm']} | {', '.join(r['fits']) or '-'} |"
        )
    L += ["", "Ask a question: `python scripts/ask.py " + s["device"] + ' "Can I add a USB-C connector?"`', ""]
    with open(os.path.join(out_dir, "report.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(L))
