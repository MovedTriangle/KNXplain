"""Group object descriptors of System B, flag changes, and the size, priority and flag codes of an object."""
import pytest

from configuration.conftest import ALL_ON, flags, refused
from knxplain.configuration.group_objects import (FLAGS, apply_flag_changes, decode_descriptor, encode_descriptor,
                                                  split_table)
from knxplain.configuration.object_size import pack_flags, priority_code, size_code

# Flag byte bits: update 7, transmit 6, read on init 5, write 4, read 3, communication 2; priority in bits 1..0.
FLAG_VALUES = {'update': 0x80, 'transmit': 0x40, 'read_on_init': 0x20, 'write': 0x10, 'read': 0x08,
               'communication': 0x04}


class TestSizeCode:
    @pytest.mark.parametrize(('size', 'code'), [
        ('1 Bit', 0), ('2 Bit', 1), ('4 Bit', 3), ('7 Bit', 6),
        ('1 Byte', 7), ('2 Bytes', 8), ('3 Bytes', 9), ('4 Bytes', 10), ('6 Bytes', 11), ('8 Bytes', 12),
        ('10 Bytes', 13), ('14 Bytes', 14), ('5 Bytes', 15), ('7 Bytes', 16), ('9 Bytes', 17), ('11 Bytes', 18),
        ('12 Bytes', 19), ('13 Bytes', 20), ('15 Bytes', 21), ('248 Bytes', 254), ('252 Bytes', 255),
        ('LegacyVarData', 15),
    ])
    def test_known_sizes_get_their_knx_code(self, size, code):
        assert size_code(size) == code

    @pytest.mark.parametrize('size', [None, '', '0 Bit', '8 Bit', '0 Bytes', '249 Bytes', '251 Bytes', '253 Bytes',
                                      '1 bit', '2  Bytes', 'one Byte', '1 Bytes extra'])
    def test_missing_or_unknown_sizes_get_code_zero(self, size):
        assert size_code(size) == 0


class TestPriorityCode:
    @pytest.mark.parametrize(('priority', 'code'), [('High', 1), ('Alert', 2), ('Low', 3), (None, 0), ('', 0),
                                                    ('Normal', 0), ('high', 0)])
    def test_priority_names_map_to_two_bit_codes(self, priority, code):
        assert priority_code(priority) == code


class TestPackFlags:
    @pytest.mark.parametrize(('name', 'value'), list(FLAG_VALUES.items()))
    def test_each_flag_has_its_own_bit(self, name, value):
        assert pack_flags(flags(name), None) == value

    def test_all_flags_and_the_priority_fill_the_byte(self):
        assert pack_flags(flags(*ALL_ON), 'Low') == 0xFF

    def test_missing_flags_count_as_off(self):
        assert pack_flags({'write': True}, 'High') == 0x11


class TestDescriptors:
    def test_a_table_splits_into_two_byte_descriptors(self):
        assert split_table(b'\x01\x02\x03\x04') == [b'\x01\x02', b'\x03\x04']

    @pytest.mark.parametrize('make', [lambda: b'\x01', lambda: bytearray(2), lambda: '\x01\x02'])
    def test_a_table_of_odd_length_or_wrong_type_is_refused(self, make):
        with refused():
            split_table(make())

    def test_a_descriptor_decodes_flags_priority_and_value_field_type(self):
        descriptor = decode_descriptor(bytes((0x9E, 0x07)))  # update, write, read, communication; priority 2

        assert descriptor == {'flags': flags('update', 'write', 'read', 'communication'), 'priority': 2,
                              'value_field_type': 7}

    @pytest.mark.parametrize('make', [lambda: b'\x01', lambda: b'\x01\x02\x03', lambda: bytearray(2)])
    def test_a_descriptor_needs_exactly_two_bytes(self, make):
        with refused():
            decode_descriptor(make())

    @pytest.mark.parametrize('on', [(), ALL_ON, ('transmit', 'read_on_init'), ('communication',)])
    @pytest.mark.parametrize(('priority', 'field_type'), [(0, 0), (3, 255), (1, 8)])
    def test_encoding_and_decoding_round_trip(self, on, priority, field_type):
        raw = encode_descriptor(flags(*on), priority, field_type)

        assert decode_descriptor(raw) == {'flags': flags(*on), 'priority': priority, 'value_field_type': field_type}

    def test_the_high_octet_holds_flags_and_priority(self):
        assert encode_descriptor(flags('update', 'communication'), 3, 0x12) == bytes((0x87, 0x12))

    @pytest.mark.parametrize('make', [
        lambda: {name: True for name in FLAGS[:-1]},
        lambda: {**flags(), 'urgent': True},
        lambda: {**flags(), 'read': 1},
    ])
    def test_the_flags_must_be_exactly_the_six_truth_values(self, make):
        with refused():
            encode_descriptor(make(), 0, 0)

    @pytest.mark.parametrize(('priority', 'field_type'), [(4, 0), (-1, 0), (True, 0), (0, 256), (0, -1),
                                                          (0, 1.0), ('1', 0)])
    def test_priority_and_value_field_type_must_be_in_range(self, priority, field_type):
        with refused():
            encode_descriptor(flags(), priority, field_type)


class TestApplyFlagChanges:
    TABLE = bytes((0x9E, 0x07, 0x00, 0x08, 0x47, 0x01))  # objects 1, 2, 3

    def test_only_the_named_flags_of_the_named_object_change(self):
        result = apply_flag_changes(self.TABLE, {2: {'write': True, 'communication': True}})

        assert result[:2] == self.TABLE[:2] and result[4:] == self.TABLE[4:]
        assert decode_descriptor(result[2:4]) == {'flags': flags('write', 'communication'), 'priority': 0,
                                                  'value_field_type': 8}

    def test_priority_and_value_field_type_stay(self):
        result = apply_flag_changes(self.TABLE, {3: {'transmit': False}})

        assert decode_descriptor(result[4:]) == {**decode_descriptor(self.TABLE[4:]),
                                                 'flags': flags('communication')}
        assert decode_descriptor(result[4:])['priority'] == 3

    def test_object_one_is_the_first_descriptor(self):
        result = apply_flag_changes(self.TABLE, {1: {'update': False}})

        assert result[:2] == bytes((0x1E, 0x07)) and result[2:] == self.TABLE[2:]

    def test_no_changes_keep_the_table(self):
        assert apply_flag_changes(self.TABLE, {}) == self.TABLE

    @pytest.mark.parametrize('number', [0, 4, -1, '1', True])
    def test_the_object_must_be_in_the_table(self, number):
        with refused():
            apply_flag_changes(self.TABLE, {number: {'read': True}})

    @pytest.mark.parametrize('make', [dict, lambda: {'urgent': True}, lambda: {'read': 1}])
    def test_only_known_flags_with_truth_values_can_change(self, make):
        with refused():
            apply_flag_changes(self.TABLE, {1: make()})
