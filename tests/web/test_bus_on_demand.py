"""The bus connects on the first action that needs it (plan bus on demand): opening a project and reading a status never connect,
two actions at once connect once, a failed connect is tried again by the next action."""
import asyncio

import pytest
from fastapi.testclient import TestClient

import knxplain.web.app as app_module
from knxplain.i18n import language
from knxplain.projects.storage import ProjectStore
from knxplain.web.app import create_app

ORIGIN = {"Origin": "http://testserver"}
GATEWAY = "10.10.1.61"


class FakeBus:
    connected = True
    connection_epoch = "fake-epoch"
    gateway_endpoint = {"host": GATEWAY, "port": 3671}

    def set_group_address_dpts(self, _mapping) -> None:
        pass


@pytest.fixture
def starts(monkeypatch) -> dict:
    """Counts the bus starts. `fail` makes the next starts set no bus, like an unreachable gateway."""
    record = {"count": 0, "fail": 0}

    async def start_bus(stack, host, ctx, hub, state, controls) -> None:
        record["count"] += 1
        record["language"] = language()
        await asyncio.sleep(0.01)
        if record["fail"]:
            record["fail"] -= 1
            return
        state["bus"] = FakeBus()

    monkeypatch.setattr(app_module, "_start_bus", start_bus)
    return record


def project(model, tmp_path, host: str | None = GATEWAY) -> ProjectStore:
    store = ProjectStore.create(tmp_path / "project.json", model.project_data(), "Test")
    if host:
        store.meta.setdefault("settings", {})["communication"] = {"type": "ip", "host": host}
        store.save("settings", ["communication"])
    return ProjectStore.open(store.path)


@pytest.fixture
def client(model, tmp_path, starts):
    app = create_app(store=project(model, tmp_path), draft_path=tmp_path / "draft.json")
    with TestClient(app) as test_client:
        yield test_client


def ensure(client):
    return client.portal.call(client.app.state.ensure_bus)


def test_opening_a_project_does_not_connect(client, starts):
    assert client.get("/api/status").json()["connected"] is False
    assert starts["count"] == 0


def test_the_first_bus_action_connects_once(client, starts):
    async def twice():
        return await asyncio.gather(client.app.state.ensure_bus(), client.app.state.ensure_bus())

    first, second = client.portal.call(twice)
    assert first is second and isinstance(first, FakeBus)
    assert starts["count"] == 1
    assert ensure(client) is first and starts["count"] == 1


def test_a_failed_connect_is_tried_again(client, starts):
    starts["fail"] = 1
    with pytest.raises(Exception) as failed:
        ensure(client)
    assert getattr(failed.value, "status_code", None) == 409
    assert failed.value.detail == f"Das Gateway {GATEWAY} ist nicht erreichbar."
    assert isinstance(ensure(client), FakeBus)
    assert starts["count"] == 2


def test_a_bus_action_connects(client, starts):
    assert client.post("/api/controls/unbekannt/read", headers=ORIGIN).status_code == 404  # connected first, then the unknown control
    assert starts["count"] == 1


def test_a_simulated_preview_does_not_connect(client, starts, model):
    device = model.device_summaries()[0]["id"]
    client.post(f"/api/devices/{device}/programming/preview", headers=ORIGIN, json={"fingerprint": "x", "parameters": {}, "mode": "simulation"})
    client.post("/api/programming/batch/preview", headers=ORIGIN, json={"devices": [], "mode": "simulation"})
    assert starts["count"] == 0


def test_an_unreachable_gateway_answers_409(client, starts):
    starts["fail"] = 1
    answer = client.post("/api/refresh", headers=ORIGIN, json={"device_ids": None})
    assert answer.status_code == 409 and answer.json()["detail"] == f"Das Gateway {GATEWAY} ist nicht erreichbar."


def test_programming_request_language_does_not_change_bus_monitor_language(client, starts, model):
    starts["fail"] = 1
    device = model.device_summaries()[0]["id"]
    answer = client.post(f"/api/devices/{device}/programming/preview?language=en", headers=ORIGIN,
                         json={"fingerprint": "x", "parameters": {}, "mode": "real"})
    assert (answer.status_code, answer.json()["detail"]) == (409, f"The gateway {GATEWAY} cannot be reached.")
    assert starts["language"] == "de"


def test_status_reads_never_connect(client, starts):
    for path in ["/api/status", "/api/controls", "/api/scan", "/api/discovery", "/api/refresh", "/api/programming", "/api/address-commissioning"]:
        assert client.get(path, headers=ORIGIN).status_code == 200, path
    assert starts["count"] == 0


def test_real_programming_is_offered_with_a_gateway(client, starts):
    assert client.get("/api/programming").json()["real_available"] is True
    assert client.get("/api/address-commissioning").json()["real_available"] is True
    assert client.get("/api/status").json() == {"gateway": GATEWAY, "available": True, "connected": False}
    assert client.get("/api/discovery").json()["bus_available"] is True
    assert starts["count"] == 0


def test_a_new_gateway_disconnects_without_connecting(client, starts):
    ensure(client)
    assert client.get("/api/status").json()["connected"] is True
    details = {"name": "Test", "address": {"street": "", "postal_code": "", "city": ""}, "communication": {"type": "ip", "host": "10.10.1.62"}}
    assert client.put("/api/project/details", headers=ORIGIN, json=details).status_code == 200
    assert client.get("/api/status").json() == {"gateway": "10.10.1.62", "available": True, "connected": False}
    assert starts["count"] == 1


def test_without_gateway_nothing_connects(model, tmp_path, starts):
    app = create_app(store=project(model, tmp_path, host=None), draft_path=tmp_path / "draft.json")
    with TestClient(app) as test_client:
        assert ensure(test_client) is None
    assert starts["count"] == 0


def test_bus_false_never_connects(model, tmp_path, starts):
    app = create_app(store=project(model, tmp_path), draft_path=tmp_path / "draft.json", bus=False)
    with TestClient(app) as test_client:
        assert ensure(test_client) is None
    assert starts["count"] == 0
