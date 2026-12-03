import copy
import json
from pathlib import Path

import pytest
from conftest import RAW
from fastapi.testclient import TestClient

from knxplain.web.app import create_app
from knxplain.projects.model import ProjectModel
from knxplain.projects.storage import ProjectStore

FUNCTION = {"template_id": "switch", "name": "Küche-Tischlicht", "room_id": "R-1",
            "bindings": {"switch": ["d956304dff2b56398d1da7d0929d43d1/O-2", "2917dbd20f7b5633ba519ca8077600e1/O-2"]}}


@pytest.fixture
def project_file(tmp_path: Path) -> Path:
    return ProjectStore.create(tmp_path / "haus" / "project.json", copy.deepcopy(RAW), name="Haus").path


@pytest.fixture
def client(project_file: Path, tmp_path: Path) -> TestClient:
    store = ProjectStore.open(project_file)
    app = create_app(store=store, draft_path=tmp_path / "draft.json", scan_path=tmp_path / "scan.json", products=[])
    with TestClient(app) as test_client:
        yield test_client


def on_disk(path: Path) -> dict:
    return json.loads(path.read_text())


def test_the_project_reports_whether_it_can_be_edited(client: TestClient, model: ProjectModel) -> None:
    assert client.get("/api/project").json()["editable"] is True
    with TestClient(create_app(model)) as read_only:
        assert read_only.get("/api/project").json()["editable"] is False
        response = read_only.patch("/api/devices/d956304dff2b56398d1da7d0929d43d1", json={"name": "x"})
        assert response.status_code == 409 and "schreibgeschützt" in response.json()["detail"]


def test_a_device_is_renamed_saved_and_logged(client: TestClient, project_file: Path) -> None:
    response = client.patch("/api/devices/d956304dff2b56398d1da7d0929d43d1", json={"name": "Taster Küche"})
    assert response.status_code == 200
    body = response.json()
    assert body["device"]["name"] == "Taster Küche" and body["messages"] == ["1.1.2: Name von „Taster“ in „Taster Küche“ geändert"]
    assert {d["id"]: d["name"] for d in client.get("/api/devices").json()}["d956304dff2b56398d1da7d0929d43d1"] == "Taster Küche"
    saved = on_disk(project_file)
    assert saved["devices"]["d956304dff2b56398d1da7d0929d43d1"]["name"] == "Taster Küche"
    assert saved["metadata"]["history"][-1]["action"] == "edit_device"
    assert len(list((project_file.parent / "backups").glob("project-*.json"))) == 1


def test_name_and_room_can_change_in_one_request(client: TestClient) -> None:
    body = client.patch("/api/devices/d956304dff2b56398d1da7d0929d43d1", json={"name": "Taster Bad", "space_id": "R-2"}).json()
    assert body["device"]["name"] == "Taster Bad" and body["device"]["location"] == ["EG", "Bad"] and body["device"]["space_id"] == "R-2"


def test_a_null_room_removes_the_assignment_while_a_missing_field_keeps_it(client: TestClient) -> None:
    kept = client.patch("/api/devices/d956304dff2b56398d1da7d0929d43d1", json={"name": "Anders"}).json()["device"]
    assert kept["space_id"] == "R-1"
    cleared = client.patch("/api/devices/d956304dff2b56398d1da7d0929d43d1", json={"space_id": None}).json()["device"]
    assert cleared["space_id"] is None and cleared["location"] == []


@pytest.mark.parametrize("device, payload, status", [
    pytest.param("d956304dff2b56398d1da7d0929d43d1", {}, 422, id="empty-body"),
    pytest.param("d956304dff2b56398d1da7d0929d43d1", {"name": "  "}, 422, id="blank-name"),
    pytest.param("8f295d1f5a00525082df5569a1486015", {"name": "x"}, 404, id="unknown-device"),
    pytest.param("d956304dff2b56398d1da7d0929d43d1", {"space_id": "R-99"}, 404, id="unknown-room"),
])
def test_invalid_edits_are_refused_and_change_nothing(client: TestClient, project_file: Path, device: str, payload: dict, status: int) -> None:
    before = project_file.read_bytes()
    assert client.patch(f"/api/devices/{device}", json=payload).status_code == status
    assert project_file.read_bytes() == before


def test_removing_a_device_drops_it_everywhere(client: TestClient, project_file: Path) -> None:
    response = client.delete("/api/devices/d956304dff2b56398d1da7d0929d43d1")
    assert response.status_code == 200 and "entfernt" in response.json()["messages"][0]
    assert client.get("/api/devices/d956304dff2b56398d1da7d0929d43d1").status_code == 404
    assert "d956304dff2b56398d1da7d0929d43d1" not in on_disk(project_file)["devices"]
    assert on_disk(project_file)["metadata"]["history"][-1]["action"] == "remove_device"
    assert client.delete("/api/devices/d956304dff2b56398d1da7d0929d43d1").status_code == 404


def test_a_group_address_is_renamed_even_though_its_address_contains_slashes(client: TestClient, project_file: Path) -> None:
    response = client.patch("/api/group-addresses/9/9/9", json={"name": "Schaltuhr-Tag-Nacht"})
    assert response.status_code == 200
    assert {g["address"]: g["name"] for g in client.get("/api/group-addresses").json()}["9/9/9"] == "Schaltuhr-Tag-Nacht"
    assert on_disk(project_file)["group_addresses"]["9/9/9"]["name"] == "Schaltuhr-Tag-Nacht"
    assert client.patch("/api/group-addresses/7/7/7", json={"name": "x"}).status_code == 404
    assert client.patch("/api/group-addresses/9/9/9", json={"name": ""}).status_code == 422


def test_the_draft_survives_changes_that_do_not_touch_it_and_drops_plans_that_no_longer_fit(client: TestClient) -> None:
    preview = client.post("/api/functions/preview", json=FUNCTION).json()
    assert preview["ok"]
    plan_id = client.post("/api/draft/functions", json={**FUNCTION, "preview_token": preview["preview_token"]}).json()["id"]
    renamed = client.patch("/api/devices/2917dbd20f7b5633ba519ca8077600e1", json={"name": "Aktor Küche"}).json()
    assert renamed["dropped_plans"] == [] and [p["id"] for p in client.get("/api/draft").json()] == [plan_id]
    removed = client.delete("/api/devices/d956304dff2b56398d1da7d0929d43d1").json()
    assert removed["dropped_plans"] == [plan_id] and client.get("/api/draft").json() == []


def test_changes_are_visible_to_the_live_views_without_a_restart(client: TestClient) -> None:
    client.patch("/api/group-addresses/1/1/1", json={"name": "Neuer-Name"})
    assert next(o for o in client.get("/api/objects").json() if o["id"] == "d956304dff2b56398d1da7d0929d43d1/O-1")["links"][0]["name"] == "Neuer-Name"
    assert client.get("/api/group-addresses").json()[0]["name"] == "Neuer-Name"


def test_taking_over_a_device_checks_its_preconditions(client: TestClient, model: ProjectModel) -> None:
    assert client.post("/api/discovery/adopt", json={"address": "nonsense"}).status_code == 422
    no_bus = client.post("/api/discovery/adopt", json={"observation_id": "5320a44e489c544fa2b5c63adab3a7eb"})
    assert no_bus.status_code == 409 and "nicht verbunden" in no_bus.json()["detail"]
    with TestClient(create_app(model)) as read_only:
        assert read_only.post("/api/discovery/adopt", json={"observation_id": "5320a44e489c544fa2b5c63adab3a7eb"}).status_code == 409
