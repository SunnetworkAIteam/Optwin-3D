"""End-to-end checks of the photo route, engines, editing, chat routing and the web API (stand-in AI, no API cost)."""

import time

import pytest


@pytest.fixture(scope="module")
def demo_det():
    from l3d.photo import demo, vision

    img, truth = demo.photo()
    demo.use_stand_in(truth)
    det = vision.analyze(img, model="fake", second_model="fake", passes=2, workers=4)
    return img, truth, det


def test_detection_finds_parts_and_estimates_coverage(demo_det):
    from l3d.photo import demo

    _img, truth, det = demo_det
    s = demo.score(det["parts"], truth)
    assert s["recall"] >= 0.95 and s["precision"] >= 0.95, s
    st = det["stats"]
    assert st["n_est"] and 0.9 <= st["coverage"] <= 1.0 and st["matched"] > 0.6 * st["found"]


def test_photo_to_3d_scale_and_analysis(demo_det, tmp_path):
    from l3d.photo import demo, recon, vision

    img, _truth, det = demo_det
    chk = vision.check_board(img, "fake")
    s = recon.build(img, det, chk, str(tmp_path), name="t")
    assert abs(s["scale"]["mm_per_px"] / (1 / demo.PX_PER_MM) - 1) < 0.03, s["scale"]
    assert abs(s["face_size_mm"][0] - 305) < 8 and abs(s["face_size_mm"][1] - 244) < 8
    for f in (
        "viewer.glb",
        "analysis.json",
        "analysis.npz",
        "photo.jpg",
        "detections.json",
        "free_space.png",
        "heat_map.png",
    ):
        assert (tmp_path / f).exists(), f


def test_rotation_maps_back():
    from l3d.photo.demo import _rot
    from l3d.photo.vision import unrotate_box

    b = (0.1, 0.2, 0.3, 0.5)
    assert all(abs(u - v) < 1e-9 for u, v in zip(unrotate_box(_rot(b)), b))


def test_parse_json_repairs_cut_output():
    from l3d.ai.llm import parse_json

    assert len(parse_json('[{"a": 1}, {"a": 2}, {"a"')) == 2
    assert parse_json('note {"is_board": true} end', dict)["is_board"] is True


def test_router_understands_questions():
    from l3d.ai.agent import route

    assert route("alternatives for the cpu socket")[0] == "alternatives"
    assert route("compare board A and board B")[0] == "compare_boards"
    assert route("board size 305 x 244")[0] == "set_board_size"
    assert route("replace #4 with a 19x19 chip")[0] == "replace_part"
    assert route("give me the BOM")[0] == "get_bom"
    assert route("#7 is a bios chip")[0] == "rename_part"


@pytest.fixture(scope="module")
def client():
    from fastapi.testclient import TestClient

    import server

    c = TestClient(server.app)
    bid = c.post("/api/demo").json()["id"]
    for _ in range(240):
        b = next(x for x in c.get("/api/boards").json() if x["id"] == bid)
        if b["status"] in ("ready", "failed", "rejected"):
            break
        time.sleep(0.5)
    assert b["status"] == "ready", b
    return c, bid


def test_api_board_bom_detail_alternatives(client):
    c, bid = client
    v = c.get(f"/api/boards/{bid}").json()
    assert v["source"] == "photo" and len(v["parts"]) > 60 and v["has_photo"]
    bom = c.get(f"/api/boards/{bid}/bom").json()
    assert sum(g["qty"] for g in bom["grouped"]) == len(bom["rows"])
    sock = next(p for p in v["parts"] if p["type"] == "cpu socket")
    d = c.get(f"/api/boards/{bid}/parts/{sock['id']}").json()
    assert d["pins"] and d["solder_joints"] and d["replaceable"] and d["size"][2] > 0
    assert c.get(f"/api/boards/{bid}/parts/{sock['id']}/crop.jpg").status_code == 200
    m2 = next(p for p in v["parts"] if p["type"] == "m.2 slot")
    alts = c.get(f"/api/boards/{bid}/parts/{m2['id']}/alternatives").json()
    best = max(alts["rows"], key=lambda r: r["area_saved_mm2"])
    assert "2230" in best["name"] and best["area_saved_mm2"] > 800


def test_api_chat_and_edits(client):
    c, bid = client
    r = c.post("/api/chat", json=dict(message="where is the free space?", session="t", board=bid)).json()
    assert "free" in r["text"].lower()
    r = c.post(
        "/api/chat", json=dict(message="replace the m.2 slot with a 22x42 m.2 slot", session="t", board=bid)
    ).json()
    assert "fits in place" in r["text"] or "fits in the same place" in r["text"]
    det = c.get(f"/api/boards/{bid}/detections").json()
    n = len(det["parts"])
    ops = [
        dict(op="delete", id=det["parts"][0]["id"]),
        dict(op="add", box=[0.45, 0.45, 0.48, 0.48], type="ic", name="TPM chip"),
        dict(op="rename", id=det["parts"][1]["id"], type="bios chip", name="BIOS"),
    ]
    s = c.post(f"/api/boards/{bid}/edit", json=dict(ops=ops)).json()["summary"]
    assert s["components"] == n
    names = [p["name"] for p in c.get(f"/api/boards/{bid}").json()["parts"]]
    assert "TPM chip" in names and "BIOS" in names


def test_api_editable_catalog_library_settings(client):
    c, _ = client
    sid = c.put(
        "/api/skus", json=dict(name="Test socket", function="CPU socket", type="cpu socket", w=50, d=50, h=8, heat_w=60)
    ).json()["id"]
    assert any(s["id"] == sid for s in c.get("/api/skus").json())
    c.put("/api/library/tpm module", json=dict(w=10, d=8, h=2, heat_w=0.1, role="TPM"))
    assert "tpm module" in c.get("/api/library").json()
    st = c.put("/api/settings", json=dict(brand="HP Board Lens", accent="#123456")).json()
    assert st["brand"] == "HP Board Lens"
