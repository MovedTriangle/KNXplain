"""The start mode of the guided setup (plan Einrichtung, Task 5, decisions E9 and E10): adopt, relink or fresh, never the bus."""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from knxplain.projects.storage import ProjectStore
from knxplain.web.app import create_app
from projects.test_linking_batch import consumers, preview

ORIGIN = {"Origin": "http://testserver"}


@pytest.fixture
def project_file(model, tmp_path) -> Path:
    path = tmp_path / "project.json"
    ProjectStore.create(path, model.project_data(), "Test")
    return path


@pytest.fixture
def client(project_file):
    with TestClient(create_app(store=ProjectStore.open(project_file), draft_path=project_file.with_name("draft.json"), bus=False)) as app:
        yield app


def start(client, mode, *, confirmed=True, digest=None):
    state = client.get("/api/project/setup").json()
    return client.post("/api/project/setup/start-mode", headers=ORIGIN,
                       json={"mode": mode, "digest": digest or state["digest"], "confirmed": confirmed})


def test_the_state_names_what_a_new_start_would_drop(client, project_file):
    state = client.get("/api/project/setup").json()
    data = ProjectStore.open(project_file).data
    assert state["counts"]["group_addresses"] == len(data["group_addresses"]) > 0
    assert state["counts"]["links"] == sum(len(o["group_address_links"]) for o in data["communication_objects"].values()) > 0
    assert state["counts"]["devices"] == len(data["devices"])
    assert len(state["digest"]) == 64


def test_adopt_keeps_every_address(client, project_file):
    before = ProjectStore.open(project_file).data["group_addresses"]
    answer = start(client, "adopt", confirmed=False)
    assert answer.status_code == 200, answer.text
    assert answer.json()["state"] == {"state": "running", "step": "building", "start_mode": "adopt"}
    assert ProjectStore.open(project_file).data["group_addresses"] == before


def test_relink_drops_links_and_keeps_devices_with_a_backup(client, project_file):
    devices = ProjectStore.open(project_file).data["devices"]
    answer = start(client, "relink")
    assert answer.status_code == 200, answer.text
    data = ProjectStore.open(project_file).data
    assert data["group_addresses"] == {} and data["devices"] == devices
    assert all(o["group_address_links"] == [] for o in data["communication_objects"].values())
    assert any((project_file.parent / "backups").iterdir())
    assert "verworfen" in answer.json()["messages"][0]


def test_fresh_names_devices_without_product_data(client, project_file):
    answer = start(client, "fresh")
    assert answer.status_code == 200, answer.text
    assert ProjectStore.open(project_file).data["group_addresses"] == {}
    assert len(answer.json()["without_product_data"]) == len(ProjectStore.open(project_file).data["devices"])  # this fixture has none


def test_the_answers_fit_the_contract(client):
    from web.test_api_contracts import ENDPOINTS, validate_shape
    assert validate_shape(ENDPOINTS["project.setup.get"]["response"], client.get("/api/project/setup").json()) == []
    answer = start(client, "relink").json()
    assert validate_shape(ENDPOINTS["project.setup.start-mode"]["response"], answer) == []


def test_without_confirmation_nothing_is_dropped(client, project_file):
    before = ProjectStore.open(project_file).data["group_addresses"]
    assert start(client, "relink", confirmed=False).status_code == 422
    assert ProjectStore.open(project_file).data["group_addresses"] == before


def test_old_digest_is_409(client):
    assert start(client, "relink", digest="0" * 64).status_code == 409


def test_nothing_is_dropped_with_open_plans(client, project_file):
    result = preview(client, consumers())
    assert client.post("/api/draft/connections", json={"entries": consumers(), "preview_token": result["preview_token"]}).status_code == 201
    before = ProjectStore.open(project_file).data["group_addresses"]
    answer = start(client, "relink")
    assert answer.status_code == 409 and "offenen" in answer.json()["detail"]
    assert ProjectStore.open(project_file).data["group_addresses"] == before
