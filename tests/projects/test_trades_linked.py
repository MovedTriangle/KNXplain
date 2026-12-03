"""The Gewerke of the project (function groups, numbers 0 to 31) are the ones the rest of the app uses: functions, room templates, matrix and focus.

Before, a fixed list of twelve trades in the code decided which trade a function may use, and each kind of function allowed only one or two of
them. Now every Gewerk defined in the project is available for every kind of function, a renamed Gewerk shows its new name everywhere, and a
trade that is not defined (or outside 0 to 31) is refused with a German text.
"""
import copy

import pytest
from fastapi.testclient import TestClient
from projects.test_focus import BUTTON, CH1, SWITCH_A, with_function
from projects.test_functions import REQUEST, proposal

from knxplain.projects.addressing import allocate_block, validate_addressing
from knxplain.projects.editing import EditError
from knxplain.projects.focus import focus_graph
from knxplain.projects.function_groups import create_group, defined_trades, delete_group, group_catalog, update_group
from knxplain.projects.functions import function_catalog, plan_function, plan_function_edit
from knxplain.projects.matrix import build_matrix
from knxplain.projects.model import ProjectModel
from knxplain.projects.room_templates import create_template
from knxplain.projects.storage import ProjectStore
from knxplain.web.app import create_app


def with_group(model: ProjectModel, number: int, name: str = "Garten") -> ProjectModel:
    raw, _, _ = create_group(model.project_data(), name=name, main_group=number, entries=[{"name": "Schalten", "dpt": "1.001"}])
    return ProjectModel(raw)


def renamed(model: ProjectModel, number: int, name: str) -> ProjectModel:
    raw = model.project_data()
    group = next(g for g in group_catalog(raw) if g["main_group"] == number)
    new_raw, _, _ = update_group(raw, group["id"], name=name, main_group=number, entries=group["entries"], expected=group["fingerprint"])
    return ProjectModel(new_raw)


# --- which Gewerke exist --------------------------------------------------------------------------------------------------

def test_the_defined_trades_are_the_function_groups_of_the_project(model):
    assert defined_trades(model.project_data()) == {number: name for number, name in enumerate(
        ["Systemweite Funktionen", "Beleuchtung", "Beschattung", "Heizung und Klima", "Steckdosen und Schaltverbraucher", "Kontakte und Meldungen",
         "Wetter", "Energie", "Szenen", "Lüftung", "Raumluftqualität", "Stör- und Alarmmeldung"])}
    assert defined_trades(with_group(model, 20).project_data())[20] == "Garten"
    assert defined_trades(renamed(model, 1, "Licht").project_data())[1] == "Licht"


# --- functions -----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("number, address", [(0, "0/0/10"), (2, "2/0/10"), (4, "4/0/10"), (11, "11/0/10")])
def test_a_function_can_use_any_defined_gewerk_whatever_its_kind(model, number, address):
    plan = proposal(model, trade=number)
    assert plan.ok and plan.address == address, plan.errors


def test_a_function_can_use_a_gewerk_that_the_project_added(model):
    garden = with_group(model, 20)
    plan = proposal(garden, trade=20)
    assert plan.ok and plan.address == "20/0/10" and plan.function["trade"] == 20
    assert garden.with_changes(list(plan.changes)).project_data()["function_units"][plan.function["id"]]["trade"] == 20


def test_the_highest_gewerk_is_31_and_the_numbers_beyond_it_stay_refused(model):
    assert proposal(with_group(model, 31, "Letztes"), trade=31).address == "31/0/10"
    refused = proposal(model, trade=32)
    assert not refused.ok and any("Gewerk" in error for error in refused.errors)


def test_a_gewerk_the_project_does_not_define_is_refused_with_a_german_text(model):
    plan = proposal(model, trade=15)
    assert not plan.ok and plan.errors == ("Dieses Gewerk gibt es im Projekt nicht. Lege es unter Projekt → Gewerke an.",)


def test_a_function_keeps_working_when_its_gewerk_is_removed_later(model):
    garden = with_group(model, 20)
    plan = proposal(garden, trade=20)
    with_unit = garden.with_changes(list(plan.changes))
    raw = with_unit.project_data()
    group = next(g for g in group_catalog(raw) if g["main_group"] == 20)
    reduced, _ = delete_group(raw, group["id"], expected=group["fingerprint"])
    after = ProjectModel(reduced)  # the project still loads and validates
    validate_addressing(after.project_data())
    edit = plan_function_edit(after, plan.function["id"], name="Gartenlicht")
    assert edit.ok and edit.function["trade"] == 20 and edit.function["name"] == "Gartenlicht"


def test_the_catalog_lists_the_defined_gewerke_with_their_names_for_every_kind(model):
    catalog = function_catalog(renamed(with_group(model, 20), 1, "Licht"))
    assert {"id": 1, "name": "Licht"} in catalog["trades"] and {"id": 20, "name": "Garten"} in catalog["trades"]
    numbers = [trade["id"] for trade in catalog["trades"]]
    assert numbers == sorted(numbers) and len(numbers) == 13
    assert all(template["allowed_trades"] == numbers for template in catalog["templates"])


@pytest.mark.parametrize("number", [0, 12, 31])
def test_the_allocator_accepts_every_number_from_0_to_31(number):
    assert allocate_block({}, number, 0, 10)[0] == 10


@pytest.mark.parametrize("number", [
    pytest.param(-1, id="below-0"), pytest.param(32, id="above-31"), pytest.param(True, id="bool"), pytest.param("1", id="text"),
])
def test_the_allocator_refuses_every_other_number(number):
    with pytest.raises(ValueError):
        allocate_block({}, number, 0, 10)


# --- room templates -------------------------------------------------------------------------------------------------------

def test_a_room_template_function_may_name_any_gewerk_in_range(model):
    raw = model.project_data()
    created, _, _ = create_template(raw, name="Garten", functions=[{"template_id": "switch", "name": "Licht", "trade": 20}], live=set())
    template_id = next(iter(created["room_templates"]))
    assert created["room_templates"][template_id]["functions"][0]["trade"] == 20
    with pytest.raises(EditError):
        create_template(raw, name="Zu hoch", functions=[{"template_id": "switch", "name": "Licht", "trade": 40}], live=set())


# --- matrix and focus ----------------------------------------------------------------------------------------------------

def light(model, trade=1):
    plan = plan_function(model, template_id="switch", name="Deckenlicht", room_id="R-1", bindings={"switch": [SWITCH_A, CH1]}, trade=trade)
    assert plan.ok, plan.errors
    return model.with_changes(list(plan.changes)), plan.function["id"]


def test_the_matrix_names_the_trades_of_the_functions_after_the_project(model):
    lit, _ = light(renamed(model, 1, "Licht"))
    assert {"id": 1, "name": "Licht", "functions": 1} in build_matrix(lit, None, False, 0, 30)["trades"]


def test_the_matrix_filters_by_a_gewerk_the_project_added(model):
    lit, _ = light(with_group(model, 20), trade=20)
    body = build_matrix(lit, None, False, 0, 30, trade=20)
    assert {"id": 20, "name": "Garten", "functions": 1} in body["trades"] and body["total_rows"] >= 1
    assert build_matrix(lit, None, False, 0, 30, trade=21)["total_rows"] == 0
    with pytest.raises(ValueError, match="Unbekanntes Gewerk"):
        build_matrix(lit, None, False, 0, 30, trade=99)


def test_the_focus_names_the_gewerk_after_the_project(model):
    lit, function_id = light(renamed(model, 1, "Licht"))
    assert focus_graph(lit, function_id, 1)["center"]["trade"] == "Licht"
    garden, garden_id = light(with_group(model, 20), trade=20)
    assert focus_graph(garden, garden_id, 1)["center"]["trade"] == "Garten"


# --- the routes ---------------------------------------------------------------------------------------------------------

@pytest.fixture
def client(model, tmp_path):
    store = ProjectStore.create(tmp_path / "project.json", with_group(model, 20).project_data(), "Gewerkehaus")
    with TestClient(create_app(store=store, gateway_ip=None, draft_path=tmp_path / "draft.json")) as test_client:
        yield test_client


def test_a_function_with_the_new_gewerk_goes_through_preview_and_the_change_list(client):
    body = {**copy.deepcopy(REQUEST), "trade": 20}
    preview = client.post("/api/functions/preview", json=body)
    assert preview.status_code == 200 and preview.json()["ok"], preview.text
    assert preview.json()["addresses"][0]["address"] == "20/0/10"
    added = client.post("/api/draft/functions", json={**body, "preview_token": preview.json()["preview_token"]})
    assert added.status_code == 201, added.text
    assert {"id": 20, "name": "Garten"} in client.get("/api/functions/catalog").json()["trades"]
    refused = client.post("/api/functions/preview", json={**body, "trade": 21}).json()
    assert refused["ok"] is False and "gibt es im Projekt nicht" in refused["errors"][0]
