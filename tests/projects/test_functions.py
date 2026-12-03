"""Offline acceptance of the fixed trade/consumer-area/function-block workflow."""
import copy
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from knxplain.projects.addressing import FunctionUnit, allocate_block, validate_addressing
from knxplain.projects.changes import CreateGroupAddress
from knxplain.projects.draft import DraftStore
from knxplain.projects.function_templates import FunctionTemplate, templates
from knxplain.projects.functions import function_plan_to_dict, plan_function, remove_function
from knxplain.projects.editing import EditError, NotFound, remove_device
from knxplain.projects.linking import plan_link
from knxplain.projects.model import ProjectModel
from knxplain.projects.spaces import remove_space
from knxplain.projects.storage import ProjectStore
from knxplain.web.app import create_app

FUNCTION_ADDRESSING_FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "function-addressing" / "project.json"
ACTOR = "2917dbd20f7b5633ba519ca8077600e1"
BUTTON = "d956304dff2b56398d1da7d0929d43d1"
RECEIVER = f"{ACTOR}/O-2"
SENDER = f"{BUTTON}/O-2"
OTHER_RECEIVER = f"{ACTOR}/O-4"
REQUEST = {"template_id": "switch", "name": "Deckenlicht", "room_id": "R-1",
           "bindings": {"switch": [SENDER, RECEIVER]}}
TEMPLATE_SIZES = {
    "switch": 10, "dimming": 10, "socket": 10, "roller_shutter": 20, "shading": 20,
    "heating": 20, "window_contact": 10, "door_contact": 10, "presence": 10,
    "temperature": 10, "humidity": 10, "ventilation": 20, "scene": 10, "central": 10, "measurement": 10,
}


def proposal(model, **changes):
    return plan_function(model, **{**copy.deepcopy(REQUEST), **changes})


def role_model(model, dpt, *, write=True, transmit=False):
    raw = model.project_data()
    raw["communication_objects"][RECEIVER]["dpts"] = [{"main": dpt[0], "sub": dpt[1]}]
    raw["communication_objects"][RECEIVER]["flags"].update(write=write, transmit=transmit)
    return ProjectModel(raw)


@pytest.fixture
def function_client(model, tmp_path):
    store = ProjectStore.create(tmp_path / "project.json", model.project_data(), "Funktionshaus")
    with TestClient(create_app(store=store, gateway_ip=None, draft_path=tmp_path / "draft.json")) as client:
        yield client


def review(client, request=REQUEST):
    response = client.post("/api/functions/preview", json=request)
    assert response.status_code == 200, response.text
    assert response.json()["ok"], response.text
    return response.json()


def persisted_function_store(model, tmp_path):
    plan = proposal(model)
    effective = model.with_changes(list(plan.changes))
    extension = plan_link(effective, SENDER, OTHER_RECEIVER)
    assert extension.ok
    effective = effective.with_changes(list(extension.changes))
    store = ProjectStore.create(tmp_path / "project.json", effective.project_data(), "Funktionshaus")
    return store, plan.function["id"]


@pytest.mark.parametrize("size", [0, 1, 2, 9, 11, 15, 21, True])
def test_allocator_rejects_anything_except_at_least_one_complete_ten(size):
    with pytest.raises(ValueError):
        allocate_block({}, 1, 0, size)


@pytest.mark.parametrize("size,expected", [(10, (10, 23)), (20, (10, 22))])
def test_allocator_reserves_complete_blocks_with_explicit_capacity(size, expected):
    assert allocate_block({}, 1, 0, size) == expected


@pytest.mark.parametrize("trade,middle", [(True, 0), (1, True), (32, 0), (1, 8), (-1, 0)])
def test_allocator_rejects_invalid_trade_and_middle_coordinates(trade, middle):
    with pytest.raises(ValueError):
        allocate_block({}, trade, middle, 10)


def test_allocator_does_not_use_central_addresses_or_the_incomplete_tail():
    raw = {"group_addresses": {f"1/0/{base}": {} for base in range(10, 240, 10)}}
    assert allocate_block(raw, 1, 0, 10) == (240, 0)
    with pytest.raises(ValueError):
        allocate_block(raw, 1, 0, 20)
    raw["group_addresses"]["1/0/249"] = {}
    with pytest.raises(ValueError):
        allocate_block(raw, 1, 0, 10)


def test_fragmented_capacity_does_not_allow_a_twenty_address_block():
    raw = {"group_addresses": {f"1/0/{base}": {} for base in range(20, 250, 20)}}
    assert allocate_block(raw, 1, 0, 10)[0] == 10
    with pytest.raises(ValueError):
        allocate_block(raw, 1, 0, 20)


def test_templates_enforce_the_minimum_even_for_new_template_definitions():
    with pytest.raises(ValueError):
        FunctionTemplate("invalid", "Invalid", 1, (1,), 2, ())
    assert {key: template.block_size for key, template in templates().items()} == TEMPLATE_SIZES


def test_a_new_block_is_allocated_behind_the_reservations_of_the_cross_floor_fixture():
    model = ProjectModel.load(FUNCTION_ADDRESSING_FIXTURE)
    raw = model.project_data()
    assert allocate_block(raw, 2, 1, 20) == (30, 20)
    assert "2/1/11" not in model.group_addresses


def test_preview_is_pure_and_returns_a_whole_reservation(model):
    before = model.project_data()
    plan = proposal(model)
    assert plan.ok, plan.errors
    assert plan.address == "1/0/10"
    assert plan.function["size"] == 10 and plan.function["base"] == 10
    assert plan.function["room_id"] == "R-1" and plan.function["area_id"] == "F-1"
    assert plan.function["roles"]["switch"]["objects"] == [SENDER, RECEIVER]
    assert len(plan.addresses) == 1
    assert plan.preview_token
    assert model.project_data() == before
    public = function_plan_to_dict(plan)
    assert public["reservation"]["size"] == 10


def test_unused_role_slots_stay_reserved_and_survive_draft_reload(model, tmp_path):
    path = tmp_path / "draft.json"
    draft = DraftStore(model, path)
    record = draft.add(proposal(model))
    effective = DraftStore(model, path).model
    assert "1/0/11" not in effective.group_addresses
    next_plan = proposal(effective, name="Tischlicht", bindings={"switch": [OTHER_RECEIVER]})
    assert next_plan.ok, next_plan.errors
    assert next_plan.address == "1/0/20"
    assert len(effective.project_data()["function_units"]) == 1
    assert draft.remove(record["id"])
    assert proposal(draft.model).address == "1/0/10"


def test_removing_independent_first_function_keeps_shared_area_and_second_reservation(model):
    draft = DraftStore(model)
    first = draft.add(proposal(model))
    second = proposal(draft.model, name="Tischlicht", bindings={"switch": [OTHER_RECEIVER]})
    draft.add(second)
    assert draft.remove(first["id"])
    raw = draft.model.project_data()
    assert raw["addressing"]["areas"]["F-1"]["middle"] == 0
    assert set(raw["function_units"]) == {second.function["id"]}
    assert second.address in draft.model.group_addresses
    assert allocate_block(raw, 1, 0, 10)[0] == 10


def test_existing_role_extension_updates_metadata_and_undo_restores_it(model, tmp_path):
    path = tmp_path / "draft.json"
    draft = DraftStore(model, path)
    original = proposal(model)
    draft.add(original)
    extension = plan_link(draft.model, SENDER, OTHER_RECEIVER)
    assert extension.ok and extension.address == "1/0/10"
    record = draft.add(extension)
    reloaded = DraftStore(model, path)
    unit = reloaded.model.project_data()["function_units"][original.function["id"]]
    assert unit["roles"]["switch"]["objects"] == [SENDER, RECEIVER, OTHER_RECEIVER]
    assert "1/0/10" in reloaded.model.objects[OTHER_RECEIVER].group_addresses
    assert reloaded.remove(record["id"])
    restored = reloaded.model.project_data()["function_units"][original.function["id"]]
    assert restored["roles"]["switch"]["objects"] == [SENDER, RECEIVER]
    assert "1/0/10" not in reloaded.model.objects[OTHER_RECEIVER].group_addresses


def test_role_extension_rejects_conflicting_subtype_before_returning_a_valid_plan(model):
    original = proposal(model)
    effective = model.with_changes(list(original.changes))
    raw = effective.project_data()
    raw["communication_objects"][OTHER_RECEIVER]["dpts"] = [{"main": 1, "sub": 8}]
    plan = plan_link(ProjectModel(raw), SENDER, OTHER_RECEIVER)
    assert not plan.ok and plan.errors and not plan.changes


def test_explicit_status_is_separate_despite_sharing_the_command_datatype(model):
    plan = proposal(model, bindings={"switch": [RECEIVER], "switch_status": [SENDER]})
    assert plan.ok, plan.errors
    assert plan.function["roles"]["switch"]["address"] == "1/0/10"
    assert plan.function["roles"]["switch_status"]["address"] == "1/0/11"


@pytest.mark.parametrize("bindings", [
    {}, {"unknown": [RECEIVER]}, {"switch": ["missing"]},
    {"switch": [RECEIVER, RECEIVER]},
    {"switch": [SENDER, RECEIVER], "switch_status": [SENDER]},
])
def test_invalid_or_ambiguous_bindings_are_not_partially_applied(model, bindings):
    before = model.project_data()
    plan = proposal(model, bindings=bindings)
    assert not plan.ok and plan.errors and not plan.changes
    assert model.project_data() == before


def test_command_requires_receiver_and_status_requires_sender(model):
    sender_only = role_model(model, (1, 1), write=False, transmit=True)
    assert not proposal(sender_only, bindings={"switch": [RECEIVER]}).ok
    assert not proposal(model, bindings={"switch": [RECEIVER], "switch_status": [OTHER_RECEIVER]}).ok


def test_conflicting_datapoint_subtype_is_rejected(model):
    incompatible = role_model(model, (1, 8))
    assert not proposal(incompatible, bindings={"switch": [RECEIVER]}).ok


@pytest.mark.parametrize("template,dpt,size,trade", [
    ("dimming", (1, 1), 10, 1), ("shading", (1, 8), 20, 2),
    ("heating", (9, 1), 20, 3),
])
def test_template_allocates_its_own_trade_and_complete_block(model, template, dpt, size, trade):
    prepared = role_model(model, dpt)
    role = {"dimming": "switch", "shading": "move", "heating": "setpoint"}[template]
    plan = proposal(prepared, template_id=template, bindings={role: [RECEIVER]})
    assert plan.ok, plan.errors
    assert plan.function["size"] == size
    assert plan.address == f"{trade}/0/10"


def test_switch_can_target_any_gewerk_the_project_defines_and_no_other(model):
    # Changed on purpose (Gewerke linked to the function groups, see test_trades_linked.py): before, a kind allowed only one or two trades.
    assert proposal(model, trade=4).address == "4/0/10"
    assert proposal(model, trade=2).address == "2/0/10"
    assert not proposal(model, trade=15).ok


def test_consumer_room_controls_area_even_when_actor_is_installed_on_another_floor(model):
    raw = model.project_data()
    building = raw["locations"]["Haus"]
    building["spaces"]["OG"] = {"type": "Floor", "identifier": "F-2", "devices": [], "spaces": {
        "Schlafzimmer": {"type": "Room", "identifier": "R-3", "devices": [], "spaces": {}}
    }}
    draft = DraftStore(ProjectModel(raw))
    draft.add(proposal(draft.model))
    upstairs = proposal(draft.model, name="Schlafzimmerlicht", room_id="R-3", bindings={"switch": [OTHER_RECEIVER]})
    assert upstairs.ok, upstairs.errors
    assert upstairs.address == "1/1/10" and upstairs.function["area_id"] == "F-2"
    assert draft.model.objects[OTHER_RECEIVER].location == ("EG", "Küche")


def test_central_scope_uses_middle_seven_without_room(model):
    plan = proposal(model, room_id=None, scope="central", bindings={"switch": [RECEIVER, OTHER_RECEIVER]})
    assert plan.ok, plan.errors
    assert plan.address == "1/7/10" and plan.function["area_id"] is None
    assert not proposal(model, scope="central").ok


def test_source_only_temperature_template_uses_its_own_required_sender_role(model):
    source = f"{BUTTON}/O-3"
    plan = proposal(model, template_id="temperature", bindings={"temperature": [source]})
    assert plan.ok, plan.errors
    assert plan.function["trade"] == 3 and plan.function["size"] == 10
    assert plan.function["roles"]["temperature"]["objects"] == [source]
    assert plan.address == "3/0/10"


def test_a_measured_value_is_read_only_and_takes_the_data_type_of_its_sender(model):
    # Spec Stufe 4, "Dummy-Empfänger nur auslesen": any sending object gets its own address, no receiver needed.
    source = f"{BUTTON}/O-3"
    plan = proposal(model, template_id="measurement", name="Temperatur Küche", bindings={"value": [source]})
    assert plan.ok, plan.errors
    assert plan.function["roles"]["value"]["objects"] == [source]
    assert plan.function["roles"]["value"]["dpt"] == "9.001"  # from the temperature sensor, the template has none
    created = [c for c in function_plan_to_dict(plan)["changes"] if c.get("kind") == "create_group_address"]
    assert [c["dpt"] for c in created] == [{"main": 9, "sub": 1}]


def test_a_measured_value_needs_a_sender_with_a_known_data_type(model):
    assert not proposal(model, template_id="measurement", bindings={"value": [RECEIVER]}).ok  # a switch actuator does not send
    raw = model.project_data()
    raw["communication_objects"][f"{BUTTON}/O-3"]["dpts"] = []  # a sensor that declares no data type
    plan = proposal(ProjectModel(raw), template_id="measurement", bindings={"value": [f"{BUTTON}/O-3"]})
    assert not plan.ok and any("Datentyp" in error for error in plan.errors)


def test_central_template_defaults_to_cross_area_without_a_consumer_room(model):
    plan = plan_function(model, template_id="central", name="Alles aus", bindings={"command": [RECEIVER]})
    assert plan.ok, plan.errors
    assert plan.function["scope"] == "central" and plan.function["room_id"] is None
    assert plan.function["trade"] == 0 and plan.function["size"] == 10
    assert plan.address == "0/7/10"


def test_eighth_distinct_area_is_rejected_instead_of_reusing_central_middle(model):
    raw = model.project_data()
    areas = {}
    building = raw["locations"]["Haus"]
    for index in range(1, 9):
        fid, rid = f"Floor-{index}", f"Room-{index}"
        building["spaces"][f"Geschoss {index}"] = {
            "type": "Floor", "identifier": fid, "devices": [], "spaces": {
                "Zimmer": {"type": "Room", "identifier": rid, "devices": [], "spaces": {}}
            },
        }
        if index <= 7:
            areas[fid] = {"space_id": fid, "middle": index - 1}
    raw["addressing"] = {"scheme": "trade-area-function", "version": 1, "areas": areas}
    plan = proposal(ProjectModel(raw), room_id="Room-8")
    assert not plan.ok and plan.errors and not plan.changes


@pytest.mark.parametrize("change", [
    pytest.param({"size": 2}, id="too-small"),
    pytest.param({"size": 15}, id="not-a-ten-block"),
    pytest.param({"base": 240, "size": 20}, id="overflowing"),
])
def test_persisted_function_contract_rejects_small_or_overflowing_blocks(model, change):
    plan = proposal(model)
    assert plan.ok
    with pytest.raises(ValueError):
        FunctionUnit.model_validate({**plan.function, **change})


def test_project_roundtrip_preserves_function_roles_and_reserved_slots(model, tmp_path):
    plan = proposal(model, bindings={"switch": [RECEIVER], "switch_status": [SENDER]})
    effective = model.with_changes(list(plan.changes))
    store = ProjectStore.create(tmp_path / "project.json", effective.project_data(), "Funktionshaus")
    loaded = ProjectStore.open(store.path)
    validate_addressing(loaded.data)
    assert loaded.data["function_units"] == effective.project_data()["function_units"]
    assert loaded.data["addressing"] == effective.project_data()["addressing"]
    assert allocate_block(loaded.data, 1, 0, 10)[0] == 20


def test_foreign_address_cannot_be_created_in_an_unused_reserved_slot(model):
    plan = proposal(model)
    effective = model.with_changes(list(plan.changes))
    with pytest.raises(ValueError):
        effective.with_changes([CreateGroupAddress("1/0/15", "Fremde Funktion", {"main": 1, "sub": 1})])
    assert "1/0/15" not in effective.group_addresses


@pytest.mark.parametrize("damage", ["missing", "corrupt"])
def test_missing_or_corrupt_profile_preserves_function_and_other_devices(model, tmp_path, damage):
    plan = proposal(model)
    effective = model.with_changes(list(plan.changes))
    store = ProjectStore.create(tmp_path / "project.json", effective.project_data(), "Funktionshaus")
    profile = tmp_path / "device-profiles" / (store.data["devices"][ACTOR]["profile_name"] + ".json")
    if damage == "missing":
        profile.unlink()
    else:
        profile.write_text("broken profile")
    loaded = ProjectStore.open(store.path)
    assert loaded.data["devices"][ACTOR]["profile_problem"]
    assert not loaded.data["devices"][BUTTON].get("profile_problem")
    assert loaded.data["function_units"] == effective.project_data()["function_units"]
    assert "1/0/10" in loaded.data["communication_objects"][RECEIVER]["group_address_links"]
    assert allocate_block(loaded.data, 1, 0, 10)[0] == 20


def role_extension_plan(draft):
    return plan_link(draft.model, SENDER, OTHER_RECEIVER)


def new_function_plan(draft):
    return proposal(draft.model, name="Tischlicht", bindings={"switch": [OTHER_RECEIVER]})


def assert_function_metadata_unchanged(draft, first):
    unit = draft.model.project_data()["function_units"][first.function["id"]]
    assert unit["roles"]["switch"]["objects"] == [SENDER, RECEIVER]
    assert "1/0/10" not in draft.model.objects[OTHER_RECEIVER].group_addresses


def assert_reservation_unchanged(draft, first):
    assert set(draft.model.project_data()["function_units"]) == {first.function["id"]}
    assert "1/0/20" not in draft.model.group_addresses


@pytest.mark.parametrize("next_plan_for, assert_memory_unchanged", [
    pytest.param(role_extension_plan, assert_function_metadata_unchanged, id="failed-role-extension"),
    pytest.param(new_function_plan, assert_reservation_unchanged, id="failed-new-function"),
])
def test_draft_write_failure_keeps_memory_disk_and_reservation_unchanged(model, tmp_path, monkeypatch, next_plan_for, assert_memory_unchanged):
    path = tmp_path / "draft.json"
    draft = DraftStore(model, path)
    first = proposal(model)
    draft.add(first)
    before = path.read_bytes()
    next_plan = next_plan_for(draft)
    assert next_plan.ok

    def fail_replace(*args):
        raise OSError("disk unavailable")

    monkeypatch.setattr("knxplain.projects.draft.os.replace", fail_replace)
    with pytest.raises(OSError):
        draft.add(next_plan)
    assert path.read_bytes() == before and len(draft.plans()) == 1
    assert_memory_unchanged(draft, first)


def test_catalog_describes_fixed_schema_and_template_capacity(function_client):
    data = function_client.get("/api/functions/catalog").json()
    assert data["scheme"]["id"] == "trade-area-function"
    assert {t["id"]: t["block_size"] for t in data["templates"]} == TEMPLATE_SIZES
    assert any(space["id"] == "R-1" and space["area_id"] == "F-1" for space in data["spaces"])


def test_changed_proposal_cannot_be_committed_with_previous_review(function_client):
    plan = review(function_client)
    response = function_client.post("/api/draft/functions", json={
        **REQUEST, "name": "Andere Funktion", "preview_token": plan["preview_token"],
    })
    assert response.status_code == 409
    assert function_client.get("/api/draft").json() == []


def test_two_previews_cannot_both_claim_the_same_block(function_client):
    first = review(function_client)
    second_request = {**REQUEST, "name": "Andere Funktion", "bindings": {"switch": [OTHER_RECEIVER]}}
    second = review(function_client, second_request)
    committed = function_client.post("/api/draft/functions", json={**REQUEST, "preview_token": first["preview_token"]})
    assert committed.status_code == 201, committed.text
    stale = function_client.post("/api/draft/functions", json={**second_request, "preview_token": second["preview_token"]})
    assert stale.status_code == 409
    assert len(function_client.get("/api/functions").json()) == 1
    refreshed = review(function_client, second_request)
    assert refreshed["function"]["base"] == 20


def test_concurrent_commit_of_one_preview_creates_exactly_one_function(function_client):
    plan = review(function_client)
    body = {**REQUEST, "preview_token": plan["preview_token"]}
    with ThreadPoolExecutor(max_workers=2) as workers:
        responses = list(workers.map(lambda _: function_client.post("/api/draft/functions", json=body), range(2)))
    assert sorted(response.status_code for response in responses) == [201, 409]
    assert len(function_client.get("/api/draft").json()) == 1


def test_legacy_pair_api_cannot_allocate_unreserved_single_addresses(function_client):
    request = {"sender": SENDER, "receiver": RECEIVER, "name": "Einzeladresse", "group": "2/0"}
    plan = function_client.post("/api/links/preview", json=request).json()
    assert not plan["ok"] and not plan["changes"]
    assert function_client.post("/api/draft/links", json=request).status_code == 422


def test_function_commit_requires_review_token(function_client):
    assert function_client.post("/api/draft/functions", json=REQUEST).status_code == 422
    assert function_client.get("/api/draft").json() == []


def test_function_preview_remains_available_on_readonly_project_but_commit_does_not(model, tmp_path):
    with TestClient(create_app(model, gateway_ip=None, draft_path=tmp_path / "readonly-draft.json")) as client:
        plan = review(client)
        response = client.post("/api/draft/functions", json={**REQUEST, "preview_token": plan["preview_token"]})
        assert response.status_code == 409
        assert client.get("/api/draft").json() == []


def test_function_commit_rejects_foreign_origin_without_creating_reservation(function_client):
    plan = review(function_client)
    response = function_client.post("/api/draft/functions", json={**REQUEST, "preview_token": plan["preview_token"]},
                                    headers={"Origin": "https://foreign.example"})
    assert response.status_code == 403
    assert function_client.get("/api/functions").json() == []


def test_removing_saved_function_removes_all_role_participants_and_frees_its_block(model, tmp_path):
    store, function_id = persisted_function_store(model, tmp_path)
    before = store.path.read_bytes()
    original = copy.deepcopy(store.data)
    new, messages = remove_function(store.data, function_id)
    assert store.data == original and store.path.read_bytes() == before
    assert function_id not in new["function_units"] and messages
    assert "1/0/10" not in new["group_addresses"]
    assert all("1/0/10" not in obj["group_address_links"] for obj in new["communication_objects"].values())
    assert set(new["group_addresses"]) == set(model.group_addresses)
    assert allocate_block(new, 1, 0, 10)[0] == 10
    store.save("remove_function", messages, data=new)
    reloaded = ProjectStore.open(store.path)
    assert reloaded.data["function_units"] == {}
    assert reloaded.data["group_addresses"] == new["group_addresses"]
    assert all("1/0/10" not in obj["group_address_links"] for obj in reloaded.data["communication_objects"].values())


def test_removing_one_template_preserves_other_functions_and_addresses():
    model = ProjectModel.load(FUNCTION_ADDRESSING_FIXTURE)
    original = model.project_data()
    dimming = next(unit for unit in original["function_units"].values() if unit["template_id"] == "dimming")
    owned = {binding["address"] for binding in dimming["roles"].values()}
    new, _ = remove_function(original, dimming["id"])
    assert set(new["function_units"]) == set(original["function_units"]) - {dimming["id"]}
    assert set(new["group_addresses"]) == set(original["group_addresses"]) - owned
    for fid, unit in new["function_units"].items():
        assert unit == original["function_units"][fid]
    assert allocate_block(new, 1, 1, 10)[0] == 10
    validate_addressing(new)


@pytest.mark.parametrize("operation, identifier", [
    pytest.param(remove_device, ACTOR, id="device"),
    pytest.param(remove_space, "R-2", id="room"),
    pytest.param(remove_space, "F-1", id="area"),
])
def test_function_dependency_blocks_device_room_and_area_removal_without_mutation(model, operation, identifier):
    plan = proposal(model, room_id="R-2")
    raw = model.with_changes(list(plan.changes)).project_data()
    before = copy.deepcopy(raw)
    with pytest.raises(EditError, match="Funktion"):
        operation(raw, identifier)
    assert raw == before


def test_removing_the_function_releases_its_device_and_room(model):
    plan = proposal(model, room_id="R-2")
    raw = model.with_changes(list(plan.changes)).project_data()
    released, _ = remove_function(raw, plan.function["id"])
    without_actor, _ = remove_device(released, ACTOR)
    assert ACTOR not in without_actor["devices"]
    without_room, _ = remove_space(released, "R-2")
    assert "Bad" not in without_room["locations"]["Haus"]["spaces"]["EG"]["spaces"]


def test_removing_empty_unused_area_releases_its_mapping(model):
    raw = model.project_data()
    raw["locations"]["Haus"]["spaces"]["OG"] = {
        "type": "Floor", "identifier": "F-unused", "devices": [], "spaces": {},
    }
    raw["addressing"]["areas"]["F-unused"] = {"space_id": "F-unused", "middle": 0}
    result, _ = remove_space(raw, "F-unused")
    assert "F-unused" not in result["addressing"]["areas"]
    assert "OG" not in result["locations"]["Haus"]["spaces"]
    assert "F-unused" in raw["addressing"]["areas"]
    validate_addressing(result)


def test_removing_unknown_function_preserves_project(model):
    before = model.project_data()
    with pytest.raises(NotFound):
        remove_function(before, "f" * 32)
    assert before == model.project_data()


@pytest.fixture
def function_api(model, tmp_path):
    """The app with one saved function (block 1/0/10) and no pending functions."""
    store, function_id = persisted_function_store(model, tmp_path)
    with TestClient(create_app(store=store, gateway_ip=None, draft_path=tmp_path / "draft.json")) as client:
        yield SimpleNamespace(client=client, store=store, function_id=function_id)


def add_pending_function(client):
    fresh = review(client)
    added = client.post("/api/draft/functions", json={**REQUEST, "preview_token": fresh["preview_token"]})
    assert added.status_code == 201
    return added.json()


def test_api_removes_a_saved_function(function_api):
    client = function_api.client
    functions = client.get("/api/functions").json()
    assert len(functions) == 1 and functions[0]["id"] == function_api.function_id and not functions[0]["planned"]
    response = client.delete(f"/api/functions/{function_api.function_id}")
    assert response.status_code == 200, response.text
    assert response.json()["messages"] and client.get("/api/functions").json() == []


def test_api_answers_404_when_a_saved_function_is_removed_twice(function_api):
    client = function_api.client
    assert client.delete(f"/api/functions/{function_api.function_id}").status_code == 200
    assert client.delete(f"/api/functions/{function_api.function_id}").status_code == 404


def test_the_address_block_of_a_removed_function_is_offered_again(function_api):
    client = function_api.client
    assert client.delete(f"/api/functions/{function_api.function_id}").status_code == 200
    assert review(client)["function"]["base"] == 10


def test_api_lists_a_function_in_the_draft_as_planned(function_api):
    client = function_api.client
    assert client.delete(f"/api/functions/{function_api.function_id}").status_code == 200
    add_pending_function(client)
    pending = client.get("/api/functions").json()
    assert len(pending) == 1 and pending[0]["planned"]


def test_api_does_not_remove_a_pending_function_through_the_function_route(function_api):
    client = function_api.client
    assert client.delete(f"/api/functions/{function_api.function_id}").status_code == 200
    add_pending_function(client)
    pending = client.get("/api/functions").json()
    assert client.delete(f"/api/functions/{pending[0]['id']}").status_code == 404


def test_api_removes_a_pending_function_through_the_draft_and_leaves_no_trace_in_the_project(function_api):
    client = function_api.client
    assert client.delete(f"/api/functions/{function_api.function_id}").status_code == 200
    added = add_pending_function(client)
    assert client.delete(f"/api/draft/{added['id']}").status_code == 204
    reloaded = ProjectStore.open(function_api.store.path)
    assert reloaded.data["function_units"] == {}
    assert "1/0/10" not in reloaded.data["group_addresses"]


@pytest.mark.parametrize("path", [
    pytest.param(f"/api/devices/{ACTOR}", id="device"),
    pytest.param("/api/spaces/R-2", id="room"),
    pytest.param("/api/spaces/F-1", id="area"),
])
def test_api_dependency_rejections_leave_project_and_backups_unchanged(model, tmp_path, path):
    plan = proposal(model, room_id="R-2")
    effective = model.with_changes(list(plan.changes))
    store = ProjectStore.create(tmp_path / "project.json", effective.project_data(), "Funktionshaus")
    before = store.path.read_bytes()
    with TestClient(create_app(store=store, gateway_ip=None)) as client:
        response = client.delete(path)
        assert response.status_code == 422 and "Funktion" in response.json()["detail"]
        assert store.path.read_bytes() == before
        assert not list((tmp_path / "backups").glob("*.json"))


def test_removing_saved_function_reports_and_drops_its_pending_role_extensions(model, tmp_path):
    store, function_id = persisted_function_store(model, tmp_path)
    with TestClient(create_app(store=store, gateway_ip=None, draft_path=tmp_path / "draft.json")) as client:
        added = client.post("/api/draft/links", json={"sender": SENDER, "receiver": f"{ACTOR}/O-1"})
        assert added.status_code == 201, added.text
        response = client.delete(f"/api/functions/{function_id}")
        assert response.status_code == 200, response.text
        assert response.json()["dropped_plans"] == [added.json()["id"]]
        assert client.get("/api/draft").json() == []
        assert client.get("/api/functions").json() == []
    reloaded = ProjectStore.open(store.path)
    assert "1/0/10" not in reloaded.data["group_addresses"]
    assert reloaded.data["communication_objects"][f"{ACTOR}/O-1"]["group_address_links"] == ["1/1/1"]


def test_function_delete_rejects_foreign_origin_and_readonly_project(model, tmp_path):
    store, function_id = persisted_function_store(model, tmp_path)
    before = store.path.read_bytes()
    with TestClient(create_app(store=store, gateway_ip=None)) as client:
        response = client.delete(f"/api/functions/{function_id}", headers={"Origin": "https://foreign.example"})
        assert response.status_code == 403 and store.path.read_bytes() == before
    with TestClient(create_app(ProjectModel(store.data), gateway_ip=None)) as client:
        assert client.delete(f"/api/functions/{function_id}").status_code == 409


def test_failed_saved_function_removal_keeps_store_memory_file_and_roles(model, tmp_path, monkeypatch):
    store, function_id = persisted_function_store(model, tmp_path)
    original = copy.deepcopy(store.data)
    before = store.path.read_bytes()
    new, messages = remove_function(store.data, function_id)

    def fail_replace(*args):
        raise OSError("disk unavailable")

    monkeypatch.setattr("knxplain.projects.storage.os.replace", fail_replace)
    with pytest.raises(OSError):
        store.save("remove_function", messages, data=new)
    assert store.path.read_bytes() == before and store.data == original
    assert function_id in store.data["function_units"]
    assert set(store.data["function_units"][function_id]["roles"]["switch"]["objects"]) == {SENDER, RECEIVER, OTHER_RECEIVER}
