"""Routes of the guided setup state (plan Einrichtung, Task 1): GET and PUT /api/project/setup, no bus."""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from knxplain.projects.storage import ProjectStore
from knxplain.web.app import create_app


@pytest.fixture
def project_file(model, tmp_path) -> Path:
    path = tmp_path / "project.json"
    ProjectStore.create(path, model.project_data(), "Test")
    return path


def client_for(path: Path) -> TestClient:
    return TestClient(create_app(store=ProjectStore.open(path), draft_path=path.with_name("draft.json"), bus=False))


def test_a_new_project_is_new(project_file):
    with client_for(project_file) as client:
        state = client.get("/api/project/setup").json()
        assert {key: state[key] for key in ("state", "step", "start_mode")} == {"state": "new", "step": None, "start_mode": None}


def test_decline_survives_a_new_app(project_file):
    with client_for(project_file) as client:
        assert client.put("/api/project/setup", json={"state": "declined"}).json()["state"] == "declined"
    with client_for(project_file) as client:
        assert client.get("/api/project/setup").json()["state"] == "declined"


def test_a_running_setup_keeps_its_step_and_the_gateway_setting(project_file):
    with client_for(project_file) as client:
        before = client.get("/api/project/details").json()["communication"]
        assert client.put("/api/project/setup", json={"state": "running", "step": "search"}).json()["step"] == "search"
        assert client.get("/api/project/details").json()["communication"] == before


def test_a_wrong_step_or_change_is_422(project_file):
    with client_for(project_file) as client:
        assert client.put("/api/project/setup", json={"state": "running", "step": "coffee"}).status_code == 422
        assert client.put("/api/project/setup", json={"state": "done"}).status_code == 422  # nothing is done without a run
        assert client.put("/api/project/setup", json={"state": "new"}).status_code == 422
