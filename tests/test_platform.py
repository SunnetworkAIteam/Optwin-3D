"""Production safety: sign-in, the audit log, backups and restore, crash recovery, health checks."""

import os

import pytest


@pytest.fixture()
def isolated(tmp_path, monkeypatch):
    """A fresh, empty store and backup folder, so accounts made here do not switch sign-in on for other tests."""
    from l3d.storage import store

    monkeypatch.setattr(store, "STORE", str(tmp_path / "store"))
    monkeypatch.setenv("BACKUP_DIR", str(tmp_path / "backups"))
    monkeypatch.setenv("BACKUP_EVERY_HOURS", "0")
    return tmp_path


@pytest.fixture()
def client(isolated):
    from fastapi.testclient import TestClient

    import server

    with TestClient(server.app) as c:
        yield c


def test_no_sign_in_everyone_is_the_local_admin(client):
    assert client.get("/api/me").json() == dict(username="local", role="admin")
    assert client.get("/api/admin/users").status_code == 404  # user accounts are not managed in the app
    assert client.get("/login").status_code == 404  # there is no sign-in page
    assert client.get("/api/boards").is_success


def test_audit_log_records_changes(client):
    client.post("/api/demo")
    from l3d.storage import store

    entry = store.audit_log(5)[0]
    assert entry["method"] == "POST" and entry["path"] == "/api/demo" and entry["status"] == 200
    assert entry["request_id"]


def test_backup_and_restore_round_trip(client, isolated):
    from l3d.storage import store

    store.set_settings(dict(brand="Before"))
    made = client.post("/api/admin/backups").json()
    assert made["manifest"]["app"] == "optiq"
    store.set_settings(dict(brand="After"))
    listed = client.get("/api/admin/backups").json()["backups"]
    assert listed[0]["name"] == made["name"]
    assert client.get(f"/api/admin/backups/{made['name']}").content[:2] == b"PK"
    res = client.post(f"/api/admin/backups/{made['name']}/restore").json()
    assert os.path.isdir(res["previous_store"])
    assert store.get_settings()["brand"] == "Before"
    assert client.get("/api/admin/backups/../../etc/passwd").status_code == 404


def test_interrupted_analysis_is_requeued(isolated):
    from l3d import service
    from l3d.storage import store

    path, _truth = service.copy_demo_photo(str(isolated / "in"))
    bid = store.new_board("crashed", path, note="demo", model="fake")
    store.set_status(bid, "processing", 3, "finding parts")
    assert service.recover_interrupted() == 1
    assert store.get_board(bid)["status"] in ("queued", "processing", "ready")


def test_health_and_readiness(client):
    assert client.get("/healthz").json()["ok"]
    ready = client.get("/readyz").json()
    assert ready["ok"] and ready["checks"]["database"] is True
    r = client.get("/api/boards/nope/metrics")
    assert r.status_code == 404 and r.headers["X-Request-ID"]


def test_json_writes_are_atomic(tmp_path):
    from l3d.jsonio import read_json, write_json

    path = tmp_path / "a.json"
    write_json(str(path), {"v": 1})
    with pytest.raises(TypeError):
        write_json(str(path), {"v": object()})  # fails mid-write
    assert read_json(str(path)) == {"v": 1}  # the old content survives
    assert [p.name for p in tmp_path.iterdir()] == ["a.json"]  # no temp files left behind
