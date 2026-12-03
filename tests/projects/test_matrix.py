"""The sender x receiver link matrix: cell states, filters, paging, and agreement with plan_link."""
import copy

import pytest
from fastapi.testclient import TestClient
from projects.test_app import NEW_FUNCTION, add_function, client  # noqa: F401  (fixture `client` of the project app)

from knxplain.projects.changes import LinkObject
from knxplain.projects.linking import plan_link
from knxplain.projects.matrix import build_matrix
from knxplain.projects.model import ProjectModel

ACTOR = "2917dbd20f7b5633ba519ca8077600e1"
BUTTON = "d956304dff2b56398d1da7d0929d43d1"
SWITCH_A, SWITCH_B, TEMPERATURE, LED = (f"{BUTTON}/O-{n}" for n in (1, 2, 3, 4))
CH1, CH2, DIMMER, CH4, STATUS = (f"{ACTOR}/O-{n}" for n in (1, 2, 3, 4, 5))
NEEDS_ADDRESS = "Neue Gruppenadressen werden über eine Funktion"  # start of the plan_link text for a pair without an address


def key(sender: str, receiver: str) -> str:
    return f"{sender}|{receiver}"


def extended(model: ProjectModel) -> ProjectModel:
    """The shared fixture plus a receive-only LED on the button and a send-only status object on the actuator."""
    raw = model.project_data()
    objects = raw["communication_objects"]
    led = copy.deepcopy(objects[SWITCH_B])
    led.update(number=7, text="Status LED", function_text="LED", group_address_links=[])
    led["flags"].update(write=True, transmit=False)
    status = copy.deepcopy(objects[CH2])
    status.update(number=5, text="Status", function_text="Feedback", group_address_links=[])
    status["flags"].update(write=False, transmit=True)
    objects[LED], objects[STATUS] = led, status
    raw["devices"][BUTTON]["communication_object_ids"].append(LED)
    raw["devices"][ACTOR]["communication_object_ids"].append(STATUS)
    return ProjectModel(raw)


@pytest.fixture
def wide(model: ProjectModel) -> ProjectModel:
    return extended(model)


def matrix(model: ProjectModel, space=None, only_unlinked=False, offset=0, limit=30, **more) -> dict:
    return build_matrix(model, space, only_unlinked, offset, limit, **more)


def link(model: ProjectModel, *object_ids: str, address: str = "1/1/7") -> ProjectModel:
    return model.with_changes([LinkObject(object_id, address) for object_id in object_ids])


# --- cell states ---------------------------------------------------------------------------------------------------

def test_a_free_pair_with_matching_datapoint_types_is_possible(wide: ProjectModel) -> None:
    result = matrix(wide)
    assert result["cells"][key(SWITCH_B, CH2)] == "possible"
    assert key(SWITCH_B, CH2) not in result["reasons"]


def test_linking_a_pair_turns_it_into_linked(wide: ProjectModel) -> None:
    linked = link(wide, SWITCH_B, CH2)
    result = matrix(linked)
    assert result["cells"][key(SWITCH_B, CH2)] == "linked"
    assert "1/1/7" in result["reasons"][key(SWITCH_B, CH2)]
    assert result["cells"][key(SWITCH_B, CH4)] == "possible"


def test_an_existing_link_is_linked(wide: ProjectModel) -> None:
    assert matrix(wide)["cells"][key(SWITCH_A, CH1)] == "linked"


@pytest.mark.parametrize("sender, receiver", [
    # The second pair: the sender is on 1/1/1 (switch), the dimmer would join that address, plan_link refuses, so the matrix does too.
    pytest.param(SWITCH_B, DIMMER, id="a-dimmer-does-not-fit-a-switch"),
    pytest.param(SWITCH_A, DIMMER, id="datapoint-conflict-with-the-address-of-the-other-side"),
])
def test_a_pair_with_conflicting_datapoint_types_is_incompatible(wide: ProjectModel, sender: str, receiver: str) -> None:
    result = matrix(wide)
    assert result["cells"][key(sender, receiver)] == "incompatible"
    assert "Datentyp" in result["reasons"][key(sender, receiver)]


@pytest.mark.parametrize("sender, receiver", [
    pytest.param(LED, CH2, id="a-receiver-in-a-row"),
    pytest.param(SWITCH_B, STATUS, id="a-send-only-column"),
])
def test_a_pair_against_the_direction_is_incompatible(wide: ProjectModel, sender: str, receiver: str) -> None:
    result = matrix(wide)
    assert result["cells"][key(sender, receiver)] == "incompatible"
    assert "Richtung" in result["reasons"][key(sender, receiver)]


def test_the_direction_wins_over_the_datapoint_type(wide: ProjectModel) -> None:
    """plan_link checks the direction first, so the reason is the same."""
    assert "Richtung" in matrix(wide)["reasons"][key(TEMPERATURE, STATUS)]


def test_rows_are_the_sensor_objects_and_columns_are_the_actuator_objects(wide: ProjectModel) -> None:
    result = matrix(wide)
    assert [row["id"] for row in result["rows"]] == [SWITCH_A, SWITCH_B, TEMPERATURE, LED]
    assert [col["id"] for col in result["cols"]] == [CH1, CH2, DIMMER, CH4, STATUS]
    assert (result["total_rows"], result["total_cols"]) == (4, 5)
    assert len(result["cells"]) == 20


def test_rows_and_columns_carry_names_and_the_datapoint_type_of_the_column(wide: ProjectModel) -> None:
    result = matrix(wide)
    row, col = result["rows"][1], result["cols"][2]
    assert row["name"] == "Taster" and "Switch B" in row["sub"]
    assert col["name"] == "Aktor" and "Dimming" in col["sub"] and col["tag"] == "3.007"
    assert all(isinstance(value, str) for item in (*result["rows"], *result["cols"]) for value in item.values())


# --- filters -------------------------------------------------------------------------------------------------------

def test_only_unlinked_hides_rows_without_an_open_possibility(wide: ProjectModel) -> None:
    result = matrix(wide, only_unlinked=True)
    assert [row["id"] for row in result["rows"]] == [SWITCH_A, SWITCH_B]
    assert result["total_rows"] == 2
    assert result["total_cols"] == 5  # columns stay


def test_only_unlinked_hides_a_row_once_all_its_possible_pairs_are_linked(wide: ProjectModel) -> None:
    partly = link(wide, SWITCH_B, CH2, address="1/1/1")  # B joins 1/1/1 next to CH1 and CH2, CH4 stays open
    assert [row["id"] for row in matrix(partly, only_unlinked=True)["rows"]] == [SWITCH_A, SWITCH_B]
    done = link(wide, SWITCH_B, CH2, CH4, address="1/1/1")  # every 1.001 receiver now shares the address
    assert matrix(done, only_unlinked=True)["rows"] == []
    assert matrix(done, only_unlinked=True)["total_rows"] == 0


def _in_rooms(model: ProjectModel) -> ProjectModel:
    """Button in the bathroom (R-2), actuator in the kitchen (R-1)."""
    raw = model.project_data()
    kitchen = raw["locations"]["Haus"]["spaces"]["EG"]["spaces"]["Küche"]
    bath = raw["locations"]["Haus"]["spaces"]["EG"]["spaces"]["Bad"]
    kitchen["devices"], bath["devices"] = [ACTOR], [BUTTON]
    return ProjectModel(raw)


def test_a_room_keeps_only_its_own_rows_but_every_actuator_column(wide: ProjectModel) -> None:
    """Actuators sit in the cabinet, not in the room they switch: the room filter cuts only the senders."""
    rooms = _in_rooms(wide)
    bathroom, kitchen = matrix(rooms, "R-2"), matrix(rooms, "R-1")
    assert (bathroom["total_rows"], bathroom["total_cols"], len(bathroom["cells"])) == (4, 5, 20)
    assert (kitchen["total_rows"], kitchen["total_cols"], kitchen["cells"]) == (0, 5, {})


def test_a_floor_includes_the_devices_of_its_rooms(wide: ProjectModel) -> None:
    rooms = _in_rooms(wide)
    assert (matrix(rooms, "F-1")["total_rows"], matrix(rooms, "F-1")["total_cols"]) == (4, 5)
    assert matrix(rooms, "R-1", only_unlinked=True)["total_rows"] == 0


def test_an_unknown_space_is_refused_with_a_german_text(wide: ProjectModel) -> None:
    with pytest.raises(ValueError, match="Raum"):
        matrix(wide, "R-nope")


# --- paging --------------------------------------------------------------------------------------------------------

def test_a_small_limit_cuts_the_page_but_not_the_totals(wide: ProjectModel) -> None:
    result = matrix(wide, limit=2)
    assert [row["id"] for row in result["rows"]] == [SWITCH_A, SWITCH_B]
    assert [col["id"] for col in result["cols"]] == [CH1, CH2]
    assert (result["total_rows"], result["total_cols"]) == (4, 5)
    assert set(result["cells"]) == {key(r, c) for r in (SWITCH_A, SWITCH_B) for c in (CH1, CH2)}
    assert set(result["reasons"]) <= set(result["cells"])


def test_the_offset_pages_the_rows_in_a_stable_order(wide: ProjectModel) -> None:
    pages = [[row["id"] for row in matrix(wide, offset=offset, limit=2)["rows"]] for offset in (0, 2, 4)]
    assert pages == [[SWITCH_A, SWITCH_B], [TEMPERATURE, LED], []]


def test_the_column_offset_pages_the_columns(wide: ProjectModel) -> None:
    result = matrix(wide, limit=2, col_offset=3)
    assert [col["id"] for col in result["cols"]] == [CH4, STATUS]
    assert result["total_cols"] == 5


def test_the_offset_counts_after_the_unlinked_filter(wide: ProjectModel) -> None:
    result = matrix(wide, only_unlinked=True, offset=1, limit=2)
    assert [row["id"] for row in result["rows"]] == [SWITCH_B]
    assert result["total_rows"] == 2


@pytest.mark.parametrize("offset, limit, col_offset", [(-1, 30, 0), (0, 0, 0), (0, 61, 0), (0, 30, -1)])
def test_out_of_range_paging_is_refused_with_a_german_text(wide: ProjectModel, offset: int, limit: int, col_offset: int) -> None:
    with pytest.raises(ValueError, match="zwischen|mindestens|höchstens"):
        matrix(wide, offset=offset, limit=limit, col_offset=col_offset)


def test_the_order_is_by_room_then_device_then_object_number(wide: ProjectModel) -> None:
    raw = wide.project_data()
    raw["devices"][BUTTON]["name"] = "Zeta"
    other = copy.deepcopy(raw["devices"][BUTTON])
    other.update(name="Alpha", communication_object_ids=[f"{BUTTON[:-1]}0/O-1"], device_id=BUTTON[:-1] + "0",
                 individual_address="1.1.3", profile_name="acme_b1_" + BUTTON[:-1] + "0")
    raw["devices"][BUTTON[:-1] + "0"] = other
    raw["locations"]["Haus"]["spaces"]["EG"]["spaces"]["Küche"]["devices"].append(BUTTON[:-1] + "0")
    obj = copy.deepcopy(raw["communication_objects"][SWITCH_B])
    obj.update(device_id=BUTTON[:-1] + "0", group_address_links=[])
    raw["communication_objects"][f"{BUTTON[:-1]}0/O-1"] = obj
    ids = [row["id"] for row in matrix(ProjectModel(raw))["rows"]]
    assert ids[0] == f"{BUTTON[:-1]}0/O-1" and ids[1:] == [SWITCH_A, SWITCH_B, TEMPERATURE, LED]


# --- agreement with plan_link --------------------------------------------------------------------------------------


def test_the_matrix_never_shows_possible_for_a_pair_plan_link_rejects(wide: ProjectModel) -> None:
    for case in (wide, link(wide, SWITCH_B, CH2)):
        result = matrix(case)
        for pair, state in result["cells"].items():
            sender, receiver = pair.split("|")
            plan = plan_link(case, sender, receiver)
            if state == "possible":
                assert not plan.errors or plan.errors[0].startswith(NEEDS_ADDRESS), (pair, plan.errors)
                if plan.errors:  # no address on either side: a custom address is the way, and it must work
                    own = plan_link(case, sender, receiver, name="Eigene", custom_address="1/0/40")
                    assert own.ok, (pair, own.errors)
            else:
                assert plan.errors and not plan.ok, (pair, state)
            if state == "linked":
                assert plan.errors[0].startswith("Bereits verbunden"), pair


# --- size and speed ------------------------------------------------------------------------------------------------

def _big(model: ProjectModel, per_axis: int = 250) -> ProjectModel:
    raw = model.project_data()
    room = raw["locations"]["Haus"]["spaces"]["EG"]["spaces"]["Küche"]
    dpts = [{"main": 1, "sub": 1}, {"main": 3, "sub": 7}, {"main": 9, "sub": 1}]
    for index in range(2 * per_axis):
        sender = index < per_axis
        device = f"{index:032x}"
        oid = f"{device}/O-1"
        proto = copy.deepcopy(raw["communication_objects"][SWITCH_B if sender else CH2])
        proto.update(device_id=device, dpts=[dpts[index % 3]], group_address_links=[])
        raw["devices"][device] = {**copy.deepcopy(raw["devices"][BUTTON if sender else ACTOR]), "name": f"Gerät {index:04d}",
                                  "communication_object_ids": [oid], "device_id": device,
                                  "individual_address": f"2.{index // 200}.{index % 200}", "profile_name": f"acme_{device}"}
        raw["communication_objects"][oid] = proto
        room["devices"].append(device)
    return ProjectModel(raw)


@pytest.mark.parametrize("options", [{}, {"only_unlinked": True}, {"space": "R-1"}, {"space": "F-1", "only_unlinked": True}, {"offset": 200}])
def test_a_page_of_a_large_project_is_bounded(model: ProjectModel, options: dict) -> None:
    big = _big(model)
    assert len(big.objects) > 500
    result = matrix(big, limit=60, **{"space": None, **options})
    assert len(result["rows"]) <= 60 and len(result["cols"]) <= 60
    assert len(result["cells"]) <= 60 * 60 and len(result["cells"]) == len(result["rows"]) * len(result["cols"])


def test_the_first_page_of_a_large_project_is_full_and_reports_the_totals(model: ProjectModel) -> None:
    big = _big(model)
    full = matrix(big, limit=60)
    assert full["total_rows"] > 250 and full["total_cols"] > 250 and len(full["cells"]) == 3600


# --- the route -----------------------------------------------------------------------------------------------------

def test_the_route_answers_with_the_matrix(client: TestClient) -> None:  # noqa: F811
    response = client.get("/api/matrix")
    assert response.status_code == 200
    body = response.json()
    assert {"rows", "cols", "cells", "reasons", "total_rows", "total_cols"} <= set(body)
    assert body["cells"][key(SWITCH_B, CH2)] == "possible"


def test_the_route_reflects_the_draft(client: TestClient) -> None:  # noqa: F811
    assert client.get("/api/matrix").json()["cells"][key(SWITCH_B, CH2)] == "possible"
    assert add_function(client, NEW_FUNCTION).status_code == 201
    assert client.get("/api/matrix").json()["cells"][key(SWITCH_B, CH2)] == "linked"


def test_the_route_passes_the_filters_and_the_paging(client: TestClient) -> None:  # noqa: F811
    body = client.get("/api/matrix", params={"space": "R-1", "only_unlinked": "true", "offset": 1, "limit": 1}).json()
    assert body["total_rows"] == 2 and len(body["rows"]) == 1 and len(body["cols"]) == 1
    assert client.get("/api/matrix", params={"space": "R-2"}).json()["total_rows"] == 0


@pytest.mark.parametrize("params", [{"limit": 61}, {"limit": 0}, {"offset": -1}, {"space": "R-nope"}])
def test_the_route_refuses_out_of_range_values_with_a_german_text(client: TestClient, params: dict) -> None:  # noqa: F811
    response = client.get("/api/matrix", params=params)
    assert response.status_code == 422
    assert isinstance(response.json()["detail"], str) and response.json()["detail"]


# --- trades (Gewerke) and link details for the board layout ------------------------------------------------------------

def with_light(model: ProjectModel) -> tuple[ProjectModel, str]:
    """A lighting function (trade 1) that binds SWITCH_B and CH2."""
    from knxplain.projects.functions import plan_function
    plan = plan_function(model, template_id="switch", name="Deckenlicht", room_id="R-1", bindings={"switch": [SWITCH_B, CH2]})
    assert plan.ok, plan.errors
    return model.with_changes(list(plan.changes)), plan.function["id"]


def test_a_trade_keeps_only_the_objects_of_its_functions(wide: ProjectModel) -> None:
    lit, _ = with_light(wide)
    body = matrix(lit, trade=1)
    assert [r["id"] for r in body["rows"]] == [SWITCH_B] and [c["id"] for c in body["cols"]] == [CH2]
    assert (body["total_rows"], body["total_cols"]) == (1, 1)


def test_a_trade_without_functions_is_empty_not_an_error(wide: ProjectModel) -> None:
    lit, _ = with_light(wide)
    body = matrix(lit, trade=2)
    assert body["rows"] == [] and body["cols"] == [] and body["total_rows"] == 0


def test_an_unknown_trade_is_refused_with_a_german_text(wide: ProjectModel) -> None:
    with pytest.raises(ValueError, match="Unbekanntes Gewerk"):
        matrix(wide, trade=99)


def test_every_gewerk_of_the_project_is_listed_with_its_number_of_functions(wide: ProjectModel) -> None:
    empty = matrix(wide)["trades"]
    assert [trade["id"] for trade in empty] == list(range(12)) and all(trade["functions"] == 0 for trade in empty)
    lit, _ = with_light(wide)
    listed = {trade["id"]: trade for trade in matrix(lit)["trades"]}
    assert listed[1] == {"id": 1, "name": "Beleuchtung", "functions": 1} and listed[2]["functions"] == 0 and len(listed) == 12


def test_a_trade_combines_with_a_room_and_with_only_unlinked(wide: ProjectModel) -> None:
    lit, _ = with_light(wide)
    assert matrix(lit, space="R-2", trade=1)["rows"] == []
    assert matrix(lit, only_unlinked=True, trade=1)["rows"] == []  # its one pair is linked already


def test_a_linked_cell_names_its_address_and_the_function_that_owns_it(wide: ProjectModel) -> None:
    lit, function_id = with_light(wide)
    body = matrix(lit)
    detail = body["links"][key(SWITCH_B, CH2)]
    assert detail["function_id"] == function_id and detail["address"] == next(a for a in lit.objects[SWITCH_B].group_addresses if a in lit.objects[CH2].group_addresses)
    assert set(body["links"]) == {k for k, state in body["cells"].items() if state == "linked"}


def test_a_link_without_a_function_has_an_empty_function_id(wide: ProjectModel) -> None:
    detail = matrix(link(wide, SWITCH_B, CH2))["links"][key(SWITCH_B, CH2)]
    assert detail == {"address": "1/1/7", "function_id": ""}


def test_the_route_passes_the_trade(client: TestClient) -> None:  # noqa: F811
    assert client.get("/api/matrix", params={"trade": 1}).json()["total_rows"] == 0
    assert add_function(client, NEW_FUNCTION).status_code == 201
    body = client.get("/api/matrix", params={"trade": 1}).json()
    assert body["total_rows"] >= 1 and {"id": 1, "name": "Beleuchtung", "functions": 1} in body["trades"]
    refused = client.get("/api/matrix", params={"trade": 99})
    assert refused.status_code == 422 and "Unbekanntes Gewerk" in refused.json()["detail"]
