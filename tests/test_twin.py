"""The digital twin features end to end on the demo board (stand-in AI, no API cost): part page, BOM page and
exports, layers, fits-here, what-if, re-runs and run comparison, accuracy, metrics, inspection, extra views,
the expert panel and the smart chat."""

import io
import time

import pytest
from PIL import Image


def _wait_ready(c, bid, timeout_s=120):
    for _ in range(int(timeout_s / 0.5)):
        b = next(x for x in c.get("/api/boards").json() if x["id"] == bid)
        if b["status"] in ("ready", "failed", "rejected"):
            return b
        time.sleep(0.5)
    raise AssertionError("board not ready in time")


def _wait_job(c, bid, jid, timeout_s=120):
    for _ in range(int(timeout_s / 0.5)):
        job = c.get(f"/api/boards/{bid}/jobs/{jid}").json()
        if job["status"] in ("done", "failed"):
            return job
        time.sleep(0.5)
    raise AssertionError("job not finished in time")


@pytest.fixture(scope="module")
def client():
    from fastapi.testclient import TestClient

    import server

    with TestClient(server.app) as c:
        yield c


@pytest.fixture(scope="module")
def demo(client):
    bid = client.post("/api/demo").json()["id"]
    assert _wait_ready(client, bid)["status"] == "ready"
    return bid


def _part_id(client, bid, part_type):
    parts = client.get(f"/api/boards/{bid}").json()["parts"]
    return next(p["id"] for p in parts if p["type"] == part_type)


def test_part_page_has_physics_identity_and_history(client, demo):
    pid = _part_id(client, demo, "bios chip")
    page = client.get(f"/api/boards/{demo}/parts/{pid}/page").json()
    assert page["physics"]["max_temp_c"] and 0 <= page["physics"]["health"]["score"] <= 100
    assert page["identity"]["manufacturer"] == "Winbond"  # marking W25Q256JV read by the stand-in model
    assert page["bom"]["mpn"].startswith("W25Q256")
    assert client.get(f"/api/boards/{demo}/parts/99999/page").status_code == 404


def test_bom_page_edits_exports_and_import(client, demo):
    bom = client.get(f"/api/boards/{demo}/bom-page").json()
    row = next(r for r in bom["rows"] if r["type"] == "cpu socket")
    assert row["perimeter_mm"] and row["zone"] != "unplaced" and "total_cost_usd" not in bom["summary"]
    assert client.patch(
        f"/api/boards/{demo}/bom-page/{row['id']}", json=dict(field="manufacturer", value="Lotes")
    ).is_success
    assert client.patch(
        f"/api/boards/{demo}/bom-page/{row['id']}", json=dict(field="notes", value="check height")
    ).is_success
    assert client.patch(f"/api/boards/{demo}/bom-page/{row['id']}", json=dict(field="qty", value=0)).status_code == 400
    assert client.patch(f"/api/boards/{demo}/bom-page/{row['id']}", json=dict(field="hack", value=1)).status_code == 400
    again = next(r for r in client.get(f"/api/boards/{demo}/bom-page").json()["rows"] if r["id"] == row["id"])
    assert again["manufacturer"] == "Lotes" and again["notes"] == "check height"
    assert "supplier" not in again and "unit_price_usd" not in again
    assert (
        client.patch(f"/api/boards/{demo}/bom-page/{row['id']}", json=dict(field="unit_price_usd", value=1)).status_code
        == 400
    )

    xlsx = client.get(f"/api/boards/{demo}/bom-page/export/xlsx")
    assert xlsx.is_success and xlsx.content[:2] == b"PK"
    cpl = client.get(f"/api/boards/{demo}/bom-page/export/cpl").text
    assert cpl.startswith("Designator,") and "mm" in cpl
    twin = client.get(f"/api/boards/{demo}/bom-page/export/json").json()
    assert twin["format"] == "optiq-twin" and twin["bom"]

    sheet = f"Reference,MPN,Notes\n{row['ref'].rstrip('?')},LGA1700-X,from CAD\nZZ99,NOPE,1\n"
    res = client.post(f"/api/boards/{demo}/bom-page/import", files=dict(file=("erp.csv", sheet, "text/csv"))).json()
    assert res["applied"] == 2 and res["unmatched"] == ["ZZ99"]


def test_layers_fits_and_whatif(client, demo):
    for name in ("heat", "height", "free", "noise", "health"):
        info = client.get(f"/api/boards/{demo}/layers/{name}").json()
        assert len(info["corners"]) == 4 and info["parts"] and len(info["stops"]) == 7
        png = client.get(f"/api/boards/{demo}/layers/{name}.png")
        assert png.is_success and Image.open(io.BytesIO(png.content)).mode == "RGBA"
    assert client.get(f"/api/boards/{demo}/layers/nope").status_code == 404

    pid = _part_id(client, demo, "m.2 slot")
    fits = client.get(f"/api/boards/{demo}/parts/{pid}/fits").json()
    assert "spots" in fits and set(fits["room"]) >= {"left", "right", "up", "down"}

    part = next(p for p in client.get(f"/api/boards/{demo}").json()["parts"] if p["id"] == pid)
    stay = client.post(
        f"/api/boards/{demo}/whatif/check", json=dict(part=pid, x_mm=part["pos"][0], y_mm=part["pos"][1])
    ).json()
    assert stay["verdict"] in ("fits", "fits with warnings") and not stay["overlaps"]
    cpu = next(p for p in client.get(f"/api/boards/{demo}").json()["parts"] if p["type"] == "cpu socket")
    clash = client.post(
        f"/api/boards/{demo}/whatif/check", json=dict(part=pid, x_mm=cpu["pos"][0], y_mm=cpu["pos"][1])
    ).json()
    assert clash["verdict"] == "does not fit" and cpu["id"] in clash["overlaps"]
    off = client.post(f"/api/boards/{demo}/whatif/check", json=dict(part=pid, x_mm=-500, y_mm=-500)).json()
    assert off["verdict"] == "does not fit" and not off["on_board"]


def test_reruns_compare_accuracy_and_metrics(client, demo):
    runs = client.get(f"/api/boards/{demo}/runs").json()
    assert runs[0]["accuracy"]["f1"] > 0.8  # the demo ships with its answer key
    rerun = client.post(f"/api/boards/{demo}/rerun", json={}).json()["id"]
    assert _wait_ready(client, rerun)["status"] == "ready"
    assert len(client.get(f"/api/boards/{demo}/runs").json()) == 2
    cmp = client.post("/api/runs/compare", json=dict(a=demo, b=rerun)).json()
    assert cmp["same_input"] and cmp["diff"]["agreement"] > 0.7 and cmp["b"]["accuracy"]["recall"] > 0.8
    bd = cmp["bom_diff"]
    assert bd["parts_a"] > 0 and bd["changes"] and set(bd["count"]) == {"added", "removed", "quantity", "cost", "same"}
    overview = client.get("/api/metrics/overview").json()
    assert overview["runs"] and any(m["model"] == "demo stand-in" for m in overview["models"])


def test_inspection_finds_planted_defects(client, demo):
    jid = client.post(f"/api/boards/{demo}/inspections", data=dict(mode="quick", test="true")).json()["id"]
    job = _wait_job(client, demo, jid)
    assert job["status"] == "done", job
    result = job["result"]
    assert result["alignment"]["inliers"] > 25
    found = {f["part"] for f in result["findings"]}
    planted = {p["part"] for p in result["planted"]}
    assert len(found & planted) >= 3, (result["findings"], result["planted"])
    assert client.get(result["image"]).is_success


def test_extra_views_measure_heights(client, demo):
    photo = Image.new("RGB", (640, 480), (30, 40, 35))
    buf = io.BytesIO()
    photo.save(buf, "JPEG")
    add = client.post(f"/api/boards/{demo}/views", files=dict(file=("side.jpg", buf.getvalue(), "image/jpeg")))
    assert add.is_success and add.json()["views"]["photos"]
    jid = client.post(f"/api/boards/{demo}/heights").json()["id"]
    job = _wait_job(client, demo, jid)
    assert job["status"] == "done" and job["result"]["updated"] > 5, job
    pid = _part_id(client, demo, "ram slot")
    assert "measured" in client.get(f"/api/boards/{demo}/parts/{pid}/page").json()["height_note"]


def test_expert_panel_and_smart_chat(client, demo):
    panel = client.post(f"/api/boards/{demo}/personas", json=dict(question="Is this board ready?")).json()
    assert [a["key"] for a in panel["answers"]] == ["thermal", "manufacturing", "reliability"] and all(
        a["answer"] for a in panel["answers"]
    )
    pid = _part_id(client, demo, "cpu socket")
    r = client.post(
        "/api/chat", json=dict(message="tell me about this part", session="twin_chat", board=demo, part=pid)
    ).json()
    assert r["focus"] == pid


def test_bom_identity_columns_and_grouping(client, demo):
    bom = client.get(f"/api/boards/{demo}/bom-page").json()
    parts = [r for r in bom["rows"] if r["kind"] == "part"]
    ram = next(r for r in parts if r["type"] == "ram slot")
    assert ram["package"] == "DIMM slot" and ram["pins"] and ram["mounting"] and ram["rotation"] in (0, 90)
    cap = next(r for r in parts if r["type"] == "capacitor")
    assert cap["package"] in ("0402", "0603", "0805", "1206") and cap["package_source"] == "estimated from the size"
    # identical parts collapse into one line with a quantity and the list of references
    total = sum(g["qty"] for g in bom["grouped"])
    assert total == sum(r["qty"] for r in parts) and len(bom["grouped"]) < len(parts)
    caps = next(g for g in bom["grouped"] if g["type"] == "capacitor")
    assert caps["qty"] > 1 and "," in caps["refs"]
    # the new fields can be edited and are validated
    url = f"/api/boards/{demo}/bom-page/{cap['id']}"
    assert client.patch(url, json=dict(field="value", value="100nF")).is_success
    assert client.patch(url, json=dict(field="rotation", value=450)).is_success
    again = next(r for r in client.get(f"/api/boards/{demo}/bom-page").json()["rows"] if r["id"] == cap["id"])
    assert again["value"] == "100nF" and again["rotation"] == 90
    assert client.patch(url, json=dict(field="pins", value=-2)).status_code == 400
    grouped_csv = client.get(f"/api/boards/{demo}/bom-page/export/grouped").text
    assert grouped_csv.startswith("no,qty,refs,type,value")


def test_bom_costs_typical_then_yours(client, demo):
    bom = client.get(f"/api/boards/{demo}/bom-page").json()
    parts = [r for r in bom["rows"] if r["kind"] == "part"]
    ram = next(r for r in parts if r["type"] == "ram slot")
    # a typical price per part type until someone enters a real one
    assert ram["unit_cost"] > 0 and ram["cost_source"] == "typical estimate"
    assert ram["ext_cost"] == round(ram["unit_cost"] * ram["qty"], 4)
    assert bom["summary"]["total_cost"] > 0 and bom["summary"]["priced_by_you"] == 0
    url = f"/api/boards/{demo}/bom-page/{ram['id']}"
    assert client.patch(url, json=dict(field="unit_cost", value="$1,250.5")).is_success  # money as people type it
    assert client.patch(url, json=dict(field="qty", value=2)).is_success
    after = client.get(f"/api/boards/{demo}/bom-page").json()
    mine = next(r for r in after["rows"] if r["id"] == ram["id"])
    assert mine["unit_cost"] == 1250.5 and mine["ext_cost"] == 2501.0 and mine["cost_source"] == "you"
    assert after["summary"]["priced_by_you"] == 1 and after["summary"]["total_cost"] > 2501
    assert client.patch(url, json=dict(field="unit_cost", value=-1)).status_code == 400
    # the price goes out in every export and comes back in with an imported part list
    assert "unit_cost,ext_cost,cost_source" in client.get(f"/api/boards/{demo}/bom-page/export/csv").text
    cap = next(r for r in parts if r["type"] == "capacitor")
    csv_text = f"Ref,Unit price\n{cap['ref'].rstrip('?')},0.031\n"
    r = client.post(f"/api/boards/{demo}/bom-page/import", files={"file": ("list.csv", csv_text, "text/csv")}).json()
    assert r["applied"] == 1
    again = next(x for x in client.get(f"/api/boards/{demo}/bom-page").json()["rows"] if x["id"] == cap["id"])
    assert again["unit_cost"] == 0.031 and again["cost_source"] == "you"


def test_boards_home_summary(client, demo):
    pid = _part_id(client, demo, "cpu socket")
    c = client.post(f"/api/boards/{demo}/comments", json=dict(part=pid, text="Check the cooler clearance here")).json()
    h = client.get("/api/home").json()
    card = h["cards"][demo]
    assert card["picture"].endswith("/image/photo.jpg") and card["est_cost"] > 0 and card["coverage"]
    assert h["month"]["boards"] >= 1 and h["month"]["parts"] > 0
    kinds = {a["kind"] for a in h["activity"]}
    assert {"ready", "comment"} <= kinds and all(a["board_name"] for a in h["activity"])
    todo = [x for x in h["attention"] if x["board"] == demo and x["kind"] == "comments"]
    assert todo and todo[0]["n"] == 1 and todo[0]["go"] == f"/twin/{demo}"
    assert sum(1 for x in h["attention"] if x["kind"] == "prices") <= 1  # one price reminder at most
    # a real price shows up in the activity
    client.patch(f"/api/boards/{demo}/bom-page/{pid}", json=dict(field="unit_cost", value=3.1))
    h = client.get("/api/home").json()
    assert any(a["kind"] == "prices" and a["board"] == demo for a in h["activity"])
    client.delete(f"/api/boards/{demo}/comments/{c['id']}")  # leave the shared demo board as it was


def test_functions_board_map_and_report(client, demo):
    b = client.get(f"/api/boards/{demo}/bom-page").json()
    fns = {f["function"]: f for f in b["summary"]["functions"]}
    assert {"Processing", "Memory", "Power"} <= set(fns) and sum(f["parts"] for f in fns.values()) == sum(
        r["qty"] for r in b["rows"] if r["kind"] == "part"
    )
    assert all(r["function"] for r in b["rows"] if r["kind"] == "part")
    m = b["board_map"]
    assert m["size"] and m["picture"] and all(str(r["id"]) in m["parts"] for r in b["rows"] if r["kind"] == "part")
    r = client.get(f"/api/boards/{demo}/report")
    assert r.status_code == 200 and "text/html" in r.headers["content-type"]
    assert "Bill of materials" in r.text and "Save as PDF" in r.text
    assert client.get("/api/boards/nope/report").status_code == 404


def test_bom_diff_lines():
    from l3d.twin.bom_page import bom_diff

    def row(ref, type_, qty, value="", package="", cost=None):
        return dict(kind="part", ref=ref, type=type_, name=type_, mpn="", value=value, package=package, qty=qty,
                    ext_cost=cost)  # fmt: skip

    a = [row("C1", "capacitor", 4, "10uF", "0805", 0.08), row("FAN1", "fan header", 1)]
    b = [row("C1", "capacitor", 6, "10uf", "0805", 0.12), row("USB1", "usb port", 2)]
    d = bom_diff(a, b)
    kinds = {x["type"]: x["change"] for x in d["changes"]}
    assert kinds == {"capacitor": "quantity", "fan header": "removed", "usb port": "added"}
    assert d["count"]["added"] == 1 and d["count"]["removed"] == 1 and d["count"]["quantity"] == 1
    assert (d["parts_a"], d["parts_b"], d["cost_a"], d["cost_b"]) == (5, 8, 0.08, 0.12)


def test_old_product_name_follows_the_new_default(client):
    from l3d.storage import store

    store.set_settings(dict(brand="Optiq", tagline="From photo to digital twin"))
    s = client.get("/api/settings").json()
    assert s["brand"] == "Optwin" and s["tagline"] == "From capture to production-ready digital twin"
    store.set_settings(dict(brand="Board Lab"))  # a name someone chose stays
    assert client.get("/api/settings").json()["brand"] == "Board Lab"


def test_comments_save_reply_resolve_and_export(client, demo):
    pid = _part_id(client, demo, "cpu socket")
    base = f"/api/boards/{demo}/comments"
    assert client.post(base, json=dict(part=pid, text="   ")).status_code == 400  # nothing to save
    c = client.post(base, json=dict(part=pid, text="Check the cooler clearance here")).json()
    assert c["by"] == "Admin" and c["can_edit"] and not c["resolved"]
    reply = client.post(base, json=dict(parent=c["id"], text="Confirmed, 2 mm left")).json()
    assert reply["part"] == pid  # a reply belongs to the same part
    listing = client.get(base).json()
    assert listing["open"] == 1 and listing["threads"][0]["replies"][0]["text"] == "Confirmed, 2 mm left"
    # open comments show on the part, the BOM row, the board list and in the exports' review notes
    assert client.get(f"/api/boards/{demo}/parts/{pid}/page").json()["comments"] == 1
    row = next(r for r in client.get(f"/api/boards/{demo}/bom-page").json()["rows"] if r["id"] == pid)
    assert row["comments"] == 1 and "cooler clearance" in row["review_notes"]
    assert next(b for b in client.get("/api/boards").json() if b["id"] == demo)["comments"] == 1
    assert "cooler clearance" in client.get(f"/api/boards/{demo}/bom-page/export/csv").text
    # edit, resolve (no longer counted), reopen, delete with its replies
    assert (
        client.patch(f"{base}/{c['id']}", json=dict(text="Check the cooler height")).json()["text"]
        == "Check the cooler height"
    )
    assert client.patch(f"{base}/{c['id']}", json=dict(resolved=True)).json()["resolved"]
    assert client.get(base).json()["open"] == 0
    assert client.get(f"/api/boards/{demo}/parts/{pid}/page").json()["comments"] == 0
    assert client.delete(f"{base}/{c['id']}").is_success
    assert client.get(base).json()["threads"] == []
    assert client.patch(f"{base}/99999", json=dict(text="x")).status_code == 404


def test_enhanced_close_up(client, demo):
    pid = _part_id(client, demo, "bios chip")
    plain = client.get(f"/api/boards/{demo}/parts/{pid}/crop.jpg?context=1")
    sharp = client.get(f"/api/boards/{demo}/parts/{pid}/crop.jpg?context=1&enhanced=1")
    assert plain.headers["content-type"] == sharp.headers["content-type"] == "image/jpeg"
    a, b = Image.open(io.BytesIO(plain.content)), Image.open(io.BytesIO(sharp.content))
    assert max(b.size) >= max(a.size)  # enlarged for viewing


def test_compare_marks_common_parts_and_answers_in_chat(client, demo):
    from l3d import service
    from l3d.twin import runs

    an = service.analysis(demo)
    other = runs.diff(an, an, same_input=False)  # two "different boards": parts are matched by type
    assert other["same"] == len(an["components"]) and not other["only_a"] and other["highlight"]["a"]["same"]
    rerun = client.post(f"/api/boards/{demo}/rerun", json={}).json()["id"]
    assert _wait_ready(client, rerun)["status"] == "ready"
    cmp = client.post("/api/runs/compare", json=dict(a=demo, b=rerun)).json()
    assert cmp["diff"]["highlight"]["a"]["same"] and cmp["diff"]["highlight"]["b"]["same"]
    sid = f"compare-{demo}-{rerun}"
    r = client.post("/api/chat", json=dict(message="Summarize the differences", session=sid, compare=[demo, rerun]))
    assert r.status_code == 200 and "In both" in r.json()["text"], r.json()
    assert client.get(f"/api/chat/{sid}").json()[-1]["role"] == "assistant"


def test_living_bom_saves_versions_and_shows_what_changed(client, demo):
    base = f"/api/boards/{demo}/bom-page/versions"
    before = client.get(base).json()  # oldest first; earlier tests may have saved versions on this demo
    assert before[0]["n"] == 1
    pid = _part_id(client, demo, "bios chip")
    fits = client.get(f"/api/boards/{demo}/parts/{pid}/fits").json()["spots"]
    spot = fits[0]
    r = client.post(f"/api/boards/{demo}/whatif/apply", json=dict(part=pid, x_mm=spot["x_mm"], y_mm=spot["y_mm"]))
    assert r.status_code == 200
    vs = client.get(base).json()
    n = vs[-1]["n"]
    assert n == before[-1]["n"] + 1 and "Moved" in vs[-1]["reason"]
    diff = client.get(f"{base}/{n}/diff").json()
    assert any(m["id"] == pid for m in diff["moved"])
    assert client.patch(f"{base}/{n}", json=dict(name="Variant B")).status_code == 200
    assert client.get(base).json()[-1]["name"] == "Variant B"
    assert client.get(f"{base}/999/diff").status_code == 404


def test_placement_rules_are_checked_when_a_part_moves(client, demo):
    url = f"/api/boards/{demo}/placement"
    info = client.get(url).json()
    assert 0 < info["usage"]["used_pct"] < 100 and len(info["usage"]["zones"]) == 9
    rules = dict(min_gap_mm=1, max_height_mm=40, keepouts=[dict(x=20, y=20, w=40, l=30, label="Mounting area")])
    assert client.put(url, json=rules).status_code == 200
    assert client.put(url, json=dict(keepouts=[dict(x="a")])).status_code == 400
    pid = _part_id(client, demo, "bios chip")
    r = client.post(f"/api/boards/{demo}/whatif/check", json=dict(part=pid, x_mm=40, y_mm=35)).json()
    assert r["status"] == "fail" and any(c["name"] == "Keep-out" and c["status"] == "fail" for c in r["checks"])
    assert r["area"]["freed_mm2"] > 0


def test_describe_ops_names_each_edit():
    from l3d.twin import history

    assert history.describe_ops([dict(op="move", id=7)]) == "Moved #7"
    assert history.describe_ops([dict(op="weird")]) == "Edited"
