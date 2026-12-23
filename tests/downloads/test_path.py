"""Read-only capacity evidence of the local interface, the candidate routers and the path to the target."""
import asyncio

import pytest
from xknx.cemi import CEMIFrame, CEMIMessageCode, CEMIMPropInfo, CEMIMPropReadRequest
from xknx.exceptions import CouldNotParseAddress
from xknx.profile.const import ResourceObjectType

from configuration.conftest import refused
from downloads.ids import safe_id
from downloads.preflight_fakes import FakeLocalConnection, local_replies, local_response, router_reader, thaw
from knxplain.downloads.path import (LocalCapacityReader, LocalPropertyProblem, address_conflict, coupler_candidates,
                                     gateway_lines_clear, inspect_local, inspect_router, normal_capacity,
                                     summarize_path)
from knxplain.transport.apdu import APDUError

ALLOWED = ((0, 57), (0, 58), (0, 56), (8, 68), (8, 69))
WIDTHS = {(0, 57): 1, (0, 58): 1, (0, 56): 2, (8, 68): 2, (8, 69): 2}


def read(connection, object_type, pid, timeout=1):
    reader = LocalCapacityReader(connection, timeout)
    return reader, asyncio.run(reader.read(object_type, pid))


def inspected(connection=None):
    reader = LocalCapacityReader(connection or FakeLocalConnection(), 1)
    result = {}
    asyncio.run(inspect_local(reader, result))
    return reader, result


class TestNormalCapacity:
    @pytest.mark.parametrize('value', (15, 16, 100, 253, 254))
    def test_a_value_in_the_normal_range_is_present(self, value):
        assert normal_capacity(value.to_bytes(2, 'big')) == {'status': 'present', 'value': value}

    @pytest.mark.parametrize('value', (0, 1, 14, 255, 256, 65535))
    def test_a_value_outside_the_normal_range_is_unsupported(self, value):
        assert normal_capacity(value.to_bytes(2, 'big')) == {'status': 'unsupported_value', 'value': value}

    def test_the_value_is_big_endian(self):
        assert normal_capacity(b'\x00\x20')['value'] == 32
        assert normal_capacity(b'\x20\x00') == {'status': 'unsupported_value', 'value': 8192}

    @pytest.mark.parametrize('raw', (b'', b'\x0f', b'\x00\x00\x0f', '15', 15, None), ids=safe_id)
    def test_anything_but_two_bytes_is_refused(self, raw):
        with pytest.raises(APDUError):
            normal_capacity(raw)

    def test_a_bytearray_is_no_bytes(self):
        with pytest.raises(APDUError):
            normal_capacity(bytearray(b'\x00\x0f'))


class TestLocalRead:
    @pytest.mark.parametrize('object_type,pid', ALLOWED)
    def test_each_allowed_property_is_read_with_its_width(self, object_type, pid):
        connection = FakeLocalConnection({(object_type, pid): bytes(range(1, WIDTHS[object_type, pid] + 1))})

        _, data = read(connection, object_type, pid)

        assert data == bytes(range(1, WIDTHS[object_type, pid] + 1))

    @pytest.mark.parametrize('object_type,pid', ((0, 1), (0, 59), (8, 70), (1, 57), (8, 56), (9, 68)))
    def test_a_property_outside_the_allowlist_is_refused_and_nothing_is_sent(self, object_type, pid):
        connection = FakeLocalConnection()
        reader = LocalCapacityReader(connection, 1)

        with pytest.raises(APDUError):
            asyncio.run(reader.read(object_type, pid))

        assert connection.requests == []
        assert reader.audit == []

    def test_the_request_is_a_property_read_of_the_first_element_of_instance_one(self):
        connection = FakeLocalConnection()

        read(connection, 8, 68)

        request, = connection.requests
        info = request.data.property_info
        assert request.code == CEMIMessageCode.M_PROP_READ_REQ
        assert (int(info.object_type), info.object_instance, info.property_id, info.number_of_elements,
                info.start_index) == (8, 1, 68, 1, 1)

    def test_the_audit_records_request_and_response(self):
        connection = FakeLocalConnection()

        reader, _ = read(connection, 0, 56)

        record, = reader.audit
        assert record == {'object_type': 0, 'object_instance': 1, 'property_id': 56, 'start_index': 1, 'count': 1,
                          'request_hex': connection.requests[0].to_knx().hex(),
                          'response_hex': local_response(0, 56, (100).to_bytes(2, 'big')).to_knx().hex()}

    def test_the_connection_gets_a_matcher_that_selects_the_response_of_this_property(self):
        connection = FakeLocalConnection()
        read(connection, 0, 56)
        matches = connection.matcher

        assert matches(local_response(0, 56, b'\x00\x64')) is True
        assert matches(local_response(0, 57, b'\x11')) is False
        assert matches(local_response(8, 56, b'\x00\x64')) is False
        assert matches(local_response(0, 56, b'\x00\x64', code=CEMIMessageCode.M_PROP_READ_REQ)) is False
        other_instance = CEMIFrame(code=CEMIMessageCode.M_PROP_READ_CON, data=local_response(0, 56, b'\x00\x64').data)
        other_instance.data.property_info.object_instance = 2
        assert matches(other_instance) is False
        request = CEMIFrame(code=CEMIMessageCode.M_PROP_READ_CON, data=CEMIMPropReadRequest(
            property_info=CEMIMPropInfo(object_type=ResourceObjectType(0), property_id=56)))
        assert matches(request) is False

    @pytest.mark.parametrize('object_type,pid', ALLOWED)
    @pytest.mark.parametrize('delta', (-1, 1))
    def test_a_response_of_the_wrong_width_is_refused(self, object_type, pid, delta):
        width = WIDTHS[object_type, pid] + delta
        connection = FakeLocalConnection({(object_type, pid): bytes(width)})
        reader = LocalCapacityReader(connection, 1)

        with pytest.raises(APDUError) as caught:
            asyncio.run(reader.read(object_type, pid))

        assert reader.audit[0]['error'] == f'APDUError: {caught.value}'

    @pytest.mark.parametrize('answer', ('other_property', 'other_type', 'other_code', 'other_instance'))
    def test_a_response_for_something_else_is_refused(self, answer):
        def replace(frame, request):
            if answer == 'other_property':
                return local_response(0, 58, b'\x00')
            if answer == 'other_type':
                return local_response(8, 57, b'\x00')
            if answer == 'other_code':
                return CEMIFrame(code=CEMIMessageCode.M_PROP_READ_REQ, data=frame.data)
            frame.data.property_info.object_instance = 2
            return frame
        connection = FakeLocalConnection(reply=replace)

        with pytest.raises(APDUError):
            read(connection, 0, 57)

    def test_a_response_with_another_start_index_is_refused(self):
        connection = FakeLocalConnection(reply=lambda frame, request: local_response(0, 57, b'\x11', start_index=2))

        with pytest.raises(APDUError):
            read(connection, 0, 57)

    @pytest.mark.parametrize('elements', (2, 3, 15))
    def test_a_response_with_another_element_count_is_refused(self, elements):
        connection = FakeLocalConnection(
            reply=lambda frame, request: local_response(0, 57, b'\x11', elements=elements))

        with pytest.raises(APDUError):
            read(connection, 0, 57)

    def test_a_response_that_is_no_property_response_is_refused(self):
        wrong = CEMIFrame(code=CEMIMessageCode.M_PROP_READ_CON, data=CEMIMPropReadRequest(
            property_info=CEMIMPropInfo(object_type=ResourceObjectType(0), property_id=57)))
        connection = FakeLocalConnection(reply=lambda frame, request: wrong)

        with pytest.raises(APDUError):
            read(connection, 0, 57)

    def test_a_response_of_the_device_is_returned_as_bytes(self):
        _, data = read(FakeLocalConnection(), 0, 57)

        assert type(data) is bytes


class TestLocalProblem:
    def test_an_explicit_problem_response_is_a_translated_problem_with_its_code(self):
        connection = FakeLocalConnection({(0, 56): ('problem', 7)})
        reader = LocalCapacityReader(connection, 1)

        with refused(LocalPropertyProblem) as caught:
            asyncio.run(reader.read(0, 56))

        assert reader.audit[0]['problem_code'] == 7
        assert '7' in str(caught.value)
        assert reader.audit[0]['error'] == f'LocalPropertyProblem: {caught.value}'

    def test_a_problem_response_is_no_plain_protocol_error_of_another_kind(self):
        assert issubclass(LocalPropertyProblem, APDUError)

    @pytest.mark.parametrize('data', (b'', b'\x07\x08'))
    def test_a_problem_response_must_carry_exactly_one_byte(self, data):
        connection = FakeLocalConnection(reply=lambda frame, request: local_response(0, 56, data, elements=0))

        with pytest.raises(APDUError) as caught:
            read(connection, 0, 56)

        assert not isinstance(caught.value, LocalPropertyProblem)

    def test_a_problem_response_with_another_start_index_is_refused_as_protocol_error(self):
        connection = FakeLocalConnection(
            reply=lambda frame, request: local_response(0, 56, b'\x07', elements=0, start_index=2))

        with pytest.raises(APDUError) as caught:
            read(connection, 0, 56)

        assert not isinstance(caught.value, LocalPropertyProblem)


class TestLocalTimeoutAndCancel:
    def test_a_missing_answer_ends_with_a_timeout_that_the_audit_records(self):
        class Silent:
            async def request(self, request, matches=None):
                await asyncio.sleep(30)

        reader = LocalCapacityReader(Silent(), 0.01)

        with pytest.raises(TimeoutError):
            asyncio.run(reader.read(0, 57))

        assert reader.audit[0]['error'].startswith('TimeoutError')
        assert 'response_hex' not in reader.audit[0]

    def test_a_cancelled_read_is_recorded_and_stays_cancelled(self):
        started = asyncio.Event()

        class Silent:
            async def request(self, request, matches=None):
                started.set()
                await asyncio.sleep(30)

        reader = LocalCapacityReader(Silent(), 5)

        async def scenario():
            task = asyncio.ensure_future(reader.read(0, 57))
            await started.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

        asyncio.run(scenario())

        assert reader.audit[0]['error'].startswith('CancelledError')

    def test_the_timeout_is_kept_and_the_audit_starts_empty(self):
        reader = LocalCapacityReader(FakeLocalConnection(), 2.5)

        assert (reader.timeout, reader.audit) == (2.5, [])


class TestInspectLocal:
    def test_a_gateway_with_normal_capacities_is_present(self):
        _, result = inspected()

        assert result['status'] == 'present'
        assert result['device_capacity'] == {'status': 'present', 'value': 100}
        assert result['bus_access'] == {'status': 'present', 'value': 96}
        assert result['own_management'] == {'status': 'present', 'value': 80}

    def test_the_address_is_built_from_the_subnet_and_the_device_byte(self):
        connection = FakeLocalConnection(local_replies(((0, 57), b'\x12'), ((0, 58), b'\x34')))

        _, result = inspected(connection)

        assert result['address'] == result['router_address'] == '1.2.52'
        assert result['identity_source'] == 'local_device_pid57_pid58'

    def test_the_five_properties_are_read_in_order(self):
        connection = FakeLocalConnection()

        inspected(connection)

        assert [(int(r.data.property_info.object_type), r.data.property_info.property_id)
                for r in connection.requests] == [(0, 57), (0, 58), (0, 56), (8, 68), (8, 69)]

    def test_the_result_is_filled_in_place_and_returned(self):
        reader = LocalCapacityReader(FakeLocalConnection(), 1)
        result = {'endpoint': 'kept'}

        returned = asyncio.run(inspect_local(reader, result))

        assert returned is result
        assert result['endpoint'] == 'kept'
        assert result['audit'] is reader.audit

    def test_without_a_result_a_new_one_is_made(self):
        reader = LocalCapacityReader(FakeLocalConnection(), 1)

        result = asyncio.run(inspect_local(reader))

        assert result['status'] == 'present'
        assert result['address'] == '1.1.5'

    def test_an_unspecified_gateway_address_is_refused(self):
        connection = FakeLocalConnection(local_replies(((0, 57), b'\x00'), ((0, 58), b'\x00')))

        with pytest.raises(APDUError):
            inspected(connection)

    @pytest.mark.parametrize('subnet,device', ((b'\x00', b'\x01'), (b'\x10', b'\x00')))
    def test_an_address_with_one_non_zero_byte_is_accepted(self, subnet, device):
        connection = FakeLocalConnection(local_replies(((0, 57), subnet), ((0, 58), device)))

        _, result = inspected(connection)

        assert result['status'] == 'present'

    @pytest.mark.parametrize('value', (14, 255))
    def test_an_unsupported_device_capacity_ends_the_inspection(self, value):
        connection = FakeLocalConnection(local_replies(((0, 56), value.to_bytes(2, 'big'))))

        _, result = inspected(connection)

        assert result['status'] == 'unsupported_value'
        assert result['device_capacity'] == {'status': 'unsupported_value', 'value': value}
        assert 'bus_access' not in result and 'own_management' not in result
        assert len(connection.requests) == 3

    @pytest.mark.parametrize('key,pid', (('bus_access', 68), ('own_management', 69)))
    def test_a_problem_of_one_role_is_recorded_and_the_other_role_is_still_read(self, key, pid):
        other = 'own_management' if key == 'bus_access' else 'bus_access'
        connection = FakeLocalConnection(local_replies(((8, pid), ('problem', 3))))

        _, result = inspected(connection)

        assert result[key]['status'] == 'property_problem'
        assert '3' in result[key]['detail']
        assert result[other]['status'] == 'present'
        assert result['status'] == 'present'

    def test_an_unsupported_value_of_a_role_is_recorded_without_a_problem(self):
        connection = FakeLocalConnection(local_replies(((8, 68), (255).to_bytes(2, 'big'))))

        _, result = inspected(connection)

        assert result['bus_access'] == {'status': 'unsupported_value', 'value': 255}

    def test_a_malformed_answer_of_a_role_ends_the_channel(self):
        connection = FakeLocalConnection(local_replies(((8, 68), b'\x00')))

        with pytest.raises(APDUError):
            inspected(connection)

    def test_the_problem_of_the_device_capacity_is_not_tolerated(self):
        connection = FakeLocalConnection(local_replies(((0, 56), ('problem', 3))))

        with pytest.raises(LocalPropertyProblem):
            inspected(connection)

    def test_the_result_is_pending_until_the_capacity_is_known(self):
        connection = FakeLocalConnection(local_replies(((0, 56), ('problem', 3))))
        reader = LocalCapacityReader(connection, 1)
        result = {}

        with pytest.raises(LocalPropertyProblem):
            asyncio.run(inspect_local(reader, result))

        assert result['status'] == 'pending'
        assert result['address'] == '1.1.5'


class TestCouplerCandidates:
    @pytest.mark.parametrize('local,target,expected', (
        ('1.1.5', '1.1.7', ()),
        ('1.1.5', '1.1.5', ()),
        ('1.1.5', '1.2.7', ('1.1.0', '1.2.0')),
        ('1.1.5', '2.3.7', ('1.1.0', '1.0.0', '2.0.0', '2.3.0')),
        ('1.0.5', '2.3.7', ('1.0.0', '2.0.0', '2.3.0')),
        ('1.1.5', '2.0.7', ('1.1.0', '1.0.0', '2.0.0')),
        ('1.1.5', '1.0.7', ('1.1.0',)),
        ('1.0.5', '1.2.7', ('1.2.0',)),
        ('1.1.0', '1.2.7', ('1.2.0',)),
        ('1.1.5', '1.2.0', ('1.1.0',)),
        ('1.0.0', '2.0.7', ('2.0.0',)),
        ('0.1.5', '1.1.7', ('0.1.0', '1.0.0', '1.1.0')),
        ('1.1.5', '0.1.7', ('1.1.0', '1.0.0', '0.1.0')),
        ('1.2.5', '1.1.7', ('1.2.0', '1.1.0')),
    ))
    def test_the_candidates_lie_between_the_gateway_line_and_the_target_line(self, local, target, expected):
        assert coupler_candidates(local, target) == list(expected)

    def test_a_target_on_the_line_of_the_gateway_needs_no_coupler(self):
        assert coupler_candidates('3.4.1', '3.4.200') == []

    def test_the_result_is_a_list(self):
        assert type(coupler_candidates('1.1.5', '1.2.7')) is list

    @pytest.mark.parametrize('local,target', (('x', '1.1.7'), ('1.1.5', 'x'), ('', '1.1.7'), ('1.1.5', '16.1.1')))
    def test_an_invalid_address_is_refused(self, local, target):
        with pytest.raises(CouldNotParseAddress):
            coupler_candidates(local, target)


class TestInspectRouter:
    def test_a_router_with_a_standard_mask_has_the_standard_capacity_without_further_reads(self):
        for mask in (b'\x09\x10', b'\x09\x11'):
            reader = router_reader(mask=mask)

            result = asyncio.run(inspect_router(reader))

            assert result == {'status': 'standard_only', 'mask': '0x' + mask.hex().upper(), 'value': 15,
                              'source': 'CFG_2.6.2.3_DD0', 'trace': reader.report['trace']}
            assert reader.calls == ['Descriptor']

    @pytest.mark.parametrize('raw', (b'', b'\x09', b'\x09\x10\x00', b'\x09\x10\x00\x00'))
    def test_a_descriptor_of_another_length_is_refused(self, raw):
        with pytest.raises(APDUError):
            asyncio.run(inspect_router(router_reader(mask=raw)))

    def test_the_forwarding_capacity_of_the_router_object_is_the_result(self):
        reader = router_reader(object_types=(0, 3, 6), forwarding=100)

        result = asyncio.run(inspect_router(reader))

        assert result == {'status': 'present', 'value': 100, 'mask': '0x091A', 'trace': reader.report['trace'],
                          'object_index': 2, 'property_id': 58, 'role': 'forwarding_on_controlled_network',
                          'direction_verified': False}

    def test_the_router_object_is_found_at_each_position(self):
        for position in range(3):
            types = [0, 3, 3]
            types[position] = 6

            result = asyncio.run(inspect_router(router_reader(object_types=tuple(types))))

            assert result['object_index'] == position

    def test_an_unsupported_forwarding_value_is_reported_with_the_other_fields(self):
        result = asyncio.run(inspect_router(router_reader(forwarding=255)))

        assert result['status'] == 'unsupported_value'
        assert result['value'] == 255
        assert result['object_index'] == 1

    def test_a_router_without_router_object_is_unresolved_and_not_absent(self):
        result = asyncio.run(inspect_router(router_reader(object_types=(0, 3, 4))))

        assert result['status'] == 'router_object_unresolved'
        assert result['object_indices'] == []
        assert 'value' not in result

    def test_more_than_one_router_object_is_unresolved(self):
        result = asyncio.run(inspect_router(router_reader(object_types=(0, 6, 3, 6))))

        assert result['status'] == 'router_object_unresolved'
        assert result['object_indices'] == [1, 3]

    @pytest.mark.parametrize('io_list', ((2, 8), (9, 8), (4, 0), (4, 257)))
    def test_an_io_list_with_another_datatype_or_size_is_refused(self, io_list):
        with pytest.raises(APDUError):
            asyncio.run(inspect_router(router_reader(io_list=io_list)))

    @pytest.mark.parametrize('maximum', (2, 3, 256))
    def test_the_io_list_may_hold_up_to_256_elements(self, maximum):
        result = asyncio.run(inspect_router(router_reader(io_list=(4, maximum))))

        assert result['status'] == 'present'

    @pytest.mark.parametrize('count', (0, 3))
    def test_an_io_list_count_of_zero_or_above_the_maximum_is_refused(self, count):
        with pytest.raises(APDUError):
            asyncio.run(inspect_router(router_reader(io_list=(4, 2), count=count)))

    def test_an_io_list_of_one_element_is_valid(self):
        result = asyncio.run(inspect_router(router_reader(object_types=(0,), io_list=(4, 1))))

        assert result['status'] == 'router_object_unresolved'
        assert result['object_indices'] == []

    def test_an_io_list_that_is_exactly_full_is_read(self):
        result = asyncio.run(inspect_router(router_reader(object_types=(0, 6), io_list=(4, 2))))

        assert result['status'] == 'present'

    @pytest.mark.parametrize('router_type', ((2, 1), (4, 0), (4, 2)))
    def test_a_router_object_type_with_another_description_is_refused(self, router_type):
        with pytest.raises(APDUError):
            asyncio.run(inspect_router(router_reader(router_type=router_type)))

    def test_a_router_object_that_reports_another_type_is_refused(self):
        reader = router_reader()
        reader.values[1, 1, 1, 1] = b'\x00\x03'

        with pytest.raises(ValueError):
            asyncio.run(inspect_router(reader))

    @pytest.mark.parametrize('forwarding_type', ((2, 1), (4, 0), (4, 2)))
    def test_a_forwarding_capacity_with_another_description_is_refused(self, forwarding_type):
        with pytest.raises(APDUError):
            asyncio.run(inspect_router(router_reader(forwarding_type=forwarding_type)))

    def test_a_forwarding_capacity_of_another_width_is_refused(self):
        reader = router_reader()
        reader.values[1, 58, 1, 1] = b'\x0f'

        with pytest.raises(APDUError):
            asyncio.run(inspect_router(reader))


def observed_path(**changes):
    """The path of a target on the line of the gateway after a complete, consistent observation."""
    path = {
        'target': {'status': 'present', 'value': 15},
        'local_interface': {
            'status': 'present', 'router_address': '1.1.5', 'tunnel_address': '1.1.250',
            'knxnetip_description': {'individual_address': '1.1.5'},
            'device_capacity': {'status': 'present', 'value': 100},
            'bus_access': {'status': 'present', 'value': 96},
            'own_management': {'status': 'present', 'value': 80}},
        'candidate_observations': [], 'session_consistent': True}
    return path | changes


def summary(path=None, *, local_address='1.1.5', target='1.1.7'):
    path = observed_path() if path is None else path
    summarize_path(path, local_address=local_address, target=target)
    return path


class TestAddressConflict:
    @pytest.mark.parametrize('router,described,expected', (
        ('1.1.5', '1.1.5', False), ('1.1.5', '1.1.6', True), ('1.1.5', None, False), (None, '1.1.5', False),
        (None, None, False), ('1.1.5', 5, False), (5, '1.1.5', False), ('1.1.5', '', True)), ids=safe_id)
    def test_two_different_addresses_are_a_conflict(self, router, described, expected):
        local = {'router_address': router, 'knxnetip_description': {'individual_address': described}}

        assert address_conflict(local) is expected

    @pytest.mark.parametrize('local', (
        'unqueried', None, 5, (), (('router_address', '1.1.5'),),
        (('router_address', '1.1.5'), ('knxnetip_description', 'x')),
        (('router_address', '1.1.5'), ('knxnetip_description', (('status', 'x'),))),
        (('knxnetip_description', (('individual_address', '1.1.5'),)),)), ids=safe_id)
    def test_without_both_addresses_there_is_no_conflict(self, local):
        assert address_conflict(thaw(local)) is False


class TestGatewayLinesClear:
    def local(self, **changes):
        return observed_path()['local_interface'] | changes

    def test_the_router_and_the_tunnel_on_the_line_of_the_target_are_clear(self):
        assert gateway_lines_clear(self.local(), '1.1.7') is True

    @pytest.mark.parametrize('local', (None, 'unqueried', 5, ('x',)), ids=safe_id)
    def test_a_local_interface_that_is_no_dictionary_is_not_clear(self, local):
        assert gateway_lines_clear(local, '1.1.7') is False

    @pytest.mark.parametrize('key', ('router_address', 'tunnel_address'))
    @pytest.mark.parametrize('value', (None, 5, b'1.1.5'), ids=safe_id)
    def test_a_missing_or_unusable_address_is_not_clear(self, key, value):
        assert gateway_lines_clear(self.local(**{key: value}), '1.1.7') is False

    @pytest.mark.parametrize('description', (None, 'x', (), (('individual_address', None),),
                                             (('individual_address', 5),), (('individual_address', '1.1.6'),)),
                             ids=safe_id)
    def test_a_description_that_does_not_name_the_router_address_is_not_clear(self, description):
        assert gateway_lines_clear(self.local(knxnetip_description=thaw(description)), '1.1.7') is False

    def test_a_router_on_another_line_than_the_target_is_not_clear(self):
        local = self.local(router_address='1.2.5', knxnetip_description={'individual_address': '1.2.5'})

        assert gateway_lines_clear(local, '1.1.7') is False

    def test_a_tunnel_on_another_line_than_the_target_is_not_clear(self):
        assert gateway_lines_clear(self.local(tunnel_address='1.2.250'), '1.1.7') is False

    def test_a_tunnel_in_another_area_is_not_clear(self):
        assert gateway_lines_clear(self.local(tunnel_address='2.1.250'), '1.1.7') is False

    @pytest.mark.parametrize('router', ('x', '1.1', '99.1.1'))
    def test_an_address_that_does_not_parse_is_not_clear(self, router):
        local = self.local(router_address=router, knxnetip_description={'individual_address': router})

        assert gateway_lines_clear(local, '1.1.7') is False

    def test_a_target_that_does_not_parse_is_not_clear(self):
        assert gateway_lines_clear(self.local(), 'x') is False


class TestSummarizePath:
    def test_a_target_on_the_gateway_line_with_all_capacities_is_a_direct_line_with_the_minimum(self):
        path = summary()

        assert path['status'] == 'direct_line'
        assert path['route_verified'] is True
        assert path['usable_download_budget'] == 15
        assert path['observed_minimum'] == 15
        assert path['target_address'] == '1.1.7'
        assert path['address_conflict'] is False
        assert path['units'].startswith('KNX management APDU length')

    def test_the_summary_returns_nothing_and_changes_the_path_in_place(self):
        path = observed_path()

        assert summarize_path(path, local_address='1.1.5', target='1.1.7') is None
        assert path['status'] == 'direct_line'

    @pytest.mark.parametrize('target,device,bus,expected', ((50, 40, 60, 40), (50, 60, 30, 30), (20, 60, 70, 20)))
    def test_the_minimum_of_target_device_and_bus_access_is_the_budget(self, target, device, bus, expected):
        path = observed_path(target={'status': 'present', 'value': target})
        path['local_interface']['device_capacity']['value'] = device
        path['local_interface']['bus_access']['value'] = bus

        assert summary(path)['usable_download_budget'] == expected

    def test_the_capacity_for_the_own_management_does_not_count(self):
        path = observed_path()
        path['local_interface']['own_management'] = {'status': 'present', 'value': 5}

        assert summary(path)['observed_minimum'] == 15

    def test_a_present_router_and_a_standard_router_count(self):
        path = observed_path(candidate_observations=[
            {'status': 'present', 'value': 70}, {'status': 'standard_only', 'value': 15}])
        path['target']['value'] = 90

        assert summary(path)['observed_minimum'] == 15

    @pytest.mark.parametrize('status', ('unsupported_value', 'router_object_unresolved', 'timeout', None))
    def test_a_router_with_another_status_does_not_count(self, status):
        path = observed_path(candidate_observations=[{'status': status, 'value': 1}])

        assert summary(path)['observed_minimum'] == 15

    def test_a_router_without_a_status_does_not_count(self):
        path = observed_path(candidate_observations=[{'value': 1}])

        assert summary(path)['observed_minimum'] == 15

    def test_a_router_capacity_lowers_the_minimum_but_not_the_proof_of_the_line(self):
        path = observed_path(candidate_observations=[{'status': 'present', 'value': 8}])

        summary(path)

        assert path['observed_minimum'] == 8
        assert path['usable_download_budget'] == 8
        assert path['status'] == 'direct_line'

    def test_an_inconsistent_session_clears_every_value(self):
        path = summary(observed_path(session_consistent=False))

        assert path['observed_minimum'] is None
        assert path['usable_download_budget'] is None
        assert path['route_verified'] is False
        assert path['status'] == 'unresolved'

    @pytest.mark.parametrize('flag', (None, 1, 'yes', 0))
    def test_a_session_that_is_not_confirmed_gives_no_verified_line_but_keeps_the_minimum(self, flag):
        path = summary(observed_path(session_consistent=flag))

        assert path['observed_minimum'] == 15
        assert path['route_verified'] is False
        assert path['usable_download_budget'] is None
        assert path['status'] == 'unresolved'

    def test_a_missing_session_flag_gives_no_verified_line(self):
        path = observed_path()
        del path['session_consistent']

        assert summary(path)['route_verified'] is False

    def test_without_any_observation_there_is_no_minimum(self):
        path = summary({'session_consistent': True})

        assert path['observed_minimum'] is None
        assert path['route_verified'] is False
        assert path['status'] == 'unresolved'
        assert path['address_conflict'] is False

    def test_a_local_interface_that_is_not_queried_adds_only_the_target(self):
        path = summary(observed_path(local_interface='unqueried'))

        assert path['observed_minimum'] == 15
        assert path['route_verified'] is False

    @pytest.mark.parametrize('status', ('unsupported_value', 'timeout', 'pending'))
    def test_a_local_interface_that_is_not_present_adds_no_capacity(self, status):
        path = observed_path()
        path['local_interface']['status'] = status
        path['target']['value'] = 200

        summary(path)

        assert path['observed_minimum'] == 200
        assert path['route_verified'] is False

    @pytest.mark.parametrize('key', ('device_capacity', 'bus_access'))
    def test_a_capacity_that_is_not_present_adds_no_value_and_breaks_the_proof(self, key):
        path = observed_path()
        path['local_interface'][key] = {'status': 'unsupported_value', 'value': 1}
        path['target']['value'] = 200

        summary(path)

        assert path['observed_minimum'] == (100 if key == 'bus_access' else 96)
        assert path['route_verified'] is False

    @pytest.mark.parametrize('key', ('device_capacity', 'bus_access'))
    def test_a_missing_capacity_breaks_the_proof(self, key):
        path = observed_path()
        del path['local_interface'][key]

        summary(path)

        assert path['route_verified'] is False
        assert path['observed_minimum'] == 15

    @pytest.mark.parametrize('target', (None, 'x', (('status', 'timeout'),),
                                        (('status', 'unsupported_value'), ('value', 3))), ids=safe_id)
    def test_a_target_that_is_not_present_adds_no_value_and_breaks_the_proof(self, target):
        path = observed_path(target=thaw(target))

        summary(path)

        assert path['observed_minimum'] == 96
        assert path['route_verified'] is False

    def test_a_missing_target_breaks_the_proof(self):
        path = observed_path()
        del path['target']

        assert summary(path)['route_verified'] is False

    def test_without_a_proven_gateway_address_there_is_no_direct_line(self):
        path = summary(local_address=None)

        assert path['route_verified'] is False
        assert path['status'] == 'unresolved'
        assert path['observed_minimum'] == 15

    def test_another_gateway_address_than_the_router_address_is_no_direct_line(self):
        assert summary(local_address='1.1.6')['route_verified'] is False

    def test_a_target_behind_a_coupler_is_no_direct_line_but_keeps_the_minimum(self):
        path = observed_path()
        path['local_interface'].update(router_address='1.1.5')

        summary(path, target='1.2.7')

        assert path['route_verified'] is False
        assert path['status'] == 'unresolved'
        assert path['usable_download_budget'] is None
        assert path['observed_minimum'] == 15
        assert path['target_address'] == '1.2.7'

    def test_a_tunnel_address_on_another_line_is_no_direct_line(self):
        path = observed_path()
        path['local_interface']['tunnel_address'] = '1.2.250'

        assert summary(path)['route_verified'] is False

    def test_a_missing_description_is_no_direct_line(self):
        path = observed_path()
        path['local_interface']['knxnetip_description'] = {'status': 'not_requested'}

        assert summary(path)['route_verified'] is False

    def test_a_conflict_between_description_and_router_address_is_reported_and_no_direct_line(self):
        path = observed_path()
        path['local_interface']['knxnetip_description'] = {'individual_address': '1.1.9'}

        summary(path)

        assert path['address_conflict'] is True
        assert path['route_verified'] is False

    def test_a_present_target_value_is_used_as_it_is(self):
        path = observed_path(target={'status': 'present', 'value': 33})
        path['local_interface']['device_capacity']['value'] = 120
        path['local_interface']['bus_access']['value'] = 130

        assert summary(path)['usable_download_budget'] == 33
