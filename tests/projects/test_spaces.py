import copy
import json
from pathlib import Path

import pytest
from conftest import RAW
from fastapi.testclient import TestClient

from knxplain.web.app import create_app
from knxplain.projects.editing import EditError, NotFound
from knxplain.projects.spaces import CHILD_TYPES, add_space, remove_space, rename_space, space_labels
from knxplain.projects.storage import ProjectStore


def names(spaces: dict) -> list[str]:
    return list(spaces)


def test_a_floor_is_added_below_the_building_with_a_new_identifier() -> None:
    new, messages, identifier = add_space(RAW, "B-1", "OG", "Floor")
    assert names(new["locations"]["Haus"]["spaces"]) == ["EG", "OG"]
    assert new["locations"]["Haus"]["spaces"]["OG"] == {"identifier": identifier, "type": "Floor", "devices": [], "spaces": {}}
    assert messages == ["Etage „OG“ angelegt"] and identifier == "S-1"
    assert "OG" not in RAW["locations"]["Haus"]["spaces"]


def test_identifiers_stay_unique() -> None:
    first, _, one = add_space(RAW, "B-1", "OG", "Floor")
    _, _, two = add_space(first, "B-1", "DG", "Floor")
    assert (one, two) == ("S-1", "S-2")


def test_a_distribution_board_nests_inside_a_room() -> None:
    new, _, identifier = add_space(RAW, "R-2", "Schaltschrank", "DistributionBoard")
    assert new["locations"]["Haus"]["spaces"]["EG"]["spaces"]["Bad"]["spaces"]["Schaltschrank"]["identifier"] == identifier


@pytest.mark.parametrize("parent, kind", [("R-1", "Floor"), ("B-1", "Room"), ("F-1", "Floor"), ("R-1", "Garden"), (None, "Room")])
def test_a_space_only_goes_where_it_fits(parent: str | None, kind: str) -> None:
    with pytest.raises(EditError):
        add_space(RAW, parent, "X", kind)


def test_the_top_level_takes_a_building_for_an_empty_project() -> None:
    empty = {**copy.deepcopy(RAW), "locations": {}}
    new, _, _ = add_space(empty, None, "Haus", "Building")
    assert names(new["locations"]) == ["Haus"]


@pytest.mark.parametrize("name", ["", "  ", "x" * 121, "Küche"])
def test_names_must_be_valid_and_unique_among_siblings(name: str) -> None:
    with pytest.raises(EditError):
        add_space(RAW, "F-1", name, "Room")


def test_the_same_name_is_fine_in_another_place() -> None:
    new, _, _ = add_space(RAW, "R-2", "Küche", "DistributionBoard")
    assert "Küche" in new["locations"]["Haus"]["spaces"]["EG"]["spaces"]["Bad"]["spaces"]


def test_a_missing_parent_is_not_found() -> None:
    with pytest.raises(NotFound):
        add_space(RAW, "nope", "X", "Room")


def test_a_rename_keeps_order_devices_and_identifier() -> None:
    new, messages = rename_space(RAW, "R-1", "Wohnküche")
    rooms = new["locations"]["Haus"]["spaces"]["EG"]["spaces"]
    assert names(rooms) == ["Wohnküche", "Bad"]
    assert rooms["Wohnküche"]["devices"] == ["2917dbd20f7b5633ba519ca8077600e1", "d956304dff2b56398d1da7d0929d43d1"] and rooms["Wohnküche"]["identifier"] == "R-1"
    assert messages == ["Raum „Küche“ in „Wohnküche“ umbenannt"]


@pytest.mark.parametrize("name", ["Bad", "Küche", ""])
def test_a_rename_to_a_taken_or_empty_name_is_refused(name: str) -> None:
    with pytest.raises(EditError):
        rename_space(RAW, "R-1", name)


def test_an_empty_space_is_removed() -> None:
    new, messages = remove_space(RAW, "R-2")
    assert names(new["locations"]["Haus"]["spaces"]["EG"]["spaces"]) == ["Küche"]
    assert messages == ["Raum „Bad“ entfernt"]


@pytest.mark.parametrize("identifier, text", [("R-1", "2 Geräte"), ("F-1", "2 Unterelemente"), ("B-1", "1 Unterelement")])
def test_a_space_with_content_is_not_removed(identifier: str, text: str) -> None:
    with pytest.raises(EditError, match=text):
        remove_space(RAW, identifier)


def test_the_rules_only_name_known_types() -> None:
    assert all(kind in space_labels() for kinds in CHILD_TYPES.values() for kind in kinds) and set(CHILD_TYPES) == set(space_labels())


@pytest.fixture
def project_file(tmp_path: Path) -> Path:
    return ProjectStore.create(tmp_path / "haus" / "project.json", copy.deepcopy(RAW), name="Haus").path


@pytest.fixture
def client(project_file: Path, tmp_path: Path) -> TestClient:
    app = create_app(store=ProjectStore.open(project_file), draft_path=tmp_path / "draft.json", scan_path=tmp_path / "scan.json", products=[])
    with TestClient(app) as test_client:
        yield test_client


def test_the_api_adds_renames_and_removes_a_space_and_saves_each_step(client: TestClient, project_file: Path) -> None:
    created = client.post("/api/spaces", json={"parent_id": "B-1", "name": "OG", "type": "Floor"})
    assert created.status_code == 201
    floor = created.json()["id"]
    room = client.post("/api/spaces", json={"parent_id": floor, "name": "Büro", "type": "Room"}).json()["id"]
    tree = client.get("/api/project").json()["tree"][0]["spaces"]
    assert [s["name"] for s in tree] == ["EG", "OG"] and tree[1]["spaces"][0]["id"] == room
    assert client.patch(f"/api/spaces/{room}", json={"name": "Arbeitszimmer"}).status_code == 200
    assert client.delete(f"/api/spaces/{floor}").status_code == 422
    assert client.delete(f"/api/spaces/{room}").status_code == 200
    assert client.delete(f"/api/spaces/{floor}").status_code == 200
    saved = json.loads(project_file.read_text())
    assert [s["name"] for s in saved["spaces"][0]["children"]] == ["EG"]
    assert [h["action"] for h in saved["metadata"]["history"][-5:]] == ["add_space", "add_space", "rename_space", "remove_space", "remove_space"]


def test_the_api_moves_a_room_to_another_floor(client: TestClient, project_file: Path) -> None:
    floor = client.post("/api/spaces", json={"parent_id": "B-1", "name": "OG", "type": "Floor"}).json()["id"]
    assert client.patch("/api/spaces/R-1", json={"parent_id": floor}).status_code == 200
    tree = client.get("/api/project").json()["tree"][0]["spaces"]
    assert [s["name"] for s in tree[1]["spaces"]] == ["Küche"]
    assert client.patch("/api/spaces/R-1", json={"parent_id": "R-2"}).status_code == 422  # a room never lies in a room
    assert client.patch("/api/spaces/R-1", json={}).status_code == 422
    assert json.loads(project_file.read_text())["metadata"]["history"][-1]["action"] == "move_space"


def test_a_device_can_be_moved_into_a_new_room(client: TestClient) -> None:
    room = client.post("/api/spaces", json={"parent_id": "F-1", "name": "Flur", "type": "Corridor"}).json()["id"]
    assert client.patch("/api/devices/d956304dff2b56398d1da7d0929d43d1", json={"space_id": room}).json()["device"]["location"] == ["EG", "Flur"]


def test_api_errors_are_422_or_404_and_save_nothing(client: TestClient, project_file: Path) -> None:
    before = project_file.read_bytes()
    assert client.post("/api/spaces", json={"parent_id": "R-1", "name": "X", "type": "Floor"}).status_code == 422
    assert client.post("/api/spaces", json={"parent_id": "nope", "name": "X", "type": "Room"}).status_code == 404
    assert client.patch("/api/spaces/nope", json={"name": "X"}).status_code == 404
    assert client.delete("/api/spaces/R-1").status_code == 422
    assert project_file.read_bytes() == before


def test_the_api_publishes_the_rules_for_the_ui(client: TestClient) -> None:
    rules = client.get("/api/space-types").json()
    assert rules["children"]["Room"] == ["DistributionBoard"] and rules["top_level"] == ["Building"] and rules["labels"]["Floor"] == "Etage"


def test_a_read_only_project_refuses_space_changes(model) -> None:
    with TestClient(create_app(model)) as read_only:
        assert read_only.post("/api/spaces", json={"parent_id": "B-1", "name": "X", "type": "Floor"}).status_code == 409


# --- moving a room or a floor (spec Stufe 4) ---

from knxplain.projects.spaces import move_space  # noqa: E402


def with_upper_floor():
    raw, _, upper = add_space(RAW, "B-1", "OG", "Floor")
    return raw, upper


def test_a_room_moves_to_another_floor_with_its_devices_and_name() -> None:
    raw, upper = with_upper_floor()
    new, messages = move_space(raw, "R-1", upper)
    og = new["locations"]["Haus"]["spaces"]["OG"]["spaces"]
    assert "Küche" in og and og["Küche"]["identifier"] == "R-1" and len(og["Küche"]["devices"]) == 2
    assert "Küche" not in new["locations"]["Haus"]["spaces"]["EG"]["spaces"]
    assert messages == ["Raum „Küche“ nach „OG“ verschoben"]
    assert "Küche" in raw["locations"]["Haus"]["spaces"]["EG"]["spaces"]  # the input stays


def test_a_space_never_moves_into_itself_or_below_itself() -> None:
    with pytest.raises(EditError, match="in sich selbst"):
        move_space(RAW, "F-1", "F-1")
    with pytest.raises(EditError, match="in sich selbst"):
        move_space(RAW, "B-1", "R-1")


def test_a_space_only_moves_where_it_fits() -> None:
    with pytest.raises(EditError, match="kann nicht in"):
        move_space(RAW, "F-1", "R-2")  # a floor never lies in a room


def test_an_unknown_target_or_space_is_refused() -> None:
    with pytest.raises(NotFound):
        move_space(RAW, "R-1", "X-9")
    with pytest.raises(NotFound):
        move_space(RAW, "X-9", "F-1")


def test_a_name_taken_at_the_target_is_refused_and_the_same_place_is_nothing_to_do() -> None:
    raw, upper = with_upper_floor()
    raw, _, _ = add_space(raw, upper, "Küche", "Room")
    with pytest.raises(EditError, match="schon einen Eintrag"):
        move_space(raw, "R-1", upper)
    with pytest.raises(EditError, match="nichts zu ändern"):
        move_space(RAW, "R-1", "F-1")
