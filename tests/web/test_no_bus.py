import copy
from pathlib import Path

from conftest import RAW
from fastapi.testclient import TestClient

import knxplain.web.app as app_module
from knxplain.projects.storage import ProjectStore
from knxplain.web.app import create_app

DETAILS = {"name": "Haus", "address": {"street": "", "postal_code": "", "city": ""},
           "communication": {"type": "ip", "host": "10.10.1.62"}}


def _client(tmp_path: Path, monkeypatch) -> tuple[TestClient, list]:
    started: list = []
    monkeypatch.setattr(app_module, "BusMonitor", lambda *args, **kwargs: started.append(args) or (_ for _ in ()).throw(AssertionError("bus")))
    store = ProjectStore.create(tmp_path / "haus" / "project.json", copy.deepcopy(RAW), name="Haus")
    store.meta.setdefault("settings", {})["communication"] = {"type": "ip", "host": "10.10.1.61"}
    store.save("settings", ["communication"])
    app = create_app(store=ProjectStore.open(store.path), draft_path=tmp_path / "draft.json", products=[], bus=False)
    return TestClient(app), started


def test_project_gateway_is_ignored_without_bus(tmp_path: Path, monkeypatch) -> None:
    client, started = _client(tmp_path, monkeypatch)
    with client:
        assert client.get("/api/status").json() == {"gateway": None, "available": False, "connected": False}
    assert started == []


def test_a_new_gateway_is_not_connected_without_bus(tmp_path: Path, monkeypatch) -> None:
    client, started = _client(tmp_path, monkeypatch)
    with client:
        assert client.put("/api/project/details", json=DETAILS).status_code == 200
        assert client.get("/api/status").json() == {"gateway": None, "available": False, "connected": False}
    assert started == []
