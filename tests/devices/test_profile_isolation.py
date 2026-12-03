"""A missing, damaged or incomplete device profile affects only its own device. The rest of the project works."""
import json
import shutil

import pytest
from fastapi.testclient import TestClient
from fixture_data import fixture_path, current_project_document

from knxplain.devices.facts import PROBLEM_KEY
from knxplain.devices.profile_store import DeviceProfileStore
from knxplain.projects.storage import ProjectStore
from knxplain.web.app import create_app

HOUSE = fixture_path("projects/haus")
ORIGIN = {"Origin": "http://testserver"}


@pytest.fixture
def project(tmp_path):
    """The house fixture with three damaged profiles: one broken, one missing, one without facts."""
    shutil.copytree(HOUSE / "device-profiles", tmp_path / "device-profiles")
    (tmp_path / "project.json").write_text(json.dumps(current_project_document()))
    shutil.copytree(HOUSE / "products", tmp_path / "product-data")
    document = json.loads((tmp_path / "project.json").read_text())
    names = {key: device["profile_name"] for key, device in document["devices"].items() if device["links"]}
    broken, missing, incomplete = list(names)[:3]
    (tmp_path / "device-profiles" / (names[broken] + ".json")).write_text("{broken")
    (tmp_path / "device-profiles" / (names[missing] + ".json")).unlink()
    stored = json.loads((tmp_path / "device-profiles" / (names[incomplete] + ".json")).read_text())
    profiles = DeviceProfileStore(tmp_path / "device-profiles")
    (tmp_path / "device-profiles" / (names[incomplete] + ".json")).write_bytes(
        profiles.render({"device_id": incomplete, "profile_name": names[incomplete]}, None, facts={"application": stored["device"]["application"]}))
    return tmp_path, {"corrupt": broken, "missing": missing, "incomplete": incomplete}, document


def test_only_the_damaged_devices_carry_a_hint_and_the_project_opens(project) -> None:
    folder, damaged, document = project
    store = ProjectStore.open(folder / "project.json")
    assert len(store.data["devices"]) == len(document["devices"])
    for status, device_id in damaged.items():
        assert store.data["devices"][device_id][PROBLEM_KEY]["status"] == status
    assert sum(1 for device in store.data["devices"].values() if PROBLEM_KEY in device) == 3
    # The links of a damaged device stay visible as placeholder objects.
    broken = store.data["devices"][damaged["corrupt"]]
    assert broken["communication_object_ids"] and all("nicht im Geräteprofil" in store.data["communication_objects"][o]["text"] for o in broken["communication_object_ids"])


@pytest.fixture
def session(project):
    """An open app over the damaged project: (client, folder, damaged ids, id of a healthy device)."""
    folder, damaged, _ = project
    store = ProjectStore.open(folder / "project.json")
    healthy = next(key for key, device in store.data["devices"].items() if PROBLEM_KEY not in device and device["communication_object_ids"])
    with TestClient(create_app(store=store, products=[folder / "product-data"])) as client:
        yield client, folder, damaged, healthy


def test_the_device_list_marks_exactly_the_damaged_devices(session) -> None:
    client, _, damaged, _ = session
    rows = client.get("/api/devices").json()
    assert {row["id"] for row in rows if row["profile_problem"]} == set(damaged.values())


def test_the_detail_of_a_device_with_a_broken_profile_reports_it_as_corrupt(session) -> None:
    client, _, damaged, _ = session
    assert client.get(f"/api/devices/{damaged['corrupt']}").json()["profile_problem"]["status"] == "corrupt"


def test_a_healthy_device_can_be_renamed_while_other_profiles_are_damaged(session) -> None:
    client, folder, _, healthy = session
    assert client.patch(f"/api/devices/{healthy}", json={"name": "Neu benannt"}).status_code == 200
    detail = client.get(f"/api/devices/{healthy}").json()
    assert detail["name"] == "Neu benannt" and detail["profile_problem"] is None and detail["objects"]
    assert ProjectStore.open(folder / "project.json").data["devices"][healthy]["name"] == "Neu benannt"


def test_an_object_flag_of_a_healthy_device_can_be_changed_while_other_profiles_are_damaged(session) -> None:
    client, folder, _, healthy = session
    detail = client.get(f"/api/devices/{healthy}").json()
    flags = detail["objects"][0]["flags"]
    patch = client.patch(f"/api/devices/{healthy}/object-flags", headers=ORIGIN,
                         json={"object_id": detail["objects"][0]["id"], "flags": {**flags, "read": not flags["read"]}, "expected": flags})
    assert patch.status_code == 200, patch.text
    reopened = ProjectStore.open(folder / "project.json")
    assert reopened.data["communication_objects"][detail["objects"][0]["id"]]["flags"]["read"] is (not flags["read"])


def test_the_configuration_of_a_device_with_a_missing_profile_is_refused(session) -> None:
    client, _, damaged, _ = session
    assert client.get(f"/api/devices/{damaged['missing']}/configuration").status_code == 422


def test_a_save_neither_replaces_a_broken_profile_nor_recreates_a_missing_one(session) -> None:
    client, folder, damaged, healthy = session
    reopened_before = ProjectStore.open(folder / "project.json")
    broken_file = folder / "device-profiles" / (reopened_before.data["devices"][damaged["corrupt"]]["profile_name"] + ".json")
    missing_file = folder / "device-profiles" / (reopened_before.data["devices"][damaged["missing"]]["profile_name"] + ".json")
    assert client.patch(f"/api/devices/{healthy}", json={"name": "Neu benannt"}).status_code == 200
    assert broken_file.read_text() == "{broken"  # a damaged profile is never replaced by a save
    assert not missing_file.exists()


def test_a_damaged_device_can_be_removed(project) -> None:
    folder, damaged, _ = project
    store = ProjectStore.open(folder / "project.json")
    with TestClient(create_app(store=store, products=[folder / "product-data"])) as client:
        assert client.delete(f"/api/devices/{damaged['incomplete']}").status_code == 200
    assert damaged["incomplete"] not in ProjectStore.open(folder / "project.json").data["devices"]
