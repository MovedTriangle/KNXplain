"""Dropping the links of a project for a new start: group addresses, links and functions go, the rest stays."""
import copy

import pytest

from configuration.conftest import translated
from knxplain.projects.fresh_start import discard_links
from projects.storage_data import ACTOR, ACTOR_SWITCH, BUTTON_SEND, fresh_caches, house  # noqa: F401

pytestmark = pytest.mark.usefixtures('fresh_caches')


class TestDiscardLinks:
    def test_group_addresses_and_functions_are_empty_afterwards(self):
        result, _ = discard_links(house())

        assert result['group_addresses'] == {}
        assert result['function_units'] == {}

    def test_every_object_loses_its_links_and_keeps_its_other_fields(self):
        raw = house()

        result, _ = discard_links(raw)

        assert all(obj['group_address_links'] == [] for obj in result['communication_objects'].values())
        before, after = raw['communication_objects'], result['communication_objects']
        assert after[ACTOR_SWITCH]['text'] == before[ACTOR_SWITCH]['text']
        assert after[BUTTON_SEND]['flags'] == before[BUTTON_SEND]['flags']

    def test_devices_rooms_ranges_and_the_scheme_stay(self):
        raw = house()

        result, _ = discard_links(raw)

        for key in ('info', 'devices', 'locations', 'group_ranges', 'addressing'):
            assert result[key] == raw[key]

    def test_the_input_stays_as_it_was(self):
        raw = house()
        before = copy.deepcopy(raw)

        result, _ = discard_links(raw)

        assert raw == before
        assert result['devices'] is not raw['devices']
        assert result['communication_objects'][ACTOR_SWITCH] is not raw['communication_objects'][ACTOR_SWITCH]

    def test_the_message_counts_addresses_links_and_functions(self):
        _, messages = discard_links(house())

        assert len(messages) == 1 and translated(messages[0])
        assert messages[0].values == {'addresses': 2, 'links': 3, 'functions': 1}

    def test_a_project_without_links_reports_zeros(self):
        raw = house(function=False)
        raw['group_addresses'] = {}
        for obj in raw['communication_objects'].values():
            obj['group_address_links'] = []

        result, messages = discard_links(raw)

        assert messages[0].values == {'addresses': 0, 'links': 0, 'functions': 0}
        assert result['group_addresses'] == {} and result['function_units'] == {}


class TestMissingParts:
    def test_a_project_without_objects_gets_no_objects(self):
        raw = {'devices': {ACTOR: {}}}

        result, messages = discard_links(raw)

        assert 'communication_objects' not in result
        assert result['group_addresses'] == {} and result['function_units'] == {}
        assert messages[0].values == {'addresses': 0, 'links': 0, 'functions': 0}

    def test_an_object_without_a_link_list_counts_no_links(self):
        objects = {'a': {'group_address_links': None}, 'b': {}, 'c': {'group_address_links': ['1/1/1']}}
        raw = {'communication_objects': objects, 'group_addresses': None, 'function_units': None}

        result, messages = discard_links(raw)

        assert messages[0].values == {'addresses': 0, 'links': 1, 'functions': 0}
        assert [obj['group_address_links'] for obj in result['communication_objects'].values()] == [[], [], []]
