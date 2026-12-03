"""Independent CRC check vectors; no update of protected normative expectations."""
from fixture_data import current_archive
import binascii
from pathlib import Path

import pytest

from knxplain.configuration.crc import crc16_ccitt_aug, crc16_ccitt_augmented_register, convention_evidence
from knxplain.programming.release_gate import inspect_release_evidence


@pytest.mark.parametrize('data,expected', [(b'', 0x1d0f), (b'A', 0x9479),
    (b'123456789', 0xe5cc), (b'A'*256, 0xe938), (bytes(range(256)), 0x3c8e)])
def test_fixed_aug_vectors_in_independent_direct_and_serial_forms(data, expected):
    assert crc16_ccitt_aug(data) == expected
    assert crc16_ccitt_augmented_register(data) == expected


def test_all_single_byte_values_have_equivalent_conventions():
    for value in range(256):
        data = bytes([value])
        assert crc16_ccitt_aug(data) == crc16_ccitt_augmented_register(data)


def test_appending_bytes_to_direct_hqx_is_a_different_operation():
    raw = b'123456789'
    assert crc16_ccitt_augmented_register(raw) == 0xe5cc
    assert binascii.crc_hqx(b'\x00\x00' + raw, 0xffff) == crc16_ccitt_aug(raw)


@pytest.mark.parametrize('routine', [crc16_ccitt_aug, crc16_ccitt_augmented_register])
def test_implementations_do_not_expose_mixable_init_and_augmentation_flags(routine):
    with pytest.raises(TypeError): routine(b'123456789', init=0xffff)
    with pytest.raises(TypeError): routine(b'123456789', augment=True)
    with pytest.raises(TypeError): routine('123456789')



def test_release_gate_keeps_algorithms_and_device_scope_separate():
    report = inspect_release_evidence(current_archive('1.1.7'))
    assert report['crc_algorithm_conventions']['direct_aug']['check'] == 'e5cc'
    assert report['selected_execution_crc'] is None and not report['real_profile_ready']
    assert report['pid27_wire_lengths_valid']
    assert report['mcb_lifecycle']['crc_owner'] == 'device_on_loaded'
    assert not report['mcb_lifecycle']['host_crc_required_before_write']
    assert not report['download_ready'] and not report['written']
