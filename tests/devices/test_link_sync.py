"""After a reading the device wins: the project links of a known device follow the association table the device reports."""
import copy

from devices.test_adopt import fixed_new_device_id  # noqa: F401  (autouse fixture)
from application_fixtures import app_from
from devices.test_derived_objects import DEVICE, DYNAMIC, adopted

from knxplain.devices.adoption import sync_links_from_device

APP = app_from(DYNAMIC)
OBJECT_1, OBJECT_2 = f"{DEVICE}/O-1_R-1", f"{DEVICE}/O-2_R-2"


def links_of(raw: dict, object_id: str) -> list[str]:
    return raw["communication_objects"][object_id]["group_address_links"]


def test_a_link_the_device_has_and_the_project_lacks_is_added_and_the_object_created() -> None:
    raw = adopted()
    new, notes = sync_links_from_device(raw, DEVICE, APP, None, {(2, "1/1/9")})
    assert links_of(new, OBJECT_2) == ["1/1/9"] and OBJECT_2 in new["group_addresses"]["1/1/9"]["communication_object_ids"]
    assert OBJECT_2 in new["devices"][DEVICE]["communication_object_ids"]
    assert any("Vorrang" in note for note in notes) and links_of(raw, OBJECT_1) == []


def test_a_link_the_project_has_and_the_device_lacks_is_removed() -> None:
    raw = adopted(frozenset({(1, "1/1/9")}))
    new, notes = sync_links_from_device(raw, DEVICE, APP, None, set())
    assert links_of(new, OBJECT_1) == [] and OBJECT_1 not in new["group_addresses"]["1/1/9"]["communication_object_ids"]
    assert notes


def test_a_link_moves_to_another_object_when_the_device_says_so() -> None:
    raw = adopted(frozenset({(1, "1/1/9")}))
    new, _ = sync_links_from_device(raw, DEVICE, APP, None, {(2, "1/1/9")})
    assert links_of(new, OBJECT_1) == [] and links_of(new, OBJECT_2) == ["1/1/9"]


def test_an_unknown_group_address_is_created_with_a_placeholder_name() -> None:
    new, notes = sync_links_from_device(adopted(), DEVICE, APP, None, {(1, "7/7/7")})
    assert new["group_addresses"]["7/7/7"]["name"] == "Unbenannt 7/7/7" and links_of(new, OBJECT_1) == ["7/7/7"]
    assert any("7/7/7" in note for note in notes)


def test_an_object_the_application_does_not_know_is_skipped_and_reported() -> None:
    new, notes = sync_links_from_device(adopted(), DEVICE, APP, None, {(99, "1/1/9")})
    assert any("Objekt 99" in note for note in notes) and all(not links_of(new, o) for o in new["devices"][DEVICE]["communication_object_ids"])


def test_equal_links_change_nothing() -> None:
    raw = adopted(frozenset({(1, "1/1/9")}))
    new, notes = sync_links_from_device(raw, DEVICE, APP, None, {(1, "1/1/9")})
    assert new == raw and notes == []


def test_the_original_is_untouched() -> None:
    raw = adopted()
    before = copy.deepcopy(raw)
    sync_links_from_device(raw, DEVICE, APP, None, {(1, "1/1/9")})
    assert raw == before
