"""Router group filter table: bit field, project scope of a coupler and ETS `GroupFilterTableUse` rule (synthetic data)."""
import pytest
from coupler_fixtures import linked_project as _model

from knxplain.configuration.table_formats.router import (configured_filter, filter_addresses, filter_applies,
                                                        filter_configuration, format_filter, parse_filter)
from knxplain.devices.masks.errors import UnsupportedLayout
from knxplain.devices.table_image import TableError, parse_group_address


def _numbers(*texts: str) -> frozenset[int]:
    return frozenset(parse_group_address(text) for text in texts)


def test_roundtrip_keeps_the_bytes_of_a_filter_table():
    raw = bytes([0b0000_0110, 0, 0xFF, 0, 0, 0x80, 0, 0b1000_0001])
    assert format_filter(parse_filter(raw), len(raw)) == raw


def test_group_address_zero_is_never_set():
    assert parse_filter(b'\x01\x00') == frozenset()
    assert format_filter(frozenset({0, 9}), 2) == b'\x00\x02'


def test_bit_is_group_address_mod_8_in_byte_group_address_div_8():
    assert parse_filter(b'\x00\x00\x04') == frozenset({18})
    assert format_filter(frozenset({18}), 3) == b'\x00\x00\x04'


def test_group_address_beyond_the_table_length_is_rejected():
    with pytest.raises(UnsupportedLayout, match='Gruppenadresse'):
        format_filter(frozenset({16}), 2)
    assert format_filter(frozenset({15}), 2) == b'\x00\x80'


def test_line_coupler_takes_only_devices_of_its_line():
    model = _model({'1.1.1': ['1/0/1'], '1.1.2': ['1/0/2', '1/0/1'], '1.2.1': ['1/0/3'], '1.10.1': ['1/0/4'],
                    '2.1.1': ['1/0/5'], '1.1.0': ['1/0/6']})
    assert filter_addresses(model, '1.1.0') == _numbers('1/0/1', '1/0/2')


def test_area_coupler_takes_all_lines_of_its_area():
    model = _model({'1.1.1': ['1/0/1'], '1.2.1': ['1/0/3'], '1.10.1': ['1/0/4'], '2.1.1': ['1/0/5'],
                    '1.1.0': ['1/0/6'], '1.0.0': ['1/0/7']})
    assert filter_addresses(model, '1.0.0') == _numbers('1/0/1', '1/0/3', '1/0/4')


def test_group_address_zero_of_a_project_link_is_dropped():
    assert filter_addresses(_model({'1.1.1': ['0/0/0', '0/0/9']}), '1.1.0') == _numbers('0/0/9')


@pytest.mark.parametrize('text', ['1/0', 'x/0/1', '32/0/1'])
def test_an_invalid_project_group_address_is_a_table_error(text):
    with pytest.raises(TableError, match='Ungültige Gruppenadresse'):
        filter_addresses(_model({'1.1.1': [text]}), '1.1.0')


@pytest.mark.parametrize('configuration', [{'filter': [5]}, {'filter': '1/0/1'}, {'links': [], 'flags': {}}])
def test_a_malformed_coupler_configuration_is_a_table_error(configuration):
    with pytest.raises(TableError, match='Kopplerkonfiguration|Ungültige Gruppenadresse'):
        configured_filter(configuration)


def test_the_filter_configuration_lists_the_group_addresses_below_the_coupler():
    model = _model({'1.1.1': ['1/0/2'], '1.1.2': ['1/0/1'], '1.2.1': ['1/0/3']})
    assert filter_configuration(model, '1.1.0') == {'filter': ['1/0/1', '1/0/2']}


@pytest.mark.parametrize('address', ['1.1.1', '1.1', 'x.1.0'])
def test_a_device_address_is_no_coupler_address(address):
    with pytest.raises(UnsupportedLayout, match='Kopplera'):
        filter_addresses(_model({'1.1.1': ['1/0/1']}), address)


@pytest.mark.parametrize('use, expected', [
    (None, True), ({'raw': '01', 'in_use': True}, True), ({'raw': '00', 'in_use': False}, False)])
def test_filter_table_is_skipped_only_when_the_use_value_is_zero(use, expected):
    assert filter_applies(use) is expected
