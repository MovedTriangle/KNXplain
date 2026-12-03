import copy

import pytest
from conftest import RAW

from knxplain.projects.editing import EditError, NotFound, move_device, remove_device, rename_device, rename_group_address
from knxplain.projects.model import ProjectModel


def test_rename_device_cleans_the_name_and_keeps_the_original() -> None:
    before = copy.deepcopy(RAW)
    new, messages = rename_device(RAW, "d956304dff2b56398d1da7d0929d43d1", "  Taster   Küche  ")
    assert new["devices"]["d956304dff2b56398d1da7d0929d43d1"]["name"] == "Taster Küche"
    assert RAW == before
    assert messages == ["1.1.2: Name von „Taster“ in „Taster Küche“ geändert"]


@pytest.mark.parametrize("name", ["", "   ", "x" * 121])
def test_invalid_names_are_rejected(name: str) -> None:
    with pytest.raises(EditError):
        rename_device(RAW, "d956304dff2b56398d1da7d0929d43d1", name)
    with pytest.raises(EditError):
        rename_group_address(RAW, "1/1/1", name)


def test_rename_group_address() -> None:
    new, messages = rename_group_address(RAW, "9/9/9", "Schaltuhr-Tag-Nacht")
    assert new["group_addresses"]["9/9/9"]["name"] == "Schaltuhr-Tag-Nacht"
    assert "Unbenutzt" in messages[0]
    assert ProjectModel(new).group_addresses["9/9/9"].name == "Schaltuhr-Tag-Nacht"


@pytest.mark.parametrize("operation, args", [
    pytest.param(rename_device, ("8f295d1f5a00525082df5569a1486015", "x"), id="rename_device"),
    pytest.param(rename_group_address, ("7/7/7", "x"), id="rename_group_address"),
    pytest.param(move_device, ("8f295d1f5a00525082df5569a1486015", "R-2"), id="move_device"),
    pytest.param(remove_device, ("8f295d1f5a00525082df5569a1486015",), id="remove_device"),
])
def test_things_that_do_not_exist_are_not_found(operation, args) -> None:
    with pytest.raises(NotFound):
        operation(RAW, *args)


def test_a_device_moves_to_another_room_and_leaves_the_old_one() -> None:
    new, messages = move_device(RAW, "d956304dff2b56398d1da7d0929d43d1", "R-2")
    assert new["locations"]["Haus"]["spaces"]["EG"]["spaces"]["Bad"]["devices"] == ["d956304dff2b56398d1da7d0929d43d1"]
    assert new["locations"]["Haus"]["spaces"]["EG"]["spaces"]["Küche"]["devices"] == ["2917dbd20f7b5633ba519ca8077600e1"]
    assert messages == ["1.1.2: dem Raum EG › Bad zugeordnet"]
    assert ProjectModel(new).device_detail("d956304dff2b56398d1da7d0929d43d1")["location"] == ["EG", "Bad"]


def test_a_device_can_be_unassigned_and_never_sits_in_two_rooms() -> None:
    new, messages = move_device(RAW, "d956304dff2b56398d1da7d0929d43d1", None)
    assert "d956304dff2b56398d1da7d0929d43d1" not in str(new["locations"]) and "keinem Raum" in messages[0]
    again, _ = move_device(new, "d956304dff2b56398d1da7d0929d43d1", "R-1")
    twice, _ = move_device(again, "d956304dff2b56398d1da7d0929d43d1", "R-2")
    assert str(twice["locations"]).count("d956304dff2b56398d1da7d0929d43d1") == 1


def test_moving_to_an_unknown_room_changes_nothing() -> None:
    before = copy.deepcopy(RAW)
    with pytest.raises(NotFound, match="Raum"):
        move_device(RAW, "d956304dff2b56398d1da7d0929d43d1", "R-99")
    assert RAW == before


def test_removing_a_device_removes_its_objects_links_and_room_entry() -> None:
    new, messages = remove_device(RAW, "d956304dff2b56398d1da7d0929d43d1")
    assert "d956304dff2b56398d1da7d0929d43d1" not in new["devices"] and "d956304dff2b56398d1da7d0929d43d1/O-1" not in new["communication_objects"]
    assert new["group_addresses"]["1/1/1"]["communication_object_ids"] == ["2917dbd20f7b5633ba519ca8077600e1/O-1"]
    assert new["locations"]["Haus"]["spaces"]["EG"]["spaces"]["Küche"]["devices"] == ["2917dbd20f7b5633ba519ca8077600e1"]
    assert "3 Objekten" in messages[0]
    assert "d956304dff2b56398d1da7d0929d43d1" not in {d["id"] for d in ProjectModel(new).device_summaries()}


def test_group_addresses_stay_and_the_message_names_those_left_without_participant() -> None:
    once, _ = remove_device(RAW, "d956304dff2b56398d1da7d0929d43d1")
    new, messages = remove_device(once, "2917dbd20f7b5633ba519ca8077600e1")
    assert "1/1/1" in new["group_addresses"] and new["group_addresses"]["1/1/1"]["communication_object_ids"] == []
    assert any("1/1/1" in m and "keinen Teilnehmer" in m for m in messages)
    ProjectModel(new)  # still a valid project


def test_the_original_is_never_changed() -> None:
    before = copy.deepcopy(RAW)
    rename_device(RAW, "d956304dff2b56398d1da7d0929d43d1", "A")
    rename_group_address(RAW, "1/1/1", "B")
    move_device(RAW, "d956304dff2b56398d1da7d0929d43d1", "R-2")
    remove_device(RAW, "d956304dff2b56398d1da7d0929d43d1")
    assert RAW == before
