"""The in-memory System B device: faults, descriptions, load state machines, properties and memory."""
import asyncio
import math

import pytest

from configuration.conftest import refused
from downloads.ids import safe_id
from knxplain.downloads.engine import SimulationError
from knxplain.simulation import download
from knxplain.simulation.download import Fault, SimulatedSystemBDevice, SimulationDisconnected
from knxplain.transport.apdu import APDUCapacity, APDUError, PropertyAccessError
from simulation.systemb_data import (Clock, allocate, allocation_event, complete, data, describe, device, event,
                                     load, loading, memory_read, memory_write, read, run, send, start_loading,
                                     unload, write)

SERVICES = ['Connect', 'Disconnect', 'Identity', 'ObjectType', 'Description', 'RestartModel', 'LoadEvent',
            'ReadProperty', 'WriteProperty', 'MemoryRead', 'MemoryWrite', 'UserMemoryRead', 'UserMemoryWrite']
KINDS = ['reject', 'timeout', 'disconnect', 'wrong_target', 'short', 'corrupt', 'wrong_state', 'null_reference',
         'timeout_after_apply', 'wrong_apci', 'wrong_count', 'trailing_bytes', 'reserved_bits']
APDU_KINDS = ['wrong_apci', 'wrong_count', 'trailing_bytes', 'reserved_bits']


class TestFault:
    @pytest.mark.parametrize('service', SERVICES)
    def test_every_model_service_can_fail(self, service):
        assert Fault(service).service == service

    def test_the_first_occurrence_is_rejected_by_default(self):
        fault = Fault('Connect')

        assert (fault.occurrence, fault.kind) == (1, 'reject')

    @pytest.mark.parametrize('kind', KINDS)
    def test_every_fault_kind_is_known(self, kind):
        assert Fault('ReadProperty', 2, kind).kind == kind

    @pytest.mark.parametrize('occurrence', [0, -1, True, 1.0, '1', None], ids=safe_id)
    def test_an_invalid_occurrence_is_refused(self, occurrence):
        with pytest.raises(SimulationError):
            Fault('Connect', occurrence)

    @pytest.mark.parametrize('service', ['connect', 'Restart', 'SecurityModeRead', ''])
    def test_an_unknown_service_is_refused(self, service):
        with pytest.raises(SimulationError):
            Fault(service)

    def test_an_unknown_kind_is_refused(self):
        with pytest.raises(SimulationError):
            Fault('ReadProperty', 1, 'explode')

    @pytest.mark.parametrize('kind', APDU_KINDS)
    @pytest.mark.parametrize('service', ['Connect', 'Identity', 'RestartModel', 'MemoryWrite', 'UserMemoryWrite'])
    def test_an_apdu_fault_needs_a_service_with_a_response(self, service, kind):
        with pytest.raises(SimulationError):
            Fault(service, 1, kind)

    @pytest.mark.parametrize('kind', APDU_KINDS)
    @pytest.mark.parametrize('service', ['ReadProperty', 'MemoryRead', 'UserMemoryRead', 'LoadEvent'])
    def test_an_apdu_fault_fits_a_service_with_a_response(self, service, kind):
        assert Fault(service, 1, kind).kind == kind


class TestConstruction:
    @pytest.mark.parametrize('delay', [-1, -.5, math.nan, math.inf, True, '1', None], ids=safe_id)
    def test_an_invalid_transition_delay_is_refused(self, delay):
        with pytest.raises(SimulationError):
            SimulatedSystemBDevice(transition_delay=delay)

    @pytest.mark.parametrize('delay', [0, .5, 3])
    def test_a_delay_that_is_not_negative_is_kept(self, delay):
        assert SimulatedSystemBDevice(transition_delay=delay).transition_delay == delay

    @pytest.mark.parametrize('mode', [1, 0, None, 'true'], ids=safe_id)
    def test_a_verify_mode_that_is_no_bool_is_refused(self, mode):
        with pytest.raises(SimulationError):
            SimulatedSystemBDevice(memory_verify_mode=mode)

    def test_the_defaults_describe_a_loaded_device(self):
        model = SimulatedSystemBDevice()

        assert model.stuck_transitions is False and model.requested_memory_verify_mode is False
        assert model.memory_verify_mode is False and model.device_control == 0 and model.transition_delay == 0
        assert model.session_level == 15 and model.connected is False and model.faults == ()
        assert model.states == {1: 1, 2: 1, 3: 1, 4: 1, 5: 1}
        assert model.free_authorize_level is None and model.capacity == APDUCapacity()
        assert model.object_indices == {1: 1, 2: 2, 3: 3, 4: 4, 5: 5}
        assert model.object_types == {0: 0, 1: 1, 2: 2, 3: 9, 4: 3, 5: 4}
        assert model.table_objects == {1, 2, 3}
        assert model.bases == {4: 0xFFFC, 3: 0x12000, 1: 0x13000, 2: 0x14000}
        assert model.memory == {} and model.allocations == {} and model.calls == [] and model.counts == {}

    def test_a_permutation_moves_the_types_tables_and_bases(self):
        model = SimulatedSystemBDevice(object_indices={1: 5, 2: 4, 3: 3, 4: 2, 5: 1})

        assert model.object_types == {0: 0, 5: 1, 4: 2, 3: 9, 2: 3, 1: 4}
        assert model.table_objects == {5, 4, 3}
        assert model.bases == {2: 0xFFFC, 3: 0x12000, 5: 0x13000, 4: 0x14000}
        assert read(device(object_indices={1: 5, 2: 4, 3: 3, 4: 2, 5: 1}), 2, 13) == bytes.fromhex('0064184110')

    @pytest.mark.parametrize('indices', [
        {1: 1, 2: 2, 3: 3, 4: 4}, {1: 1, 2: 2, 3: 3, 4: 4, 6: 5}, {1: 1, 2: 2, 3: 3, 4: 4, 5: 4},
        {1: 1, 2: 2, 3: 3, 4: 4, 5: 6}], ids=safe_id)
    def test_an_object_mapping_that_is_no_permutation_is_refused(self, indices):
        with pytest.raises(SimulationError):
            SimulatedSystemBDevice(object_indices=dict(indices))

    def test_given_bases_replace_the_default_bases_by_reference(self):
        model = SimulatedSystemBDevice(bases={4: 0x200, 1: 0x300}, object_indices={1: 4, 2: 2, 3: 3, 4: 1, 5: 5})

        assert model.bases == {1: 0x200, 4: 0x300}

    def test_the_capacity_context_is_checked(self):
        with pytest.raises(SimulationError):
            SimulatedSystemBDevice(capacity=(16, 16))

    def test_a_given_capacity_is_kept(self):
        capacity = APDUCapacity(20, 21)

        assert SimulatedSystemBDevice(capacity=capacity).capacity is capacity

    @pytest.mark.parametrize('options', [{'unloaded': 1}, {'unloaded': None}, {'manufacturer': -1},
                                         {'manufacturer': 0x10000}, {'manufacturer': True},
                                         {'manufacturer': '100'}], ids=safe_id)
    def test_an_invalid_program_state_is_refused(self, options):
        with pytest.raises(SimulationError):
            SimulatedSystemBDevice(**options)

    @pytest.mark.parametrize('manufacturer', [0, 0xFFFF])
    def test_the_manufacturer_bounds_are_accepted(self, manufacturer):
        model = device(manufacturer=manufacturer)

        assert read(model, 4, 13) == manufacturer.to_bytes(2, 'big') + bytes.fromhex('184110')

    def test_an_unloaded_device_holds_an_empty_program(self):
        model = device(unloaded=True)

        assert model.states == {1: 0, 2: 0, 3: 0, 4: 0, 5: 0}
        assert read(model, 4, 13) == bytes.fromhex('0064ffffff')

    def test_the_second_program_is_empty_and_the_table_entry_is_fixed(self):
        model = device()

        assert read(model, 5, 13) == bytes(5)
        assert read(model, 0, 56) == b'\x00\x0f'

    @pytest.mark.parametrize('level', [-1, 16, True, 1.0, '0'], ids=safe_id)
    def test_an_invalid_free_access_level_is_refused(self, level):
        with pytest.raises(SimulationError):
            SimulatedSystemBDevice(free_authorize_level=level)

    @pytest.mark.parametrize('level', [0, 15])
    def test_a_free_access_level_in_range_is_kept(self, level):
        assert SimulatedSystemBDevice(free_authorize_level=level).free_authorize_level == level

    def test_properties_of_another_product_are_placed_at_their_runtime_object(self):
        extra = {(0, 80): ((4, False, 1, 255), b'\x01\x02'), (4, 81): ((2, False, 1, 255), bytearray(b'\x07'))}

        model = device(object_indices={1: 1, 2: 2, 3: 3, 4: 5, 5: 4}, device_properties=extra)

        assert read(model, 0, 80) == b'\x01\x02'
        assert read(model, 5, 81) == b'\x07'
        assert type(model.properties[5, 81, 1]) is bytes


class TestDescriptions:
    TABLE = {
        (0, 1): (4, False, 1, 255), (1, 1): (4, False, 1, 255), (5, 1): (4, False, 1, 255),
        (0, 71): (4, False, 6, 255), (0, 14): (51, True, 1, 255), (0, 56): (4, False, 1, 255),
        (1, 5): (0, True, 1, 255), (5, 5): (0, True, 1, 255), (1, 7): (9, False, 1, 255), (5, 7): (9, False, 1, 255),
        (4, 13): (21, True, 1, 255), (5, 13): (21, True, 1, 255), (1, 27): (24, False, 1, 255),
        (2, 27): (24, False, 1, 255), (3, 27): (24, False, 1, 255), (4, 27): (24, True, 8, 255),
    }

    @pytest.mark.parametrize('obj, pid', sorted(TABLE))
    def test_a_property_is_described_with_type_right_count_and_access(self, obj, pid):
        pdt, writable, count, access = self.TABLE[obj, pid]

        raw = describe(device(), obj, pid)

        assert raw == bytes([obj, pid, 1, pdt | (128 if writable else 0)]) + count.to_bytes(2, 'big') + bytes([access])

    @pytest.mark.parametrize('obj, pid', [(1, 13), (2, 13), (3, 13), (5, 27), (0, 5), (0, 7), (1, 99), (6, 1)])
    def test_an_absent_property_has_a_zero_description(self, obj, pid):
        assert describe(device(), obj, pid) == bytes([obj, pid, 1, 0, 0, 0, 0])


class TestExchange:
    def test_the_requests_are_logged_as_copies_and_counted(self):
        model = device()
        request = {'service': 'ReadProperty', 'object_index': 0, 'property_id': 56, 'start_index': 1, 'count': 1}

        run(model.exchange(request))
        request['count'] = 9
        run(model.exchange({'service': 'Identity'}))
        run(model.exchange({'service': 'Identity'}))

        assert model.calls[0]['count'] == 1
        assert model.counts == {'ReadProperty': 1, 'Identity': 2}

    def test_a_response_keeps_the_request_fields_and_the_apdu_bytes(self):
        response = send(device(), 'ReadProperty', object_index=0, property_id=56, start_index=1, count=1)

        assert response == {'service': 'ReadProperty', 'object_index': 0, 'property_id': 56, 'start_index': 1,
                            'count': 1, 'data': b'\x00\x0f',
                            '_apdu': {'request_hex': '03d500381001', 'response_hex': '03d600381001000f'}}

    def test_a_service_without_apdu_has_no_apdu_entry(self):
        response = send(device(), 'Identity')

        assert response == {'service': 'Identity', 'data': bytes.fromhex('07b00064184110')}

    def test_an_unknown_service_is_refused(self):
        with refused(SimulationError):
            send(device(), 'Explode')

    def test_a_service_outside_a_connection_is_refused(self):
        with pytest.raises(SimulationError):
            send(device(connected=False), 'Identity')

    def test_connect_and_disconnect_open_and_close_the_session(self):
        model = device(connected=False)

        assert data(model, 'Connect') == b'' and model.connected
        assert data(model, 'Disconnect') == b'' and not model.connected

    def test_a_second_connect_is_refused(self):
        with pytest.raises(SimulationError):
            send(device(), 'Connect')

    def test_connect_clears_only_the_verify_mode_bit(self):
        model = device(connected=False)
        model.device_control = 0xFF

        send(model, 'Connect')

        assert model.device_control == 0xFB

    def test_closing_the_connection_clears_only_the_verify_mode_bit(self):
        model = device()
        model.device_control = 0xFF

        model.close_connection()

        assert (model.connected, model.device_control, model.memory_verify_mode) == (False, 0xFB, False)

    def test_disconnect_is_possible_without_a_connection(self):
        assert data(device(connected=False), 'Disconnect') == b''

    def test_a_capacity_that_is_too_small_refuses_the_request(self):
        model = device(capacity=APDUCapacity(5, 16))

        with pytest.raises(APDUError):
            read(model, 0, 56)

    def test_a_capacity_that_is_too_small_refuses_the_response(self):
        model = device(capacity=APDUCapacity(16, 7))

        with pytest.raises(APDUError):
            read(model, 0, 56)


class TestFaults:
    def test_a_rejected_request_changes_nothing(self):
        model = device(('LoadEvent', 'reject'))

        with refused(SimulationError):
            unload(model, 4)

        assert model.states[4] == 1

    def test_a_lost_connection_closes_the_session(self):
        model = device(('Identity', 'disconnect'))

        with refused(SimulationDisconnected):
            send(model, 'Identity')

        assert not model.connected

    def test_a_lost_connection_is_a_connection_error(self):
        assert issubclass(SimulationDisconnected, ConnectionError)

    @pytest.mark.parametrize('kind, state', [('timeout', 1), ('timeout_after_apply', 0)])
    def test_a_missing_answer_keeps_or_applies_the_change(self, kind, state):
        model = device(('LoadEvent', kind))

        async def attempt():
            async with asyncio.timeout(.01):
                await model.exchange({'service': 'LoadEvent', 'object_index': 4, 'property_id': 5,
                                      'start_index': 1, 'count': 1, 'data': event(4)})

        with pytest.raises(TimeoutError):
            run(attempt())
        assert model.states[4] == state

    def test_only_the_named_occurrence_of_the_named_service_fails(self):
        model = device(('ReadProperty', 'reject', 2))

        read(model, 0, 56)
        send(model, 'Identity')
        with refused(SimulationError):
            read(model, 0, 56)
        assert read(model, 0, 56) == b'\x00\x0f'

    def test_a_fault_of_another_service_does_not_apply(self):
        model = device(('MemoryRead', 'reject'))

        assert read(model, 0, 56) == b'\x00\x0f'

    def test_a_wrong_target_is_named_in_the_answer(self):
        response = send(device(('ReadProperty', 'wrong_target')), 'ReadProperty', object_index=0, property_id=56,
                        start_index=1, count=1)

        assert response['object_index'] == 255 and response['data'] == b'\x00\x0f'

    @pytest.mark.parametrize('kind, expected', [('short', b'\x00'), ('corrupt', b'\xff\x0f'),
                                                ('wrong_state', b'\x03'), ('null_reference', bytes(4))],
                             ids=safe_id)
    def test_a_data_fault_changes_the_answer_data(self, kind, expected):
        assert data(device(('ReadProperty', kind)), 'ReadProperty', object_index=0, property_id=56, start_index=1,
                    count=1) == expected

    def test_corrupting_an_empty_answer_gives_one_byte(self):
        assert data(device(('Identity', 'corrupt'), connected=True), 'Disconnect') == b''
        model = device(('Disconnect', 'corrupt'))

        assert data(model, 'Disconnect') == b'!'

    @staticmethod
    def response_hex(kind, service, **fields):
        model = device((service, kind))
        if service != 'ReadProperty':
            loading(model, 4, 16)
        return send(model, service, **fields)['_apdu']['response_hex']

    def test_a_wrong_apci_replaces_the_first_two_bytes(self):
        assert self.response_hex('wrong_apci', 'ReadProperty', object_index=0, property_id=56, start_index=1,
                                 count=1) == '000000381001000f'

    def test_a_trailing_byte_is_appended(self):
        assert self.response_hex('trailing_bytes', 'ReadProperty', object_index=0, property_id=56, start_index=1,
                                 count=1) == '03d600381001000f00'

    def test_reserved_bits_are_set_in_the_first_byte(self):
        assert self.response_hex('reserved_bits', 'ReadProperty', object_index=0, property_id=56, start_index=1,
                                 count=1) == '07d600381001000f'

    def test_a_wrong_count_of_a_property_changes_the_count_nibble(self):
        assert self.response_hex('wrong_count', 'ReadProperty', object_index=0, property_id=56, start_index=1,
                                 count=1) == '03d600380001000f'

    def test_a_wrong_count_of_a_load_event_changes_the_count_nibble(self):
        model = device(('LoadEvent', 'wrong_count'))

        response = send(model, 'LoadEvent', object_index=4, property_id=5, start_index=1, count=1, data=event(1))

        assert response['_apdu']['response_hex'] == '03d60405000102'

    def test_a_wrong_count_of_memory_changes_the_count_in_the_header(self):
        assert self.response_hex('wrong_count', 'MemoryRead', address=0xFFFC, count=2) == '0243fffc0000'

    def test_a_wrong_count_of_user_memory_changes_the_third_byte(self):
        model = device(('UserMemoryRead', 'wrong_count'))
        loading(model, 3, 16)

        response = send(model, 'UserMemoryRead', address=0x12000, count=2)

        assert response['_apdu']['response_hex'] == '02c11320000000'

    def test_a_memory_write_without_verify_mode_has_no_response_to_damage(self):
        model = device(('MemoryWrite', 'reject', 2))
        loading(model, 4, 16)

        response = send(model, 'MemoryWrite', address=0xFFFC, count=1, data=b'\x01')

        assert response['_apdu'] == {'request_hex': '0281fffc01', 'response_hex': None}


class TestFaultDetails:
    def test_a_short_answer_loses_the_last_byte(self):
        assert data(device(('Identity', 'short')), 'Identity') == bytes.fromhex('07b000641841')

    @pytest.mark.parametrize('service, fields, expected', [
        ('WriteProperty', {'object_index': 0, 'property_id': 14, 'start_index': 1, 'count': 1, 'data': b'\x00'},
         '03d6000e000100'),
        ('ObjectType', {'object_index': 1}, '03d6010100010001')], ids=['write', 'object type'])
    def test_a_wrong_count_of_another_property_service_changes_the_count_nibble(self, service, fields, expected):
        response = send(device((service, 'wrong_count')), service, **fields)

        assert response['_apdu']['response_hex'] == expected

    def test_the_reserved_bit_is_the_third_bit_of_the_first_byte(self):
        model = device(('MemoryRead', 'reserved_bits'))
        loading(model, 4, 16)

        response = send(model, 'MemoryRead', address=0xFFFC, count=1)

        assert response['_apdu']['response_hex'] == '0641fffc00'


class TestSecurityAndAuthorize:
    @pytest.mark.parametrize('mode, answer', [('off', b'\0\0\0'), ('on', b'\0\0\1')], ids=safe_id)
    def test_the_security_mode_answer(self, mode, answer):
        model = device()
        model.security_mode = mode

        assert data(model, 'SecurityModeRead') == answer

    def test_a_model_without_the_service_does_not_answer(self):
        model = device()
        model.security_mode = 'unsupported'

        with refused(SimulationError):
            data(model, 'SecurityModeRead')

    def test_an_invalid_security_mode_is_refused(self):
        model = device()
        model.security_mode = 'maybe'

        with pytest.raises(SimulationError):
            data(model, 'SecurityModeRead')

    def test_the_free_key_sets_the_session_level(self):
        model = device(free_authorize_level=3)

        assert data(model, 'Authorize') == b'\x03' and model.session_level == 3

    def test_a_model_without_free_level_knows_no_authorize(self):
        with pytest.raises(SimulationError):
            data(device(), 'Authorize')

    def test_the_session_level_decides_on_access(self):
        model = device(device_properties={(0, 80): ((2, False, 1, 0x22), b'\x05')}, free_authorize_level=2)

        with pytest.raises(PropertyAccessError):
            read(model, 0, 80)
        data(model, 'Authorize')
        assert read(model, 0, 80) == b'\x05'

    def test_a_write_needs_the_write_level(self):
        model = device(device_properties={(4, 80): ((2, True, 1, 0xF2), b'\x05')})
        loading(model, 4, 16)

        with pytest.raises(PropertyAccessError):
            write(model, 4, 80, b'\x06')


class TestPropertyRead:
    def test_the_type_of_an_object_is_two_bytes(self):
        assert data(device(), 'ObjectType', object_index=3) == b'\x00\x09'

    def test_the_identity_is_the_mask_and_the_program(self):
        assert data(device(), 'Identity') == bytes.fromhex('07b0') + bytes.fromhex('0064184110')

    def test_element_zero_of_a_single_property_counts_one(self):
        assert read(device(), 0, 56, start=0) == b'\x00\x01'

    def test_element_zero_of_the_object_list_counts_the_objects(self):
        assert read(device(), 0, 71, start=0) == b'\x00\x06'

    def test_element_zero_of_the_memory_descriptors_counts_the_records(self):
        model = device()
        model.properties[4, 27, 1] = bytes(8)
        model.properties[4, 27, 2] = bytes(8)

        assert read(model, 4, 27, start=0) == b'\x00\x02'

    def test_element_zero_of_an_element_array_counts_the_elements(self):
        model = device(device_properties={(1, 53): ((51, True, 4, 255), b'\x01')})
        model.element_arrays = frozenset({(1, 53)})
        model.properties[1, 53, 2] = b'\x02'

        assert read(model, 1, 53, start=0) == b'\x00\x02'

    def test_the_object_list_starts_at_the_first_element(self):
        assert read(device(), 0, 71, start=1, count=2) == bytes.fromhex('00000001')

    def test_element_zero_of_a_property_without_stored_value_counts_one(self):
        assert read(device(), 0, 14, start=0) == b'\x00\x01'

    def test_element_zero_ignores_the_count_of_the_request(self):
        assert read(device(), 0, 56, start=0, count=3) == b'\x00\x01'

    @pytest.mark.parametrize('start', [1, 2])
    def test_a_read_of_more_elements_than_described_is_refused(self, start):
        with pytest.raises(APDUError):
            read(device(), 0, 56, start=start, count=2)

    def test_the_object_list_returns_the_requested_range(self):
        assert read(device(), 0, 71, start=2, count=3) == bytes.fromhex('000100020009')

    def test_the_load_state_of_an_object_is_one_byte(self):
        model = device()
        model.states[2] = 3

        assert read(model, 2, 5) == b'\x03'

    def test_the_table_reference_is_the_allocation_base(self):
        model = device()
        loading(model, 3, 16)

        assert read(model, 3, 7) == bytes.fromhex('00012000')

    def test_an_object_without_allocation_has_the_reference_zero(self):
        assert read(device(), 3, 7) == bytes(4)

    def test_the_device_control_reads_the_current_value(self):
        model = device()
        model.device_control = 5

        assert read(model, 0, 14) == b'\x05'

    def test_several_elements_are_joined(self):
        model = device()
        model.descriptions[4, 80] = (2, False, 3, 255)
        for n in (1, 2, 3):
            model.properties[4, 80, n] = bytes([n])

        assert read(model, 4, 80, start=2, count=2) == b'\x02\x03'

    def test_a_range_beyond_the_property_is_refused(self):
        with pytest.raises(APDUError):
            read(device(), 0, 56, start=2)


class TestPropertyWrite:
    def test_the_device_control_is_written_in_any_state(self):
        model = device()

        assert write(model, 0, 14, b'\x04') == b'\x04'
        assert model.device_control == 4 and model.memory_verify_mode is True

    @pytest.mark.parametrize('raw', [b'\x04\x00'], ids=safe_id)
    def test_a_device_control_write_has_one_byte(self, raw):
        with pytest.raises(SimulationError):
            write(device(), 0, 14, raw)

    def test_the_program_identity_is_written_while_loading(self):
        model = device()
        start_loading(model, 4)

        assert write(model, 4, 13, b'\0\1\2\3\4') == b'\0\1\2\3\4'
        assert read(model, 4, 13) == b'\0\1\2\3\4'

    def test_a_memory_descriptor_is_written_while_loading(self):
        model = device()
        start_loading(model, 4)

        write(model, 4, 27, bytes(range(8)), start=3)

        assert model.properties[4, 27, 3] == bytes(range(8))

    def test_a_write_outside_loading_is_refused(self):
        with pytest.raises(SimulationError):
            write(device(), 4, 13, bytes(5))

    def test_a_write_of_two_elements_is_refused(self):
        model = device(capacity=APDUCapacity(40, 40))
        start_loading(model, 4)

        with pytest.raises(SimulationError):
            write(model, 4, 27, bytes(16), count=2)

    def test_a_write_of_another_property_is_refused(self):
        model = device()
        model.descriptions[4, 80] = (2, True, 1, 255)
        start_loading(model, 4)

        with pytest.raises(SimulationError):
            write(model, 4, 80, b'\x01')

    def test_a_write_with_the_wrong_width_is_refused(self):
        model = device()
        start_loading(model, 4)

        with pytest.raises(SimulationError):
            write(model, 4, 13, bytes(4))

    @staticmethod
    def array():
        model = device(device_properties={(1, 53): ((4, True, 8, 255), b'\x00\x09')})
        model.element_arrays = frozenset({(1, 53)})
        model.properties[1, 53, 5] = b'\x00\x08'
        start_loading(model, 1)
        return model

    def test_an_element_array_is_replaced_by_the_written_elements(self):
        model = self.array()

        assert write(model, 1, 53, b'\x00\x01\x00\x02', count=2) == b'\x00\x01\x00\x02'

        assert {k: v for k, v in model.properties.items() if k[:2] == (1, 53)} == {
            (1, 53, 1): b'\x00\x01', (1, 53, 2): b'\x00\x02'}

    def test_an_element_array_write_starts_at_the_first_element(self):
        with pytest.raises(SimulationError):
            write(self.array(), 1, 53, b'\x00\x01', start=2)

    def test_an_element_array_is_written_only_while_loading(self):
        model = self.array()
        complete(model, 1)

        with pytest.raises(SimulationError):
            write(model, 1, 53, b'\x00\x01')

    def test_an_element_array_needs_the_full_width_of_every_element(self):
        with pytest.raises(SimulationError):
            write(self.array(), 1, 53, b'\x00\x01\x00', count=2)


class TestRestart:
    def test_a_loaded_device_restarts_and_closes_the_session(self):
        model = device()

        assert data(model, 'RestartModel') == b'' and not model.connected

    def test_an_unloaded_object_blocks_the_restart(self):
        model = device()
        unload(model, 2)

        with pytest.raises(SimulationError):
            data(model, 'RestartModel')

    def test_an_absent_second_program_does_not_block_the_restart(self):
        model = device()
        unload(model, 5)

        assert data(model, 'RestartModel') == b''

    def test_a_present_second_program_must_be_loaded(self):
        model = device()
        model.properties[5, 13, 1] = b'\0\0\0\0\x01'
        unload(model, 5)

        with pytest.raises(SimulationError):
            data(model, 'RestartModel')


class TestLoadStateMachine:
    def test_an_event_has_ten_bytes(self):
        with pytest.raises(SimulationError):
            load(device(), 4, bytes(9))

    def test_unload_ends_unloaded_and_frees_the_allocation(self):
        model = device()
        loading(model, 4, 16)

        assert unload(model, 4) == b'\x00'
        assert model.states[4] == 0 and model.allocations == {}

    def test_unload_of_an_object_without_allocation_is_possible(self):
        assert unload(device(), 2) == b'\x00'

    @pytest.mark.parametrize('state', [0, 1, 2])
    def test_start_loading_from_a_resting_state(self, state):
        model = device()
        model.states[4] = state

        assert start_loading(model, 4) == b'\x02' and model.states[4] == 2

    @pytest.mark.parametrize('state', [3, 4, 5])
    def test_start_loading_from_another_state_is_ignored(self, state):
        model = device()
        model.states[4] = state

        assert start_loading(model, 4) == bytes([state]) and model.states[4] == state

    @pytest.mark.parametrize('command', [0, 5, 9])
    def test_an_unknown_event_is_ignored(self, command):
        model = device()

        assert load(model, 4, event(command)) == b'\x01'

    def test_completion_outside_loading_is_ignored(self):
        model = device()

        assert complete(model, 4) == b'\x01' and model.states[4] == 1

    def test_completion_ends_loaded(self):
        model = device()
        start_loading(model, 4)

        assert complete(model, 4) == b'\x01' and model.states[4] == 1

    def test_the_load_control_must_be_writable(self):
        model = device()
        model.descriptions[4, 5] = (0, False, 1, 255)

        with pytest.raises(APDUError):
            unload(model, 4)

    def test_a_load_control_write_via_write_property_is_an_event(self):
        model = device()

        assert write(model, 4, 5, event(4)) == b'\x00' and model.states[4] == 0


class TestAllocation:
    def test_an_allocation_keeps_the_loading_state(self):
        model = device()

        assert loading(model, 3, 4) == b'\x02'
        base, raw = model.allocations[3]
        assert (base, bytes(raw)) == (0x12000, bytes(4))
        assert model.memory == {0x12000 + i: 0 for i in range(4)}

    def test_the_other_segment_type_is_ignored(self):
        model = device()
        start_loading(model, 4)

        assert allocate(model, 4, 4, kind=10) == b'\x02' and model.allocations == {}

    def test_an_allocation_outside_loading_is_ignored(self):
        model = device()

        assert allocate(model, 4, 4) == b'\x01' and model.allocations == {}

    def test_fill_mode_writes_the_fill_byte(self):
        model = device()
        model.memory[0x12000] = 9

        loading(model, 3, 3, mode=1, fill=0xAB)

        assert bytes(model.allocations[3][1]) == b'\xab' * 3

    @pytest.mark.parametrize('mode', [0, 2])
    def test_an_even_mode_keeps_the_physical_bytes(self, mode):
        model = device()
        model.memory[0x12001] = 9

        loading(model, 3, 3, mode=mode, fill=0xAB)

        assert bytes(model.allocations[3][1]) == b'\x00\x09\x00'

    def test_a_new_allocation_of_the_object_replaces_the_old_one(self):
        model = device()
        loading(model, 3, 4)

        assert allocate(model, 3, 8) == b'\x02'
        assert len(model.allocations[3][1]) == 8

    @pytest.mark.parametrize('base, size, state', [
        (1, 1, 2), (0, 4, 3), (0x200, 0, 3), (0xFFFFC, 4, 2), (0xFFFFD, 4, 3)])
    def test_the_allocation_must_lie_in_the_address_space(self, base, size, state):
        model = device(bases={3: base, 4: 0x9000, 1: 0x9100, 2: 0x9200})

        assert loading(model, 3, size) == bytes([state])
        assert model.states[3] == state

    @pytest.mark.parametrize('base, state', [(0x1010, 2), (0x100F, 3), (0x0FF0, 2), (0x0FF1, 3), (0x1000, 3)])
    def test_allocations_do_not_overlap(self, base, state):
        model = device(bases={3: 0x1000, 4: base, 1: 0x9100, 2: 0x9200})
        loading(model, 3, 16)

        assert loading(model, 4, 16) == bytes([state])


class TestMemoryDescriptorCompletion:
    @staticmethod
    def crc(raw):
        return download.crc16_ccitt_augmented_register(bytes(raw)).to_bytes(2, 'big')

    def test_an_object_without_allocation_keeps_its_descriptors(self):
        model = device()
        start_loading(model, 4)
        complete(model, 4)

        assert not [key for key in model.properties if key[:2] == (4, 27)]

    def test_a_table_gets_one_descriptor_over_the_whole_allocation(self):
        model = device()
        model.properties[1, 27, 1] = bytes(8)
        loading(model, 1, 4, mode=1, fill=7)

        complete(model, 1)

        assert model.properties[1, 27, 1] == bytes.fromhex('00000004' '00ff') + self.crc(b'\x07' * 4)

    def test_an_application_without_written_descriptor_gets_one_over_the_memory(self):
        model = device()
        loading(model, 4, 4, mode=1, fill=7)

        complete(model, 4)

        assert model.properties[4, 27, 1] == bytes.fromhex('00000004' '00ff') + self.crc(b'\x07' * 4)

    @staticmethod
    def record(size, control=3):
        return size.to_bytes(4, 'big') + bytes([control, 0xFF, 0, 0])

    def written(self, *records, size=6, start=1):
        model = device()
        loading(model, 4, size, mode=1, fill=5)
        for n, raw in enumerate(records):
            write(model, 4, 27, raw, start=start + n)
        return model

    def test_the_written_descriptors_keep_their_fields_and_get_the_checksum(self):
        model = self.written(self.record(2), self.record(4, control=1))

        complete(model, 4)

        assert model.properties[4, 27, 1] == self.record(2)[:6] + self.crc(b'\x05' * 2)
        assert model.properties[4, 27, 2] == self.record(4, control=1)[:6] + self.crc(b'\x05' * 4)

    def test_the_checksum_follows_the_memory_of_each_range(self):
        model = self.written(self.record(2), self.record(4))
        memory_write(model, model.allocations[4][0], b'\x01\x02\x03')

        complete(model, 4)

        assert model.properties[4, 27, 1][6:] == self.crc(b'\x01\x02')
        assert model.properties[4, 27, 2][6:] == self.crc(b'\x03\x05\x05\x05')

    @pytest.mark.parametrize('sizes', [(2, 5), (7,), (0, 6), (2, 3)])
    def test_descriptors_that_do_not_cover_the_memory_are_refused(self, sizes):
        model = self.written(*[self.record(n) for n in sizes])

        with pytest.raises(SimulationError):
            complete(model, 4)

    def test_a_gap_in_the_descriptor_indices_is_refused(self):
        model = self.written(self.record(6), start=2)

        with pytest.raises(SimulationError):
            complete(model, 4)


class TestDelayedTransitions:
    @pytest.fixture
    def clock(self, monkeypatch):
        clock = Clock()
        monkeypatch.setattr(download, 'time', clock)
        return clock

    @pytest.mark.parametrize('command, middle, end', [(event(4), 4, 0), (event(2), 5, 1)], ids=safe_id)
    def test_a_delayed_transition_reports_the_middle_state_until_the_delay_is_over(self, clock, command, middle, end):
        model = device(transition_delay=2)
        model.states[4] = 2

        assert load(model, 4, command) == bytes([middle])
        clock.now += 1.9
        assert read(model, 4, 5) == bytes([middle])
        clock.now += .1
        assert read(model, 4, 5) == bytes([end])
        assert model.pending == {}

    def test_a_delayed_completion_computes_the_descriptor_at_the_end(self, clock):
        model = device(transition_delay=2)
        loading(model, 4, 4)

        complete(model, 4)
        assert not [key for key in model.properties if key[:2] == (4, 27)]
        clock.now += 2
        read(model, 4, 5)

        assert model.properties[4, 27, 1][:4] == (4).to_bytes(4, 'big')

    def test_a_delayed_unload_does_not_compute_a_descriptor(self, clock):
        model = device(transition_delay=2)
        loading(model, 4, 4)

        unload(model, 4)
        clock.now += 3

        assert read(model, 4, 5) == b'\x00' and not [key for key in model.properties if key[:2] == (4, 27)]

    @pytest.mark.parametrize('command, middle', [(event(4), 4), (event(2), 5)], ids=safe_id)
    @pytest.mark.parametrize('delay', [0, 1])
    def test_a_stuck_transition_never_ends(self, clock, command, middle, delay):
        model = device(stuck_transitions=True, transition_delay=delay)
        model.states[4] = 2

        assert load(model, 4, command) == bytes([middle])
        clock.now += 1000

        assert read(model, 4, 5) == bytes([middle]) and 4 in model.pending

    def test_the_other_objects_finish_while_one_is_still_pending(self, clock):
        model = device(transition_delay=5)
        unload(model, 1)
        clock.now += 3
        unload(model, 2)
        clock.now += 2

        assert read(model, 1, 5) == b'\x00' and read(model, 2, 5) == b'\x04'


class TestMemoryBounds:
    def test_user_memory_starts_at_64_kib(self):
        model = device(bases={3: 0x10000, 4: 0x200, 1: 0x9100, 2: 0x9200})
        loading(model, 3, 16)

        assert memory_read(model, 0x10000, 1, service='UserMemoryRead') == b'\x00'

    def test_the_largest_memory_read_has_63_bytes(self):
        model = device(capacity=APDUCapacity(70, 70), bases={4: 0x1000, 3: 0x12000, 1: 0x13000, 2: 0x14000})
        loading(model, 4, 80)
        assert memory_read(model, 0x1000, 63) == bytes(63)

    def test_a_size_with_a_high_first_byte_is_too_large(self):
        model = device(bases={3: 0x200, 4: 0x9000, 1: 0x9100, 2: 0x9200})
        start_loading(model, 3)

        assert allocate(model, 3, 0x01000004) == b'\x03'

    def test_a_record_of_one_byte_is_valid(self):
        model = device()
        loading(model, 4, 6)
        write(model, 4, 27, TestMemoryDescriptorCompletion.record(1))
        write(model, 4, 27, TestMemoryDescriptorCompletion.record(5), start=2)

        complete(model, 4)

        assert model.states[4] == 1

    def test_a_record_beyond_the_memory_keeps_its_written_bytes(self):
        model = device()
        loading(model, 4, 6)
        write(model, 4, 27, TestMemoryDescriptorCompletion.record(2))
        write(model, 4, 27, TestMemoryDescriptorCompletion.record(5), start=2)

        with pytest.raises(SimulationError):
            complete(model, 4)

        assert model.properties[4, 27, 2] == TestMemoryDescriptorCompletion.record(5)


class TestMemory:
    @staticmethod
    def filled(*, verify=False, state_complete=False):
        model = device(bases={4: 0xFFF0, 3: 0x12000, 1: 0x13000, 2: 0x14000})
        loading(model, 4, 16)
        loading(model, 3, 40)
        if verify:
            write(model, 0, 14, b'\x04')
        return model

    def test_a_write_changes_the_memory_and_answers_nothing(self):
        model = self.filled()

        assert memory_write(model, 0xFFF2, b'\x01\x02') == b''
        assert memory_read(model, 0xFFF1, 4) == b'\x00\x01\x02\x00'
        assert model.memory[0xFFF2] == 1 and model.memory[0xFFF3] == 2
        assert bytes(model.allocations[4][1][2:4]) == b'\x01\x02' and len(model.allocations[4][1]) == 16

    def test_a_write_in_verify_mode_answers_the_written_bytes(self):
        model = self.filled(verify=True)

        assert memory_write(model, 0xFFF2, b'\x01\x02') == b'\x01\x02'

    def test_user_memory_lies_above_64_kib(self):
        model = self.filled()

        memory_write(model, 0x12001, b'\x07', service='UserMemoryWrite')

        assert memory_read(model, 0x12000, 2, service='UserMemoryRead') == b'\x00\x07'

    @pytest.mark.parametrize('service, address', [('MemoryRead', 0x12000), ('UserMemoryRead', 0xFFF0)])
    def test_the_wrong_memory_service_is_refused(self, service, address):
        model = self.filled()

        with pytest.raises((SimulationError, APDUError)):
            memory_read(model, address, 1, service=service)

    def test_a_request_across_64_kib_is_refused(self):
        with pytest.raises(APDUError):
            memory_read(self.filled(), 0xFFFF, 2)

    def test_the_last_byte_below_64_kib_is_readable(self):
        assert memory_read(self.filled(), 0xFFFF, 1) == b'\x00'

    @pytest.mark.parametrize('address, count', [(0xFFEF, 1), (0x1000, 1)])
    def test_an_access_outside_the_allocation_is_refused(self, address, count):
        with pytest.raises(SimulationError):
            memory_read(self.filled(), address, count)

    @pytest.mark.parametrize('address, count, accepted', [(0x12027, 1, True), (0x12026, 2, True),
                                                          (0x12027, 2, False), (0x12028, 1, False)])
    def test_the_end_of_an_allocation_bounds_the_access(self, address, count, accepted):
        model = self.filled()

        if accepted:
            assert len(memory_read(model, address, count, service='UserMemoryRead')) == count
        else:
            with pytest.raises(SimulationError):
                memory_read(model, address, count, service='UserMemoryRead')

    def test_a_write_outside_loading_is_refused(self):
        model = self.filled()
        complete(model, 4)

        with pytest.raises(SimulationError):
            memory_write(model, 0xFFF0, b'\x01')

    def test_a_read_is_possible_after_loading(self):
        model = self.filled()
        complete(model, 4)

        assert memory_read(model, 0xFFF0, 1) == b'\x00'


class TestSimulationInput:
    def test_the_archive_is_read_by_the_shared_input(self, monkeypatch):
        monkeypatch.setattr(download, 'archive_input', lambda raw: (raw, 'contract'))

        assert download.simulation_input(b'archive') == (b'archive', 'contract')
