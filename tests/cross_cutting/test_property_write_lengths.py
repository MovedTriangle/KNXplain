"""Independent count/length vectors; no padding, truncation or Count inference."""
from fixture_data import current_archive
import asyncio
from pathlib import Path

import pytest

from knxplain.downloads.runtime import PropertyDescription, PropertyDataLengthError
from knxplain.programming.release_gate import inspect_release_evidence, ReleaseBlocked
from knxplain.transport.adapter.management import PreparedRealManagementAdapter


def mcb():
    return PropertyDescription(4, 27, 0, 24, True, 4095, 15, 15)


@pytest.mark.parametrize('count,expected', [(1, 8), (2, 16), (3, 24)])
def test_ten_source_bytes_never_fit_generic08(count, expected):
    raw = bytes.fromhex('00000014003200000000')
    with pytest.raises(PropertyDataLengthError) as error:
        mcb().validate_write_data(raw, count)
    assert error.value.expected_length == expected
    assert error.value.actual_length == 10
    assert error.value.element_size == 8
    assert error.value.count == count


@pytest.mark.parametrize('size,count', [(8, 1), (16, 2), (24, 3)])
def test_correct_lengths_validate_but_do_not_grant_write_authority(size, count):
    assert mcb().validate_write_data(bytes(size), count) == {
        'valid': True, 'property_id': 27, 'pdt': 24, 'count': count,
        'element_size': 8, 'expected_length': size, 'actual_length': size}


@pytest.mark.parametrize('size', [0, 2, 6, 7, 9, 10, 12, 15, 16])
def test_count_one_accepts_only_eight_bytes(size):
    with pytest.raises(PropertyDataLengthError): mcb().validate_write_data(bytes(size), 1)


@pytest.mark.parametrize('count', [0, -1, True, '1', 1.25, 4096])
def test_count_is_not_derived_or_coerced_from_data(count):
    with pytest.raises(ValueError): mcb().validate_write_data(bytes(8), count)


def test_control_directional_width_cannot_be_reused_for_generic08():
    control = PropertyDescription(4, 5, 0, 0, True, 1, 15, 15)
    assert control.width == 1 and control.write_width == 10
    assert control.validate_write_data(bytes.fromhex('01000000000000000000'), 1)['valid']
    assert mcb().width == mcb().write_width == 8
    with pytest.raises(PropertyDataLengthError): mcb().validate_write_data(bytes(10), 1)


def test_archived_recipe_preserves_raw_rejection_and_prepares_eight_byte_wire_values():
    report = inspect_release_evidence(current_archive('1.1.7'))
    assert report['pid27_wire_lengths_valid']
    assert len(report['pid27_recipe']) == 8
    assert [row['start_element'] for row in report['pid27_recipe']] == list(range(1, 9))
    for row in report['pid27_recipe']:
        assert row['count_source'] == 'default_1'
        assert row['raw_wire_length_validation'] == {
            'valid': False, 'reason': 'property_data_length_mismatch', 'property_id': 27,
            'pdt': 24, 'count': 1, 'element_size': 8, 'expected_length': 8, 'actual_length': 10}
        assert row['prepared_write_bytes'] == 8 and row['wire_length_validation']['valid']
        assert len(bytes.fromhex(row['prepared_data_hex'])) == 8
    assert report['prepared_pid27_write_bytes'] == [8] * 8 and not report['download_ready']


def test_valid_preparation_does_not_open_real_transport_or_authorize_writes():
    opened = []
    adapter = PreparedRealManagementAdapter(current_archive('1.1.7'),
                                           lambda: opened.append('transport'))
    with pytest.raises(ReleaseBlocked) as error:
        asyncio.run(adapter.exchange({'service': 'Connect'}))
    assert error.value.report['pid27_wire_lengths_valid'] and not opened
    assert 'USER_WRITE_APPROVAL' in {row['code'] for row in error.value.report['blockers']}
