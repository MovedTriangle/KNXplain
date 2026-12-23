"""Runtime metadata of a download: property descriptions, the PID 56 capacity probe, wait timing and the profile
contract of a mask with property-mapped LSMs."""
import asyncio
import dataclasses

import pytest

from configuration.conftest import make_app, refused
from downloads.ids import safe_id
from downloads.resource_images import edit_resource, property_app, relative_app
from downloads.runtime_fakes import (NEGATIVE, ProbeCall, compare_step, configuration, declare_step, description_bytes,
                                     image_of, interface_object, load_pair, load_step, never, profile_app,
                                     property_step, relative_step, resource_xml, set_rights, short_pause,
                                     standard_objects, with_configurations)
from knxplain.downloads.runtime import (CapacityProbe, CapacityProbeStatus, PropertyDataLengthError,
                                        PropertyDescription, WaitPolicy, probe_pid56, profile_contract,
                                        snapshot_identity)
from knxplain.transport.apdu import APDUError, PropertyAccessError, PropertyDescriptionProblem

FIXED_WIDTHS = {0: 1, 1: 1, 2: 1, 3: 2, 4: 2, 5: 2, 6: 3, 7: 3, 8: 4, 9: 4, 10: 4, 11: 8, 12: 10, 13: 3, 14: 5,
                15: 8, 48: 2, 49: 6, 50: 1, 51: 1, 52: 2, 53: 1, 54: 1} | {n: n - 16 for n in range(17, 37)}
UNSUPPORTED_PDTS = (16, 37, 38, 47, 55, 56, 60, 62, 63)


def described(**changes):
    values = {'object_index': 1, 'property_id': 2, 'property_index': 3, 'pdt': 4, 'writable': True, 'max_count': 5,
              'read_level': 15, 'write_level': 15} | changes
    return PropertyDescription(**values)


class TestPropertyDataLengthError:
    def make(self):
        return PropertyDataLengthError(11, 4, 3, 2, 5)

    def test_it_is_an_apdu_error(self):
        assert isinstance(self.make(), APDUError)

    def test_it_keeps_its_fields_and_computes_the_expected_length(self):
        error = self.make()

        assert (error.property_id, error.pdt, error.count) == (11, 4, 3)
        assert (error.element_size, error.actual_length, error.expected_length) == (2, 5, 6)

    def test_the_dictionary_names_the_mismatch(self):
        assert self.make().as_dict() == {
            'valid': False, 'reason': 'property_data_length_mismatch', 'property_id': 11, 'pdt': 4, 'count': 3,
            'element_size': 2, 'expected_length': 6, 'actual_length': 5}

    def test_the_message_names_the_property_and_both_lengths(self):
        text = str(self.make())

        assert '11' in text and '6' in text and '5' in text


class TestParseDescription:
    def test_every_field_is_read_from_its_position(self):
        raw = description_bytes(obj=9, pid=8, index=7, pdt=6, writable=True, count=5, read=4, write=3)

        assert PropertyDescription.parse(raw) == PropertyDescription(9, 8, 7, 6, True, 5, 4, 3)

    def test_a_read_only_property_is_not_writable(self):
        assert PropertyDescription.parse(description_bytes(writable=False)).writable is False

    def test_the_writable_flag_is_a_bool(self):
        assert PropertyDescription.parse(description_bytes(writable=True)).writable is True

    def test_the_datatype_uses_six_bits(self):
        assert PropertyDescription.parse(description_bytes(pdt=63)).pdt == 63

    def test_the_legacy_array_bit_is_ignored(self):
        parsed = PropertyDescription.parse(description_bytes(pdt=4, legacy_bit=True))

        assert parsed.pdt == 4 and parsed.writable is False

    def test_the_count_is_big_endian_over_two_bytes(self):
        assert PropertyDescription.parse(description_bytes(count=0x0102)).max_count == 0x0102

    def test_the_count_may_use_twelve_bits(self):
        assert PropertyDescription.parse(description_bytes(count=4095)).max_count == 4095

    @pytest.mark.parametrize('high', [0x10, 0x20, 0x40, 0x80, 0xf0])
    def test_reserved_bits_of_the_capacity_are_refused(self, high):
        raw = bytearray(description_bytes(count=1))
        raw[4] = high

        with pytest.raises(APDUError):
            PropertyDescription.parse(bytes(raw))

    def test_the_access_levels_are_the_two_nibbles_of_the_last_byte(self):
        parsed = PropertyDescription.parse(description_bytes(read=0xA, write=0x5))

        assert (parsed.read_level, parsed.write_level) == (10, 5)

    @pytest.mark.parametrize('raw', [b'', b'\x00' * 6, b'\x00' * 8, bytearray(description_bytes()), None, 'x' * 7],
                             ids=safe_id)
    def test_anything_but_seven_bytes_is_refused(self, raw):
        with pytest.raises(APDUError):
            PropertyDescription.parse(raw)

    def test_a_negative_description_is_a_translated_description_problem(self):
        with refused(PropertyDescriptionProblem):
            PropertyDescription.parse(NEGATIVE)

    def test_the_legacy_bit_may_stand_in_a_negative_description(self):
        raw = bytes([0, 56, 0, 0x40, 0, 0, 0])

        with refused(PropertyDescriptionProblem):
            PropertyDescription.parse(raw)

    @pytest.mark.parametrize('raw', [bytes([0, 56, 0, 0x80, 0, 0, 0]), bytes([0, 56, 0, 0x04, 0, 0, 0]),
                                     bytes([0, 56, 0, 0x01, 0, 0, 0]), bytes([0, 56, 0, 0, 0, 0, 0x01]),
                                     bytes([0, 56, 0, 0, 0, 0, 0x10])], ids=safe_id)
    def test_a_negative_description_with_other_metadata_is_a_plain_protocol_error(self, raw):
        with pytest.raises(APDUError) as caught:
            PropertyDescription.parse(raw)

        assert not isinstance(caught.value, PropertyDescriptionProblem)

    def test_the_description_is_immutable(self):
        with pytest.raises(dataclasses.FrozenInstanceError):
            described().pdt = 1


class TestWidth:
    @pytest.mark.parametrize(('pdt', 'width'), sorted(FIXED_WIDTHS.items()))
    def test_every_supported_datatype_has_its_octet_width(self, pdt, width):
        assert described(pdt=pdt).width == width

    @pytest.mark.parametrize('pdt', UNSUPPORTED_PDTS)
    def test_a_variable_or_unknown_datatype_has_no_width(self, pdt):
        with pytest.raises(APDUError):
            described(pdt=pdt).width

    def test_the_generic_datatypes_take_their_number_as_width(self):
        assert [described(pdt=n).width for n in (17, 24, 36)] == [1, 8, 20]

    @pytest.mark.parametrize(('pdt', 'width'), [(0, 10), (24, 8), (4, 2), (51, 1), (11, 8)])
    def test_only_the_control_datatype_is_written_with_ten_bytes(self, pdt, width):
        assert described(pdt=pdt).write_width == width

    def test_an_unsupported_datatype_has_no_write_width(self):
        with pytest.raises(APDUError):
            described(pdt=37).write_width


class TestValidateWriteData:
    def test_a_payload_of_count_times_width_is_valid(self):
        result = described(pdt=4, max_count=8).validate_write_data(b'\x00' * 6, 3)

        assert result == {'valid': True, 'property_id': 2, 'pdt': 4, 'count': 3, 'element_size': 2,
                          'expected_length': 6, 'actual_length': 6}

    def test_the_control_datatype_takes_ten_bytes_per_element(self):
        result = described(pdt=0, max_count=2).validate_write_data(b'\x00' * 20, 2)

        assert result['element_size'] == 10 and result['expected_length'] == 20

    @pytest.mark.parametrize('data', [b'\x00' * 5, b'\x00' * 7, b''], ids=safe_id)
    def test_a_payload_of_another_length_raises_the_length_error(self, data):
        with pytest.raises(PropertyDataLengthError) as caught:
            described(pdt=4, max_count=8).validate_write_data(data, 3)

        assert caught.value.as_dict()['actual_length'] == len(data)
        assert caught.value.expected_length == 6 and caught.value.element_size == 2
        assert (caught.value.property_id, caught.value.pdt, caught.value.count) == (2, 4, 3)

    @pytest.mark.parametrize('data', [bytearray(b'\x00\x00'), 'ab', memoryview(b'\x00\x00'), None, [0, 0]],
                             ids=safe_id)
    def test_a_payload_that_is_no_bytes_is_refused(self, data):
        with pytest.raises(APDUError) as caught:
            described(pdt=4, max_count=8).validate_write_data(data, 1)

        assert not isinstance(caught.value, PropertyDataLengthError)

    def test_a_bytes_subclass_is_refused(self):
        class Raw(bytes):
            pass

        with pytest.raises(APDUError):
            described(pdt=4, max_count=8).validate_write_data(Raw(b'\x00\x00'), 1)

    def test_the_count_may_reach_the_maximum(self):
        assert described(pdt=2, max_count=4).validate_write_data(b'\x00' * 4, 4)['count'] == 4

    @pytest.mark.parametrize('count', [0, 5, -1, True, 1.0, '1'], ids=safe_id)
    def test_a_count_outside_one_to_the_maximum_is_refused(self, count):
        with pytest.raises(APDUError) as caught:
            described(pdt=2, max_count=4).validate_write_data(b'\x00', count)

        assert not isinstance(caught.value, PropertyDataLengthError)

    def test_a_count_of_zero_is_refused_even_for_an_empty_payload(self):
        with pytest.raises(APDUError):
            described(pdt=2, max_count=4).validate_write_data(b'', 0)

    def test_a_count_above_the_maximum_is_refused_even_for_a_fitting_payload(self):
        with pytest.raises(APDUError):
            described(pdt=2, max_count=4).validate_write_data(b'\x00' * 5, 5)


class TestAuthorize:
    def test_a_read_inside_the_capacity_and_level_passes(self):
        assert described(max_count=5, read_level=3).authorize(1, 5, level=3) is None

    def test_the_default_level_is_the_highest(self):
        assert described(read_level=15).authorize(1, 1) is None

    def test_a_property_with_a_lower_read_level_needs_a_lower_default_level(self):
        with pytest.raises(PropertyAccessError):
            described(read_level=14).authorize(1, 1)

    def test_a_session_level_above_the_read_level_is_refused(self):
        with pytest.raises(PropertyAccessError):
            described(read_level=3).authorize(1, 1, level=4)

    def test_a_session_level_equal_to_the_read_level_is_allowed(self):
        assert described(read_level=3).authorize(1, 1, level=3) is None

    def test_a_write_uses_the_write_level_not_the_read_level(self):
        with pytest.raises(PropertyAccessError):
            described(read_level=15, write_level=2).authorize(1, 1, write=True, level=3)

    def test_a_read_uses_the_read_level_not_the_write_level(self):
        with pytest.raises(PropertyAccessError):
            described(read_level=2, write_level=15).authorize(1, 1, level=3)

    def test_a_write_at_the_write_level_passes(self):
        assert described(write_level=2).authorize(1, 1, write=True, level=2) is None

    def test_a_write_to_a_property_that_is_not_writable_is_refused_by_the_description(self):
        with pytest.raises(APDUError) as caught:
            described(writable=False).authorize(1, 1, write=True, level=0)

        assert not isinstance(caught.value, PropertyAccessError)

    def test_a_read_of_a_property_that_is_not_writable_passes(self):
        assert described(writable=False).authorize(1, 1, level=0) is None

    def test_an_unknown_level_allows_a_read(self):
        assert described(read_level=0).authorize(1, 1, level=None) is None

    def test_an_unknown_level_never_shows_a_write_right(self):
        with pytest.raises(PropertyAccessError):
            described(write_level=15).authorize(1, 1, write=True, level=None)

    def test_the_end_of_the_range_may_equal_the_capacity(self):
        assert described(max_count=5).authorize(3, 3) is None

    def test_a_range_past_the_capacity_is_refused(self):
        with pytest.raises(APDUError):
            described(max_count=5).authorize(3, 4)

    def test_the_start_may_be_zero(self):
        assert described(max_count=5).authorize(0, 5) is None

    def test_a_start_of_4095_is_the_last_one(self):
        assert described(max_count=4095).authorize(4095, 1) is None

    def test_the_largest_count_with_start_zero_is_4096(self):
        assert described(max_count=4095).authorize(0, 4096) is None

    @pytest.mark.parametrize(('start', 'count'), [(4096, 1), (-1, 1), (0, 0), (0, 4097), (0, -1), (True, 1), (0, True),
                                                  (1.0, 1), (0, 1.0)], ids=safe_id)
    def test_a_start_or_count_outside_the_logical_range_is_refused(self, start, count):
        with pytest.raises(APDUError):
            described(max_count=4095).authorize(start, count)

    def test_a_refused_start_is_no_access_error(self):
        with pytest.raises(APDUError) as caught:
            described(max_count=4095).authorize(4096, 1)

        assert not isinstance(caught.value, PropertyAccessError)


class TestCapacityProbeTypes:
    def test_the_statuses_have_their_text_values(self):
        assert [s.value for s in CapacityProbeStatus] == [
            'present', 'description_problem', 'access_denied', 'timeout', 'disconnected', 'protocol_error',
            'unsupported_value']

    def test_a_status_equals_its_text(self):
        assert CapacityProbeStatus.PRESENT == 'present'

    def test_a_probe_without_value_and_detail_has_defaults(self):
        probe = CapacityProbe(CapacityProbeStatus.TIMEOUT)

        assert probe.value is None and probe.detail == ''

    def test_a_probe_is_immutable(self):
        with pytest.raises(dataclasses.FrozenInstanceError):
            CapacityProbe(CapacityProbeStatus.PRESENT).value = 1


def probe(call, **keywords):
    return asyncio.run(probe_pid56(call, **({'timeout': 1} | keywords)))


class TestProbePid56:
    def test_the_description_and_the_first_element_are_requested(self):
        call = ProbeCall()

        probe(call)

        assert call.requests == [
            ('Description', {'object_index': 0, 'property_id': 56}),
            ('ReadProperty', {'object_index': 0, 'property_id': 56, 'start_index': 1, 'count': 1,
                              'element_width': 2})]

    def test_a_value_inside_the_range_is_present(self):
        assert probe(ProbeCall(value=b'\x00\x6e')) == CapacityProbe(CapacityProbeStatus.PRESENT, 110)

    @pytest.mark.parametrize('number', [15, 16, 253, 254])
    def test_the_limits_of_a_normal_management_apdu_are_present(self, number):
        result = probe(ProbeCall(value=number.to_bytes(2, 'big')))

        assert result.status is CapacityProbeStatus.PRESENT and result.value == number and result.detail == ''

    @pytest.mark.parametrize('number', [0, 1, 14, 255, 256, 0xffff])
    def test_a_value_outside_fifteen_to_254_is_unsupported(self, number):
        result = probe(ProbeCall(value=number.to_bytes(2, 'big')))

        assert result.status is CapacityProbeStatus.UNSUPPORTED_VALUE
        assert result.value == number and result.detail

    def test_the_value_is_read_big_endian(self):
        assert probe(ProbeCall(value=b'\x01\x00')).value == 256

    def test_a_negative_description_is_a_description_problem_with_its_text(self):
        result = probe(ProbeCall(NEGATIVE))

        assert result.status is CapacityProbeStatus.DESCRIPTION_PROBLEM and result.value is None
        assert result.detail

    def test_no_value_is_read_after_a_negative_description(self):
        call = ProbeCall(NEGATIVE)

        probe(call)

        assert [service for service, _ in call.requests] == ['Description']

    def test_an_insufficient_level_is_access_denied(self):
        call = ProbeCall(description_bytes(read=3))

        result = probe(call, level=4)

        assert result.status is CapacityProbeStatus.ACCESS_DENIED and result.detail
        assert [service for service, _ in call.requests] == ['Description']

    def test_the_level_of_the_description_is_enough(self):
        result = probe(ProbeCall(description_bytes(read=3)), level=3)

        assert result.status is CapacityProbeStatus.PRESENT

    def test_the_default_level_is_the_highest(self):
        assert probe(ProbeCall(description_bytes(read=15))).status is CapacityProbeStatus.PRESENT

    def test_a_property_that_needs_a_lower_level_than_the_default_is_denied(self):
        assert probe(ProbeCall(description_bytes(read=14))).status is CapacityProbeStatus.ACCESS_DENIED

    def test_an_unknown_level_reads_anyway(self):
        result = probe(ProbeCall(description_bytes(read=0)), level=None)

        assert result.status is CapacityProbeStatus.PRESENT

    def test_the_description_of_another_property_is_a_protocol_error(self):
        result = probe(ProbeCall(description_bytes(pid=57)))

        assert result.status is CapacityProbeStatus.PROTOCOL_ERROR and result.detail

    def test_the_description_of_another_object_is_a_protocol_error(self):
        assert probe(ProbeCall(description_bytes(obj=1))).status is CapacityProbeStatus.PROTOCOL_ERROR

    @pytest.mark.parametrize('raw', [description_bytes()[:6], description_bytes() + b'\x00', b'', 'text', None,
                                     bytearray(description_bytes())], ids=safe_id)
    def test_a_description_that_is_no_seven_bytes_is_a_protocol_error(self, raw):
        assert probe(ProbeCall(raw)).status is CapacityProbeStatus.PROTOCOL_ERROR

    def test_a_datatype_other_than_unsigned_int_is_a_protocol_error(self):
        assert probe(ProbeCall(description_bytes(pdt=2))).status is CapacityProbeStatus.PROTOCOL_ERROR

    @pytest.mark.parametrize('count', [2, 5, 4095])
    def test_a_capacity_of_more_than_one_element_is_a_protocol_error(self, count):
        assert probe(ProbeCall(description_bytes(count=count))).status is CapacityProbeStatus.PROTOCOL_ERROR

    @pytest.mark.parametrize('value', [b'', b'\x00', b'\x00\x0f\x00', 'ab', None, bytearray(b'\x00\x0f')],
                             ids=safe_id)
    def test_a_value_that_is_no_two_bytes_is_a_protocol_error(self, value):
        assert probe(ProbeCall(value=value)).status is CapacityProbeStatus.PROTOCOL_ERROR

    @pytest.mark.parametrize(('error', 'status'), [
        (PropertyDescriptionProblem('negative'), CapacityProbeStatus.DESCRIPTION_PROBLEM),
        (PropertyAccessError('level'), CapacityProbeStatus.ACCESS_DENIED),
        (TimeoutError('late'), CapacityProbeStatus.TIMEOUT),
        (ConnectionError('gone'), CapacityProbeStatus.DISCONNECTED),
        (ConnectionResetError('reset'), CapacityProbeStatus.DISCONNECTED),
        (APDUError('bad'), CapacityProbeStatus.PROTOCOL_ERROR),
        (ValueError('bad'), CapacityProbeStatus.PROTOCOL_ERROR),
    ])
    def test_an_error_of_the_call_gives_the_status_of_its_kind_and_keeps_its_text(self, error, status):
        for service in ('Description', 'ReadProperty'):
            call = ProbeCall()
            call.answers[service] = error

            result = probe(call)

            assert result == CapacityProbe(status, detail=str(error))

    def test_an_error_of_another_kind_is_not_caught(self):
        call = ProbeCall()
        call.answers['Description'] = KeyError('boom')

        with pytest.raises(KeyError):
            probe(call)

    def test_a_call_that_does_not_answer_in_time_is_a_timeout(self):
        call = ProbeCall()
        call.answers['Description'] = never

        result = probe(call, timeout=0.05)

        assert result.status is CapacityProbeStatus.TIMEOUT

    def test_the_timeout_covers_the_second_call_too(self):
        call = ProbeCall()
        call.answers['ReadProperty'] = never

        assert probe(call, timeout=0.05).status is CapacityProbeStatus.TIMEOUT

    def test_a_call_that_needs_a_little_time_still_finishes(self):
        call = ProbeCall()
        call.answers['Description'] = short_pause

        assert probe(call, timeout=5).status is CapacityProbeStatus.PRESENT

    def test_an_integer_timeout_is_allowed(self):
        assert probe(ProbeCall(), timeout=3).status is CapacityProbeStatus.PRESENT

    @pytest.mark.parametrize('timeout', [0, -1, 0.0, -0.5, float('nan'), float('inf'), float('-inf'), True, False, None,
                                         '1', b'1'], ids=safe_id)
    def test_an_invalid_timeout_is_refused_before_any_call(self, timeout):
        call = ProbeCall()

        with pytest.raises(APDUError):
            probe(call, timeout=timeout)

        assert call.requests == []

    @pytest.mark.parametrize('level', [16, -1, 255, True, 1.5, '3'], ids=safe_id)
    def test_an_invalid_level_is_refused_before_any_call(self, level):
        call = ProbeCall()

        with pytest.raises(APDUError):
            probe(call, level=level)

        assert call.requests == []

    @pytest.mark.parametrize('level', [0, 15, None])
    def test_the_levels_zero_fifteen_and_unknown_are_valid(self, level):
        assert probe(ProbeCall(description_bytes(read=15)), level=level).status is CapacityProbeStatus.PRESENT

    def test_a_timeout_error_inside_the_call_is_also_a_timeout(self):
        call = ProbeCall()
        call.answers['ReadProperty'] = TimeoutError('inner')

        assert probe(call).detail == 'inner'


class TestWaitPolicy:
    def test_the_defaults_wait_thirty_seconds_in_steps_of_a_tenth(self):
        policy = WaitPolicy()

        assert (policy.timeout, policy.interval, policy.max_polls) == (30.0, 0.1, 4096)

    @pytest.mark.parametrize(('timeout', 'normative'), [(30, True), (30.0, True), (30.01, True), (29.99, False),
                                                        (1, False), (600, True)])
    def test_a_deadline_of_at_least_thirty_seconds_is_the_normative_one(self, timeout, normative):
        assert WaitPolicy(timeout=timeout).normative_transition_deadline is normative

    def test_the_values_are_kept(self):
        policy = WaitPolicy(timeout=2, interval=0.5, max_polls=7)

        assert (policy.timeout, policy.interval, policy.max_polls) == (2, 0.5, 7)

    @pytest.mark.parametrize('bad', [0, -1, 0.0, float('nan'), float('inf'), True, None, '1'], ids=safe_id)
    def test_an_invalid_timeout_is_refused(self, bad):
        with pytest.raises(APDUError):
            WaitPolicy(timeout=bad)

    @pytest.mark.parametrize('bad', [0, -1, 0.0, float('nan'), float('inf'), True, None, '1'], ids=safe_id)
    def test_an_invalid_interval_is_refused(self, bad):
        with pytest.raises(APDUError):
            WaitPolicy(interval=bad)

    @pytest.mark.parametrize('polls', [1, 2, 10000])
    def test_the_poll_limit_may_be_one_to_ten_thousand(self, polls):
        assert WaitPolicy(max_polls=polls).max_polls == polls

    @pytest.mark.parametrize('polls', [0, -1, 10001, True, 1.0, None, '5'], ids=safe_id)
    def test_a_poll_limit_outside_the_range_is_refused(self, polls):
        with pytest.raises(APDUError):
            WaitPolicy(max_polls=polls)

    def test_the_policy_is_immutable(self):
        with pytest.raises(dataclasses.FrozenInstanceError):
            WaitPolicy().timeout = 1


class TestSnapshotIdentity:
    def snapshot(self, **program):
        return {'mask': '07B0', 'program': {'manufacturer': 0x0083, 'number': 0x0B5E, 'version': 0x0B} | program}

    def test_the_identity_is_mask_manufacturer_number_and_version(self):
        assert snapshot_identity(self.snapshot()) == bytes.fromhex('07b0' '0083' '0b5e' '0b')

    def test_the_mask_is_read_as_hex(self):
        assert snapshot_identity(self.snapshot() | {'mask': '0020'})[:2] == b'\x00\x20'

    def test_the_numbers_are_two_bytes_big_endian_and_the_version_one_byte(self):
        identity = snapshot_identity(self.snapshot(manufacturer=0x0102, number=0x0304, version=0x05))

        assert identity == bytes([0x07, 0xb0, 1, 2, 3, 4, 5])

    def test_the_identity_has_seven_bytes(self):
        assert len(snapshot_identity(self.snapshot())) == 7

    @pytest.mark.parametrize('program', [{'manufacturer': 0x10000}, {'number': 0x10000}, {'version': 256},
                                         {'version': -1}], ids=safe_id)
    def test_a_number_that_does_not_fit_its_width_is_refused(self, program):
        with pytest.raises((OverflowError, ValueError)):
            snapshot_identity(self.snapshot(**program))


def contract(resources, *steps, declared=(), runtime=False, objects=None, features=None):
    extra = {} if features is None else {'features': features}
    app = profile_app(*resources, objects=standard_objects(*declared) if objects is None else objects, **extra)
    return profile_contract(app, image_of(*steps), runtime_compares=runtime)


def lsm_contract(*pair_resources, ref=4):
    return contract(list(pair_resources), load_step(ref))


class TestProfileModel:
    def test_a_mask_with_one_configuration_and_the_lsm_feature_gives_a_contract(self):
        assert contract([], )['lsms'] == []

    def test_a_mask_without_a_current_configuration_is_refused(self):
        app = with_configurations(configuration(legacy='1'))

        with pytest.raises(APDUError):
            profile_contract(app, image_of())

    def test_a_mask_without_any_configuration_is_refused(self):
        app = with_configurations()

        with pytest.raises(APDUError):
            profile_contract(app, image_of())

    def test_two_current_configurations_are_ambiguous(self):
        app = with_configurations(configuration(), configuration())

        with pytest.raises(APDUError):
            profile_contract(app, image_of())

    def test_a_legacy_configuration_next_to_the_current_one_is_ignored(self):
        app = with_configurations(configuration(legacy='1', features=''), configuration())

        assert profile_contract(app, image_of())['lsms'] == []

    def test_a_mask_without_the_lsm_mapping_feature_is_refused(self):
        with pytest.raises(APDUError):
            contract([], features='')

    def test_a_feature_with_value_zero_is_refused(self):
        with pytest.raises(APDUError):
            contract([], features='<Feature Name="PropertyMappedLsms" Value="0"/>')

    def test_a_feature_without_value_is_refused(self):
        with pytest.raises(APDUError):
            contract([], features='<Feature Name="PropertyMappedLsms"/>')

    def test_the_feature_of_another_name_does_not_count(self):
        with pytest.raises(APDUError):
            contract([], features='<Feature Name="VerifyMode" Value="1"/>')

    def test_two_lsm_mapping_features_are_ambiguous(self):
        feature = '<Feature Name="PropertyMappedLsms" Value="1"/>'

        with pytest.raises(APDUError):
            contract([], features=feature + feature)

    def test_other_features_next_to_it_are_allowed(self):
        features = '<Feature Name="VerifyMode" Value="1"/><Feature Name="PropertyMappedLsms" Value="1"/>'

        assert contract([], features=features)['lsms'] == []

    def test_the_contract_names_the_crc_owner_and_the_master_data_hash(self):
        app = profile_app()
        app.master_data_sha256 = 'abc123'

        result = profile_contract(app, image_of())

        assert result == {'types': {}, 'lsms': [], 'properties': {}, 'mcb_crc_owner': 'device_on_loaded',
                          'master_data_sha256': 'abc123'}

    def test_a_bundled_system_b_mask_gives_a_contract(self):
        image = image_of(load_step(4), property_step('LdCtrlCompareProp', 4, 13))

        result = profile_contract(make_app('MV-07B0'), image)

        assert result['properties'] == {(4, 1): {'pdt': 4, 'width': 2}, (4, 5): {'pdt': 0, 'width': 1},
                                        (4, 13): {'pdt': 21, 'width': 5}}
        assert result['types'] == {4: 3}


class TestLsmProperties:
    def test_a_load_event_gives_the_state_and_control_entries_of_its_lsm(self):
        result = lsm_contract(*load_pair(4))

        assert result['lsms'] == [4]
        assert result['properties'] == {(4, 1): {'pdt': 4, 'width': 2}, (4, 5): {'pdt': 0, 'width': 1}}
        assert result['types'] == {4: 3}

    def test_the_lsms_are_sorted_and_unique(self):
        resources = load_pair(4) + load_pair(2, 'Association')

        result = contract(resources, load_step(4), load_step(2, index=1), load_step(4, 'LdCtrlLoadCompleted', 2))

        assert result['lsms'] == [2, 4] and list(result['types']) == [2, 4]

    def test_an_operation_without_load_event_names_no_lsm(self):
        step = {'operation': 'LdCtrlLoad', 'index': 0, 'attributes': {'LsmIdx': '4'}}

        assert contract(load_pair(4), step)['lsms'] == []

    def test_an_lsm_that_the_mask_does_not_know_is_refused(self):
        with pytest.raises(APDUError):
            contract(load_pair(7), load_step(7))

    def test_an_lsm_without_resources_is_refused(self):
        with pytest.raises(APDUError):
            contract([], load_step(4))

    def test_the_control_of_the_lsm_may_sit_at_another_object_of_the_device(self):
        result = contract(load_pair(3, device=7), load_step(3))

        assert result['properties'][3, 5] == {'pdt': 0, 'width': 1}

    def test_a_control_without_the_load_control_flavour_is_found_at_the_object_of_the_lsm(self):
        resources = load_pair(4, control_flavour=None)

        assert lsm_contract(*resources)['lsms'] == [4]

    @pytest.mark.parametrize('changes', [
        'control_length=9', 'control_length=11', 'status_length=0', 'status_length=2',
        'control_write=None', 'control_write=Manufacturer', 'status_read=None', 'status_read=Configuration',
        'control_start=4', 'status_start=4'])
    def test_a_pair_that_differs_from_the_normative_one_is_refused(self, changes):
        key, value = changes.split('=')

        with pytest.raises(APDUError):
            lsm_contract(*load_pair(4, **{key: value}))

    def test_both_starts_must_be_zero_even_when_they_are_equal(self):
        with pytest.raises(APDUError):
            lsm_contract(*load_pair(4, control_start='8', status_start='8'))

    def test_two_controls_are_ambiguous(self):
        with pytest.raises(APDUError):
            lsm_contract(*load_pair(4), resource_xml('OtherLoadControl', 4, 5, 10, 'None', 'Configuration'))

    def test_two_statuses_are_ambiguous(self):
        with pytest.raises(APDUError):
            lsm_contract(*load_pair(4), resource_xml('OtherLoadStatus', 4, 5, 1))

    def test_a_pair_without_status_is_refused(self):
        with pytest.raises(APDUError):
            lsm_contract(load_pair(4)[0])

    def test_a_pair_without_control_is_refused(self):
        with pytest.raises(APDUError):
            lsm_contract(load_pair(4)[1])

    def test_a_resource_that_only_begins_with_the_name_is_no_control(self):
        resources = [resource_xml('LoadControlApplication', 4, 5, 10, 'None', 'Configuration'),
                     resource_xml('LoadStatusApplication', 4, 5, 1)]

        with pytest.raises(APDUError):
            lsm_contract(*resources)

    def test_a_control_and_a_status_of_the_same_name_suffix_may_have_any_prefix(self):
        resources = [resource_xml('XLoadControl', 4, 5, 10, 'None', 'Configuration'),
                     resource_xml('YLoadStatus', 4, 5, 1)]

        assert lsm_contract(*resources)['lsms'] == [4]

    def test_the_pair_of_another_property_does_not_count(self):
        resources = [resource_xml('ApplicationLoadControl', 4, 6, 10, 'None', 'Configuration'),
                     resource_xml('ApplicationLoadStatus', 4, 6, 1)]

        with pytest.raises(APDUError):
            lsm_contract(*resources)

    def test_the_status_may_be_read_by_the_runtime_only(self):
        with pytest.raises(APDUError):
            lsm_contract(*load_pair(4, status_read='Manufacturer'))


class TestObjectTypes:
    def test_the_contract_names_only_the_types_of_the_involved_objects(self):
        result = contract(load_pair(4), load_step(4))

        assert result['types'] == {4: 3}

    def test_an_object_that_only_a_property_request_names_is_involved(self):
        resources = [resource_xml('Stamp', 1, 27, 8, 'Runtime', 'None')]

        result = contract(resources, compare_step(1, 27, '00' * 8), declared=[(1, 27, 'PDT_GENERIC_08')])

        assert result['types'] == {1: 1}

    def test_every_involved_object_gets_the_type_entry(self):
        result = contract([resource_xml('Stamp', 1, 27, 8, 'Runtime', 'None')] + load_pair(4), load_step(4),
                          compare_step(1, 27, '00' * 8), declared=[(1, 27, 'PDT_GENERIC_08')])

        assert result['properties'][1, 1] == {'pdt': 4, 'width': 2}
        assert result['properties'][4, 1] == {'pdt': 4, 'width': 2}

    def test_an_object_that_the_plan_does_not_touch_has_no_type_entry(self):
        result = contract(load_pair(4), load_step(4))

        assert (2, 1) not in result['properties'] and (0, 1) not in result['properties']

    def test_a_resource_of_the_type_entry_is_not_replaced(self):
        resources = [resource_xml('Kind', 4, 1, 1, 'Runtime', 'None')]

        result = contract(resources, compare_step(4, 1, '03'), declared=[(4, 1, 'PDT_UNSIGNED_CHAR')])

        assert result['properties'][4, 1] == {'pdt': 2, 'width': 1}

    def test_equal_object_types_get_occurrence_numbers_of_the_involved_objects(self):
        objects = [interface_object(0, 0), interface_object(1, 3), interface_object(2, 3), interface_object(3, 3)]
        resources = load_pair(1) + load_pair(3, 'Third')

        result = contract(resources, load_step(1), load_step(3, index=1), objects=objects)

        assert result['occurrences'] == {1: 0, 3: 2}

    def test_without_equal_object_types_there_are_no_occurrences(self):
        assert 'occurrences' not in contract(load_pair(4), load_step(4))

    def test_the_object_types_come_from_the_mask(self):
        assert profile_contract(make_app('MV-07B0'), image_of(load_step(3)))['types'] == {3: 9}


def props(*resources, steps, declared=(), runtime=False):
    return contract(list(resources), *steps, declared=declared, runtime=runtime)['properties']


class TestStampProperty:
    resource = resource_xml('Stamp', 1, 27, 8, 'Runtime', 'None')
    step = compare_step(1, 27, '00' * 8)

    def test_a_stamp_is_a_generic_eight_octet_property(self):
        result = props(self.resource, steps=[self.step], declared=[(1, 27, 'PDT_GENERIC_08')])

        assert result[1, 27] == {'pdt': 24, 'width': 8}

    @pytest.mark.parametrize('changes', ['length=7', 'length=9', 'read=None', 'read=Configuration',
                                         'write=Configuration', 'write=Manufacturer'])
    def test_a_stamp_resource_that_differs_is_refused(self, changes):
        key, value = changes.split('=')
        values = {'length': 8, 'read': 'Runtime', 'write': 'None', key: value}

        with pytest.raises(APDUError):
            props(resource_xml('Stamp', 1, 27, **values), steps=[self.step], declared=[(1, 27, 'PDT_GENERIC_08')])

    def test_a_stamp_without_declaration_is_refused(self):
        with pytest.raises(APDUError):
            props(self.resource, steps=[self.step])

    def test_a_stamp_with_another_declared_datatype_is_refused(self):
        with pytest.raises(APDUError):
            props(self.resource, steps=[self.step], declared=[(1, 27, 'PDT_GENERIC_07')])


class TestKnownProperties:
    @pytest.mark.parametrize(('pid', 'width', 'pdt'), [(12, 2, 4), (78, 6, 22), (13, 5, 21)])
    def test_the_normative_properties_have_their_fixed_width_and_datatype(self, pid, width, pdt):
        resource = resource_xml('Prop', 0, pid, width, 'Runtime', 'Configuration')

        result = props(resource, steps=[compare_step(0, pid, '00' * width)])

        assert result[0, pid] == {'pdt': pdt, 'width': width}

    @pytest.mark.parametrize('pid', [12, 78, 13])
    def test_a_resource_of_another_width_is_refused(self, pid):
        with pytest.raises(APDUError):
            props(resource_xml('Prop', 0, pid, 3, 'Runtime', 'Configuration'), steps=[compare_step(0, pid, '000000')])

    @pytest.mark.parametrize('pid', [12, 78, 13])
    def test_a_resource_that_the_runtime_cannot_read_is_refused(self, pid):
        width = {12: 2, 78: 6, 13: 5}[pid]

        with pytest.raises(APDUError):
            props(resource_xml('Prop', 0, pid, width, 'None', 'Configuration'), steps=[compare_step(0, pid, '00')])

    def test_the_program_id_must_be_writable_by_configuration(self):
        with pytest.raises(APDUError):
            props(resource_xml('ApplicationId', 4, 13, 5, 'Runtime', 'None'), steps=[compare_step(4, 13, '00' * 5)])

    @pytest.mark.parametrize('write', ['None', 'Manufacturer', 'Configuration'])
    def test_the_write_right_of_the_other_known_properties_is_not_checked(self, write):
        resource = resource_xml('Manufacturer', 0, 12, 2, 'Runtime', write)

        assert props(resource, steps=[compare_step(0, 12, '0083')])[0, 12] == {'pdt': 4, 'width': 2}

    def test_a_relative_operation_needs_the_pointer_of_its_object(self):
        resource = resource_xml('Pointer', 4, 7, 4, 'Runtime', 'None')

        result = props(resource, steps=[relative_step(4)], declared=[(4, 7, 'PDT_UNSIGNED_LONG')])

        assert result[4, 7] == {'pdt': 9, 'width': 4}

    @pytest.mark.parametrize('name', ['LdCtrlWriteRelMem', 'LdCtrlCompareRelMem', 'LdCtrlLoadImageRelMem'])
    def test_each_relative_operation_requires_the_pointer(self, name):
        with pytest.raises(APDUError):
            props(steps=[relative_step(4, name)])

    def test_an_absolute_memory_operation_requires_no_pointer(self):
        step = {'operation': 'LdCtrlWriteMem', 'index': 0, 'attributes': {'ObjIdx': '4'}}

        assert props(steps=[step]) == {}

    def test_the_pointer_without_declaration_is_refused(self):
        with pytest.raises(APDUError):
            props(resource_xml('Pointer', 4, 7, 4, 'Runtime', 'None'), steps=[relative_step(4)])

    def test_the_pointer_with_another_declared_datatype_is_refused(self):
        with pytest.raises(APDUError):
            props(resource_xml('Pointer', 4, 7, 4, 'Runtime', 'None'), steps=[relative_step(4)],
                  declared=[(4, 7, 'PDT_UNSIGNED_INT')])

    def test_the_pointer_must_be_four_octets_wide(self):
        with pytest.raises(APDUError):
            props(resource_xml('Pointer', 4, 7, 2, 'Runtime', 'None'), steps=[relative_step(4)],
                  declared=[(4, 7, 'PDT_UNSIGNED_INT')])

    def test_the_pointer_must_be_readable_at_runtime(self):
        with pytest.raises(APDUError):
            props(resource_xml('Pointer', 4, 7, 4, 'None', 'None'), steps=[relative_step(4)],
                  declared=[(4, 7, 'PDT_UNSIGNED_LONG')])


class TestDeclaredDatatypeOfAResource:
    def resource(self, **changes):
        values = {'length': 1, 'read': 'Runtime', 'write': 'Configuration'} | changes
        return resource_xml('Setting', 0, 54, **values)

    def test_the_declared_datatype_gives_the_datatype_and_the_resource_gives_the_width(self):
        result = props(self.resource(), steps=[compare_step(0, 54, '01')], declared=[(0, 54, 'PDT_UNSIGNED_CHAR')])

        assert result[0, 54] == {'pdt': 2, 'width': 1}

    def test_a_wider_datatype_needs_a_resource_of_that_width(self):
        result = props(self.resource(length=2), steps=[compare_step(0, 54, '0001')],
                       declared=[(0, 54, 'PDT_UNSIGNED_INT')])

        assert result[0, 54] == {'pdt': 4, 'width': 2}

    def test_a_property_without_declaration_is_refused(self):
        with pytest.raises(APDUError):
            props(self.resource(), steps=[compare_step(0, 54, '01')])

    def test_a_token_that_is_no_datatype_is_refused(self):
        with pytest.raises(APDUError):
            props(self.resource(), steps=[compare_step(0, 54, '01')], declared=[(0, 54, 'PDT_NOT_A_TYPE')])

    def test_a_datatype_of_another_width_than_the_resource_is_refused(self):
        with pytest.raises(APDUError):
            props(self.resource(length=2), steps=[compare_step(0, 54, '0001')],
                  declared=[(0, 54, 'PDT_UNSIGNED_CHAR')])

    def test_a_datatype_without_fixed_width_is_refused(self):
        with pytest.raises(APDUError):
            props(self.resource(), steps=[compare_step(0, 54, '01')], declared=[(0, 54, 'PDT_REFERENCE')])

    def test_a_resource_that_the_runtime_cannot_read_is_refused(self):
        with pytest.raises(APDUError):
            props(self.resource(read='None'), steps=[compare_step(0, 54, '01')],
                  declared=[(0, 54, 'PDT_UNSIGNED_CHAR')])

    def test_a_property_that_the_plan_writes_must_be_writable_by_configuration(self):
        with pytest.raises(APDUError):
            props(self.resource(write='None'), steps=[property_step('LdCtrlWriteProp', 0, 54)],
                  declared=[(0, 54, 'PDT_UNSIGNED_CHAR')])

    @pytest.mark.parametrize('write', ['None', 'Manufacturer', 'Configuration'])
    def test_a_property_that_the_plan_only_compares_needs_no_write_right(self, write):
        result = props(self.resource(write=write), steps=[compare_step(0, 54, '01')],
                       declared=[(0, 54, 'PDT_UNSIGNED_CHAR')])

        assert result[0, 54]['pdt'] == 2

    def test_a_write_of_another_property_of_the_object_does_not_count(self):
        result = props(self.resource(write='None'), resource_xml('Other', 0, 55, 1, 'Runtime', 'Configuration'),
                       steps=[compare_step(0, 54, '01'), property_step('LdCtrlWriteProp', 0, 55, 1)],
                       declared=[(0, 54, 'PDT_UNSIGNED_CHAR'), (0, 55, 'PDT_UNSIGNED_CHAR')])

        assert result[0, 54]['width'] == 1

    def test_a_write_of_the_same_property_at_another_object_does_not_count(self):
        result = props(self.resource(write='None'), resource_xml('Other', 1, 54, 1, 'Runtime', 'Configuration'),
                       steps=[compare_step(0, 54, '01'), property_step('LdCtrlWriteProp', 1, 54, 1)],
                       declared=[(0, 54, 'PDT_UNSIGNED_CHAR'), (1, 54, 'PDT_UNSIGNED_CHAR')])

        assert result[0, 54]['width'] == 1

    def test_only_a_write_property_operation_counts_as_a_write(self):
        result = props(self.resource(write='None'), steps=[property_step('LdCtrlLoadImageProp', 0, 54)],
                       declared=[(0, 54, 'PDT_UNSIGNED_CHAR')])

        assert result[0, 54]['pdt'] == 2

    def test_a_write_step_without_property_request_is_no_write(self):
        step = {'operation': 'LdCtrlWriteProp', 'index': 1, 'attributes': {}}

        result = props(self.resource(write='None'), steps=[compare_step(0, 54, '01'), step],
                       declared=[(0, 54, 'PDT_UNSIGNED_CHAR')])

        assert result[0, 54]['pdt'] == 2

    def test_a_group_acknowledge_table_is_a_bitset_of_one_octet_per_element(self):
        resource = resource_xml('GroupAcknowledgeTable', 1, 60, 0, 'Runtime', 'Configuration')

        result = props(resource, steps=[property_step('LdCtrlWriteProp', 1, 60)], declared=[(1, 60, 'PDT_BITSET8')])

        assert result[1, 60] == {'pdt': 51, 'width': 1}

    @pytest.mark.parametrize('changes', ['read=None', 'write=None', 'write=Manufacturer'])
    def test_an_acknowledge_table_with_other_rights_is_refused(self, changes):
        key, value = changes.split('=')
        values = {'read': 'Runtime', 'write': 'Configuration', key: value}
        resource = resource_xml('GroupAcknowledgeTable', 1, 60, 0, **values)

        with pytest.raises(APDUError):
            props(resource, steps=[compare_step(1, 60, '00')], declared=[(1, 60, 'PDT_BITSET8')])

    def test_an_acknowledge_table_needs_the_bitset_declaration(self):
        resource = resource_xml('GroupAcknowledgeTable', 1, 60, 0, 'Runtime', 'Configuration')

        with pytest.raises(APDUError):
            props(resource, steps=[compare_step(1, 60, '00')], declared=[(1, 60, 'PDT_UNSIGNED_CHAR')])

    def test_an_acknowledge_table_without_declaration_is_refused(self):
        resource = resource_xml('GroupAcknowledgeTable', 1, 60, 0, 'Runtime', 'Configuration')

        with pytest.raises(APDUError):
            props(resource, steps=[compare_step(1, 60, '00')])


class TestResourceSelection:
    stamp = ('Stamp', 1, 27, 8, 'Runtime', 'None')

    def test_a_property_without_resource_and_declaration_is_refused(self):
        with pytest.raises(APDUError):
            props(steps=[property_step('LdCtrlWriteProp', 0, 54)])

    def test_two_resources_of_one_property_are_ambiguous(self):
        resources = [resource_xml('A', 0, 12, 2, 'Runtime', 'None'), resource_xml('B', 0, 12, 2, 'Runtime', 'None')]

        with pytest.raises(APDUError):
            props(*resources, steps=[compare_step(0, 12, '0083')])

    def test_a_resource_that_does_not_start_at_zero_is_refused(self):
        with pytest.raises(APDUError):
            props(resource_xml('A', 0, 12, 2, 'Runtime', 'None', start='2'), steps=[compare_step(0, 12, '0083')])

    def test_a_resource_without_start_address_starts_at_zero(self):
        result = props(resource_xml('A', 0, 12, 2, 'Runtime', 'None', start=None), steps=[compare_step(0, 12, '0083')])

        assert result[0, 12]['width'] == 2

    def test_a_resource_of_an_object_that_the_mask_does_not_know_is_refused(self):
        with pytest.raises(APDUError):
            props(resource_xml('A', 9, 12, 2, 'Runtime', 'None'), steps=[compare_step(9, 12, '0083')])

    @pytest.mark.parametrize('access', ['local', 'local2', '', None])
    def test_a_resource_without_remote_access_does_not_exist_for_the_plan(self, access):
        with pytest.raises(APDUError):
            props(resource_xml('A', 0, 12, 2, 'Runtime', 'None', access=access), steps=[compare_step(0, 12, '0083')])

    def test_the_remote_token_may_stand_among_others(self):
        result = props(resource_xml('A', 0, 12, 2, 'Runtime', 'None', access='local remote'),
                       steps=[compare_step(0, 12, '0083')])

        assert result[0, 12]['width'] == 2

    @pytest.mark.parametrize('part', ['location', 'kind', 'rights'])
    def test_a_resource_without_location_type_or_rights_does_not_exist_for_the_plan(self, part):
        resource = resource_xml('A', 0, 12, 2, 'Runtime', 'None', **{part: False})

        with pytest.raises(APDUError):
            props(resource, steps=[compare_step(0, 12, '0083')])

    def test_a_resource_without_object_reference_is_skipped(self):
        resources = [resource_xml('Loose', None, 12, 2, 'Runtime', 'None'),
                     resource_xml('A', 0, 12, 2, 'Runtime', 'None')]

        assert props(*resources, steps=[compare_step(0, 12, '0083')])[0, 12]['width'] == 2

    def test_a_resource_in_the_property_space_does_not_count_for_an_indexed_mask(self):
        with pytest.raises(APDUError):
            props(resource_xml('A', 0, 12, 2, 'Runtime', 'None', space='Property'), steps=[compare_step(0, 12, '00')])

    def test_a_resource_in_another_space_does_not_count(self):
        with pytest.raises(APDUError):
            props(resource_xml('A', 0, 12, 2, 'Runtime', 'None', space='StandardMemory'),
                  steps=[compare_step(0, 12, '00')])

    def test_a_resource_in_the_system_property_space_counts(self):
        result = props(resource_xml('A', 0, 12, 2, 'Runtime', 'None', space='SystemProperty'),
                       steps=[compare_step(0, 12, '0083')])

        assert result[0, 12]['width'] == 2

    def test_the_other_objects_of_the_plan_are_checked_too(self):
        resources = [resource_xml('A', 0, 12, 2, 'Runtime', 'None')]

        with pytest.raises(APDUError):
            props(*resources, steps=[compare_step(0, 12, '0083'), compare_step(0, 78, '00' * 6, index=1)])


class TestDeclaredInThePlan:
    def declare(self, token='PDT_UNSIGNED_INT', **changes):
        return declare_step(4, 60, token, **changes)

    def write(self, index=1):
        return property_step('LdCtrlWriteProp', 4, 60, index)

    def test_a_declared_property_needs_no_resource(self):
        result = props(steps=[self.declare(), self.write()])

        assert result[4, 60] == {'pdt': 4, 'width': 2}

    def test_the_declared_datatype_decides_pdt_and_width(self):
        assert props(steps=[self.declare('PDT_UNSIGNED_LONG'), self.write()])[4, 60] == {'pdt': 9, 'width': 4}

    def test_the_resource_wins_over_a_declaration_when_the_mask_lists_the_property(self):
        resource = resource_xml('Manufacturer', 4, 60, 2, 'Runtime', 'Configuration')

        result = props(resource, steps=[declare_step(4, 60, 'PDT_UNSIGNED_CHAR'), compare_step(4, 60, '0001', index=1)],
                       declared=[(4, 60, 'PDT_UNSIGNED_INT')])

        assert result[4, 60] == {'pdt': 4, 'width': 2}

    def test_a_declared_control_property_is_refused(self):
        with pytest.raises(APDUError):
            props(steps=[self.declare('PDT_CONTROL'), self.write()])

    def test_a_declared_property_that_is_not_writable_cannot_be_written(self):
        with pytest.raises(APDUError):
            props(steps=[self.declare(writable=False), self.write()])

    def test_a_declared_property_that_is_not_writable_can_be_compared(self):
        result = props(steps=[self.declare(writable=False), compare_step(4, 60, '0001', index=1)])

        assert result[4, 60]['pdt'] == 4

    def test_a_declared_property_that_is_writable_can_be_written(self):
        assert props(steps=[self.declare(writable=True), self.write()])[4, 60]['pdt'] == 4

    def test_a_write_of_another_property_does_not_ask_for_the_write_right(self):
        result = props(resource_xml('Other', 4, 61, 1, 'Runtime', 'Configuration'),
                       steps=[self.declare(writable=False), compare_step(4, 60, '0001', index=1),
                              property_step('LdCtrlWriteProp', 4, 61, 2)],
                       declared=[(4, 61, 'PDT_UNSIGNED_CHAR')])

        assert result[4, 60]['pdt'] == 4

    def test_the_same_declaration_twice_is_allowed(self):
        assert props(steps=[self.declare(), self.declare(index=1), self.write(2)])[4, 60]['pdt'] == 4

    def test_a_declaration_that_changes_the_datatype_is_refused(self):
        with pytest.raises(APDUError):
            props(steps=[self.declare('PDT_UNSIGNED_INT'), self.declare('PDT_UNSIGNED_LONG', index=1), self.write(2)])

    def test_the_last_declaration_of_a_datatype_decides_whether_it_is_writable(self):
        with pytest.raises(APDUError):
            props(steps=[self.declare(writable=True), self.declare(writable=False, index=1), self.write(2)])

    def test_a_declaration_of_an_object_that_the_mask_does_not_know_is_refused(self):
        with pytest.raises(ValueError):
            props(steps=[declare_step(9, 60, 'PDT_UNSIGNED_INT'), property_step('LdCtrlWriteProp', 9, 60, 1)])

    def test_a_declaration_without_plan_use_gives_no_entry(self):
        assert (4, 60) not in props(steps=[self.declare()])


class TestRuntimeCompares:
    def test_without_the_first_programming_flag_an_unlisted_comparison_is_refused(self):
        with pytest.raises(APDUError):
            props(steps=[compare_step(0, 66, '01020304')])

    def test_a_comparison_of_a_property_that_the_mask_does_not_list_is_described_at_runtime(self):
        result = props(steps=[compare_step(0, 66, '01020304', count=2)], runtime=True)

        assert result[0, 66] == {'pdt': None, 'width': 2, 'runtime': True}

    def test_the_width_is_the_data_length_per_element(self):
        assert props(steps=[compare_step(0, 66, '0102030405060708')], runtime=True)[0, 66]['width'] == 8

    def test_two_comparisons_of_the_same_width_are_one_property(self):
        steps = [compare_step(0, 66, '0102'), compare_step(0, 66, '0304', index=1)]

        assert props(steps=steps, runtime=True)[0, 66]['width'] == 2

    def test_two_comparisons_of_different_widths_are_ambiguous(self):
        steps = [compare_step(0, 66, '0102'), compare_step(0, 66, '030405', index=1)]

        with pytest.raises(APDUError):
            props(steps=steps, runtime=True)

    def test_data_that_does_not_divide_by_the_count_is_refused(self):
        with pytest.raises(APDUError):
            props(steps=[compare_step(0, 66, '010203', count=2)], runtime=True)

    def test_a_count_of_zero_is_refused(self):
        with pytest.raises(APDUError):
            props(steps=[compare_step(0, 66, '0102', count=0)], runtime=True)

    def test_a_property_that_the_plan_also_writes_is_not_compare_only(self):
        steps = [compare_step(0, 66, '0102'), property_step('LdCtrlWriteProp', 0, 66, 1)]

        with pytest.raises(APDUError):
            props(steps=steps, runtime=True)

    def test_a_property_that_the_plan_also_loads_is_not_compare_only(self):
        steps = [compare_step(0, 66, '0102'), property_step('LdCtrlLoadImageProp', 0, 66, 1)]

        with pytest.raises(APDUError):
            props(steps=steps, runtime=True)

    def test_a_write_of_another_property_does_not_spoil_the_comparison(self):
        resource = resource_xml('Other', 0, 54, 1, 'Runtime', 'Configuration')
        steps = [compare_step(0, 66, '0102'), property_step('LdCtrlWriteProp', 0, 54, 1)]

        result = props(resource, steps=steps, runtime=True, declared=[(0, 54, 'PDT_UNSIGNED_CHAR')])

        assert result[0, 66]['runtime'] is True

    def test_a_write_to_the_same_pid_of_another_object_does_not_spoil_the_comparison(self):
        resource = resource_xml('Other', 1, 66, 1, 'Runtime', 'Configuration')
        steps = [compare_step(0, 66, '0102'), property_step('LdCtrlWriteProp', 1, 66, 1)]

        result = props(resource, steps=steps, runtime=True, declared=[(1, 66, 'PDT_UNSIGNED_CHAR')])

        assert result[0, 66]['runtime'] is True

    def test_a_comparison_of_an_object_that_the_mask_does_not_know_is_refused(self):
        with pytest.raises(APDUError):
            props(steps=[compare_step(9, 66, '0102')], runtime=True)

    def test_a_listed_property_is_not_described_at_runtime(self):
        resource = resource_xml('Known', 0, 12, 2, 'Runtime', 'None')

        result = props(resource, steps=[compare_step(0, 12, '0083')], runtime=True)

        assert result[0, 12] == {'pdt': 4, 'width': 2}

    def test_a_declared_property_is_not_described_at_runtime(self):
        result = props(steps=[declare_step(0, 66, 'PDT_UNSIGNED_INT'), compare_step(0, 66, '0102', index=1)],
                       runtime=True)

        assert result[0, 66] == {'pdt': 4, 'width': 2}

    def test_a_relative_operation_does_not_make_the_pointer_a_runtime_property(self):
        with pytest.raises(APDUError):
            props(steps=[relative_step(0)], runtime=True)


class TestPropertyMappedLsmsOnTypeAddressedMask:
    """System 300 addresses its objects by type: the Property space is read, the tables get their type from the mask."""

    def test_the_load_control_of_a_system_300_mask_is_found_by_the_object_type(self):
        result = profile_contract(property_app(), image_of(load_step(3)))

        assert result['properties'][3, 5] == {'pdt': 0, 'width': 1} and result['types'] == {3: 3}

    def test_a_table_property_has_its_datatype_and_element_width_from_the_mask_file(self):
        step = property_step('LdCtrlWriteProp', 1, 23)

        result = profile_contract(property_app(), image_of(step))

        assert result['properties'][1, 23] == {'pdt': 18, 'width': 2}

    @pytest.mark.parametrize(('ref', 'pid', 'pdt', 'width'), [(2, 23, 20, 4), (9, 51, 22, 6)])
    def test_the_other_tables_have_their_own_type(self, ref, pid, pdt, width):
        result = profile_contract(property_app(), image_of(property_step('LdCtrlWriteProp', ref, pid)))

        assert result['properties'][ref, pid] == {'pdt': pdt, 'width': width}

    @pytest.mark.parametrize('change', ['length', 'read', 'write'])
    def test_a_table_resource_that_differs_is_refused(self, change):
        app = property_app()
        if change == 'length':
            edit_resource(app, 'GroupAddressTable', kind={'Length': '2'})
        else:
            set_rights(app, 'GroupAddressTable', **{change if change == 'read' else 'write': 'None'})

        with pytest.raises(APDUError):
            profile_contract(app, image_of(property_step('LdCtrlWriteProp', 1, 23)))

    def test_a_system_b_mask_has_no_table_properties(self):
        with pytest.raises(APDUError):
            profile_contract(relative_app(), image_of(property_step('LdCtrlWriteProp', 1, 23)))

    def test_the_property_space_counts_only_for_an_object_type_addressed_mask(self):
        resource = resource_xml('Prop', 0, 54, 1, 'Runtime', 'Configuration', space='Property')
        step = property_step('LdCtrlWriteProp', 0, 54)

        with pytest.raises(APDUError):
            contract([resource], step, declared=[(0, 54, 'PDT_UNSIGNED_CHAR')])

    def test_a_declared_property_of_an_object_without_index_is_found_by_its_object_type(self):
        objects = [interface_object(None, 3, (54, 'PDT_UNSIGNED_CHAR'))]
        resource = resource_xml('Prop', 3, 54, 1, 'Runtime', 'Configuration', space='Property')

        result = contract([resource], compare_step(3, 54, '01'), objects=objects)

        assert result['properties'][3, 54] == {'pdt': 2, 'width': 1}

    def test_a_property_space_resource_of_a_type_addressed_mask_is_a_known_object(self):
        resource = resource_xml('Prop', 3, 54, 1, 'Runtime', 'Configuration', space='Property')

        result = contract([resource], compare_step(3, 54, '01'),
                          objects=[interface_object(None, 3, (54, 'PDT_UNSIGNED_CHAR'))])

        assert result['types'] == {3: 3}

    def test_two_objects_of_a_type_addressed_mask_that_declare_one_property_are_refused(self):
        objects = [interface_object(None, 3, (54, 'PDT_UNSIGNED_CHAR')), interface_object(None, 3,
                                                                                          (54, 'PDT_UNSIGNED_CHAR'))]
        resource = resource_xml('Prop', 3, 54, 1, 'Runtime', 'Configuration', space='Property')

        with pytest.raises(APDUError):
            contract([resource], compare_step(3, 54, '01'), objects=objects)


class TestDeclaredObjects:
    def test_an_object_without_index_is_skipped_on_an_indexed_mask(self):
        objects = [interface_object(0, 0), interface_object(None, 19, (27, 'PDT_GENERIC_08')),
                   interface_object(None, 19, (27, 'PDT_GENERIC_08'))]

        assert contract([], objects=objects)['lsms'] == []

    def test_the_same_property_declared_twice_at_one_object_is_refused(self):
        objects = [interface_object(0, 0, (54, 'PDT_UNSIGNED_CHAR'), (54, 'PDT_UNSIGNED_CHAR'))]

        with pytest.raises(APDUError):
            contract([], objects=objects)

    def test_the_same_property_declared_at_two_objects_is_allowed(self):
        objects = [interface_object(0, 0, (54, 'PDT_UNSIGNED_CHAR')), interface_object(1, 1, (54, 'PDT_UNSIGNED_CHAR'))]

        assert contract([], objects=objects)['lsms'] == []

    def test_two_properties_of_one_object_are_allowed(self):
        objects = [interface_object(0, 0, (54, 'PDT_UNSIGNED_CHAR'), (55, 'PDT_UNSIGNED_CHAR'))]

        assert contract([], objects=objects)['lsms'] == []

    def test_an_object_reference_is_the_index_not_the_object_type(self):
        objects = [interface_object(2, 5, (54, 'PDT_UNSIGNED_CHAR'))]
        resource = resource_xml('Prop', 2, 54, 1, 'Runtime', 'Configuration')

        result = contract([resource], compare_step(2, 54, '01'), objects=objects)

        assert result['properties'][2, 54] == {'pdt': 2, 'width': 1}


class TestEntriesAfterAnUnusableOne:
    """An unusable entry is skipped. The entries behind it still count (`continue`, not `break`)."""

    good = resource_xml('Manufacturer', 0, 12, 2, 'Runtime', 'None')
    step = compare_step(0, 12, '0083')

    def test_an_object_without_index_does_not_hide_the_declarations_behind_it(self):
        objects = [interface_object(None, 19, (27, 'PDT_GENERIC_08'))] + standard_objects((1, 27, 'PDT_GENERIC_08'))
        stamp = resource_xml('Stamp', 1, 27, 8, 'Runtime', 'None')

        result = contract([stamp], compare_step(1, 27, '00' * 8), objects=objects)

        assert result['properties'][1, 27] == {'pdt': 24, 'width': 8}

    @pytest.mark.parametrize('bad', ['access', 'location', 'kind', 'rights', 'ref'])
    def test_an_unusable_resource_does_not_hide_the_resources_behind_it(self, bad):
        changes = {'access': {'access': 'local'}, 'location': {'location': False}, 'kind': {'kind': False},
                   'rights': {'rights': False}, 'ref': {}}[bad]
        unusable = resource_xml('Broken', None if bad == 'ref' else 0, 12, 2, 'Runtime', 'None', **changes)

        result = props(unusable, self.good, steps=[self.step])

        assert result[0, 12] == {'pdt': 4, 'width': 2}

    def test_a_declared_property_does_not_hide_the_properties_behind_it(self):
        steps = [declare_step(0, 10, 'PDT_UNSIGNED_INT'), compare_step(0, 10, '0001', index=1), self.step]

        result = props(self.good, steps=steps)

        assert result[0, 10] == {'pdt': 4, 'width': 2} and result[0, 12] == {'pdt': 4, 'width': 2}

    def test_a_runtime_property_does_not_hide_the_properties_behind_it(self):
        steps = [compare_step(0, 11, '0102'), self.step]

        result = props(self.good, steps=steps, runtime=True)

        assert result[0, 11]['runtime'] is True and result[0, 12] == {'pdt': 4, 'width': 2}

    def test_a_system_property_resource_counts_on_a_type_addressed_mask_too(self):
        objects = [interface_object(None, 3)]

        result = contract(load_pair(4), load_step(4), objects=objects)

        assert result['lsms'] == [4] and result['properties'][4, 5] == {'pdt': 0, 'width': 1}


class TestBoundsOfADescriptionBuiltByHand:
    """`max_count` of a parsed description is at most 4095. A hand-built one can be larger: the bounds stand alone."""

    def test_a_start_of_4096_is_refused_even_when_the_capacity_would_allow_it(self):
        with pytest.raises(APDUError):
            described(max_count=5000).authorize(4096, 1)

    def test_a_count_of_4097_is_refused_even_when_the_capacity_would_allow_it(self):
        with pytest.raises(APDUError):
            described(max_count=5000).authorize(0, 4097)

    def test_a_single_element_write_is_valid(self):
        result = described(pdt=4, max_count=1).validate_write_data(b'\x00\x00', 1)

        assert result['count'] == 1 and result['valid'] is True

    @pytest.mark.parametrize('pdt', [1, 5, 63])
    def test_a_description_without_the_write_bit_is_not_writable_for_any_datatype(self, pdt):
        assert PropertyDescription.parse(description_bytes(pdt=pdt, writable=False)).writable is False


class TestRuntimeComparesInDetail:
    def test_the_first_programming_flag_is_off_by_default(self):
        app = profile_app()

        with pytest.raises(APDUError):
            profile_contract(app, image_of(compare_step(0, 66, '0102')))

    def test_an_operation_without_property_request_does_not_disturb_the_width(self):
        other = {'operation': 'LdCtrlConnect', 'index': 1, 'attributes': {}}

        result = props(steps=[compare_step(0, 66, '0102'), other], runtime=True)

        assert result[0, 66]['width'] == 2

    def test_a_comparison_without_property_request_is_no_comparison_of_the_property(self):
        other = {'operation': 'LdCtrlCompareProp', 'index': 1, 'attributes': {}}

        result = props(steps=[compare_step(0, 66, '0102'), other], runtime=True)

        assert result[0, 66]['width'] == 2

    def test_the_comparisons_of_other_properties_do_not_add_their_width(self):
        steps = [compare_step(0, 66, '0102'), compare_step(0, 67, '01020304', index=1)]

        result = props(steps=steps, runtime=True)

        assert (result[0, 66]['width'], result[0, 67]['width']) == (2, 4)

    def test_the_width_is_an_integer(self):
        result = props(steps=[compare_step(0, 66, '01020304', count=2)], runtime=True)

        assert type(result[0, 66]['width']) is int


class TestTableNamesOfAnIndexedMask:
    def test_a_resource_with_the_name_of_a_table_is_no_table_on_an_indexed_mask(self):
        resource = resource_xml('GroupAddressTable', 1, 60, 1, 'Runtime', 'Configuration')

        result = props(resource, steps=[compare_step(1, 60, '01')], declared=[(1, 60, 'PDT_UNSIGNED_CHAR')])

        assert result[1, 60] == {'pdt': 2, 'width': 1}
