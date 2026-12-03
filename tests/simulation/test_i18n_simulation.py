"""The logic simulation speaks English when the language is English; German stays covered by test_logic_simulation.py."""
import re

import pytest
from projects.test_focus import BUTTON, SWITCH_B, add_object
from simulation.test_logic_simulation import CHANNEL, FREE, ROCKER, SILENT, kitchen  # noqa: F401  (fixture)

from knxplain.i18n import set_language
from knxplain.projects.model import ProjectModel
from knxplain.simulation.logic import run_test_case, senders, simulate


@pytest.fixture(autouse=True)
def english():
    set_language("en")


def test_the_steps_are_english(kitchen):  # noqa: F811
    steps = [step["text"] for step in simulate(kitchen, {"sender_object_id": ROCKER, "value": "Ein"})["steps"]]
    assert 'sends "Ein" on' in steps[0]
    assert any("ignores the value (flag Write is missing)" in text for text in steps)
    assert any('reports "Ein" back on' in text for text in steps)


@pytest.mark.parametrize("stimulus, text", [
    ({"sender_object_id": "x/O-1", "value": "Ein"}, "Object not found."),
    ({"sender_object_id": CHANNEL, "value": "Ein"}, "cannot send (flag Transmit is missing)"),
    ({"sender_object_id": FREE, "value": "Ein"}, "cannot send (flag Transmit is missing)"),
    ({"sender_object_id": ROCKER, "value": " "}, "Please enter a value."),
    (None, "Please choose an object that sends."),
])
def test_a_refused_stimulus_is_english(kitchen, stimulus, text):  # noqa: F811
    with pytest.raises(ValueError, match=re.escape(text)):
        simulate(kitchen, stimulus)


def test_the_case_results_are_english(kitchen):  # noqa: F811
    stimulus = {"sender_object_id": ROCKER, "value": "Ein"}
    assert run_test_case(kitchen, {"stimulus": stimulus, "expect": []})["detail"] == "No expectation given"
    assert run_test_case(kitchen, {"stimulus": stimulus, "expect": [{"object_id": CHANNEL, "value": "ein"}]})["detail"] == "1 of 1 expectations met"
    silent = run_test_case(kitchen, {"stimulus": stimulus, "expect": [{"object_id": SILENT, "value": "Ein"}]})["detail"]
    assert "does not react, expected" in silent
    free = run_test_case(kitchen, {"stimulus": stimulus, "expect": [{"object_id": FREE, "value": "Ein"}]})["detail"]
    assert "Object not assigned to a rocker" in free


def test_a_long_search_is_refused_in_english(kitchen):  # noqa: F811
    with pytest.raises(ValueError, match="The search may be at most 80 characters long."):
        senders(kitchen, "x" * 81)


def test_a_sender_without_an_address_is_refused_in_english(kitchen):  # noqa: F811
    raw = kitchen.project_data()
    free_sender = add_object(raw, BUTTON, 20, SWITCH_B, transmit=True)
    with pytest.raises(ValueError, match="is linked to no group address."):
        simulate(ProjectModel(raw), {"sender_object_id": free_sender, "value": "Ein"})
