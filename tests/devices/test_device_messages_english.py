"""The device messages come out in the language of KNXplain. English is the text of the code, German comes from the catalog."""
import pytest

from knxplain.devices.adoption import adopt_identity_device
from knxplain.devices.controls import SwitchControls
from knxplain.devices.datapoint_catalog import catalog_with_codec_support
from knxplain.devices.facts import corrupt_text, identity_only_text
from knxplain.devices.keys import require_device_id
from knxplain.devices.scan import failure_reason, failure_text
from knxplain.i18n import set_language
from knxplain.projects.changes import is_device_placeholder, placeholder_group_name


def test_failure_text_follows_the_reason_code_in_english():
    set_language("en")
    assert failure_text("no_response") == "The device does not answer."
    assert failure_text("not_loaded") == "The application in the device is not loaded."
    assert failure_text("unsupported") == "The table format of this device is not supported yet."
    assert failure_text(failure_reason(RuntimeError("x"))) == "The device could not be read."


def test_failure_text_follows_the_reason_code_in_german():
    assert failure_text("no_response") == "Das Gerät antwortet nicht."


def test_key_error_is_english():
    set_language("en")
    with pytest.raises(ValueError, match="A permanent device identifier is expected"):
        require_device_id("1.1.1")


def test_taken_address_error_is_english():
    set_language("en")
    raw = {"devices": {"x": {"individual_address": "1.1.1"}}}
    with pytest.raises(ValueError, match="The address is already in use"):
        adopt_identity_device(raw, "1.1.1", manufacturer_name="M", hardware_name="H")


def test_placeholder_name_is_recognised_in_the_language_of_now():
    set_language("en")
    assert placeholder_group_name("1/2/3") == "Unnamed 1/2/3"
    assert is_device_placeholder("1/2/3", {"name": "Unnamed 1/2/3"})
    set_language("de")
    assert placeholder_group_name("1/2/3") == "Unbenannt 1/2/3"
    assert is_device_placeholder("1/2/3", {"name": "Unbenannt 1/2/3"})


def test_a_placeholder_stored_in_one_language_is_recognised_in_the_other():
    set_language("en")
    assert is_device_placeholder("1/2/3", {"name": "Unbenannt 1/2/3"})
    set_language("de")
    assert is_device_placeholder("1/2/3", {"name": "Unnamed 1/2/3"})
    assert not is_device_placeholder("1/2/3", {"name": "Unbenannt 1/2/4"}) and not is_device_placeholder("1/2/3", {"name": "Licht"})


def test_text_constants_became_functions_that_follow_the_language():
    set_language("en")
    assert corrupt_text().startswith("The device profile is damaged")
    assert identity_only_text().startswith("An identity device has no application")
    assert catalog_with_codec_support()["codec_note_de"].startswith("Library support")
    set_language("de")
    assert corrupt_text().startswith("Das Geräteprofil ist beschädigt")
    assert catalog_with_codec_support()["codec_note_de"].startswith("Bibliotheksunterstützung")


def test_switch_reasons_follow_a_change_of_language(model):
    controls = SwitchControls(lambda: model, lambda: None)
    unlinked = [snapshot for snapshot in controls.snapshots() if snapshot["command_address"] is None][0]
    assert unlinked["reason"] == "Keine Gruppenadresse verknüpft."
    set_language("en")
    again = [snapshot for snapshot in controls.snapshots() if snapshot["id"] == unlinked["id"]][0]
    assert again["reason"] == "No group address is linked."
