"""System B group object descriptors (Resources Table 87) and flag changes on a table."""
from fixture_data import current_archive
import pytest

from knxplain.configuration.group_objects import (FLAGS, FLAG_MASK, apply_flag_changes, decode_descriptor,
                                                  encode_descriptor, split_table)
from knxplain.devices.profile import DeviceProfile

NONE = {name: False for name in FLAGS}


def only(*names):
    return {name: name in names for name in FLAGS}


def test_descriptor_bits_follow_table_87():
    assert decode_descriptor(bytes.fromhex('5700')) == {
        'flags': only('transmit', 'write', 'communication'), 'priority': 3, 'value_field_type': 0}
    assert decode_descriptor(bytes.fromhex('4f08')) == {
        'flags': only('transmit', 'read', 'communication'), 'priority': 3, 'value_field_type': 8}
    assert decode_descriptor(bytes.fromhex('0000'))['flags'] == NONE
    for name, bit in {'update': 15, 'transmit': 14, 'read_on_init': 13, 'write': 12, 'read': 11, 'communication': 10}.items():
        assert decode_descriptor((1 << bit).to_bytes(2, 'big'))['flags'] == only(name)


def test_golden_vector_keeps_priority_and_value_field_type():
    flags = only('communication', 'read', 'write', 'transmit')
    assert encode_descriptor(flags, 3, 0x51) == bytes.fromhex('5f51')
    assert decode_descriptor(bytes.fromhex('0351')) == {'flags': NONE, 'priority': 3, 'value_field_type': 0x51}
    with pytest.raises(ValueError):
        encode_descriptor({'communication': True}, 0, 0)


def test_every_possible_descriptor_round_trips():
    for word in range(0x10000):
        raw = word.to_bytes(2, 'big')
        parts = decode_descriptor(raw)
        assert encode_descriptor(parts['flags'], parts['priority'], parts['value_field_type']) == raw



@pytest.mark.parametrize('raw', [b'', b'\x00', b'\x00\x00\x00', 'x', None])
def test_a_descriptor_needs_exactly_two_bytes(raw):
    with pytest.raises(ValueError):
        decode_descriptor(raw)


@pytest.mark.parametrize('flags,priority,vft', [
    ({**NONE, 'extra': True}, 0, 0), ({'read': True}, 0, 0), ({**NONE, 'read': 1}, 0, 0),
    (NONE, 4, 0), (NONE, -1, 0), (NONE, True, 0), (NONE, 0, 256), (NONE, 0, -1)])
def test_encoding_rejects_unknown_incomplete_or_out_of_range_values(flags, priority, vft):
    with pytest.raises(ValueError):
        encode_descriptor(flags, priority, vft)


def test_table_splits_into_two_byte_elements_and_rejects_odd_lengths():
    assert split_table(bytes.fromhex('57000000')) == [bytes.fromhex('5700'), bytes.fromhex('0000')]
    assert split_table(b'') == []
    with pytest.raises(ValueError):
        split_table(b'\x00\x00\x00')


def test_flag_changes_touch_only_the_named_flags_of_the_named_objects():
    table = bytes.fromhex('5700' '0000' '4f08' '1307')
    changed = apply_flag_changes(table, {1: {'read': True, 'transmit': False}, 3: {'communication': False}})
    assert changed == bytes.fromhex('1f00' '0000' '4b08' '1307')
    assert len(changed) == len(table)
    assert apply_flag_changes(table, {2: {'communication': False}}) == table


def test_object_numbers_start_at_one():
    table = bytes.fromhex('00000000')
    assert apply_flag_changes(table, {1: {'write': True}}) == bytes.fromhex('10000000')
    assert apply_flag_changes(table, {2: {'write': True}}) == bytes.fromhex('00001000')


@pytest.mark.parametrize('number', [0, 3, -1, '1', True], ids=['zero', 'beyond_the_table', 'negative', 'text', 'boolean'])
def test_object_numbers_must_exist(number):
    with pytest.raises(ValueError):
        apply_flag_changes(bytes.fromhex('00000000'), {number: {'write': True}})


@pytest.mark.parametrize('wanted', [{}, {'bogus': True}, {'write': 1}, {'write': None}])
def test_only_known_flags_with_truth_values_may_change(wanted):
    with pytest.raises(ValueError):
        apply_flag_changes(bytes.fromhex('0000'), {1: wanted})


def test_priority_and_value_field_type_survive_every_flag_change():
    table = bytes.fromhex('130a')
    changed = apply_flag_changes(table, {1: {name: True for name in FLAGS}})
    parts = decode_descriptor(changed)
    assert parts['priority'] == 3 and parts['value_field_type'] == 0x0a and all(parts['flags'].values())
    assert apply_flag_changes(changed, {1: {name: False for name in FLAGS}}) == bytes.fromhex('030a')


def test_real_reading_of_a_system_b_device_decodes_and_reproduces_its_bytes():
    profile = DeviceProfile.from_archive(current_archive('1.1.7'))
    table = bytes.fromhex(profile.snapshot['group_object_table']['data_hex'])
    elements = split_table(table)
    assert len(elements) == profile.snapshot['group_object_table']['count']
    enabled = [i + 1 for i, e in enumerate(elements) if decode_descriptor(e)['flags']['communication']]
    linked = sorted({number for number, _ in profile.snapshot['tables']['links']})
    assert enabled == linked
    assert b''.join(encode_descriptor(**{'flags': d['flags'], 'priority': d['priority'],
                                         'value_field_type': d['value_field_type']})
                    for d in map(decode_descriptor, elements)) == table
    assert apply_flag_changes(table, {n: {'communication': True} for n in enabled}) == table
