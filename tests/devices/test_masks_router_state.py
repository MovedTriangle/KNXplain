"""Forwarding and filter state of a router or coupler: raw bytes and status per resource, and what it means."""
import asyncio

import pytest
from xknx.exceptions import ManagementConnectionError

from configuration.conftest import translated
from devices.mask_master import Device, isolated_masks, profile, resource_xml  # noqa: F401
from downloads.ids import safe_id
from knxplain.devices.masks import router_state
from knxplain.devices.masks.errors import DeviceNotLoaded, UnsupportedLayout
from knxplain.devices.masks.router_state import (FORWARDING_RESOURCES, MODE_BLOCK, MODE_FILTER, MODE_FORWARD, READ,
                                                 UNDECLARED, UNREADABLE, forwarding_effect, read_router_state)

PIDS = dict(zip(FORWARDING_RESOURCES, range(51, 56)))
FILTER = resource_xml('GroupFilterTable', 'LcFilterMemory', start=0x100, length=2)
FILTER_USE = resource_xml('GroupFilterTableUse', 'SystemProperty', ref=0, pid=60, length=1)
FILTER_STATUS = resource_xml('GroupFilterTableLoadStatus', 'SystemProperty', ref=0, pid=5, length=1)


def declared(*names):
    return [resource_xml(name, 'SystemProperty', start=0, length=1, pid=PIDS[name], ref=0) for name in names]


def device_with(values=None, **extra):
    """A device whose forwarding resources answer with `values` (name -> bytes or error); default b'\\x01'."""
    values = values or {}
    properties = {(0, pid): values.get(name, b'\x01') for name, pid in PIDS.items()}
    return Device(properties, **extra)


def read(device, *resources):
    return asyncio.run(read_router_state(device, profile(*resources, family='system1')))


class TestStatusValues:
    def test_the_status_and_mode_values_are_the_data_that_other_modules_compare(self):
        assert (READ, UNREADABLE, UNDECLARED) == ('gelesen', 'nicht lesbar', 'nicht deklariert')
        assert (MODE_FILTER, MODE_FORWARD, MODE_BLOCK) == ('filtern', 'weiterleiten', 'sperren')

    def test_the_forwarding_resources_are_the_five_line_coupler_settings(self):
        assert FORWARDING_RESOURCES == ('MainLcConfig', 'SubLcConfig', 'MainLcGrpConfig', 'SubLcGrpConfig',
                                        'CouplServControl')


class TestReadRouterState:
    def test_every_declared_resource_is_read_as_raw_bytes(self):
        device = device_with({'MainLcConfig': b'\xa5', 'CouplServControl': b'\x00'})

        state = read(device, *declared(*FORWARDING_RESOURCES))

        assert state['resources']['MainLcConfig'] == {'raw_hex': 'a5', 'decoded': None, 'status': READ}
        assert state['resources']['CouplServControl'] == {'raw_hex': '00', 'decoded': None, 'status': READ}
        assert list(state['resources']) == list(FORWARDING_RESOURCES)

    def test_a_resource_that_the_mask_does_not_declare_is_marked_and_not_read(self):
        device = device_with()

        state = read(device, *declared('MainLcConfig'))

        assert state['resources']['SubLcConfig'] == {'raw_hex': None, 'decoded': None, 'status': UNDECLARED}
        assert device.calls == [('property', 0, PIDS['MainLcConfig'], 1, 1)]

    def test_the_result_is_marked_read_only_and_has_a_filter_table_entry(self):
        state = read(device_with())

        assert set(state) == {'resources', 'filter_table', 'read_only'}
        assert state['read_only'] is True

    def test_a_mask_without_any_of_the_resources_declares_nothing(self):
        state = read(device_with())

        assert {entry['status'] for entry in state['resources'].values()} == {UNDECLARED}
        assert state['filter_table'] == {'status': UNDECLARED}

    @pytest.mark.parametrize('error', [lambda: UnsupportedLayout('boom'), lambda: DeviceNotLoaded('boom'),
                                       lambda: ManagementConnectionError('boom'), lambda: TimeoutError('boom'),
                                       lambda: ValueError('boom')],
                             ids=['layout', 'not-loaded', 'connection', 'timeout', 'value'])
    def test_a_resource_that_cannot_be_read_is_marked_with_the_problem(self, error):
        device = device_with({'SubLcConfig': error()})

        state = read(device, *declared('MainLcConfig', 'SubLcConfig'))

        assert state['resources']['SubLcConfig'] == {'raw_hex': None, 'decoded': None, 'status': UNREADABLE,
                                                     'problem': 'boom'}
        assert state['resources']['MainLcConfig']['status'] == READ

    def test_the_other_resources_are_read_after_a_failure(self):
        device = device_with({'MainLcConfig': ValueError('x')})

        state = read(device, *declared('MainLcConfig', 'SubLcConfig'))

        assert state['resources']['SubLcConfig']['raw_hex'] == '01'

    def test_a_resource_that_is_not_readable_by_its_rights_is_marked_unreadable(self):
        bare = resource_xml('MainLcConfig', 'SystemProperty', start=0, length=1, pid=51, ref=0, rights='None')

        assert read(device_with(), bare)['resources']['MainLcConfig']['status'] == UNREADABLE

    def test_any_other_error_is_not_swallowed(self):
        device = device_with({'MainLcConfig': RuntimeError('bug')})

        with pytest.raises(RuntimeError):
            read(device, *declared('MainLcConfig'))

    def test_a_filter_table_is_listed_with_its_addresses(self):
        device = device_with(router={0x100: b'\x06\x01'})

        state = read(device, FILTER)

        assert state['filter_table'] == {'status': READ, 'raw_hex': '0601', 'size': 2, 'use': None, 'count': 3,
                                         'group_addresses': ['0/0/1', '0/0/2', '0/0/8']}

    def test_the_use_of_the_filter_table_is_part_of_the_state(self):
        device = device_with(router={0x100: b'\x00\x00'})
        device.properties[(0, 60)] = b'\x01'

        assert read(device, FILTER, FILTER_USE)['filter_table']['use'] == {'raw': '01', 'in_use': True}

    @pytest.mark.parametrize('error', [lambda: UnsupportedLayout('boom'), lambda: ManagementConnectionError('boom'),
                                       lambda: TimeoutError('boom'), lambda: ValueError('boom')],
                             ids=['layout', 'connection', 'timeout', 'value'])
    def test_a_filter_table_that_cannot_be_read_is_marked_with_the_problem(self, error):
        device = device_with(router={0x100: error()})

        assert read(device, FILTER)['filter_table'] == {'status': UNREADABLE, 'problem': 'boom'}

    def test_a_filter_table_that_is_not_loaded_is_marked_unreadable(self):
        device = device_with(router={0x100: b'\x00\x00'})
        device.properties[(0, 5)] = b'\x00'

        state = read(device, FILTER, FILTER_STATUS)

        assert state['filter_table']['status'] == UNREADABLE and 'problem' in state['filter_table']

    def test_any_other_error_in_the_filter_table_is_not_swallowed(self):
        with pytest.raises(RuntimeError):
            read(device_with(router={0x100: RuntimeError('bug')}), FILTER)

    def test_only_the_filter_table_resource_selects_the_filter_state(self):
        state = read(device_with(), FILTER_USE)

        assert state['filter_table'] == {'status': UNDECLARED}


def group(status=READ, decoded=None):
    return {'raw_hex': '00', 'decoded': decoded, 'status': status}


def state(group_entry='absent', filter_table=None):
    resources = {} if group_entry == 'absent' else {'MainLcGrpConfig': group_entry}
    return {'resources': resources, 'filter_table': filter_table or {'status': UNDECLARED}}


def effect(**options):
    found = forwarding_effect(state(**options))
    assert len(found) == 1 and translated(found[0])
    return found[0]


class TestUndecodedConfiguration:
    UNPROVEN = 'Group telegrams main line: {unclear} (configuration {reason}; bit decoding not proven).'
    UNKNOWN = 'Group telegrams main line: {unclear} (configuration {reason}).'

    def test_a_read_but_undecoded_configuration_says_that_the_bits_are_not_proven(self):
        found = effect(group_entry=group(READ, None))

        assert found.source == self.UNPROVEN
        assert found.values['reason'].source == 'read'
        assert found.values['unclear'].source == 'effect unclear'

    @pytest.mark.parametrize('decoded', ['text', ['mode'], 5, ('mode',)], ids=safe_id)
    def test_a_decoding_that_is_no_dictionary_counts_as_undecoded(self, decoded):
        assert effect(group_entry=group(READ, decoded)).source == self.UNPROVEN

    @pytest.mark.parametrize('status, label', [(UNREADABLE, 'not readable'), (UNDECLARED, 'not declared')])
    def test_a_configuration_that_is_not_read_gives_its_status_as_the_reason(self, status, label):
        found = effect(group_entry=group(status, {'mode': MODE_BLOCK}))

        assert found.source == self.UNKNOWN
        assert found.values['reason'].source == label
        assert found.values['unclear'].source == 'effect unclear'

    def test_a_missing_entry_counts_as_not_declared(self):
        found = effect(group_entry='absent')

        assert found.source == self.UNKNOWN and found.values['reason'].source == 'not declared'

    def test_an_entry_without_a_status_counts_as_not_declared(self):
        found = effect(group_entry={'decoded': None})

        assert found.source == self.UNKNOWN and found.values['reason'].source == 'not declared'

    def test_an_unknown_status_is_named_as_it_is(self):
        found = effect(group_entry=group('strange', None))

        assert found.source == self.UNKNOWN and found.values['reason'] == 'strange'
        assert found.values['unclear'].source == 'effect unclear'

    def test_the_decoded_mode_of_an_unread_configuration_is_not_used(self):
        assert effect(group_entry=group(UNREADABLE, {'mode': MODE_FORWARD})).source == self.UNKNOWN


class TestDecodedConfiguration:
    LINE = 'Group telegrams main line: {mode}'

    def decoded(self, mode, filter_table=None):
        return effect(group_entry=group(READ, {'mode': mode}), filter_table=filter_table)

    def test_a_blocking_router_lets_no_group_telegram_pass(self):
        found = self.decoded(MODE_BLOCK)

        assert found.source == '{line}. Routing participants receive no TP group telegrams.'
        assert found.values['line'].source == self.LINE and found.values['line'].values['mode'].source == 'block'

    def test_a_forwarding_router_ignores_the_filter_table(self):
        found = self.decoded(MODE_FORWARD, {'status': READ, 'count': 4})

        assert found.source == '{line}; the filter table has no effect.'
        assert found.values['line'].values['mode'].source == 'forward all'

    @pytest.mark.parametrize('mode', [None, 'other', '', 5], ids=safe_id)
    def test_an_unknown_mode_has_no_clear_effect(self, mode):
        found = self.decoded(mode)

        assert found.source == 'Group telegrams main line: {unclear}.'
        assert found.values['unclear'].source == 'effect unclear'

    def test_a_decoding_without_a_mode_has_no_clear_effect(self):
        found = effect(group_entry=group(READ, {}))

        assert found.source == 'Group telegrams main line: {unclear}.'

    @pytest.mark.parametrize('status, label', [(UNREADABLE, 'not readable'), (UNDECLARED, 'not declared')])
    def test_a_filtering_router_without_a_readable_filter_table_has_no_clear_effect(self, status, label):
        found = self.decoded(MODE_FILTER, {'status': status})

        assert found.source == '{line}; filter table {status}. {unclear}.'
        assert found.values['line'].values['mode'].source == 'filter'
        assert found.values['status'].source == label
        assert found.values['unclear'].source == 'effect unclear'

    def test_a_filter_state_without_a_status_counts_as_not_read(self):
        found = self.decoded(MODE_FILTER, {'count': 3})

        assert found.source == '{line}; filter table {status}. {unclear}.'

    def test_a_filtering_router_with_an_empty_filter_table_probably_blocks_the_routing(self):
        found = self.decoded(MODE_FILTER, {'status': READ, 'count': 0})

        assert found.source == ('{line}; filter table empty. Routing participants probably do not receive TP group '
                                'telegrams. {tunnel}')
        assert found.values['tunnel'].source.startswith('Effect on tunnel')
        assert found.values['line'].source == self.LINE and found.values['line'].values['mode'].source == 'filter'

    def test_a_filtering_router_with_one_address_uses_the_singular(self):
        found = self.decoded(MODE_FILTER, {'status': READ, 'count': 1})

        assert found.source == '{line}; filter table with {count} group address. {tunnel}'
        assert found.values['count'] == 1 and found.values['line'].values['mode'].source == 'filter'
        assert found.values['tunnel'].source.startswith('Effect on tunnel')

    @pytest.mark.parametrize('count', [2, 17])
    def test_a_filtering_router_with_several_addresses_uses_the_plural(self, count):
        found = self.decoded(MODE_FILTER, {'status': READ, 'count': count})

        assert found.source == '{line}; filter table with {count} group addresses. {tunnel}'
        assert found.values['count'] == count

    def test_the_result_is_a_list_of_one_text(self):
        found = forwarding_effect(state(group(READ, {'mode': MODE_BLOCK})))

        assert isinstance(found, list) and len(found) == 1


class TestTexts:
    def test_every_text_of_the_module_has_a_german_translation(self):
        # The texts are built by small helpers; `translated` checks the catalogue entry of each result.
        entries = [group(READ, {'mode': mode}) for mode in (MODE_BLOCK, MODE_FORWARD, MODE_FILTER, 'x')]
        entries += [group(READ, None), group(UNREADABLE, None), group(UNDECLARED, None), 'absent']
        tables = [{'status': READ, 'count': 0}, {'status': READ, 'count': 1}, {'status': READ, 'count': 2},
                  {'status': UNREADABLE}]

        for entry in entries:
            for table in tables:
                assert all(translated(text) for text in forwarding_effect(state(entry, table)))

    def test_the_status_label_of_a_value_that_is_no_status_is_its_text(self):
        assert router_state._status_label(5) == '5'
