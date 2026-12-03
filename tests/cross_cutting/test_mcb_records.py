"""Lossless parsing is separate from supported CRC ranges and authorization."""
from fixture_data import current_archive
import copy
import hashlib
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from knxplain.downloads.candidate import archive_input
from knxplain.diagnostics.download_reference import crc_observations
from knxplain.configuration.mcb import MCBRecord, parse_mcb_records


def test_fields_and_unknown_bits_survive_without_reencoding():
    raw = bytes.fromhex('1122334485a6beef')
    record, = parse_mcb_records(raw, count=1)
    assert record.size == 0x11223344
    assert record.crc_control == 0x85
    assert record.reserved_control_bits == 0x84
    assert record.mutable_after_load is True
    assert (record.read_level, record.write_level) == (10, 6)
    assert record.crc16 == 0xbeef
    assert record.raw == raw
    with pytest.raises(FrozenInstanceError):
        record.raw = bytes(8)


def test_table_preserves_order_and_zero_size_without_inventing_addresses():
    raw = bytes.fromhex('0000001400321234000000000043abcd')
    records = parse_mcb_records(raw, count=2)
    assert [record.size for record in records] == [20, 0]
    assert [record.crc16 for record in records] == [0x1234, 0xabcd]
    assert b''.join(record.raw for record in records) == raw
    assert all(not hasattr(record, 'address') for record in records)


@pytest.mark.parametrize('raw,count', [
    (bytes(10), 1), (bytes(7), 1), (bytes(9), 1),
    (bytes(16), 1), (bytes(8), 2), (b'', 0),
    (bytes(8), True), (bytes(8), 1.0), (bytes(8), -1),
])
def test_no_truncation_padding_count_coercion_or_header_removal(raw, count):
    with pytest.raises(ValueError):
        parse_mcb_records(raw, count=count)


@pytest.mark.parametrize('raw', [bytearray(8), memoryview(bytes(8)), '00' * 8, None])
def test_mutable_or_implicitly_converted_input_is_rejected(raw):
    with pytest.raises(TypeError):
        parse_mcb_records(raw, count=1)
    with pytest.raises(TypeError):
        MCBRecord(raw)


def test_reserved_control_bit_is_preserved_by_parser_but_rejected_by_analyzer():
    image, _ = archive_input(current_archive('1.1.7'))
    capture = image['source_snapshot']['load_properties'][0]
    before = capture['before']
    raw = bytearray.fromhex(before['data_hex'])
    raw[4] |= 0x80
    before.update(data_hex=raw.hex(), sha256=hashlib.sha256(raw).hexdigest())
    capture['after'] = copy.deepcopy(before)
    records = parse_mcb_records(bytes(raw), count=before['count'])
    assert records[0].reserved_control_bits == 0x80
    assert b''.join(record.raw for record in records) == bytes(raw)
    with pytest.raises(ValueError, match='Invalid MCB range/control'):
        crc_observations(image)
