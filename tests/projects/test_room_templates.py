"""Room templates: one definition, applied to many rooms as draft function plans, with per-room deviations.

Templates carry no objects. The preview suggests free objects of each room, the commit links only what it is sent.
"""
import copy
import json
from types import SimpleNamespace

import pytest
from conftest import _legacy_obj
from device_fixtures import identified
from fastapi.testclient import TestClient

from knxplain.projects.editing import EditError, NotFound
from knxplain.projects.format import ProjectFormatError, encode_project
from knxplain.projects.function_groups import GroupConflict
from knxplain.projects.linking import plan_link
from knxplain.projects.model import ProjectModel
from knxplain.projects.room_templates import (
    ApplyConflict, StalePreview, TooManyFunctions, apply_duplicate, apply_template, commit_template,
    create_template, delete_template, duplicate_note, mark_override, preview_apply, preview_duplicate, suggested_note,
    template_catalog, update_template,
)
from knxplain.projects.storage import ProjectStore
from knxplain.web.app import create_app

ROOMS = ["R-1", "R-2", "R-3", "R-4", "R-5"]
ORIGIN = {"origin": "http://testserver"}
ACTOR = {"1.001": 2, "1.008": 1, "9.001": 1}  # receiving actuator channels per room
BUTTONS = {"1.001": 3}  # sending push buttons per room
STANDARD = [{"template_id": "switch", "name": "Deckenlicht"}, {"template_id": "dimming", "name": "Dimmlicht"},
            {"template_id": "shading", "name": "Jalousie"}, {"template_id": "heating", "name": "Heizung"}]


def _channels(address: str, spec: dict, *, write: bool, transmit: bool, text: str) -> dict:
    objects, number = {}, 0
    for dpt, count in spec.items():
        main, sub = map(int, dpt.split("."))
        for _ in range(count):
            number += 1
            objects[f"{address}/O-{number}"] = _legacy_obj(address, number, f"{text} {number}", dpt, {"main": main, "sub": sub},
                                                            write=write, transmit=transmit, gas=[])
    return objects


def _room_devices(index: int, actor: dict, buttons: dict) -> tuple[dict, dict]:
    devices, objects = {}, {}
    for offset, (name, hardware, spec, transmit) in enumerate((("Aktor", "Schaltaktor", actor, False), ("Taster", "Tastsensor", buttons, True))):
        address = f"1.{1 + index // 100}.{(index % 100) * 2 + offset + 1}"
        channels = _channels(address, spec, write=True, transmit=transmit, text=name)
        devices[address] = {"name": f"{name} {index + 1}", "hardware_name": hardware, "manufacturer_name": "Acme",
                            "order_number": hardware[:4], "communication_object_ids": list(channels)}
        objects.update(channels)
    return devices, objects


def house(rooms: int = 5, *, per_floor: int = 3, actor: dict = ACTOR, buttons: dict = BUTTONS, without: dict | None = None) -> dict:
    """Rooms with a switch actuator and a push button each, three rooms per floor. `without`: room index -> actor spec."""
    raw = {"info": {"name": "Vorlagenhaus", "group_address_style": "ThreeLevel"}, "devices": {}, "communication_objects": {},
           "group_addresses": {}, "group_ranges": {}, "topology": {},
           "locations": {"Haus": {"type": "Building", "identifier": "B-1", "devices": [], "spaces": {}}}}
    floors = raw["locations"]["Haus"]["spaces"]
    for index in range(rooms):
        devices, objects = _room_devices(index, (without or {}).get(index, actor), buttons)
        raw["devices"].update(devices)
        raw["communication_objects"].update(objects)
        floor = floors.setdefault(f"Etage {index // per_floor + 1}", {"type": "Floor", "identifier": f"F-{index // per_floor + 1}",
                                                                      "devices": [], "spaces": {}})
        floor["spaces"][f"Raum {index + 1}"] = {"type": "Room", "identifier": f"R-{index + 1}", "devices": list(devices), "spaces": {}}
    return identified(raw)


def live(raw: dict) -> set[str]:
    return set(raw.get("function_units", {}))


def standard(raw: dict | None = None, functions=STANDARD) -> tuple[dict, dict]:
    raw = raw or house()
    new_raw, messages, template = create_template(raw, name="Standardraum", functions=copy.deepcopy(functions), live=live(raw))
    assert messages and template["version"] == 1
    return new_raw, template


def applied(raw: dict, template_id: str, rooms=ROOMS) -> dict:
    """Commit like the route: the reviewed objects, the index into the project, the plans into the draft (here the model)."""
    model = ProjectModel(raw)
    preview = preview_apply(model, template_id, rooms)
    new_raw, _, plans = commit_template(model, raw, template_id, rooms, preview["preview_token"], live(raw), preview["bindings"])
    return ProjectModel(new_raw).with_changes([c for plan in plans for c in plan.changes]).project_data()


def entry(raw: dict, template_id: str) -> dict:
    return next(t for t in template_catalog(ProjectModel(raw)) if t["id"] == template_id)


def objects_of(preview: dict) -> list[str]:
    return [oid for room in preview["bindings"].values() for roles in room.values() for objects in roles.values() for oid in objects]


# --- suggestions, preview and apply --------------------------------------------------------------------------------

def test_four_functions_on_five_rooms_preview_twenty_functions_without_conflicts():
    raw, template = standard()
    preview = preview_apply(ProjectModel(raw), template["id"], ROOMS)
    assert preview["functions"] == 20 and preview["conflicts"] == [] and preview["addresses"] == 20
    assert len(preview["preview_token"]) == 64 and len(preview["plans"]) == 20
    assert preview["notes"][0] == suggested_note()
    first = preview["plans"][0]
    assert (first["room"], first["function"], first["action"], first["addresses"]) == ("Raum 1", "Deckenlicht", "add", ["1/0/10"])


def test_the_suggestion_takes_the_actuator_channel_and_the_push_button_of_the_room_in_order():
    raw, template = standard()
    preview = preview_apply(ProjectModel(raw), template["id"], ["R-2"])
    functions = {f["name"]: f["id"] for f in template["functions"]}
    suggested = preview["suggested_bindings"]["R-2"]
    actor, button = [d for d in raw["devices"] if raw["devices"][d]["name"] in {"Aktor 2", "Taster 2"}]
    assert suggested[functions["Deckenlicht"]] == {"switch": [f"{actor}/O-1", f"{button}/O-1"]}
    assert suggested[functions["Dimmlicht"]] == {"switch": [f"{actor}/O-2", f"{button}/O-2"]}
    assert suggested[functions["Jalousie"]] == {"move": [f"{actor}/O-3"]}
    assert suggested[functions["Heizung"]] == {"setpoint": [f"{actor}/O-4"]}
    assert preview["objects"][f"{button}/O-1"]["device"] == "Taster 2"


def test_no_object_is_suggested_twice_and_the_suggestion_is_deterministic():
    raw, template = standard()
    first = preview_apply(ProjectModel(raw), template["id"], ROOMS)
    assert len(objects_of(first)) == len(set(objects_of(first))) == 5 * 6
    assert preview_apply(ProjectModel(raw), template["id"], ROOMS) == first


def test_a_room_without_a_free_actuator_channel_is_one_conflict_and_the_others_still_apply():
    raw, template = standard(house(without={4: {"1.001": 2, "1.008": 1}}))
    model = ProjectModel(raw)
    preview = preview_apply(model, template["id"], ROOMS)
    assert preview["conflicts"] == ["Raum 5: keine freien Objekte für die Rolle „Solltemperatur“ der Funktion „Heizung“"]
    assert preview["functions"] == 19 and preview["ok"] is False
    plans = apply_template(model, template["id"], ROOMS, preview["preview_token"], preview["bindings"])
    assert len(plans) == 19


def test_explicit_objects_win_over_the_suggestion():
    raw, template = standard()
    actor, button = [d for d in raw["devices"] if raw["devices"][d]["name"] in {"Aktor 1", "Taster 1"}]
    light, dimmer = template["functions"][0]["id"], template["functions"][1]["id"]
    chosen = {"switch": [f"{actor}/O-2", f"{button}/O-3"]}
    preview = preview_apply(ProjectModel(raw), template["id"], ["R-1"], {"R-1": {light: chosen}})
    assert preview["bindings"]["R-1"][light] == chosen and light not in preview["suggested_bindings"]["R-1"]
    assert preview["bindings"]["R-1"][dimmer] == {"switch": [f"{actor}/O-1", f"{button}/O-1"]}


def test_an_object_given_twice_is_a_conflict():
    raw, template = standard()
    actor = next(d for d in raw["devices"] if raw["devices"][d]["name"] == "Aktor 1")
    light = template["functions"][0]["id"]
    twice = {"R-1": {light: {"switch": [f"{actor}/O-1"]}}, "R-2": {light: {"switch": [f"{actor}/O-1"]}}}
    preview = preview_apply(ProjectModel(raw), template["id"], ["R-1", "R-2"], twice)
    assert [c for c in preview["conflicts"] if "schon zugeordnet" in c] and preview["functions"] == 7


def test_the_commit_links_only_sent_objects_and_refuses_a_stale_token():
    raw, template = standard()
    model = ProjectModel(raw)
    preview = preview_apply(model, template["id"], ROOMS)
    assert len(apply_template(model, template["id"], ROOMS, preview["preview_token"], preview["bindings"])) == 20
    with pytest.raises(ApplyConflict):  # no objects sent: nothing to apply
        apply_template(model, template["id"], ROOMS, preview["preview_token"])
    with pytest.raises(StalePreview):
        apply_template(model, template["id"], ROOMS, "0" * 64, preview["bindings"])
    fewer = {room: functions for room, functions in preview["bindings"].items() if room != "R-5"}
    with pytest.raises(StalePreview):  # a different set than the previewed one
        apply_template(model, template["id"], ROOMS, preview["preview_token"], fewer)


def test_an_unknown_template_is_not_found():
    raw, _ = standard()
    with pytest.raises(NotFound):
        preview_apply(ProjectModel(raw), "f" * 32, ROOMS)


@pytest.mark.parametrize("rooms", [[], ["R-1", "R-1"], [f"R-{i}" for i in range(201)]])
def test_the_room_list_is_limited(rooms):
    raw, template = standard()
    with pytest.raises(EditError):
        preview_apply(ProjectModel(raw), template["id"], rooms)


def test_rooms_times_functions_is_limited():
    raw, template = standard(functions=[{"template_id": "switch", "name": f"Licht {i}"} for i in range(30)])
    assert preview_apply(ProjectModel(raw), template["id"], ["R-1", "R-2"])["functions"] + len(
        preview_apply(ProjectModel(raw), template["id"], ["R-1", "R-2"])["conflicts"]) == 60  # 30 x 2 is the limit
    with pytest.raises(TooManyFunctions, match="höchstens 60\\)") as refused:
        preview_apply(ProjectModel(raw), template["id"], ["R-1", "R-2", "R-3"])
    assert str(refused.value) == "Zu viele Funktionen auf einmal (höchstens 60). Räume in kleineren Gruppen anwenden."
    assert refused.value.code == "too_many_functions"


def test_the_limit_counts_the_planned_entries_not_rooms_times_functions():
    """Adding one function to 15 applied rooms plans 15 entries: allowed, although 15 x 5 functions is 75."""
    raw, template = standard(house(15, actor={**ACTOR, "1.001": 3}, buttons={"1.001": 4}))
    raw = applied(raw, template["id"], [f"R-{i}" for i in range(1, 16)])
    raw = update(raw, template["id"], defined(raw, template["id"]) + [{"template_id": "switch", "name": "Stehlampe"}])
    preview = preview_apply(ProjectModel(raw), template["id"], [f"R-{i}" for i in range(1, 16)])
    assert preview["functions"] == 15 and preview["conflicts"] == []


def test_the_limit_counts_removals_too():
    """8 rooms with 8 functions each, all removed from the template: 64 removals are more than 60."""
    lights = [{"template_id": "switch", "name": f"Licht {i}"} for i in range(8)]
    raw, template = standard(house(8, actor={"1.001": 8}), lights)
    raw = applied(raw, template["id"], [f"R-{i}" for i in range(1, 5)])
    raw = applied(raw, template["id"], [f"R-{i}" for i in range(5, 9)])
    raw = update(raw, template["id"], [])
    assert preview_apply(ProjectModel(raw), template["id"], [f"R-{i}" for i in range(1, 8)])["removals"] == 56
    with pytest.raises(EditError, match="höchstens 60"):
        preview_apply(ProjectModel(raw), template["id"], [f"R-{i}" for i in range(1, 9)])


def test_the_token_covers_the_objects_of_the_same_entries():
    raw, template = standard(house(actor={**ACTOR, "1.001": 3}))
    model = ProjectModel(raw)
    preview = preview_apply(model, template["id"], ["R-1"])
    light = template["functions"][0]["id"]
    actor = next(d for d in raw["devices"] if raw["devices"][d]["name"] == "Aktor 1")
    swapped = copy.deepcopy(preview["bindings"])
    assert swapped["R-1"][light]["switch"][0] == f"{actor}/O-1"
    swapped["R-1"][light]["switch"][0] = f"{actor}/O-3"  # free and compatible, same set of entries
    with pytest.raises(StalePreview):
        apply_template(model, template["id"], ["R-1"], preview["preview_token"], swapped)


def test_a_new_function_in_an_applied_room_gets_only_objects_that_are_not_linked_yet():
    raw, template = standard(house(actor={**ACTOR, "1.001": 3}))
    raw = applied(raw, template["id"], ["R-1"])
    raw = update(raw, template["id"], defined(raw, template["id"]) + [{"template_id": "switch", "name": "Stehlampe"}])
    preview = preview_apply(ProjectModel(raw), template["id"], ["R-1"])
    actor, button = [d for d in raw["devices"] if raw["devices"][d]["name"] in {"Aktor 1", "Taster 1"}]
    lamp = next(f["id"] for f in raw["room_templates"][template["id"]]["functions"] if f["name"] == "Stehlampe")
    assert preview["suggested_bindings"] == {"R-1": {lamp: {"switch": [f"{actor}/O-3", f"{button}/O-3"]}}}


@pytest.mark.parametrize("rooms, bindings, text", [
    (["R-1", "R-77"], None, "Unbekannter Raum: R-77"),
    (["F-1"], None, "„Etage 1“ ist kein Raum."),
    (["R-1"], {"R-2": {}}, "R-2"),
])
def test_rooms_and_bindings_are_checked_before_planning(rooms, bindings, text):
    raw, template = standard()
    with pytest.raises(EditError, match=text):
        preview_apply(ProjectModel(raw), template["id"], rooms, bindings)


def test_a_commit_without_anything_to_apply_writes_nothing():
    raw, template = standard()
    raw = applied(raw, template["id"], ["R-1"])
    model = ProjectModel(raw)
    preview = preview_apply(model, template["id"], ["R-1"])
    assert preview["functions"] == 0 and preview["conflicts"] == []
    with pytest.raises(EditError, match="Es gibt nichts anzuwenden."):
        commit_template(model, raw, template["id"], ["R-1"], preview["preview_token"], live(raw), preview["bindings"])


def test_commit_records_the_applications_and_a_second_preview_plans_nothing():
    raw, template = standard()
    after = applied(raw, template["id"])
    record = after["room_templates"][template["id"]]
    assert len(record["applications"]) == 20
    assert {a["room_id"] for a in record["applications"].values()} == set(ROOMS)
    again = preview_apply(ProjectModel(after), template["id"], ROOMS)
    assert again["functions"] == 0 and again["plans"] == [] and len(again["notes"]) > 1
    assert entry(after, template["id"])["applications"] == 20


# --- template updates and deviations -------------------------------------------------------------------------------

def update(raw: dict, template_id: str, functions: list[dict], version: int = 1) -> dict:
    new_raw, _, _ = update_template(raw, template_id, name="Standardraum", functions=functions, version=version, live=live(raw))
    return new_raw


def defined(raw: dict, template_id: str) -> list[dict]:
    return copy.deepcopy(raw["room_templates"][template_id]["functions"])


def unit_of(raw: dict, template_id: str, room: str, name: str) -> str:
    apps = raw["room_templates"][template_id]["applications"]
    return next(uid for uid, a in apps.items() if a["room_id"] == room and raw["function_units"][uid]["name"] == name)


def test_an_added_template_function_is_planned_only_for_the_applied_rooms():
    raw, template = standard(house(buttons={"1.001": 4}, actor={**ACTOR, "1.001": 3}))
    raw = applied(raw, template["id"], ["R-1", "R-3"])
    raw = update(raw, template["id"], defined(raw, template["id"]) + [{"template_id": "switch", "name": "Stehlampe"}])
    listed = entry(raw, template["id"])
    assert listed["version"] == 2 and listed["rooms"] == ["R-1", "R-3"]
    preview = preview_apply(ProjectModel(raw), template["id"], listed["rooms"])
    assert preview["functions"] == 2 and {p["function"] for p in preview["plans"]} == {"Stehlampe"}
    assert preview["conflicts"] == [] and any("nicht übertragen" in note for note in preview["notes"])


def test_a_removed_template_function_removes_only_its_units_without_deviation():
    raw, template = standard()
    raw = applied(raw, template["id"], ["R-1", "R-2"])
    changed = unit_of(raw, template["id"], "R-2", "Jalousie")
    raw["function_units"][changed]["name"] = "Jalousie Süd"
    removable = unit_of(raw, template["id"], "R-1", "Jalousie")
    raw = update(raw, template["id"], [f for f in defined(raw, template["id"]) if f["name"] != "Jalousie"])
    preview = preview_apply(ProjectModel(raw), template["id"], ["R-1", "R-2"])
    removals = [p for p in preview["plans"] if p["action"] == "remove"]
    assert [(p["room"], p["function"]) for p in removals] == [("Raum 1", "Jalousie")]
    assert preview["removals"] == 1 and preview["functions"] == 0
    assert any("Jalousie Süd" in note and "bleibt wegen Abweichung" in note for note in preview["notes"])
    plans = apply_template(ProjectModel(raw), template["id"], ["R-1", "R-2"], preview["preview_token"], preview["bindings"])
    assert [type(c).__name__ for p in plans for c in p.changes] == ["RemoveFunctionUnit"]
    assert plans[0].changes[0].function_id == removable


def test_a_manually_created_unit_is_never_removed():
    raw, template = standard()
    raw = applied(raw, template["id"], ["R-1"])
    jalousie = unit_of(raw, template["id"], "R-1", "Jalousie")
    del raw["room_templates"][template["id"]]["applications"][jalousie]  # now a manual unit, like any other
    raw = update(raw, template["id"], [f for f in defined(raw, template["id"]) if f["name"] != "Jalousie"])
    preview = preview_apply(ProjectModel(raw), template["id"], ["R-1"])
    assert [p for p in preview["plans"] if p["action"] == "remove"] == []
    assert jalousie in raw["function_units"]


def test_deviations_are_derived_and_explicit_marks_are_added():
    raw, template = standard()
    raw = applied(raw, template["id"], ["R-1"])
    light = unit_of(raw, template["id"], "R-1", "Deckenlicht")
    heating = unit_of(raw, template["id"], "R-1", "Heizung")
    raw["function_units"][light]["name"] = "Decke Küche"
    mark_override(raw, heating, "addresses")
    applied_units = {a["function_id"]: a for a in entry(raw, template["id"])["applied"]}
    assert applied_units[light]["overrides"] == ["name"]
    assert applied_units[heating]["overrides"] == ["addresses"]
    assert all(a["overrides"] == [] for uid, a in applied_units.items() if uid not in {light, heating})


def test_an_object_linked_later_is_no_deviation():
    raw, template = standard()
    raw = applied(raw, template["id"], ["R-1"])
    light = unit_of(raw, template["id"], "R-1", "Deckenlicht")
    button = next(d for d in raw["devices"] if raw["devices"][d]["name"] == "Taster 1")
    model = ProjectModel(raw)
    link = plan_link(model, f"{button}/O-3", raw["function_units"][light]["roles"]["switch"]["objects"][0])
    assert link.ok, link.errors
    raw = model.with_changes(list(link.changes)).project_data()
    assert f"{button}/O-3" in raw["function_units"][light]["roles"]["switch"]["objects"]
    assert {a["function_id"]: a for a in entry(raw, template["id"])["applied"]}[light]["overrides"] == []


def test_mark_override_refuses_unknown_functions_and_fields():
    raw, template = standard()
    raw = applied(raw, template["id"], ["R-1"])
    with pytest.raises(NotFound):
        mark_override(raw, "0" * 32, "name")
    with pytest.raises(EditError):
        mark_override(raw, unit_of(raw, template["id"], "R-1", "Heizung"), "bindings")


def test_a_deviation_survives_a_template_update():
    raw, template = standard()
    raw = applied(raw, template["id"], ["R-1"])
    light = unit_of(raw, template["id"], "R-1", "Deckenlicht")
    raw["function_units"][light]["name"] = "Decke Küche"
    raw = update(raw, template["id"], defined(raw, template["id"]) + [{"template_id": "switch", "name": "Stehlampe"}])
    applied_units = {a["function_id"]: a for a in entry(raw, template["id"])["applied"]}
    assert applied_units[light]["overrides"] == ["name"] and raw["function_units"][light]["name"] == "Decke Küche"


def test_a_stale_version_is_a_conflict():
    raw, template = standard()
    with pytest.raises(GroupConflict):
        update(raw, template["id"], defined(raw, template["id"]), version=7)


def test_entries_of_vanished_units_are_ignored_and_pruned_on_the_next_write():
    raw, template = standard()
    raw = applied(raw, template["id"], ["R-1"])
    gone = unit_of(raw, template["id"], "R-1", "Heizung")
    del raw["function_units"][gone]  # e.g. the draft plan was removed
    assert entry(raw, template["id"])["applications"] == 3
    raw = update(raw, template["id"], defined(raw, template["id"]))
    assert gone not in raw["room_templates"][template["id"]]["applications"]


def test_deleting_a_template_keeps_its_function_units():
    raw, template = standard()
    raw = applied(raw, template["id"], ["R-1"])
    units = copy.deepcopy(raw["function_units"])
    new_raw, messages = delete_template(raw, template["id"], version=1, live=live(raw))
    assert new_raw["room_templates"] == {} and new_raw["function_units"] == units
    assert "bleiben" in messages[0]


@pytest.mark.parametrize("name, functions", [
    ("", STANDARD), ("x" * 61, STANDARD), ("Viel", STANDARD[:1] * 31),
    ("Falsch", [{"template_id": "nope", "name": "X"}]),
    ("Rolle", [{"template_id": "switch", "name": "X", "dpts": {"dim": "5.001"}}]),
    ("Gewerk", [{"template_id": "switch", "name": "X", "trade": 40}]),  # outside 0 to 31 (every Gewerk of the project fits every kind)
    ("Objekte", [{"template_id": "switch", "name": "X", "bindings": {"switch": ["a/O-1"]}}]),
])
def test_invalid_templates_are_refused_with_a_text(name, functions):
    with pytest.raises(EditError):
        create_template(house(1), name=name, functions=copy.deepcopy(functions), live=set())


# --- duplicate the structure of one function into other rooms -----------------------------------------------------

@pytest.fixture
def duplication():
    """The light function of room R-1 and its duplicate preview for the rooms R-2 and R-4."""
    raw, template = standard()
    raw = applied(raw, template["id"], ["R-1"])
    light = unit_of(raw, template["id"], "R-1", "Deckenlicht")
    model = ProjectModel(raw)
    return SimpleNamespace(raw=raw, light=light, model=model, preview=preview_duplicate(model, light, ["R-2", "R-4"]))


def test_the_duplicate_preview_plans_one_function_per_room_without_conflicts(duplication):
    preview = duplication.preview
    assert preview["functions"] == 2 and preview["conflicts"] == [] and duplicate_note() in preview["notes"]
    assert {p["room"] for p in preview["plans"]} == {"Raum 2", "Raum 4"}


def test_the_duplicate_preview_offers_open_roles_but_not_the_objects_of_the_source(duplication):
    preview = duplication.preview
    assert set(preview["bindings"]) == {"R-2", "R-4"} and set(preview["bindings"]["R-2"]) == {"switch"}
    assert not set(objects_of({"bindings": {"x": preview["bindings"]}})) & set(duplication.raw["function_units"][duplication.light]["roles"]["switch"]["objects"])


def test_the_duplicate_is_applied_for_the_rooms_of_the_preview(duplication):
    preview = duplication.preview
    plans = apply_duplicate(duplication.model, duplication.light, ["R-2", "R-4"], preview["preview_token"], preview["bindings"])
    assert [p.function["name"] for p in plans] == ["Deckenlicht", "Deckenlicht"]


def test_a_duplicate_with_other_bindings_than_the_preview_is_stale(duplication):
    preview = duplication.preview
    with pytest.raises(StalePreview):
        apply_duplicate(duplication.model, duplication.light, ["R-2"], preview["preview_token"], {"R-2": preview["bindings"]["R-2"]})


def test_a_duplicate_with_bindings_for_unselected_rooms_is_refused(duplication):
    preview = duplication.preview
    with pytest.raises(EditError, match="nicht ausgewählte Räume: R-4"):
        apply_duplicate(duplication.model, duplication.light, ["R-2"], preview["preview_token"], preview["bindings"])


def test_an_unknown_function_cannot_be_duplicated(duplication):
    with pytest.raises(NotFound):
        preview_duplicate(duplication.model, "0" * 32, ["R-2"])


# --- project format ------------------------------------------------------------------------------------------------

def test_a_project_with_room_templates_round_trips(tmp_path):
    raw, template = standard()
    raw = applied(raw, template["id"], ["R-1"])
    store = ProjectStore.create(tmp_path / "project.json", raw, "Vorlagenhaus")
    document = json.loads(store.path.read_text(encoding="utf-8"))
    assert document["room_templates"] == raw["room_templates"] and "room_templates" not in document.get("extensions", {})
    reopened = ProjectStore.open(store.path)
    assert reopened.data["room_templates"] == raw["room_templates"]
    reopened.save("edit", ["unchanged templates"])
    saved = json.loads(store.path.read_text(encoding="utf-8"))
    assert saved["room_templates"] == document["room_templates"]
    ProjectStore.open(store.path).save("edit", ["unchanged templates"])
    assert json.loads(store.path.read_text(encoding="utf-8"))["room_templates"] == document["room_templates"]


@pytest.mark.parametrize("mutate", [
    lambda t: t.update(id="A" * 32),
    lambda t: t.update(version=0),
    lambda t: t["functions"][0].update(template_id="nope"),
    lambda t: t["functions"][0].update(bindings={"switch": ["a/O-1"]}),
    lambda t: t["functions"].append(copy.deepcopy(t["functions"][0])),
    lambda t: t.update(colour="blau"),
    lambda t: t["applications"].update({"b" * 32: {"room_id": "R-1", "template_function_id": "c" * 32, "overrides": [], "x": 1}}),
])
def test_invalid_stored_templates_are_refused_before_storage(mutate):
    raw, template = standard()
    mutate(raw["room_templates"][template["id"]])
    with pytest.raises(ProjectFormatError):
        encode_project(raw)


# --- routes --------------------------------------------------------------------------------------------------------

@pytest.fixture
def studio(tmp_path):
    store = ProjectStore.create(tmp_path / "project.json", house(), "Vorlagenhaus")
    with TestClient(create_app(store=store, gateway_ip=None, draft_path=tmp_path / "draft.json")) as client:
        client.project_path = store.path
        yield client


def created(client) -> dict:
    response = client.post("/api/room-templates", json={"name": "Standardraum", "functions": STANDARD}, headers=ORIGIN)
    assert response.status_code == 201, response.text
    return response.json()["template"]


def test_a_change_in_german_writes_an_english_history_entry(studio):
    response = studio.post("/api/room-templates", json={"name": "Standardraum", "functions": STANDARD}, headers=ORIGIN)
    entry = json.loads(studio.project_path.read_text())["metadata"]["history"][-1]
    assert response.json()["messages"] == [f"Raumvorlage „Standardraum“ mit {len(STANDARD)} Funktionen angelegt"]
    assert entry["detail"] == f"Room template “Standardraum” with {len(STANDARD)} functions created"


def test_the_limit_answers_with_a_code_in_every_language(studio):
    from knxplain.i18n import set_language
    functions = [{"template_id": "switch", "name": f"Licht {i}"} for i in range(30)]
    template = studio.post("/api/room-templates", json={"name": "Groß", "functions": functions}, headers=ORIGIN).json()["template"]
    answers = {}
    for language in ("en", "de"):
        set_language(language)
        answers[language] = studio.post(f"/api/room-templates/{template['id']}/preview", json={"room_ids": ROOMS[:3]}, headers=ORIGIN)
    assert [answer.status_code for answer in answers.values()] == [422, 422]
    assert answers["en"].json()["detail"] == {"errors": ["Too many functions at once (at most 60). Apply rooms in smaller groups."],
                                              "code": "too_many_functions"}
    assert answers["de"].json()["detail"]["code"] == "too_many_functions"


def test_the_routes_create_preview_and_commit_a_template(studio):
    template = created(studio)
    preview = studio.post(f"/api/room-templates/{template['id']}/preview", json={"room_ids": ROOMS}, headers=ORIGIN).json()
    assert preview["functions"] == 20 and preview["conflicts"] == []
    body = {"template_id": template["id"], "room_ids": ROOMS, "bindings": preview["bindings"], "preview_token": preview["preview_token"]}
    committed = studio.post("/api/draft/room-templates", json=body, headers=ORIGIN)
    assert committed.status_code == 201, committed.text
    assert len(committed.json()["plans"]) == 20 and len(studio.get("/api/draft").json()) == 20
    listed = studio.get("/api/room-templates").json()
    assert listed[0]["applications"] == 20 and listed[0]["functions"][0]["name"] == "Deckenlicht"
    again = studio.post(f"/api/room-templates/{template['id']}/preview", json={"room_ids": ROOMS}, headers=ORIGIN).json()
    written = studio.project_path.read_bytes()
    empty = studio.post("/api/draft/room-templates", headers=ORIGIN,
                        json={**body, "bindings": again["bindings"], "preview_token": again["preview_token"]})
    assert empty.status_code == 422 and empty.json()["detail"] == "Es gibt nichts anzuwenden."
    assert studio.project_path.read_bytes() == written  # no project write, no history entry


def draft_request_without_objects(template):
    return {"template_id": template["id"], "room_ids": ROOMS, "preview_token": "0" * 64}


def preview_template(studio, template, room_ids):
    return studio.post(f"/api/room-templates/{template['id']}/preview", json={"room_ids": room_ids}, headers=ORIGIN)


def test_a_draft_request_without_objects_is_refused(studio):
    body = draft_request_without_objects(created(studio))
    assert studio.post("/api/draft/room-templates", json=body, headers=ORIGIN).status_code == 422


def test_a_draft_request_with_a_stale_preview_token_is_a_conflict(studio):
    template = created(studio)
    preview = preview_template(studio, template, ROOMS).json()
    stale = studio.post("/api/draft/room-templates", json={**draft_request_without_objects(template), "bindings": preview["bindings"]}, headers=ORIGIN)
    assert stale.status_code == 409


def test_a_preview_for_an_unknown_template_is_not_found(studio):
    assert preview_template(studio, {"id": "f" * 32}, ROOMS).status_code == 404


def test_a_draft_request_without_objects_names_the_conflicts_after_a_preview(studio):
    template = created(studio)
    preview_template(studio, template, ROOMS)
    conflict = studio.post("/api/draft/room-templates", headers=ORIGIN, json=draft_request_without_objects(template))
    assert conflict.status_code == 422 and conflict.json()["detail"]["conflicts"]


def test_a_preview_for_more_than_200_rooms_is_refused(studio):
    too_many = preview_template(studio, created(studio), [f"R-{i}" for i in range(201)])
    assert too_many.status_code == 422 and isinstance(too_many.json()["detail"], str)


def test_a_preview_for_a_building_is_refused_because_it_is_no_room(studio):
    building = preview_template(studio, created(studio), ["B-1"])
    assert building.status_code == 422 and building.json()["detail"] == "„Haus“ ist kein Raum."


def test_a_template_with_objects_is_refused(studio):
    with_objects = studio.post("/api/room-templates", json={"name": "X", "functions": [{**STANDARD[0], "bindings": {}}]}, headers=ORIGIN)
    assert with_objects.status_code == 422


def test_the_routes_update_and_delete_with_the_version(studio):
    template = created(studio)
    path = f"/api/room-templates/{template['id']}"
    stale = studio.patch(path, json={"name": "Neu", "functions": STANDARD, "version": 9}, headers=ORIGIN)
    assert stale.status_code == 409
    updated = studio.patch(path, json={"name": "Neu", "functions": template["functions"], "version": 1}, headers=ORIGIN)
    assert updated.status_code == 200 and updated.json()["template"]["version"] == 2
    assert studio.request("DELETE", path, json={"version": 2}, headers=ORIGIN).status_code == 200
    assert studio.get("/api/room-templates").json() == []


def test_the_routes_duplicate_a_function(studio):
    template = created(studio)
    preview = studio.post(f"/api/room-templates/{template['id']}/preview", json={"room_ids": ["R-1"]}, headers=ORIGIN).json()
    studio.post("/api/draft/room-templates", headers=ORIGIN, json={"template_id": template["id"], "room_ids": ["R-1"],
                                                                   "bindings": preview["bindings"], "preview_token": preview["preview_token"]})
    light = next(f["id"] for f in studio.get("/api/functions").json() if f["name"] == "Deckenlicht")
    preview = studio.post(f"/api/functions/{light}/duplicate/preview", json={"room_ids": ["R-2"]}, headers=ORIGIN).json()
    assert preview["functions"] == 1
    body = {"function_id": light, "room_ids": ["R-2"], "bindings": preview["bindings"], "preview_token": preview["preview_token"]}
    assert studio.post("/api/draft/function-duplicates", json=body, headers=ORIGIN).status_code == 201
    assert studio.post("/api/draft/function-duplicates", json=body, headers=ORIGIN).status_code == 409
