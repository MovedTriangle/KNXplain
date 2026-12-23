"""The group filter table of a coupler: which group addresses of the devices below it pass."""
from types import SimpleNamespace

import pytest

from configuration.conftest import refused
from knxplain.configuration.table_formats.router import (configured_filter, filter_addresses, filter_applies,
                                                         filter_configuration, format_filter, parse_filter,
                                                         require_coupler_address)
from knxplain.devices.masks.errors import UnsupportedLayout
from knxplain.devices.table_image import TableError


class Project:
    """The part of ProjectModel the filter reads: objects with their device and links, and device addresses."""

    def __init__(self, devices, links):
        self._devices = devices
        self.objects = {f'{device}/{n}': SimpleNamespace(device=device, group_addresses=tuple(groups))
                        for n, (device, groups) in enumerate(links)}

    def individual_address(self, device):
        return self._devices[device]


def project():
    devices = {'line_device': '1.1.4', 'coupler': '1.1.0', 'other_line': '1.2.3', 'other_area': '2.1.1'}
    return Project(devices, [('line_device', ['1/0/1', '0/0/0']), ('line_device', ['1/0/2']),
                             ('coupler', ['3/0/0']), ('other_line', ['1/0/5']), ('other_area', ['2/0/0'])])


class TestFormatFilter:
    def test_bit_address_mod_8_of_byte_address_div_8_is_set(self):
        assert format_filter(frozenset({1, 9, 10}), 2) == bytes((0b10, 0b110))

    def test_address_zero_is_dropped(self):
        assert format_filter(frozenset({0}), 1) == b'\x00'

    def test_the_field_has_the_requested_length(self):
        assert format_filter(frozenset(), 4) == bytes(4)

    def test_an_address_beyond_the_field_is_refused(self):
        with refused(UnsupportedLayout):
            format_filter(frozenset({16}), 2)

    def test_the_last_address_of_the_field_fits(self):
        assert format_filter(frozenset({15}), 2) == b'\x00\x80'

    def test_parsing_reads_the_bits_back(self):
        assert parse_filter(format_filter(frozenset({1, 9, 2047}), 256)) == {1, 9, 2047}


class TestFilterAddresses:
    def test_a_line_coupler_covers_the_devices_of_its_line(self):
        assert filter_addresses(project(), '1.1.0') == {0x0801, 0x0802}

    def test_an_area_coupler_covers_all_lines_of_its_area(self):
        assert filter_addresses(project(), '1.0.0') == {0x0801, 0x0802, 0x0805}

    def test_the_coupler_itself_never_counts(self):
        assert 0x1800 not in filter_addresses(project(), '1.1.0')

    def test_a_coupler_without_devices_below_has_an_empty_filter(self):
        assert filter_addresses(project(), '3.1.0') == frozenset()

    def test_a_device_with_an_unreadable_address_is_skipped(self):
        model = Project({'odd': 'x.y.z'}, [('odd', ['1/0/1'])])

        assert filter_addresses(model, '1.1.0') == frozenset()

    def test_an_invalid_link_is_refused(self):
        model = Project({'device': '1.1.1'}, [('device', ['32/0/0'])])

        with refused(TableError):
            filter_addresses(model, '1.1.0')

    def test_the_configuration_lists_the_sorted_addresses(self):
        assert filter_configuration(project(), '1.0.0') == {'filter': ['1/0/1', '1/0/2', '1/0/5']}


class TestConfiguredFilter:
    def test_the_list_becomes_raw_addresses_without_zero(self):
        assert configured_filter({'filter': ['1/0/1', '0/0/0', '1/0/1']}) == {0x0801}

    @pytest.mark.parametrize('make', [list, lambda: {'filter': ('1/0/1',)}, lambda: {'filter': [], 'more': 1},
                                      dict])
    def test_only_a_dict_with_exactly_the_filter_list_is_accepted(self, make):
        with refused(TableError):
            configured_filter(make())

    @pytest.mark.parametrize('text', ['1/0', 'a/b/c', '1/8/0', None])
    def test_an_invalid_group_address_is_refused(self, text):
        with refused(TableError):
            configured_filter({'filter': [text]})


class TestCouplerAddress:
    @pytest.mark.parametrize('address', ['1.1.0', '1.0.0', '15.15.0'])
    def test_a_line_or_area_coupler_address_is_accepted(self, address):
        require_coupler_address(address)

    @pytest.mark.parametrize('address', ['1.1.1', '1.1', 'a.b.0', ''])
    def test_any_other_address_is_refused(self, address):
        with refused(UnsupportedLayout):
            require_coupler_address(address)


class TestFilterApplies:
    @pytest.mark.parametrize(('use', 'applies'), [(None, True), ({'in_use': 1}, True), ({'in_use': True}, True),
                                                  ({'in_use': 0}, False), ({'in_use': False}, False)])
    def test_only_an_explicit_zero_switches_the_filter_off(self, use, applies):
        assert filter_applies(use) is applies
