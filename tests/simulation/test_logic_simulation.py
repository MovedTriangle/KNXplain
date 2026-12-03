"""Logic simulation: a value sent by one object, who reacts, who reports back; and test cases over that."""
import subprocess
import sys
from pathlib import Path

import pytest
from projects.test_focus import ACTOR, BUTTON, SWITCH_B, add_object, with_function

from knxplain.projects.model import ProjectModel
from knxplain.simulation.logic import case_labels, run_test_case, senders, simulate

ROCKER, CHANNEL, STATUS, SILENT, FREE, MUTE_STATUS = (f"{BUTTON}/O-7", f"{ACTOR}/O-8", f"{ACTOR}/O-9", f"{ACTOR}/O-10", f"{ACTOR}/O-11", f"{ACTOR}/O-12")


@pytest.fixture
def kitchen(model: ProjectModel) -> ProjectModel:
    """Rocker "Wippe 1" (sender) and actuator channel (receiver) of the function "Deckenlicht Küche" with a status object that reports back.
    SILENT could receive but has no write flag, FREE is not linked at all."""
    raw = model.project_data()
    add_object(raw, BUTTON, 7, SWITCH_B, transmit=True, write=False)
    add_object(raw, ACTOR, 8, f"{ACTOR}/O-2", write=True, transmit=False)
    add_object(raw, ACTOR, 9, f"{ACTOR}/O-2", write=False, transmit=True)
    add_object(raw, ACTOR, 10, f"{ACTOR}/O-2", write=False, transmit=False)
    add_object(raw, ACTOR, 11, f"{ACTOR}/O-2", write=True, transmit=False)
    raw["devices"][BUTTON]["name"] = "Taster Küche"
    raw["communication_objects"][ROCKER]["text"] = "Wippe 1"
    planned, _ = with_function(ProjectModel(raw), {"switch": [ROCKER, CHANNEL], "switch_status": [STATUS]}, "Deckenlicht Küche")
    raw = planned.project_data()
    link(raw, SILENT, planned.objects[ROCKER].group_addresses[0])  # sits on the command address, but cannot receive
    return ProjectModel(raw)


def link(raw: dict, object_id: str, address: str) -> None:
    raw["communication_objects"][object_id]["group_address_links"].append(address)
    raw["group_addresses"][address]["communication_object_ids"].append(object_id)


def _label(model, object_id):
    return f"{model.objects[object_id].device_name}, {model.objects[object_id].text}"


def address_of(model: ProjectModel, object_id: str) -> str:
    return model.objects[object_id].group_addresses[0]


def test_a_value_reaches_the_receivers_and_the_status_comes_back(kitchen):
    result = simulate(kitchen, {"sender_object_id": ROCKER, "value": "Ein"})
    command, status = address_of(kitchen, ROCKER), address_of(kitchen, STATUS)
    assert result["steps"][0] == {"t": 0, "text": f"Taster Küche, Wippe 1 sendet „Ein“ auf {command}", "ga": command}
    assert [(r["object_id"], r["value"]) for r in result["reactions"]] == [(CHANNEL, "Ein")]
    texts = [step["text"] for step in result["steps"]]
    assert any(f"meldet „Ein“ auf {status} zurück" in text for text in texts)
    assert [step["t"] for step in result["steps"]] == sorted(step["t"] for step in result["steps"])
    assert {step["ga"] for step in result["steps"]} == {command, status}


def test_the_status_reaches_the_other_objects_on_the_status_address(kitchen):
    raw = kitchen.project_data()
    status = address_of(kitchen, STATUS)
    listener = add_object(raw, BUTTON, 9, SWITCH_B, write=True, transmit=False)
    link(raw, listener, status)
    result = simulate(ProjectModel(raw), {"sender_object_id": ROCKER, "value": "Aus"})
    assert {(r["object_id"], r["value"]) for r in result["reactions"]} == {(CHANNEL, "Aus"), (listener, "Aus")}


def test_an_object_without_a_link_is_not_in_the_reactions_and_the_case_deviates(kitchen):
    result = simulate(kitchen, {"sender_object_id": ROCKER, "value": "Ein"})
    assert FREE not in {r["object_id"] for r in result["reactions"]}
    case = {"name": "Szene Kochen", "stimulus": {"sender_object_id": ROCKER, "value": "Ein"}, "expect": [{"object_id": FREE, "value": "Ein"}]}
    outcome = run_test_case(kitchen, case)
    assert outcome["status"] == "deviation" and "Objekt keiner Wippe zugeordnet" in outcome["detail"]


def test_an_object_without_the_write_flag_is_named_and_does_not_react(kitchen):
    result = simulate(kitchen, {"sender_object_id": ROCKER, "value": "Ein"})
    assert SILENT not in {r["object_id"] for r in result["reactions"]}
    assert any("ignoriert den Wert (Flag Schreiben fehlt)" in step["text"] for step in result["steps"])


def test_an_object_of_the_reacting_device_on_the_status_address_without_the_send_flag_does_not_report_back(kitchen):
    raw = kitchen.project_data()
    listener = add_object(raw, ACTOR, 13, f"{ACTOR}/O-2", write=True, transmit=False)
    link(raw, listener, address_of(kitchen, STATUS))
    result = simulate(ProjectModel(raw), {"sender_object_id": ROCKER, "value": "Ein"})
    assert [step["text"] for step in result["steps"] if "zurück" in step["text"]] == [f"{_label(kitchen, STATUS)} meldet „Ein“ auf {address_of(kitchen, STATUS)} zurück"]
    assert listener in {r["object_id"] for r in result["reactions"]}


def test_nobody_listening_is_said_in_the_steps(kitchen):
    raw = kitchen.project_data()
    lonely = add_object(raw, BUTTON, 21, SWITCH_B, transmit=True, write=False)
    link(raw, lonely, "9/9/9")  # an address nobody else uses
    result = simulate(ProjectModel(raw), {"sender_object_id": lonely, "value": "21"})
    assert result["reactions"] == [] and result["steps"][-1] == {"t": 1, "text": "Niemand empfängt den Wert.", "ga": "9/9/9"}


@pytest.mark.parametrize("stimulus, text", [
    ({"sender_object_id": "x/O-1", "value": "Ein"}, "Objekt nicht gefunden."),
    ({"sender_object_id": CHANNEL, "value": "Ein"}, "kann nicht senden"),
    ({"sender_object_id": FREE, "value": "Ein"}, "kann nicht senden"),
    ({"sender_object_id": ROCKER, "value": "  "}, "Bitte einen Wert angeben."),
    ({"sender_object_id": ROCKER}, "Bitte einen Wert angeben."),
    ({"sender_object_id": 5, "value": "Ein"}, "Bitte ein sendendes Objekt wählen."),
    (None, "Bitte ein sendendes Objekt wählen."),
])
def test_a_stimulus_that_cannot_happen_is_refused_with_a_german_text(kitchen, stimulus, text):
    with pytest.raises(ValueError, match=text):
        simulate(kitchen, stimulus)


def test_a_sender_without_an_address_is_refused(kitchen):
    raw = kitchen.project_data()
    free_sender = add_object(raw, BUTTON, 20, SWITCH_B, transmit=True)
    with pytest.raises(ValueError, match="mit keiner Gruppenadresse verknüpft"):
        simulate(ProjectModel(raw), {"sender_object_id": free_sender, "value": "Ein"})


def test_a_case_passes_when_every_expectation_is_met(kitchen):
    case = {"stimulus": {"sender_object_id": ROCKER, "value": "Ein"}, "expect": [{"object_id": CHANNEL, "value": "ein"}]}
    assert run_test_case(kitchen, case) == {"status": "passed", "detail": "1 von 1 Erwartungen erfüllt"}


CASE_STIMULUS = {"sender_object_id": ROCKER, "value": "Ein"}


def test_a_case_with_a_wrong_expected_value_names_expected_and_actual(kitchen):
    wrong = run_test_case(kitchen, {"stimulus": CASE_STIMULUS, "expect": [{"object_id": CHANNEL, "value": "Aus"}]})
    assert wrong["status"] == "deviation" and "erwartet „Aus“, tatsächlich „Ein“" in wrong["detail"]


def test_a_case_names_an_object_that_does_not_react(kitchen):
    silent = run_test_case(kitchen, {"stimulus": CASE_STIMULUS, "expect": [{"object_id": SILENT, "value": "Ein"}]})
    assert silent["status"] == "deviation" and "reagiert nicht, erwartet „Ein“" in silent["detail"]


def test_a_case_names_an_unknown_expected_object(kitchen):
    unknown = run_test_case(kitchen, {"stimulus": CASE_STIMULUS, "expect": [{"object_id": "gone/O-1", "value": "Ein"}]})
    assert "Objekt nicht gefunden" in unknown["detail"]


def test_a_case_with_two_failed_expectations_joins_the_details_with_a_semicolon(kitchen):
    several = run_test_case(kitchen, {"stimulus": CASE_STIMULUS, "expect": [{"object_id": FREE, "value": "Ein"}, {"object_id": CHANNEL, "value": "Aus"}]})
    assert several["detail"].count(";") == 1


def test_a_case_whose_stimulus_cannot_happen_deviates_with_the_reason(kitchen):
    outcome = run_test_case(kitchen, {"stimulus": {"sender_object_id": "x/O-1", "value": "Ein"}, "expect": []})
    assert outcome == {"status": "deviation", "detail": "Objekt nicht gefunden."}


@pytest.mark.parametrize("odd", [
    pytest.param({}, id="empty"), pytest.param({"stimulus": 5}, id="stimulus_not_a_mapping"),
    pytest.param({"stimulus": {"sender_object_id": ROCKER, "value": "Ein"}, "expect": [{}]}, id="empty_expectation")])
def test_a_case_never_raises_on_odd_input(kitchen, odd):
    assert run_test_case(kitchen, odd)["status"] == "deviation"


def test_the_sender_search_finds_a_sender_by_a_fuzzy_match_over_object_and_room(kitchen):
    found = senders(kitchen, "wippe kuche")
    assert [row["id"] for row in found["items"]] == [ROCKER] and found["total"] == 1


def test_a_sender_row_carries_id_label_address_and_room(kitchen):
    found = senders(kitchen, "wippe kuche")
    assert found["items"][0] == {"id": ROCKER, "label": "Taster Küche, Wippe 1", "address": address_of(kitchen, ROCKER), "room": "EG › Küche"}


def test_an_empty_sender_query_lists_senders_but_no_receivers(kitchen):
    everyone = senders(kitchen, "")
    assert ROCKER in {row["id"] for row in everyone["items"]} and CHANNEL not in {row["id"] for row in everyone["items"]}


def test_the_sender_limit_cuts_the_items_but_not_the_total(kitchen):
    everyone = senders(kitchen, "")
    assert senders(kitchen, "", limit=1)["total"] == everyone["total"] and len(senders(kitchen, "", limit=1)["items"]) == 1


def test_a_sender_query_without_a_hit_gives_an_empty_list(kitchen):
    assert senders(kitchen, "gibt es nicht") == {"items": [], "total": 0}


def test_a_sender_query_longer_than_80_characters_is_refused(kitchen):
    with pytest.raises(ValueError, match="höchstens 80 Zeichen"):
        senders(kitchen, "a" * 81)


def test_a_reaction_names_the_function_of_its_group_address(kitchen):
    unit = next(iter(kitchen.project_data()["function_units"].values()))
    reactions = simulate(kitchen, {"sender_object_id": ROCKER, "value": "Ein"})["reactions"]
    assert reactions and all(reaction["function_id"] == unit["id"] for reaction in reactions)
    plain = simulate(kitchen, {"sender_object_id": f"{BUTTON}/O-1", "value": "Ein"})["reactions"]  # 1/1/1 belongs to no function
    assert plain and all(reaction["function_id"] is None for reaction in plain)


def with_neighbour(model: ProjectModel) -> ProjectModel:
    """A room "Küche Nord" next to the kitchen without devices: its name contains "Küche", its id does not."""
    raw = model.project_data()
    raw["locations"]["Haus"]["spaces"]["EG"]["spaces"]["Küche Nord"] = {"type": "Room", "identifier": "R-7", "devices": [], "spaces": {}}
    return ProjectModel(raw)


def test_senders_of_one_room_only(kitchen):
    model = with_neighbour(kitchen)
    everyone = {row["id"] for row in senders(model, "")["items"]}
    assert {row["id"] for row in senders(model, "", space_id="R-1")["items"]} == everyone
    assert {row["id"] for row in senders(model, "", space_id="F-1")["items"]} == everyone  # the floor holds the kitchen
    assert senders(model, "", space_id="R-7") == {"items": [], "total": 0}
    assert senders(model, "", space_id="R-2") == {"items": [], "total": 0}
    assert [row["id"] for row in senders(model, "wippe", space_id="R-1")["items"]] == [ROCKER]


def test_an_unknown_room_is_refused(kitchen):
    with pytest.raises(ValueError, match="^Raum oder Bereich nicht gefunden.$"):
        senders(kitchen, "", space_id="R-99")


def test_a_case_gets_the_names_of_its_objects_and_keeps_every_other_field(kitchen):
    case = {"id": "a" * 32, "name": "Küche", "stimulus": {"sender_object_id": ROCKER, "value": "Ein"},
            "expect": [{"object_id": CHANNEL, "value": "Ein"}, {"object_id": "gone/O-1", "value": "Aus"}]}
    labelled = case_labels(kitchen, case)
    assert labelled["stimulus_label"] == "Taster Küche, Wippe 1"
    assert labelled["expect"] == [{"object_id": CHANNEL, "value": "Ein", "label": _label(kitchen, CHANNEL)}, {"object_id": "gone/O-1", "value": "Aus", "label": "Unbekanntes Objekt"}]
    assert {key: labelled[key] for key in ("id", "name", "stimulus")} == {key: case[key] for key in ("id", "name", "stimulus")}
    assert case["expect"][0] == {"object_id": CHANNEL, "value": "Ein"}  # the input is not changed


@pytest.mark.parametrize("odd", [
    pytest.param({}, id="empty"), pytest.param({"stimulus": 5, "expect": "x"}, id="stimulus_and_expect_wrong_type"),
    pytest.param({"stimulus": {}, "expect": [5, {}]}, id="odd_expectation_rows")])
def test_labels_never_raise_on_an_odd_case(kitchen, odd):
    labelled = case_labels(kitchen, odd)
    assert labelled["stimulus_label"] == "Unbekanntes Objekt" and isinstance(labelled["expect"], list)


def test_the_module_imports_neither_a_transport_nor_xknx():
    code = "import sys, knxplain.simulation.logic; bad = [m for m in sys.modules if m.startswith('xknx') or m.startswith('knxplain.transport') or '.adapter' in m]; print(bad); sys.exit(1 if bad else 0)"
    root = Path(__file__).resolve().parents[2]
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env={"PYTHONPATH": str(root / "src")}, timeout=60)
    assert done.returncode == 0, done.stdout + done.stderr
