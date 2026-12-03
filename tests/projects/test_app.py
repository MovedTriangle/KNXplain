import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from knxplain.web.app import create_app, enrich
from knxplain.transport.monitor import BusEvent
from knxplain.projects.model import ProjectModel
from knxplain.projects.storage import ProjectStore

NEW_FUNCTION = {"template_id": "switch", "name": "Küche-Tischlicht", "room_id": "R-1",
                "bindings": {"switch": ["d956304dff2b56398d1da7d0929d43d1/O-2", "2917dbd20f7b5633ba519ca8077600e1/O-2"]}}


def add_function(client, payload=None):
    payload = payload or NEW_FUNCTION
    plan = client.post("/api/functions/preview", json=payload)
    assert plan.status_code == 200, plan.text
    return client.post("/api/draft/functions", json={**payload, "preview_token": plan.json()["preview_token"]})


@pytest.fixture
def client(model: ProjectModel, tmp_path: Path) -> TestClient:
    store = ProjectStore.create(tmp_path / "project.json", model.project_data(), "Testhaus")
    with TestClient(create_app(store=store, gateway_ip=None, draft_path=tmp_path / "draft.json")) as test_client:
        yield test_client


def test_status_without_gateway(client: TestClient) -> None:
    assert client.get("/api/status").json() == {"gateway": None, "available": False, "connected": False}


def test_project_and_lists(client: TestClient) -> None:
    assert client.get("/api/project").json()["info"]["name"] == "Testhaus"
    assert len(client.get("/api/devices").json()) == 2
    assert {g["address"] for g in client.get("/api/group-addresses").json()} == {"1/1/1", "1/1/7", "9/9/9"}


def test_unknown_device_is_404(client: TestClient) -> None:
    assert client.get("/api/devices/8f295d1f5a00525082df5569a1486015").status_code == 404


def test_index_is_served(client: TestClient) -> None:
    page = client.get("/").text
    assert 'data-app="knxplain"' in page and "app.js" in page
    assert client.get("/style.css").status_code == 200


def test_the_ui_kit_is_served_and_loaded_between_the_api_layer_and_the_shell(client: TestClient) -> None:
    response = client.get("/kit.js")
    assert response.status_code == 200 and "Kit" in response.text
    page = client.get("/").text
    assert page.index("/api.js") < page.index("/kit.js") < page.index("/app.js")


def test_objects_and_groups(client: TestClient) -> None:
    objects = client.get("/api/objects").json()
    assert len(objects) == 7 and {"id", "label", "device_name", "location", "sends", "receives", "dpts", "links", "device_kind"} <= set(objects[0])
    by_id = {o["id"]: o for o in objects}
    assert by_id["2917dbd20f7b5633ba519ca8077600e1/O-1"]["device_kind"] == "actuator" and by_id["d956304dff2b56398d1da7d0929d43d1/O-1"]["device_kind"] == "sensor"
    assert by_id["d956304dff2b56398d1da7d0929d43d1/O-1"]["links"] == [{"address": "1/1/1", "name": "Küche-Licht"}]
    assert {"key": "1/1", "label": "Licht › EG (1/1)"} in client.get("/api/groups").json()


def test_preview_does_not_change_anything(client: TestClient) -> None:
    plan = client.post("/api/functions/preview", json=NEW_FUNCTION).json()
    assert plan["ok"] and plan["address"] == "1/0/10"
    assert client.get("/api/draft").json() == []


def test_preview_reports_errors_as_data(client: TestClient) -> None:
    plan = client.post("/api/functions/preview", json={**NEW_FUNCTION, "name": ""}).json()
    assert plan["ok"] is False and plan["errors"]


def test_add_link_updates_draft_and_objects(client: TestClient) -> None:
    created = add_function(client)
    assert created.status_code == 201 and created.json()["address"] == "1/0/10"
    assert len(client.get("/api/draft").json()) == 1
    linked = next(o for o in client.get("/api/objects").json() if o["id"] == "2917dbd20f7b5633ba519ca8077600e1/O-2")
    assert linked["group_addresses"] == ["1/0/10"]
    assert "1/0/10" not in {g["address"] for g in client.get("/api/group-addresses").json()}



def test_remove_plan_and_clear(client: TestClient) -> None:
    plan_id = add_function(client).json()["id"]
    assert client.delete(f"/api/draft/{plan_id}").status_code == 204
    assert client.delete(f"/api/draft/{plan_id}").status_code == 404
    add_function(client)
    assert client.delete("/api/draft").status_code == 204
    assert client.get("/api/draft").json() == []


def test_remove_plan_with_dependants_is_409(client: TestClient) -> None:
    first = add_function(client).json()["id"]
    dependant = client.post("/api/draft/links", json={"sender": "d956304dff2b56398d1da7d0929d43d1/O-2", "receiver": "2917dbd20f7b5633ba519ca8077600e1/O-4"})
    assert dependant.status_code == 201 and dependant.json()["address"] == "1/0/10"
    assert client.delete(f"/api/draft/{first}").status_code == 409


def test_dry_run_needs_planned_changes(client: TestClient) -> None:
    response = client.post("/api/draft/dry-run")
    assert response.status_code == 422 and "keine Änderungen" in response.json()["detail"]


@pytest.mark.parametrize("path, payload", [
    pytest.param("/api/draft/dry-run", None, id="dry-run"),
    pytest.param("/api/discovery", {"line": "1.1"}, id="discovery-start"),
    pytest.param("/api/scan", None, id="scan-start"),
])
def test_bus_actions_need_a_connected_bus(client: TestClient, path: str, payload: dict | None) -> None:
    add_function(client)  # The dry run is only refused for the bus once there is a planned change.
    response = client.post(path, json=payload)
    assert response.status_code == 409 and "nicht verbunden" in response.json()["detail"]


def test_discovery_snapshot_is_empty_before_the_first_search(client: TestClient) -> None:
    data = client.get("/api/discovery").json()
    assert data["state"] == "idle" and data["devices"] == [] and data["bus_connected"] is False and data["line"] is None


def test_scan_snapshot_serves_saved_rows_with_findings(model: ProjectModel, tmp_path: Path) -> None:
    scan_file = tmp_path / "scan.json"
    row = {"device_id": "2917dbd20f7b5633ba519ca8077600e1", "address": "1.1.1", "name": "Aktor", "mask": "0x0705", "status": "differs",
           "missing_in_device": [[1, "1/1/1"]], "extra_in_device": []}
    scan_file.write_text(json.dumps({"format": "knxplain-scan", "version": 2, "finished": "2026-11-06T12:00:00+00:00", "rows": [row]}))
    with TestClient(create_app(model, scan_path=scan_file)) as test_client:
        data = test_client.get("/api/scan").json()
    assert data["state"] == "idle" and data["bus_connected"] is False and data["finished"].startswith("2026-11-06")
    assert data["rows"][0]["findings"][0]["address_name"] == "Küche-Licht"


def test_websocket_rejects_foreign_origin(client: TestClient) -> None:
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/bus", headers={"origin": "http://evil.example"}):
            pass


def test_websocket_accepts_same_origin(client: TestClient) -> None:
    with client.websocket_connect("/ws/bus", headers={"origin": "http://testserver"}):
        pass


def _event(service: str = "GroupValueWrite") -> BusEvent:
    return BusEvent(datetime.now(timezone.utc), "1.1.2", "1/1/1", service, "0x01", "Switch.ON", None)


def test_enrich_lists_reacting_devices(model: ProjectModel) -> None:
    message = enrich(model, _event())
    assert message["destination_name"] == "Küche-Licht"
    assert message["source_name"] == "Taster"
    assert [r["device"] for r in message["reactions"]] == ["2917dbd20f7b5633ba519ca8077600e1"]


def test_enrich_ignores_reads(model: ProjectModel) -> None:
    assert enrich(model, _event("GroupValueRead"))["reactions"] == []
