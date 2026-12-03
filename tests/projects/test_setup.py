"""State of the guided setup of a project in meta.settings.setup (plan Einrichtung, Task 1). No I/O."""
import pytest

from knxplain.projects.editing import EditError
from knxplain.projects.setup import STEPS, change_setup, setup_state

COMMUNICATION = {"type": "ip", "host": "10.10.1.61"}


def meta(setup=None):
    settings = {"communication": COMMUNICATION}
    if setup is not None:
        settings["setup"] = setup
    return {"name": "Bärenhöhle", "settings": settings}


def test_missing_setup_is_new():
    assert setup_state(meta()) == {"state": "new", "step": None, "start_mode": None}
    assert setup_state({}) == {"state": "new", "step": None, "start_mode": None}



def test_decline_is_kept():
    settings = change_setup(meta(), {"state": "declined"})
    assert setup_state({"settings": settings})["state"] == "declined"


def test_running_keeps_its_step():
    settings = change_setup(meta(), {"state": "running", "step": "search"})
    assert setup_state({"settings": settings}) == {"state": "running", "step": "search", "start_mode": None}
    settings = change_setup({"settings": settings}, {"state": "running", "step": "building"})
    assert setup_state({"settings": settings})["step"] == "building"


def test_running_starts_at_the_first_step_when_none_is_given():
    assert setup_state({"settings": change_setup(meta(), {"state": "running"})})["step"] == "gateway"


def test_done_and_declined_start_again_only_on_purpose():
    running = {"settings": change_setup(meta(), {"state": "running"})}
    done = {"settings": change_setup(running, {"state": "done"})}
    with pytest.raises(EditError):
        change_setup(meta(), {"state": "done"})  # nothing is done without a run
    assert setup_state({"settings": change_setup(done, {"state": "running", "step": "gateway"})})["state"] == "running"
    with pytest.raises(EditError, match="Unbekannter Zustand"):
        change_setup(done, {"state": "new"})


def declined_project():
    return {"settings": change_setup(meta(), {"state": "declined"})}


def test_a_declined_setup_can_be_started_again_on_purpose():
    settings = change_setup(declined_project(), {"state": "running", "step": "gateway"})
    assert setup_state({"settings": settings})["state"] == "running"


def test_a_declined_setup_is_never_reset_to_new():
    with pytest.raises(EditError, match="Unbekannter Zustand"):
        change_setup(declined_project(), {"state": "new"})


def test_unknown_step_is_refused():
    with pytest.raises(EditError, match="Unbekannter Schritt"):
        change_setup(meta(), {"state": "running", "step": "coffee"})


def test_other_settings_stay():
    settings = change_setup(meta(), {"state": "running", "step": "search"})
    assert settings["communication"] == COMMUNICATION


def test_a_broken_stored_state_reads_as_new():
    assert setup_state(meta({"state": "maybe", "step": 7}))["state"] == "new"
