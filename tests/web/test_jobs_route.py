"""The job list route (plan Auftragsliste, Task 2): a saved link is a job for its devices, nothing touches the bus."""
import pytest
from fastapi.testclient import TestClient

import knxplain.web.app as app_module
from knxplain.projects.storage import ProjectStore
from knxplain.web.app import create_app
from projects.test_linking_batch import consumers, preview


@pytest.fixture
def bus_calls(monkeypatch) -> list:
    calls: list = []

    async def start_bus(*args) -> None:
        calls.append(args)

    monkeypatch.setattr(app_module, "_start_bus", start_bus)
    return calls


@pytest.fixture
def client(model, tmp_path, bus_calls):
    store = ProjectStore.create(tmp_path / "project.json", model.project_data(), "Test")
    with TestClient(create_app(store=store, draft_path=tmp_path / "draft.json", bus=False)) as app:
        yield app


@pytest.fixture
def client_with_gateway(model, tmp_path, bus_calls):
    store = ProjectStore.create(tmp_path / "project.json", model.project_data(), "Test")
    store.meta.setdefault("settings", {})["communication"] = {"type": "ip", "host": "10.10.1.61"}
    with TestClient(create_app(store=store, draft_path=tmp_path / "draft.json")) as app:
        yield app


def test_without_changes_there_is_no_job(client):
    response = client.get("/api/jobs")
    assert response.status_code == 200
    assert response.json() == []


def test_jobs_lists_a_link_only_device(client):
    result = preview(client, consumers())
    assert client.post("/api/draft/connections", json={"entries": consumers(), "preview_token": result["preview_token"]}).status_code == 201
    jobs = client.get("/api/jobs").json()
    assert jobs
    for job in jobs:
        assert job["status"] == "created"
        assert job["changes"] and all(change["kind"] == "link" for change in job["changes"])
        assert all(change["plan_id"] for change in job["changes"])
        assert all(change["note"].startswith("Funktion „") for change in job["changes"])  # the consumers are functions
        assert job["updated_at"]
        assert job["address"]  # the individual address of the device
        assert job["reading"]["state"] in {"fresh", "stale", "missing", "invalid"}
        assert job["reading"]["transfer_allowed"] is (job["reading"]["state"] == "fresh")


def test_jobs_never_touches_the_bus(client_with_gateway, bus_calls):
    client_with_gateway.get("/api/jobs")
    assert bus_calls == []
