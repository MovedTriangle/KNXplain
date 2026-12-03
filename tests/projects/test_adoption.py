"""Proposals from the links found in the devices (house fixture) and their adoption."""
import copy

import pytest
from fixture_data import current_project

from knxplain.projects.adoption import StaleAdoption, adopt, project_digest, propose_adoptions
from knxplain.projects.model import ProjectModel

LIVING_ROOM = "P-0A0B-0_BP-22"
KITCHEN = "P-0A0B-0_BP-20"


@pytest.fixture(scope="module")
def house() -> dict:
    return current_project()


def by_address(proposals, address: str):
    return next(p for p in proposals if any(b.address == address for b in p.roles.values()))


def move_device(raw: dict, device: str, room: str) -> None:
    def visit(spaces: dict) -> None:
        for space in spaces.values():
            if device in space["devices"]:
                space["devices"].remove(device)
            if space.get("identifier") == room:
                space["devices"].append(device)
            visit(space["spaces"])
    visit(raw["locations"])


def test_switch_with_status_becomes_one_proposal(house) -> None:
    proposals, _ = propose_adoptions(ProjectModel(house))
    channel_a = [p for p in proposals if {"1/1/0", "1/5/0"} & {b.address for b in p.roles.values()}]
    assert len(channel_a) == 1
    proposal = channel_a[0]
    assert proposal.template_id == "switch" and proposal.trade == 1
    assert {role: b.address for role, b in proposal.roles.items()} == {"switch": "1/1/0", "switch_status": "1/5/0"}
    assert all(b.custom_address for b in proposal.roles.values())


def test_room_comes_from_the_sender(house) -> None:
    proposals, _ = propose_adoptions(ProjectModel(house))
    proposal = by_address(proposals, "1/1/0")
    assert proposal.room_id == LIVING_ROOM
    assert proposal.name.startswith("Licht schalten Wohnzimmer")


def test_senders_in_two_rooms_leave_room_empty(house) -> None:
    raw = copy.deepcopy(house)
    model = ProjectModel(raw)
    senders = [p.device for p in model.group_addresses["1/1/0"].participants if p.sends and not model.is_actuator(p.device)]
    assert len(set(senders)) == 2
    move_device(raw, senders[0], KITCHEN)
    proposal = by_address(propose_adoptions(ProjectModel(raw))[0], "1/1/0")
    assert proposal.room_id is None
    assert proposal.name == f"Licht schalten {model.device_name(proposal.device)} Channel A"


def test_owned_address_is_never_proposed(house) -> None:
    proposal = by_address(propose_adoptions(ProjectModel(house))[0], "1/1/0")
    adopted, _ = adopt(house, [{"key": proposal.key, "name": "Deckenlicht", "room_id": LIVING_ROOM}], project_digest(house))
    proposals, links = propose_adoptions(ProjectModel(adopted))
    addresses = {b.address for p in proposals for b in p.roles.values()} | {link.address for link in links}
    assert not addresses & {"1/1/0", "1/5/0"}
    assert proposal.key not in {p.key for p in proposals}


def test_a_channel_with_a_function_gets_no_second_proposal(house) -> None:
    proposals = propose_adoptions(ProjectModel(house))[0]
    shutter = by_address(proposals, "2/1/2")
    adopted, _ = adopt(house, [{"key": shutter.key}], project_digest(house))
    proposals, links = propose_adoptions(ProjectModel(adopted))
    assert not any(b.address == "2/2/2" for p in proposals for b in p.roles.values())
    assert "2/2/2" in {link.address for link in links}


def test_unmatched_address_is_an_existing_link(house) -> None:
    model = ProjectModel(house)
    proposals, links = propose_adoptions(model)
    found = {link.address: link for link in links}
    assert "1/5/4" in found and not any(b.address == "1/5/4" for p in proposals for b in p.roles.values())
    temperature = found["6/2/0"]
    assert temperature.space_id == LIVING_ROOM
    assert temperature.participants == tuple(dict.fromkeys(p.device for p in model.group_addresses["6/2/0"].participants))
    assert "3/1/3" not in found  # no device holds it


def test_the_actuator_object_itself_must_fit_the_role(house) -> None:
    """A placeholder address takes the type of the button (3.007 dimming) while the shutter channel is 1.008: no light function."""
    raw = copy.deepcopy(house)
    before = ProjectModel(raw)
    for address, dpt in (("2/1/2", {"main": 3, "sub": 7}), ("2/2/2", {"main": 1, "sub": 1})):  # as in the Bärenhöhle: dim and switch
        raw["group_addresses"][address]["dpt"] = dpt
        for p in before.group_addresses[address].participants:
            if not before.is_actuator(p.device):
                raw["communication_objects"][p.object_id]["dpts"] = [dpt]
    proposals = propose_adoptions(ProjectModel(raw))[0]
    assert not any(b.address == "2/1/2" for p in proposals for b in p.roles.values())
    model = ProjectModel(raw)
    for proposal in proposals:
        for binding in proposal.roles.values():
            assert any(model.objects[oid].device == proposal.device for oid in binding.objects), proposal.name


def test_a_shutter_actuator_without_object_types_never_becomes_a_light(house) -> None:
    """Bärenhöhle: the shutter objects declare no type, the button on 2/1/2 dims and switches. No light function on a shutter actuator."""
    raw = copy.deepcopy(house)
    before = ProjectModel(raw)
    for address, dpt in (("2/1/2", {"main": 3, "sub": 7}), ("2/2/2", {"main": 1, "sub": 1})):
        raw["group_addresses"][address]["dpt"] = dpt
        for p in before.group_addresses[address].participants:
            raw["communication_objects"][p.object_id]["dpts"] = [] if before.is_actuator(p.device) else [dpt]
    proposals = propose_adoptions(ProjectModel(raw))[0]
    assert not any(b.address in {"2/1/2", "2/2/2"} for p in proposals for b in p.roles.values())


def test_same_model_gives_same_keys(house) -> None:
    first = [(p.key, p.name) for p in propose_adoptions(ProjectModel(house))[0]]
    second = [(p.key, p.name) for p in propose_adoptions(ProjectModel(copy.deepcopy(house)))[0]]
    assert first == second and len({key for key, _ in first}) == len(first)


def test_proposals_without_a_room_come_after_all_proposals_with_a_room(house) -> None:
    proposals = propose_adoptions(ProjectModel(house))[0]
    with_room = [p for p in proposals if p.room_id]
    assert proposals[:len(with_room)] == with_room


def test_proposals_are_grouped_by_room_in_the_order_of_the_room_path(house) -> None:
    proposals = propose_adoptions(ProjectModel(house))[0]
    assert list(dict.fromkeys(p.room_id for p in proposals)) == [
        "P-0A0B-0_BP-19", "P-0A0B-0_BP-28", "P-0A0B-0_BP-18", "P-0A0B-0_BP-20", "P-0A0B-0_BP-22",
        "P-0A0B-0_BP-29", "P-0A0B-0_BP-23", "P-0A0B-0_BP-24", None]


def test_proposals_of_one_room_are_sorted_by_name(house) -> None:
    proposals = propose_adoptions(ProjectModel(house))[0]
    assert [p.name for p in proposals if p.room_id == KITCHEN] == [
        "Licht schalten Küche", "Licht schalten Küche 2", "Licht schalten Küche 3", "Rollladen Küche"]
    assert [p.name for p in proposals if p.room_id == LIVING_ROOM] == [
        "Licht schalten Wohnzimmer", "Licht schalten Wohnzimmer 2", "Rollladen Wohnzimmer", "Rollladen Wohnzimmer 2"]


def test_adopt_writes_adopted_units_and_changes_no_address(house) -> None:
    proposals = propose_adoptions(ProjectModel(house))[0]
    result, messages = adopt(house, [{"key": p.key, "name": p.name, "room_id": p.room_id} for p in proposals], project_digest(house))
    assert result["group_addresses"] == house["group_addresses"]
    assert result["communication_objects"] == house["communication_objects"]
    assert result["group_ranges"] == house["group_ranges"] and result["addressing"] == house["addressing"]
    units = result["function_units"].values()
    assert len(units) == len(proposals) and all(u["origin"] == "adopted" and u["base"] is None for u in units)
    assert messages[0].startswith(f"{len(proposals)} Funktionen übernommen")
    ProjectModel(result)


def test_adopt_with_old_digest_is_refused(house) -> None:
    proposal = propose_adoptions(ProjectModel(house))[0][0]
    with pytest.raises(StaleAdoption, match="Das Projekt hat sich geändert. Bitte die Vorschläge neu laden."):
        adopt(house, [{"key": proposal.key}], "0" * 64)
