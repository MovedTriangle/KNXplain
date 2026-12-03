"""Dropping all links of a project for a new start (plan Einrichtung, Task 2, decision E9). No I/O."""
import copy

import pytest
from fixture_data import current_project_file

from knxplain.projects.fresh_start import discard_links
from knxplain.projects.model import ProjectModel
from knxplain.projects.storage import ProjectStore


@pytest.fixture(scope="module")
def raw(tmp_path_factory):
    return ProjectStore.open(current_project_file(tmp_path_factory.mktemp("haus") / "haus")).data


def test_discard_empties_addresses_links_and_functions(raw):
    before = copy.deepcopy(raw)
    before["function_units"] = {"f1": {"name": "Licht"}}
    after, _ = discard_links(before)
    assert after["group_addresses"] == {}
    assert all(obj["group_address_links"] == [] for obj in after["communication_objects"].values())
    assert after["function_units"] == {}


def test_devices_rooms_scheme_and_ranges_stay(raw):
    after, _ = discard_links(raw)
    for key in ("devices", "locations", "addressing", "group_ranges", "info"):
        assert after[key] == raw[key], key
    assert set(after["communication_objects"]) == set(raw["communication_objects"])


def test_the_input_is_not_changed(raw):
    copy_before = copy.deepcopy(raw)
    discard_links(raw)
    assert raw == copy_before


def test_result_is_a_valid_project(raw):
    after, _ = discard_links(raw)
    model = ProjectModel(after)
    assert model.group_addresses == {}


def test_messages_count_what_went(raw):
    links = sum(len(obj["group_address_links"]) for obj in raw["communication_objects"].values())
    _, messages = discard_links(raw)
    assert messages == [f"{len(raw['group_addresses'])} Gruppenadressen, {links} Verknüpfungen und 0 Funktionen verworfen"]
