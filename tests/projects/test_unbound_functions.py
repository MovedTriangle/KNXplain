"""A function without devices: block and required role address now, objects later (D1, list import)."""
from projects.test_custom_addresses import ACTOR, RECEIVER, SENDER

from knxplain.projects.addressing import validate_addressing
from knxplain.projects.functions import plan_function, plan_function_edit
from knxplain.projects.model import ProjectModel
from knxplain.projects.storage import ProjectStore

UNBOUND = {"template_id": "switch", "name": "Deckenlicht", "room_id": "R-1", "unbound": True}


def saved(model, plan):
    assert plan.ok, plan.errors
    return model.with_changes(list(plan.changes))


def test_an_unbound_function_has_its_required_role_address_and_no_objects(model):
    plan = plan_function(model, **UNBOUND)
    effective = saved(model, plan)
    unit = effective.project_data()["function_units"][plan.function["id"]]
    assert unit["roles"] == {"switch": {"address": "1/0/10", "objects": [], "dpt": "1.001", "custom_address": False}}
    assert effective.project_data()["group_addresses"]["1/0/10"]["communication_object_ids"] == []
    assert (plan.sender, plan.receiver) == ("", "")


def test_an_unbound_function_survives_save_and_reload(model, tmp_path):
    effective = saved(model, plan_function(model, **UNBOUND))
    function_id = list(effective.project_data()["function_units"].keys())[0]
    before_save = effective.project_data()["function_units"][function_id]
    store = ProjectStore.create(tmp_path / "project.json", effective.project_data(), "Ohne Geräte")
    loaded = ProjectStore.open(store.path)
    validate_addressing(loaded.data)
    ProjectModel(loaded.data)
    assert function_id in loaded.data["function_units"]
    assert loaded.data["function_units"][function_id]["roles"]["switch"]["address"] == "1/0/10"


def test_binding_objects_later_keeps_the_address(model):
    plan = plan_function(model, **UNBOUND)
    effective = saved(model, plan)
    edited = plan_function_edit(effective, plan.function["id"], name="Deckenlicht", bindings={"switch": [SENDER, RECEIVER]})
    assert edited.ok, edited.errors
    after = effective.with_changes(list(edited.changes)).project_data()
    assert after["function_units"][plan.function["id"]]["roles"]["switch"]["address"] == "1/0/10"
    assert after["communication_objects"][RECEIVER]["group_address_links"] == ["1/0/10"]


def test_an_unbound_function_can_be_renamed_and_stays_unbound(model):
    plan = plan_function(model, **UNBOUND)
    effective = saved(model, plan)
    edited = plan_function_edit(effective, plan.function["id"], name="Neuer Name", room_id="R-2")
    assert edited.ok, edited.errors
    assert edited.function["roles"]["switch"]["objects"] == [] and edited.function["room_id"] == "R-2"


def test_an_unbound_flag_never_skips_the_rules_for_given_objects(model):
    wrong = {"switch": [f"{ACTOR}/O-3"]}  # a dimming object (3.007) for a switch role (1.001)
    with_flag = plan_function(model, **{**UNBOUND, "bindings": wrong})
    without = plan_function(model, **{**UNBOUND, "unbound": False, "bindings": wrong})
    assert not with_flag.ok and with_flag.errors == without.errors


def test_a_bound_function_cannot_become_unbound(model):
    plan = plan_function(model, template_id="switch", name="Deckenlicht", room_id="R-1", bindings={"switch": [SENDER, RECEIVER]})
    effective = saved(model, plan)
    edited = plan_function_edit(effective, plan.function["id"], name="Deckenlicht", bindings={"switch": []})
    assert edited.errors == ("Bitte Kommunikationsobjekte für „Schalten“ auswählen.",)


def test_without_the_flag_a_function_still_needs_objects(model):
    plan = plan_function(model, **{**UNBOUND, "unbound": False})
    assert plan.errors == ("Bitte Kommunikationsobjekte für „Schalten“ auswählen.",)
