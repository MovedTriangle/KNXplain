"""CRC conventions, the segment checksum check and the eight-octet MCB records (PID 27)."""
import binascii

import pytest

from configuration.conftest import refused
from knxplain.configuration.crc import (convention_evidence, crc16_ccitt_aug, crc16_ccitt_augmented_register,
                                        crc16_ccitt_false)
from knxplain.configuration.errors import ConfigurationReadError
from knxplain.configuration.layout import validate_segment_crc
from knxplain.configuration.mcb import MCBRecord, parse_mcb_records

CHECK = b'123456789'


class TestCrcConventions:
    def test_ccitt_false_has_its_published_check_value(self):
        assert crc16_ccitt_false(CHECK) == 0x29B1

    def test_aug_ccitt_has_its_published_check_value(self):
        assert crc16_ccitt_aug(CHECK) == 0xE5CC

    def test_the_serial_augmented_register_has_the_aug_check_value(self):
        assert crc16_ccitt_augmented_register(CHECK) == 0xE5CC

    @pytest.mark.parametrize('data', [b'', b'A', b'\x00\xff', bytes(range(256)), b'\x80' * 3])
    def test_direct_and_serial_aug_forms_agree(self, data):
        assert crc16_ccitt_aug(data) == crc16_ccitt_augmented_register(data)

    def test_the_empty_input_returns_the_initial_value_of_each_direct_form(self):
        assert (crc16_ccitt_false(b''), crc16_ccitt_aug(b'')) == (0xFFFF, 0x1D0F)

    @pytest.mark.parametrize('function', [crc16_ccitt_false, crc16_ccitt_aug, crc16_ccitt_augmented_register])
    @pytest.mark.parametrize('make', [bytearray, bytes.decode, memoryview])
    def test_only_immutable_bytes_are_accepted(self, function, make):
        with pytest.raises(TypeError):
            function(make(b'1'))


class TestConventionEvidence:
    def test_every_vector_shows_matching_aug_forms(self):
        evidence = convention_evidence()

        assert evidence['vectors'] and all(v['equivalent_forms_match'] for v in evidence['vectors'])

    def test_vectors_hold_the_values_of_each_convention(self):
        vector = next(v for v in convention_evidence()['vectors'] if v['data_hex'] == CHECK.hex())

        assert vector['length'] == 9
        assert vector['direct_init_ffff'] == '29b1'
        assert vector['direct_init_1d0f'] == vector['serial_init_ffff_augmented_16_bits'] == 'e5cc'
        assert vector['direct_ffff_on_data_plus_two_zero_bytes'] == f'{binascii.crc_hqx(CHECK + bytes(2), 0xffff):04x}'

    def test_appending_zero_bytes_is_not_the_serial_augmentation(self):
        vectors = convention_evidence()['vectors']

        assert any(v['direct_ffff_on_data_plus_two_zero_bytes'] != v['serial_init_ffff_augmented_16_bits']
                   for v in vectors)

    def test_no_execution_crc_is_selected_or_proven(self):
        evidence = convention_evidence()

        assert evidence['selected_execution_crc'] is None
        assert evidence['execution_crc_changed'] is False
        assert evidence['actual_input_prefix_proven'] is False
        assert evidence['pid27_input_binding_proven'] is False


class TestSegmentCrc:
    def test_a_matching_size_and_checksum_passes(self):
        raw = b'\x01\x02\x03'

        validate_segment_crc(raw, {'size': 3, 'crc16': crc16_ccitt_false(raw)})

    def test_a_wrong_checksum_is_refused(self):
        with refused():
            validate_segment_crc(b'\x01\x02\x03', {'size': 3, 'crc16': 0})

    def test_a_wrong_size_is_refused_although_the_checksum_matches(self):
        raw = b'\x01\x02\x03'

        with refused():
            validate_segment_crc(raw, {'size': 4, 'crc16': crc16_ccitt_false(raw)})


class TestMcbRecord:
    RAW = bytes.fromhex('00012345' '01' 'a3' 'beef')

    def test_the_fields_are_read_big_endian_from_their_octets(self):
        record = MCBRecord(self.RAW)

        assert record.size == 0x12345
        assert record.crc_control == 1
        assert (record.read_level, record.write_level) == (0xA, 0x3)
        assert record.crc16 == 0xBEEF

    @pytest.mark.parametrize(('control', 'mutable', 'reserved'), [(0x00, False, 0), (0x01, True, 0),
                                                                   (0xFE, False, 0xFE), (0xFF, True, 0xFE)])
    def test_bit_zero_marks_mutable_and_the_other_bits_stay_reserved(self, control, mutable, reserved):
        record = MCBRecord(self.RAW[:4] + bytes((control,)) + self.RAW[5:])

        assert (record.mutable_after_load, record.reserved_control_bits) == (mutable, reserved)

    @pytest.mark.parametrize('length', [0, 7, 9])
    def test_a_record_needs_exactly_eight_octets(self, length):
        with refused():
            MCBRecord(bytes(length))

    def test_a_mutable_byte_buffer_is_refused(self):
        with pytest.raises(TypeError):
            MCBRecord(bytearray(8))


class TestParseMcbRecords:
    def test_each_eight_octets_become_one_record_in_order(self):
        records = parse_mcb_records(bytes(range(16)), count=2)

        assert [r.raw for r in records] == [bytes(range(8)), bytes(range(8, 16))]

    def test_a_zero_sized_record_stays_inspectable(self):
        (record,) = parse_mcb_records(bytes(8), count=1)

        assert record.size == 0

    @pytest.mark.parametrize('count', [0, -1, True, 1.0, '1'])
    def test_the_count_must_be_a_positive_integer(self, count):
        with refused():
            parse_mcb_records(bytes(8), count=count)

    @pytest.mark.parametrize(('length', 'count'), [(8, 2), (16, 1), (12, 1)])
    def test_the_length_must_match_the_count(self, length, count):
        with refused():
            parse_mcb_records(bytes(length), count=count)

    def test_a_mutable_byte_buffer_is_refused(self):
        with pytest.raises(TypeError):
            parse_mcb_records(bytearray(8), count=1)


class TestConfigurationReadError:
    def test_it_is_a_value_error_that_keeps_its_evidence(self):
        error = ConfigurationReadError('failed', {'address': '1.1.4'}, details={'step': 'tables'})

        assert isinstance(error, ValueError)
        assert (str(error), error.snapshot, error.details) == ('failed', {'address': '1.1.4'}, {'step': 'tables'})

    def test_evidence_is_optional(self):
        error = ConfigurationReadError('failed')

        assert (error.snapshot, error.details) == (None, None)
