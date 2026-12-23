import pytest
from xknx.cemi import CEMIFrame

from knxplain.transport.apdu import (APDUCapacity, APDUError, PropertyDescriptionProblem, PropertyReadRefused, bounded,
                                     decode_request, decode_response, encode_request, encode_response,
                                     property_read_requests, property_write_requests)
from knxplain.transport.cemi import REQ, Frame, connected

SERIAL = bytes.fromhex('0083a1b2c3d4')
READ_SERIAL = {'service': 'ReadProperty', 'object_index': 0, 'property_id': 11, 'start_index': 1, 'count': 1}


def xknx_payload(apdu):
    """xknx parses the same bytes inside a real cEMI frame; an independent check of the bit layout."""
    raw = Frame(REQ, '1.0.255', '1.1.4', connected(apdu, 0)).encode()
    return CEMIFrame.from_knx(raw).data.payload


class TestRequestEncoding:
    @pytest.mark.parametrize('request_, hex_', [
        (READ_SERIAL, '03d5000b1001'),
        ({'service': 'ObjectType', 'object_index': 3}, '03d503011001'),
        ({'service': 'LoadEvent', 'object_index': 4, 'property_id': 5, 'start_index': 1, 'count': 1,
          'data': b'\x02'}, '03d70405100102'),
        ({'service': 'ReadProperty', 'object_index': 9, 'property_id': 0x35, 'start_index': 0x123, 'count': 7},
         '03d509357123'),
        ({'service': 'MemoryRead', 'address': 0x4000, 'count': 12}, '020c4000'),
        ({'service': 'MemoryWrite', 'address': 0x0100, 'count': 2, 'data': b'\xaa\xbb'}, '02820100aabb'),
        ({'service': 'UserMemoryRead', 'address': 0x12345, 'count': 3}, '02c0132345'),
        ({'service': 'UserMemoryWrite', 'address': 0xfffff, 'count': 1, 'data': b'\x01'}, '02c2f1ffff01'),
        ({'service': 'Description', 'object_index': 0, 'property_id': 0, 'property_index': 5}, '03d8000005'),
        ({'service': 'SecurityModeRead'}, '01d500110010330000'),
    ])
    def test_known_requests_have_the_bytes_of_the_application_layer(self, request_, hex_):
        assert encode_request(request_).hex() == hex_

    def test_property_and_memory_reads_match_the_xknx_parser(self):
        read = xknx_payload(encode_request({**READ_SERIAL, 'start_index': 0x123, 'count': 7}))
        assert (read.object_index, read.property_id, read.start_index, read.count) == (0, 11, 0x123, 7)
        memory = xknx_payload(encode_request({'service': 'MemoryRead', 'address': 0x4000, 'count': 12}))
        assert (memory.address, memory.count) == (0x4000, 12)

    @pytest.mark.parametrize('request_', [
        {**READ_SERIAL, 'start_index': 4095, 'count': 2},
        {**READ_SERIAL, 'count': 0},
        {**READ_SERIAL, 'count': 16},
        {**READ_SERIAL, 'object_index': 256},
        {**READ_SERIAL, 'property_id': True},
        {'service': 'WriteProperty', 'object_index': 0, 'property_id': 1, 'start_index': 1, 'count': 1, 'data': b''},
        {'service': 'MemoryRead', 'address': 0xffff, 'count': 2},
        {'service': 'MemoryRead', 'address': 0, 'count': 64},
        {'service': 'UserMemoryRead', 'address': 0xfffff, 'count': 2},
        {'service': 'UserMemoryRead', 'address': 0, 'count': 16},
        {'service': 'MemoryWrite', 'address': 0, 'count': 2, 'data': b'\x01'},
        {'service': 'SecurityModeRead', 'object_index': 17},
        {'service': 'Restart'},
    ])
    def test_out_of_range_or_inconsistent_requests_are_refused(self, request_):
        with pytest.raises(APDUError):
            encode_request(request_)

    def test_request_longer_than_the_limit_is_refused(self):
        write = {'service': 'MemoryWrite', 'address': 0, 'count': 12, 'data': bytes(12)}
        assert len(encode_request(write, limit=16)) == 16
        with pytest.raises(APDUError, match='length'):
            encode_request(write, limit=15)


class TestRequestDecoding:
    @pytest.mark.parametrize('request_', [
        READ_SERIAL,
        {'service': 'WriteProperty', 'object_index': 1, 'property_id': 2, 'start_index': 3, 'count': 2,
         'data': b'\x01\x02\x03\x04'},
        {'service': 'Description', 'object_index': 2, 'property_id': 0, 'property_index': 7},
        {'service': 'MemoryRead', 'address': 0x4000, 'count': 12},
        {'service': 'MemoryWrite', 'address': 0x0100, 'count': 2, 'data': b'\xaa\xbb'},
        {'service': 'UserMemoryRead', 'address': 0x12345, 'count': 3},
        {'service': 'UserMemoryWrite', 'address': 0x10000, 'count': 2, 'data': b'\x01\x02'},
        {'service': 'SecurityModeRead'},
    ])
    def test_decode_returns_the_encoded_request(self, request_):
        assert decode_request(encode_request(request_)) == request_

    @pytest.mark.parametrize('hex_, problem', [
        ('020c400000', 'trailing byte'),
        ('02004000', 'memory count zero'),
        ('43d5000b1001', 'TPCI bits not removed'),
        ('03d5000b10', 'truncated property header'),
        ('03d80000', 'short description request'),
        ('02c01323', 'truncated user memory header'),
        ('0080', 'group value write, no management service'),
        ('01d500110010330001', 'other security mode query'),
        ('03', 'one byte only'),
    ])
    def test_non_canonical_or_foreign_bytes_are_refused(self, hex_, problem):
        with pytest.raises(APDUError):
            decode_request(bytes.fromhex(hex_))

    def test_decode_refuses_more_bytes_than_the_limit(self):
        raw = encode_request({'service': 'MemoryWrite', 'address': 0, 'count': 12, 'data': bytes(12)})
        with pytest.raises(APDUError):
            decode_request(raw, limit=15)


class TestPropertyResponses:
    def test_property_read_returns_exactly_the_element_bytes(self):
        raw = encode_response(READ_SERIAL, SERIAL)
        assert raw.hex() == '03d6000b1001' + SERIAL.hex()
        assert decode_response(READ_SERIAL, raw, element_width=6) == SERIAL

    @pytest.mark.parametrize('width', [None, 0, 5, 7])
    def test_property_read_needs_the_exact_element_width(self, width):
        with pytest.raises(APDUError):
            decode_response(READ_SERIAL, encode_response(READ_SERIAL, SERIAL), element_width=width)

    def test_zero_elements_with_the_same_target_is_a_refused_read(self):
        with pytest.raises(PropertyReadRefused):
            decode_response(READ_SERIAL, bytes.fromhex('03d6000b0001'), element_width=6)

    @pytest.mark.parametrize('hex_', ['03d6010b0001', '03d6000c0001', '03d6000b0002', '03d6000b000100'])
    def test_zero_elements_for_another_target_is_a_mismatch_not_a_refusal(self, hex_):
        with pytest.raises(APDUError) as caught:
            decode_response(READ_SERIAL, bytes.fromhex(hex_), element_width=6)
        assert type(caught.value) is APDUError

    def test_element_zero_reads_the_array_length_as_two_bytes(self):
        request = {**READ_SERIAL, 'property_id': 23, 'start_index': 0, 'count': 1}
        raw = encode_response(request, b'\x00\x04')
        assert raw.hex() == '03d600171000' + '0004'
        assert decode_response(request, raw, element_width=99) == b'\x00\x04'

    def test_load_event_answer_carries_exactly_one_state_byte(self):
        load = {'service': 'LoadEvent', 'object_index': 4, 'property_id': 5, 'start_index': 1, 'count': 1,
                'data': b'\x01'}
        assert decode_response(load, encode_response(load, b'\x02')) == b'\x02'
        with pytest.raises(APDUError):
            decode_response(load, encode_response(load, b'\x02\x00'))

    def test_wrong_response_service_is_refused(self):
        with pytest.raises(APDUError):
            decode_response(READ_SERIAL, bytes.fromhex('03d7000b1001') + SERIAL, element_width=6)


class TestMemoryResponses:
    @pytest.mark.parametrize('service, hex_', [('MemoryRead', '02434000'), ('UserMemoryRead', '02c1134000')])
    def test_memory_read_returns_the_data(self, service, hex_):
        request = {'service': service, 'address': 0x14000 if service.startswith('User') else 0x4000, 'count': 3}
        raw = encode_response(request, b'\x01\x02\x03')
        assert raw.hex() == hex_ + '010203'
        assert decode_response(request, raw) == b'\x01\x02\x03'

    def test_memory_read_with_another_address_or_length_is_refused(self):
        request = {'service': 'MemoryRead', 'address': 0x4000, 'count': 3}
        with pytest.raises(APDUError, match='mismatch'):
            decode_response(request, bytes.fromhex('02434001010203'))
        with pytest.raises(APDUError, match='length'):
            decode_response(request, bytes.fromhex('024340000102'))

    def test_memory_write_without_verify_mode_has_no_answer(self):
        write = {'service': 'MemoryWrite', 'address': 0x4000, 'count': 1, 'data': b'\x07'}
        assert encode_response(write, b'') is None
        assert decode_response(write, None) == b''
        with pytest.raises(APDUError):
            decode_response(write, bytes.fromhex('024140000107'))
        with pytest.raises(APDUError):
            encode_response(write, b'\x07')

    def test_memory_write_in_verify_mode_is_answered_like_a_read(self):
        write = {'service': 'UserMemoryWrite', 'address': 0x4000, 'count': 1, 'data': b'\x07'}
        raw = encode_response(write, b'\x07', verify_mode=True)
        assert raw.hex() == '02c1014000' + '07'
        assert decode_response(write, raw, verify_mode=True) == b'\x07'


class TestDescriptionAndSecurityMode:
    REQUEST = {'service': 'Description', 'object_index': 0, 'property_id': 11, 'property_index': 0}

    def test_description_returns_object_property_index_type_size_and_access(self):
        # PID != 0: the device reports the real table index (4), not the requested 0.
        raw = bytes.fromhex('03d9' '00' '0b' '04' '16' '0001' '31')
        assert decode_response(self.REQUEST, raw) == bytes.fromhex('000b0416000131')

    def test_description_by_index_must_name_the_requested_index(self):
        request = {'service': 'Description', 'object_index': 0, 'property_id': 0, 'property_index': 4}
        assert decode_response(request, bytes.fromhex('03d9000b0416000131'))
        with pytest.raises(APDUError, match='index'):
            decode_response(request, bytes.fromhex('03d9000b0516000131'))

    @pytest.mark.parametrize('hex_', ['03d9010b0416000131', '03d9000c0416000131', '03d9000b041610013100',
                                      '03d9000b0416100131'])
    def test_description_for_another_target_or_with_reserved_bits_is_refused(self, hex_):
        with pytest.raises(APDUError) as caught:
            decode_response(self.REQUEST, bytes.fromhex(hex_))
        assert type(caught.value) is APDUError

    @pytest.mark.parametrize('type_byte', ['00', '40'])
    def test_negative_description_is_a_problem_even_with_the_legacy_array_bit(self, type_byte):
        with pytest.raises(PropertyDescriptionProblem):
            decode_response(self.REQUEST, bytes.fromhex(f'03d9000b04{type_byte}000000'))

    @pytest.mark.parametrize('hex_', ['03d9000b0416000000', '03d9000b0400000031'])
    def test_negative_description_with_metadata_is_inconsistent(self, hex_):
        with pytest.raises(APDUError) as caught:
            decode_response(self.REQUEST, bytes.fromhex(hex_))
        assert type(caught.value) is APDUError

    def test_security_mode_answer_returns_code_and_data(self):
        request = {'service': 'SecurityModeRead'}
        raw = encode_response(request, b'\x00\x01')
        assert raw.hex() == '01d6001100103300' '01'
        assert decode_response(request, raw) == b'\x00\x01'
        with pytest.raises(APDUError):
            encode_response(request, b'')
        with pytest.raises(APDUError):
            decode_response(request, bytes.fromhex('01d60011001034000001'))


class TestCapacity:
    @pytest.mark.parametrize('local, target, couplers, limit', [
        (None, None, (), 16), (55, None, (), 16), (55, 55, (), 56), (254, 254, (254, 100), 101)])
    def test_the_smallest_path_length_plus_one_carrier_byte_is_the_budget(self, local, target, couplers, limit):
        capacity = APDUCapacity.from_management_limits(local=local, target=target, couplers=couplers)
        assert (capacity.request_limit, capacity.response_limit) == (limit, limit)

    @pytest.mark.parametrize('value', [14, 255, '55'])
    def test_implausible_management_lengths_are_refused(self, value):
        with pytest.raises(APDUError):
            APDUCapacity.from_management_limits(local=value, target=None, couplers=())

    @pytest.mark.parametrize('limits', [(1, 16), (16, 256), (16.0, 16)])
    def test_capacity_limits_must_be_whole_numbers_from_2_to_255(self, limits):
        with pytest.raises(APDUError):
            APDUCapacity(*limits)

    @pytest.mark.parametrize('limits, service, chunk', [
        ((16, 16), 'MemoryRead', 12), ((16, 16), 'UserMemoryWrite', 11), ((16, 16), None, 11),
        ((255, 255), 'MemoryWrite', 63), ((255, 255), 'UserMemoryRead', 15), ((255, 255), None, 12),
        ((5, 255), 'MemoryRead', 1), ((255, 6), None, 1)])
    def test_memory_chunk_fits_both_directions(self, limits, service, chunk):
        assert APDUCapacity(*limits).memory_chunk_size(service) == chunk

    @pytest.mark.parametrize('limits, service', [((5, 16), 'UserMemoryRead'), ((4, 16), 'MemoryRead'),
                                                 ((16, 5), None), ((16, 16), 'ReadProperty')])
    def test_memory_chunk_without_room_for_one_byte_is_refused(self, limits, service):
        with pytest.raises(APDUError):
            APDUCapacity(*limits).memory_chunk_size(service)


class TestPropertyTransferPlans:
    def test_read_plan_splits_only_at_whole_elements(self):
        plan = property_read_requests(0, 53, 1, 12, element_width=2, capacity=APDUCapacity(16, 16))
        assert [(r['start_index'], r['count']) for r in plan] == [(1, 5), (6, 5), (11, 2)]
        assert {r['service'] for r in plan} == {'ReadProperty'}

    def test_read_plan_never_exceeds_fifteen_elements(self):
        plan = property_read_requests(0, 53, 1, 31, element_width=1, capacity=APDUCapacity(255, 255))
        assert [r['count'] for r in plan] == [15, 15, 1]

    @pytest.mark.parametrize('arguments', [
        dict(start_index=0, count=2, element_width=2),
        dict(start_index=4000, count=97, element_width=2),
        dict(start_index=1, count=1, element_width=11),
    ])
    def test_read_plan_refuses_element_zero_ranges_overflow_and_too_wide_elements(self, arguments):
        with pytest.raises(APDUError):
            property_read_requests(0, 53, capacity=APDUCapacity(16, 16), **arguments)

    def test_read_plan_needs_an_explicit_capacity(self):
        with pytest.raises(APDUError, match='capacity'):
            property_read_requests(0, 53, 1, 1, element_width=2, capacity=None)

    def test_read_plan_needs_room_for_the_request_header(self):
        with pytest.raises(APDUError, match='header'):
            property_read_requests(0, 53, 1, 1, element_width=2, capacity=APDUCapacity(5, 16))

    def test_write_plan_slices_data_per_element_and_uses_the_smaller_budget(self):
        data = bytes(range(14))
        plan = property_write_requests(0, 53, 1, 7, data, element_width=2, capacity=APDUCapacity(12, 255))
        assert [(r['start_index'], r['count'], r['data']) for r in plan] == [
            (1, 3, data[0:6]), (4, 3, data[6:12]), (7, 1, data[12:14])]

    def test_atomic_write_that_needs_two_requests_is_refused(self):
        capacity = APDUCapacity(12, 12)
        assert len(property_write_requests(0, 52, 1, 3, bytes(6), element_width=2, capacity=capacity,
                                           atomic=True)) == 1
        with pytest.raises(APDUError, match='Atomic'):
            property_write_requests(0, 52, 1, 4, bytes(8), element_width=2, capacity=capacity, atomic=True)

    @pytest.mark.parametrize('start, count, data, atomic', [
        (1, 2, bytes(3), False), (0, 1, bytes(2), False), (1, 1, bytearray(2), False), (1, 1, bytes(2), 1)])
    def test_write_plan_refuses_wrong_data_element_zero_and_loose_flags(self, start, count, data, atomic):
        with pytest.raises(APDUError):
            property_write_requests(0, 52, start, count, data, element_width=2, capacity=APDUCapacity(),
                                    atomic=atomic)


class TestBoundaries:
    """Edges of the bit fields: the last valid value passes, the first invalid one is an APDUError."""

    def test_two_byte_apdus_such_as_basic_restart_fit_every_budget(self):
        assert bounded(bytes.fromhex('0380'), 2) == bytes.fromhex('0380')
        assert bounded(bytes(255), 255) == bytes(255)

    @pytest.mark.parametrize('raw, limit', [(b'\x03', 16), (bytes.fromhex('0380'), 1), (bytes(3), 256)])
    def test_too_short_apdus_and_impossible_limits_are_refused(self, raw, limit):
        with pytest.raises(APDUError):
            bounded(raw, limit)

    @pytest.mark.parametrize('request_', [
        {**READ_SERIAL, 'start_index': 4095, 'count': 1},
        {**READ_SERIAL, 'object_index': 255, 'property_id': 255},
        {'service': 'MemoryRead', 'address': 0xffff - 62, 'count': 63},
        {'service': 'UserMemoryRead', 'address': 0xfffff - 14, 'count': 15},
        {'service': 'Description', 'object_index': 255, 'property_id': 255, 'property_index': 255},
    ])
    def test_last_valid_field_values_round_trip(self, request_):
        assert decode_request(encode_request(request_)) == request_

    @pytest.mark.parametrize('request_', [
        {**READ_SERIAL, 'property_id': 256},
        {**READ_SERIAL, 'start_index': 4096, 'count': 1},
        {'service': 'Description', 'object_index': 256, 'property_id': 0},
        {'service': 'Description', 'object_index': 0, 'property_id': 256},
        {'service': 'Description', 'object_index': 0, 'property_id': 0, 'property_index': 256},
    ])
    def test_first_invalid_field_values_are_refused(self, request_):
        with pytest.raises(APDUError):
            encode_request(request_)

    def test_description_without_index_asks_for_index_zero(self):
        assert encode_request({'service': 'Description', 'object_index': 1, 'property_id': 0}).hex() == '03d8010000'
        request = {'service': 'Description', 'object_index': 0, 'property_id': 0}
        assert decode_response(request, bytes.fromhex('03d9000b0016000131'))
        with pytest.raises(APDUError):
            decode_response(request, bytes.fromhex('03d9000b0116000131'))

    @pytest.mark.parametrize('count', [1, 3, 63])
    def test_memory_reads_with_odd_and_maximum_counts_decode(self, count):
        for service in ('MemoryRead', 'MemoryWrite'):
            request = {'service': service, 'address': 0x0100, 'count': count}
            if service == 'MemoryWrite':
                request['data'] = bytes(count)
            assert decode_request(encode_request(request)) == request


class TestResponseDetails:
    def test_answer_to_element_zero_always_names_one_element(self):
        request = {**READ_SERIAL, 'property_id': 23, 'start_index': 0, 'count': 3}
        assert encode_response(request, b'\x00\x04').hex() == '03d600171000' '0004'
        assert decode_response(request, bytes.fromhex('03d600171000' '0004'), element_width=1) == b'\x00\x04'

    def test_description_answer_round_trips(self):
        request = {'service': 'Description', 'object_index': 0, 'property_id': 11}
        raw = encode_response(request, bytes.fromhex('000b04160001' '31'))
        assert raw.hex() == '03d9000b041600013' '1'
        assert decode_response(request, raw) == bytes.fromhex('000b0416000131')

    def test_description_with_a_capacity_above_255_elements_is_valid(self):
        request = {'service': 'Description', 'object_index': 0, 'property_id': 11}
        assert decode_response(request, bytes.fromhex('03d9000b0416010031'))[4:6] == b'\x01\x00'

    def test_description_answer_must_have_nine_bytes(self):
        request = {'service': 'Description', 'object_index': 0, 'property_id': 11}
        with pytest.raises(APDUError):
            decode_response(request, bytes.fromhex('03d9000b04160001310000'))

    def test_negative_read_with_a_high_start_index_is_still_a_refusal(self):
        request = {**READ_SERIAL, 'start_index': 0x123}
        with pytest.raises(PropertyReadRefused):
            decode_response(request, bytes.fromhex('03d6000b0123'), element_width=6)

    @pytest.mark.parametrize('width, data', [(1, b'\x11'), (6, SERIAL)])
    def test_narrow_and_wide_elements_are_read(self, width, data):
        raw = bytes.fromhex('03d6000b1001') + data
        assert decode_response(READ_SERIAL, raw, element_width=width) == data

    def test_zero_width_never_accepts_an_empty_answer(self):
        with pytest.raises(APDUError):
            decode_response(READ_SERIAL, bytes.fromhex('03d6000b1001'), element_width=0)

    def test_security_mode_answer_with_only_the_return_code(self):
        assert decode_response({'service': 'SecurityModeRead'}, bytes.fromhex('01d600110010330' '0')) == b'\x00'


class TestCapacityBoundaries:
    @pytest.mark.parametrize('limits', [(2, 2), (255, 255)])
    def test_extreme_valid_limits(self, limits):
        assert (APDUCapacity(*limits).request_limit, APDUCapacity(*limits).response_limit) == limits

    @pytest.mark.parametrize('limits', [(16, 1), (16, 0)])
    def test_response_limit_below_two_is_refused(self, limits):
        with pytest.raises(APDUError):
            APDUCapacity(*limits)

    def test_standard_length_15_is_a_valid_management_length(self):
        assert APDUCapacity.from_management_limits(local=15, target=15, couplers=()).request_limit == 16

    @pytest.mark.parametrize('limits, service, chunk', [((255, 9), 'MemoryRead', 5), ((255, 9), None, 4),
                                                        ((9, 255), None, 4), ((9, 255), 'UserMemoryRead', 4)])
    def test_the_smaller_direction_decides_the_chunk(self, limits, service, chunk):
        assert APDUCapacity(*limits).memory_chunk_size(service) == chunk


class TestPlanBoundaries:
    def test_read_plan_reaches_the_last_index(self):
        plan = property_read_requests(0, 53, 4000, 96, element_width=1, capacity=APDUCapacity(255, 255))
        assert plan[-1]['start_index'] + plan[-1]['count'] - 1 == 4095

    def test_read_plan_with_one_element_per_answer(self):
        plan = property_read_requests(0, 11, 1, 2, element_width=6, capacity=APDUCapacity(6, 16))
        assert [(r['start_index'], r['count']) for r in plan] == [(1, 1), (2, 1)]

    @pytest.mark.parametrize('count, width', [(0, 2), (1, 0)])
    def test_read_plan_refuses_empty_ranges_and_zero_width(self, count, width):
        with pytest.raises(APDUError):
            property_read_requests(0, 53, 1, count, element_width=width, capacity=APDUCapacity(16, 16))

    def test_write_plan_reaches_the_last_index_and_splits_at_fifteen(self):
        plan = property_write_requests(0, 53, 4080, 16, bytes(16), element_width=1, capacity=APDUCapacity(255, 255))
        assert [(r['start_index'], r['count']) for r in plan] == [(4080, 15), (4095, 1)]

    @pytest.mark.parametrize('count, width, capacity', [(1, 1, APDUCapacity()), (1, 6, APDUCapacity(16, 16)),
                                                        (2, 6, APDUCapacity(12, 12))])
    def test_write_plan_for_single_narrow_or_wide_elements(self, count, width, capacity):
        plan = property_write_requests(0, 53, 1, count, bytes(count * width), element_width=width, capacity=capacity)
        assert sum(r['count'] for r in plan) == count

    @pytest.mark.parametrize('count, width, data', [(0, 2, b''), (1, 0, b''), (1, 11, bytes(11))])
    def test_write_plan_refuses_empty_ranges_zero_width_and_elements_too_wide(self, count, width, data):
        with pytest.raises(APDUError):
            property_write_requests(0, 53, 1, count, data, element_width=width, capacity=APDUCapacity(16, 16))
