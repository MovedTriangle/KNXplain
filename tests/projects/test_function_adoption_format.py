"""An adopted function owns the addresses it found in the devices: no block, no reservation, no address change."""
import copy

import pytest
from conftest import RAW

from knxplain.projects.addressing import FunctionUnit, free_ten_blocks, validate_addressing
from knxplain.projects.functions import plan_function, plan_function_edit, remove_function
from knxplain.projects.model import ProjectModel

ACTOR = "2917dbd20f7b5633ba519ca8077600e1"
BUTTON = "d956304dff2b56398d1da7d0929d43d1"
UNIT_ID = "a" * 32


def found_raw() -> dict:
    """Channel 2 of the actuator switched by button B on 1/0/10, its status (channel 4 sends) on 1/0/11. Nothing owns them yet."""
    raw = copy.deepcopy(RAW)
    objects = raw["communication_objects"]
    objects[f"{ACTOR}/O-4"]["flags"].update(write=False, transmit=True)
    for address, members in (("1/0/10", [f"{ACTOR}/O-2", f"{BUTTON}/O-2"]), ("1/0/11", [f"{ACTOR}/O-4"])):
        raw["group_addresses"][address] = {"name": "Gefunden", "dpt": {"main": 1, "sub": 1}, "communication_object_ids": members}
        for oid in members:
            objects[oid]["group_address_links"].append(address)
    return raw


def adopted_unit(**changes) -> dict:
    unit = {"id": UNIT_ID, "name": "Licht schalten Küche", "template_id": "switch", "template_version": 1, "trade": 1,
            "room_id": "R-1", "area_id": None, "scope": "area", "origin": "adopted", "base": None, "size": None,
            "roles": {"switch": {"address": "1/0/10", "objects": [f"{ACTOR}/O-2", f"{BUTTON}/O-2"], "dpt": "1.001", "custom_address": True},
                      "switch_status": {"address": "1/0/11", "objects": [f"{ACTOR}/O-4"], "dpt": "1.001", "custom_address": True}}}
    return {**unit, **changes}


def with_adopted(raw: dict, **changes) -> dict:
    raw = copy.deepcopy(raw)
    raw.setdefault("function_units", {})[UNIT_ID] = adopted_unit(**changes)
    return raw


def test_adopted_unit_without_block_is_valid() -> None:
    raw = with_adopted(found_raw())
    validate_addressing(raw)
    assert ProjectModel(raw).project_data()["function_units"][UNIT_ID]["origin"] == "adopted"


def test_a_unit_without_origin_is_planned() -> None:
    unit = {k: v for k, v in adopted_unit(base=10, size=10, area_id="F-1").items() if k != "origin"}
    assert FunctionUnit.model_validate(unit).origin == "planned"


@pytest.mark.parametrize("changes, match", [
    pytest.param({"base": 10}, "hat keinen Adressblock", id="block-base-set"),
    pytest.param({"roles": {"switch": {**adopted_unit()["roles"]["switch"], "custom_address": False}}}, "behält ihre eigenen Adressen",
                 id="role-address-not-custom"),
])
def test_adopted_unit_with_block_is_refused(changes: dict, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        FunctionUnit.model_validate(adopted_unit(**changes))


def test_adopted_unit_does_not_reserve() -> None:
    raw = found_raw()
    assert free_ten_blocks(raw, 1, 0) == free_ten_blocks(with_adopted(raw), 1, 0)


def test_planned_unit_avoids_adopted_addresses() -> None:
    model = ProjectModel(with_adopted(found_raw()))
    plan = plan_function(model, template_id="switch", name="Deckenlicht", room_id="R-1", bindings={"switch": [f"{ACTOR}/O-1"]})
    assert plan.ok, plan.errors
    assert plan.function["base"] == 20
    assert not {a["address"] for a in plan.addresses} & {"1/0/10", "1/0/11"}
    prospective = model.with_changes(list(plan.changes)).project_data()
    assert prospective["function_units"][UNIT_ID] == adopted_unit()


def test_edit_of_adopted_unit_keeps_addresses() -> None:
    model = ProjectModel(with_adopted(found_raw()))
    before = copy.deepcopy(model.project_data()["group_addresses"])
    plan = plan_function_edit(model, UNIT_ID, name="Deckenlicht Küche")
    assert plan.ok, plan.errors
    after = model.with_changes(list(plan.changes)).project_data()
    assert after["group_addresses"] == before
    assert after["function_units"][UNIT_ID] == adopted_unit(name="Deckenlicht Küche")
    moved = plan_function_edit(model, UNIT_ID, name="Deckenlicht Küche", addresses={"switch": "1/0/12"})
    assert not moved.ok and moved.errors == ("Übernommene Funktionen behalten ihre Adressen.",)


def test_removing_an_adopted_unit_keeps_addresses_and_links() -> None:
    raw = with_adopted(found_raw())
    result, messages = remove_function(raw, UNIT_ID)
    assert UNIT_ID not in result["function_units"]
    assert result["group_addresses"] == raw["group_addresses"]
    assert result["communication_objects"] == raw["communication_objects"]
    assert messages == ["Funktion „Licht schalten Küche“ aufgelöst; ihre 2 Gruppenadressen und Verknüpfungen bleiben."]
