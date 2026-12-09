"""Quick checks: python -m pytest tests -q   (or: python tests/test_pipeline.py)"""

import os
import sys
import tempfile

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from l3d.geometry import io
from l3d.geometry import preprocess as pp


def _box(n=20000, dims=(0.4, 0.25, 0.05), seed=0):
    rng = np.random.default_rng(seed)
    P = rng.uniform(-0.5, 0.5, (n, 3)) * dims
    ax = rng.integers(0, 3, n)
    P[np.arange(n), ax] = np.sign(rng.uniform(-1, 1, n)) * np.array(dims)[ax] / 2  # push onto the faces
    return P


def test_formats_round_trip():
    P = _box(3000)
    with tempfile.TemporaryDirectory() as d:
        for name, save in [
            ("a.ply", lambda p: io.save_ply(p, P)),
            ("b.ply", lambda p: io.save_ply(p, P, binary=True)),
            ("c.obj", lambda p: io.save_obj(p, P)),
            ("d.json", lambda p: io.save_json(p, P)),
        ]:
            f = os.path.join(d, name)
            save(f)
            Q, _ = io.load_points(f)
            assert Q.shape == P.shape and np.allclose(Q, P, atol=1e-5), name


def test_mm_units_detected():
    P = _box(3000)
    with tempfile.TemporaryDirectory() as d:
        f = os.path.join(d, "mm.json")
        io.save_json(f, P, units="mm")
        Q, note = io.load_points(f)
        assert np.allclose(Q, P, atol=1e-5), note


def test_align_recovers_size():
    rng = np.random.default_rng(3)
    A = np.linalg.qr(rng.normal(size=(3, 3)))[0]
    P = _box() @ A.T + [1, 2, 3]
    Al, _ = pp.align(P)
    ext = np.sort(pp.extents(Al))[::-1]
    assert np.allclose(ext, [0.4, 0.25, 0.05], atol=0.004), ext


def test_virtual_lidar_hides_inside_and_finds_port():
    import trimesh

    from l3d.geometry.lidar import virtual_scan

    box = trimesh.creation.box((200, 120, 40))
    port = trimesh.creation.box((12, 20, 10))
    port.apply_translation((0, -60, 0))  # 10 mm deep opening
    m = trimesh.boolean.difference([box, port], engine="manifold")
    m = trimesh.util.concatenate([m, trimesh.creation.box((30, 30, 10))])  # hidden part inside
    P, _info = virtual_scan(m, noise_mm=0.0)
    assert not (np.abs(P) < [14, 14, 4]).all(1).any(), "inside part must not be scanned"
    assert np.allclose(np.ptp(P, 0), [200, 120, 40], atol=1.0)
    front = P[np.abs(P[:, 1] + 60) < 0.5]  # points on the front face plane
    assert not ((np.abs(front[:, 0]) < 5) & (np.abs(front[:, 2]) < 4)).any(), "port opening must stay open"


def test_layout_finds_parts_and_free_space():
    """A 40 x 30 mm board with one 10 x 10 x 2 mm chip: the chip is found, measured, and the rest is free."""
    import trimesh

    def _box(w, d, h, cx, cy, z0, colour=None):
        m = trimesh.creation.box((w, d, h))
        m.apply_translation((cx, cy, z0 + h / 2))
        return m

    PCB = BLACK = None
    from l3d.analysis.layout import analyse_face, free_space, load_library
    from l3d.geometry import preprocess as pp
    from l3d.geometry.lidar import virtual_scan
    from l3d.geometry.project import FACES, project

    lib, rules = load_library()
    mesh = trimesh.util.concatenate([_box(40, 30, 1.6, 0, 0, -0.8, PCB), _box(10, 10, 2.0, 5, 3, 0.75, BLACK)])
    P, _ = virtual_scan(mesh, noise_mm=0.03, min_voxel_mm=0.15)
    A, _T = pp.align(P / 1000)
    sp, nz = pp.point_spacing(A), pp.noise_sigma(A)
    px = max(0.6 * sp, pp.extents(A).max() / 1600)
    best = None
    for v in ("top", "bottom"):
        d, _, g = project(pp.denoise(A), v, FACES, px, sp, max(2.5 * sp, 5 * nz))
        r = analyse_face(d, g, nz, lib, spacing_m=sp)
        if r and (best is None or len(r["components"]) > len(best["components"])):
            best = r
    c = max(best["components"], key=lambda c: c["area_mm2"])
    assert abs(c["width_mm"] - 10) < 0.6 and abs(c["length_mm"] - 10) < 0.6 and abs(c["height_mm"] - 2) < 0.3, c
    assert c["shape"] == "rectangle"
    fs = free_space(best, lib, rules, True)
    assert 75 < fs["free_pct"] < 92, fs["free_pct"]  # (1200 - ~110 chip with gap - edge band) / 1200


def test_advisor_reads_questions():
    from l3d.analysis.advisor import parse

    comps = [
        {"id": 3, "type": "shield can", "area_mm2": 480, "heat_w": 2.5},
        {"id": 7, "type": "inductor", "area_mm2": 36, "heat_w": 0.3},
    ]
    assert parse("Can I add a USB-C connector?", comps)["type"] == "usb-c connector"
    assert parse("Can I add one more ethernet port?", comps)["type"] == "rj45 port"
    a = parse("Make the shield can 30% smaller", comps)
    assert a["action"] == "resize" and a["target"] == 3 and abs(a["scale"] - 0.7) < 1e-9
    assert parse("move the inductor near the left edge", comps)["target"] == 7
    assert parse("Where is the free space?", comps)["action"] == "free"


def test_groq_path_and_fallback():
    """Groq reads the question (stand-in client, no internet), and a Groq failure falls back to the keyword reader."""
    sys.path.insert(0, os.path.dirname(__file__))
    from fake_groq import FakeGroq
    from l3d.ai import groq_ai
    from l3d.analysis.advisor import parse_with_groq

    comps = [
        {
            "id": 3,
            "type": "shield can",
            "width_mm": 22,
            "length_mm": 22,
            "x_mm": 30,
            "y_mm": 14,
            "area_mm2": 484,
            "heat_w": 2.5,
        },
        {
            "id": 7,
            "type": "inductor",
            "width_mm": 6,
            "length_mm": 6,
            "x_mm": 10,
            "y_mm": 10,
            "area_mm2": 36,
            "heat_w": 0.3,
        },
    ]
    lib = {"shield can": {}, "inductor": {}, "usb-c connector": {}}
    os.environ["GROQ_API_KEY"] = "test"
    try:
        groq_ai.set_client(FakeGroq())
        a = parse_with_groq("swap the main chip for a smaller one", comps, lib)
        assert a["action"] == "resize" and a["target"] == 3 and a["parsed_by"].startswith("Groq"), a

        class Broken:
            chat = type(
                "C",
                (),
                {
                    "completions": type(
                        "D", (), {"create": staticmethod(lambda **k: (_ for _ in ()).throw(OSError("offline")))}
                    )
                },
            )

        groq_ai.set_client(Broken())
        b = parse_with_groq("Make the shield can 30% smaller", comps, lib)
        assert b["action"] == "resize" and b["target"] == 3 and b["parsed_by"].startswith("keywords (Groq failed"), b
    finally:
        os.environ.pop("GROQ_API_KEY", None)
        groq_ai.set_client(None)


if __name__ == "__main__":
    for k, f in list(globals().items()):
        if k.startswith("test_"):
            f()
            print("ok", k)
