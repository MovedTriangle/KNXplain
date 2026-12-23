"""The download workflow: exchanges with an adapter, session checks, memory transfers and the sequence of a run.

The adapter is a fake device (`engine_fakes.FakeAdapter`); nothing here touches a bus or a network.
"""
import asyncio
import copy
import math

import pytest

from configuration.conftest import refused
from downloads.engine_fakes import (APP, APP_REF, FAST, IDENTITY, MASTER, NORMATIVE, TABLE, FakeAdapter, FakeClock,
                                    FakeContext, PropertyDescriptionOf, add_second_program, connected, contract,
                                    description, image, load_plan, operation, run, standard_device, standard_plan,
                                    states_hook, workflow)
from downloads.ids import safe_id
from knxplain.downloads import engine
from knxplain.downloads.engine import DownloadWorkflow, SimulationError, last_written, require
from knxplain.downloads.runtime import WaitPolicy
from knxplain.simulation.adapter.simulator import SimulatorAdapter
from knxplain.simulation.download import SimulatedSystemBDevice
from knxplain.transport import apdu as wire
from knxplain.transport.apdu import (APDUCapacity, APDUError, PropertyAccessError, PropertyDescriptionProblem,
                                     PropertyReadRefused)


def write_request(address, data_hex, **more):
    return {'service': 'MemoryWrite', 'address': address, 'count': len(data_hex) // 2, 'data_hex': data_hex, **more}


class TestRequire:
    def test_a_true_condition_passes(self):
        require(True, 'text')

    def test_a_false_condition_raises_a_simulation_error_with_the_message(self):
        with pytest.raises(SimulationError) as caught:
            require(False, 'the message')

        assert caught.value.args == ('the message',)

    def test_a_simulation_error_is_a_value_error(self):
        assert issubclass(SimulationError, ValueError)

    @pytest.mark.parametrize('value', [0, None, '', ()])
    def test_a_falsy_value_counts_as_false(self, value):
        with pytest.raises(SimulationError):
            require(value, 'x')


class TestLastWritten:
    def test_a_single_write_is_kept(self):
        assert last_written([write_request(10, 'aabb')]) == [write_request(10, 'aabb')]

    def test_a_write_that_is_overwritten_completely_later_is_dropped(self):
        requests = [write_request(269, '00'), write_request(269, 'ff')]

        assert last_written(requests) == [write_request(269, 'ff')]

    def test_a_partly_overwritten_write_keeps_the_later_value_of_the_shared_byte(self):
        requests = [write_request(10, 'aabb'), write_request(11, 'cc')]

        result = last_written(requests)

        assert [(r['address'], r['count'], r['data_hex']) for r in result] == [(10, 2, 'aacc'), (11, 1, 'cc')]

    def test_the_expected_readback_follows_the_final_value_when_the_request_has_one(self):
        requests = [write_request(10, 'aabb', expected_readback_hex='aabb'), write_request(11, 'cc')]

        result = last_written(requests)

        assert result[0]['expected_readback_hex'] == 'aacc'
        assert 'expected_readback_hex' not in result[1]

    def test_the_other_fields_of_a_request_stay(self):
        result = last_written([write_request(10, 'aa', service='UserMemoryWrite', mask='x')])

        assert result[0]['service'] == 'UserMemoryWrite' and result[0]['mask'] == 'x'

    def test_a_block_that_is_overwritten_completely_later_is_dropped_byte_by_byte(self):
        requests = [write_request(10, 'aabbcc'), write_request(10, 'ddeeff')]

        assert last_written(requests) == [write_request(10, 'ddeeff')]

    def test_a_block_that_is_overwritten_by_two_later_writes_is_dropped(self):
        requests = [write_request(10, 'aabb'), write_request(10, 'cc'), write_request(11, 'dd')]

        result = last_written(requests)

        assert [(r['address'], r['data_hex']) for r in result] == [(10, 'cc'), (11, 'dd')]

    def test_the_same_value_written_twice_is_dropped_once(self):
        requests = [write_request(5, 'aa'), write_request(5, 'aa')]

        assert len(last_written(requests)) == 1

    def test_the_order_of_the_writes_is_kept(self):
        requests = [write_request(30, 'aa'), write_request(10, 'bb')]

        assert [r['address'] for r in last_written(requests)] == [30, 10]

    def test_no_request_gives_no_result(self):
        assert last_written([]) == []

    def test_a_write_at_a_high_address_is_kept(self):
        assert last_written([write_request(0x10000, 'aa')])[0]['address'] == 0x10000


class TestConstruction:
    @pytest.mark.parametrize('timeout', [0, -1, math.nan, math.inf, True, '1', None, [1]], ids=safe_id)
    def test_an_invalid_timeout_is_refused(self, timeout):
        with pytest.raises(SimulationError):
            workflow(timeout=timeout)

    @pytest.mark.parametrize('timeout', [1, .5, 1e-9])
    def test_a_positive_finite_timeout_is_accepted(self, timeout):
        assert workflow(timeout=timeout).timeout == timeout

    @pytest.mark.parametrize('mode', [1, 0, None, 'true'], ids=safe_id)
    def test_a_memory_verify_mode_that_is_no_bool_is_refused(self, mode):
        with pytest.raises(SimulationError):
            workflow(memory_verify_mode=mode)

    def test_an_unknown_operating_case_is_refused(self):
        with pytest.raises(SimulationError):
            workflow(operating_case='update')

    def test_a_wait_policy_of_another_type_is_refused(self):
        with pytest.raises(SimulationError):
            workflow(wait_policy=(1, 1, 1))

    def test_a_capacity_of_another_type_is_refused(self):
        with pytest.raises(SimulationError):
            workflow(capacity=(16, 16))

    def test_the_default_wait_policy_and_capacity_are_used(self):
        flow = DownloadWorkflow(image(), standard_device(), 1, contract=contract())

        assert flow.wait_policy == WaitPolicy() and flow.capacity == APDUCapacity()

    def test_the_identity_comes_from_the_source_snapshot(self):
        assert workflow().identity == IDENTITY

    def test_the_image_and_the_contract_are_copied(self):
        source, value = image(), contract()
        flow = DownloadWorkflow(source, standard_device(), 1, contract=value)

        flow.image['address'] = '9.9.9'
        flow.contract['lsms'].append(9)

        assert source['address'] == '1.1.7' and value['lsms'] == [1, 3]

    def test_nested_values_of_the_image_and_the_contract_are_copied_too(self):
        source, value = image(), contract()
        flow = DownloadWorkflow(source, standard_device(), 1, contract=value)

        flow.image['source_snapshot']['program']['number'] = 1
        flow.contract['properties'][(1, 1)]['width'] = 9

        assert source['source_snapshot']['program']['number'] == 6209
        assert value['properties'][(1, 1)]['width'] == 2

    def test_no_contract_stays_none(self):
        flow = DownloadWorkflow(image(), standard_device(), 1)

        assert flow.contract is None and flow.report['mcb_crc_owner'] is None

    def test_the_mcb_crc_owner_of_the_contract_is_reported(self):
        flow = workflow(contract_value=contract(mcb_crc_owner='device_on_loaded'))

        assert flow.report['mcb_crc_owner'] == 'device_on_loaded'

    def test_the_initial_state_of_a_workflow(self):
        flow = workflow(memory_verify_mode=True)

        assert (flow.session_level, flow.observe_second_program, flow.first_programming) == (15, False, False)
        assert (flow.index, flow._started, flow._connection_attempted) == (None, False, False)
        assert (flow.objects, flow.descriptions, flow.declared_descriptions) == ({}, {}, {})
        assert (flow.allocations, flow.transfers, flow.written_properties) == ({}, [], {})
        assert (flow.absolute_requests, flow.error_maps, flow.mcb_stamps) == ([], [], {})
        assert (flow.runtime_task_events, flow.explicit_reconnects) == ({}, set())
        assert (flow.partial_baseline, flow.partial_identities, flow.unload_only) == ({}, {}, frozenset())
        assert (flow.target_identity, flow.identity_write, flow.initial_states_checked) == (None, None, False)
        assert flow.memory_verify_mode is True

    def test_the_initial_report(self):
        flow = workflow(timeout=2, contract_value=contract(mcb_crc_owner='x'))

        assert flow.report == {
            'format': 'knxplain-download-workflow', 'version': 6, 'address': '1.1.7', 'image_sha256': 'ab' * 32,
            'request_deadline_seconds': 2, 'success': False,
            'apdu_capacity': {'request_limit': 16, 'response_limit': 16, 'source': 'explicit_adapter_context',
                              'units': 'APCI/data bytes including two APCI octets'},
            'property_reads': [], 'runtime_objects': [], 'property_descriptions': [], 'state_waits': [],
            'state_wait_policy': {'timeout': 1, 'interval': .001, 'max_polls': 5,
                                  'normative_transition_deadline': False},
            'memory_verify_mode': False, 'mcb_crc_owner': 'x', 'mcb_recipe_preparations': [],
            'device_mcb_stamps': [], 'base_cache_events': [],
            'completion_policy': {'loaded_state_required': True, 'positive_restart_ping_required': False,
                                  'reconnect_identity_and_readback': 'KNXplain local stricter policy'},
            'verify_mode_checks': [], 'spec_conformant': False,
            'specification_blockers': ['CONNECTION-001', 'APDU-CAP-001', 'IMAGE-001', 'MEMORY-MODE-001'],
            'written': False, 'download_ready': False, 'restore_ready': False, 'rollback_guaranteed': False,
            'mutation_attempted': False, 'state_uncertain': False, 'completed_operations': [], 'trace': [],
            'bytes_verified': 0, 'read_image_properties': [], 'error': None,
        }

    def test_the_report_holds_the_capacity_of_the_workflow(self):
        flow = workflow(capacity=APDUCapacity(20, 30))

        assert flow.report['apdu_capacity']['request_limit'] == 20
        assert flow.report['apdu_capacity']['response_limit'] == 30


class TestFirstProgrammingGate:
    def test_a_first_programming_runs_on_the_in_memory_simulator(self):
        adapter = SimulatorAdapter(SimulatedSystemBDevice())

        flow = workflow(adapter, operating_case='first_programming')

        assert flow.first_programming is True and flow.identity is None

    def test_a_restore_has_no_first_programming_state(self):
        assert workflow().first_programming is False

    def test_a_first_programming_on_another_adapter_is_refused(self):
        with pytest.raises(RuntimeError):
            workflow(standard_device(), operating_case='first_programming')

    @pytest.mark.parametrize('context', ['virtual_context', 'partial_context', 'archive_context'])
    def test_a_first_programming_with_any_context_is_refused(self, context):
        adapter = SimulatorAdapter(SimulatedSystemBDevice())

        with pytest.raises(RuntimeError):
            workflow(adapter, operating_case='first_programming', **{context: object()})


EVENT = b'\x04' + bytes(9)  # unload
READ_OBJECT = dict(object_index=APP, property_id=1, start_index=1, count=1)


class TestCall:
    def test_a_request_is_traced_with_its_response(self):
        flow = workflow()
        flow.index = 4

        data = run(flow.call('ReadProperty', element_width=2, **READ_OBJECT))

        assert data == bytes.fromhex('0003')
        entry = flow.report['trace'][0]
        assert entry['operation_index'] == 4 and entry['service'] == 'ReadProperty'
        assert entry['response_hex'] == '0003' and entry['object_index'] == APP
        assert 'error' not in entry

    def test_the_apdu_of_a_supported_service_is_traced(self):
        flow = workflow()

        run(flow.call('ReadProperty', element_width=2, **READ_OBJECT))

        apdu = flow.report['trace'][0]['apdu']
        assert apdu['request_hex'] == wire.encode_request({'service': 'ReadProperty', **READ_OBJECT}).hex()
        assert apdu['response_hex'] is not None and apdu['response_expected'] is True

    def test_a_service_without_apdu_has_no_apdu_in_the_trace(self):
        flow = workflow()

        run(flow.call('Connect', b''))

        assert 'apdu' not in flow.report['trace'][0]

    def test_bytes_of_a_request_are_traced_as_hex(self):
        flow = workflow()

        run(flow.call('WriteProperty', b'\x01', element_width=1, object_index=APP, property_id=5, start_index=1,
                      count=1, data=b'\x01'))

        assert flow.report['trace'][0]['data'] == '01'

    def test_the_adapter_gets_a_copy_of_the_request(self):
        seen = []

        def hook(request):
            seen.append(request)
        flow = workflow(standard_device(hook=hook))
        request = dict(READ_OBJECT)

        run(flow.call('ReadProperty', element_width=2, **request))

        assert seen[0] == {'service': 'ReadProperty', **READ_OBJECT}

    def test_an_expected_value_that_differs_is_refused(self):
        flow = workflow()

        with pytest.raises(SimulationError):
            run(flow.call('ReadProperty', b'\x00\x09', element_width=2, **READ_OBJECT))

        assert flow.report['trace'][0]['error'].startswith('SimulationError: ')

    def test_an_empty_expected_value_is_still_compared(self):
        flow = workflow()

        with pytest.raises(SimulationError):
            run(flow.call('Connect', b'x'))

    @pytest.mark.parametrize('service, mutates', [
        ('Connect', False), ('Identity', False), ('Disconnect', False), ('ReadProperty', False),
        ('Description', False), ('ObjectType', False), ('Restart', True), ('LoadEvent', True),
        ('WriteProperty', True), ('MemoryWrite', True), ('UserMemoryWrite', True), ('MemoryRead', False),
        ('UserMemoryRead', False)])
    def test_only_a_mutating_service_marks_a_mutation_attempt(self, service, mutates):
        flow = workflow(standard_device(hook=lambda request: None))
        requests = {
            'Connect': {}, 'Identity': {}, 'Disconnect': {}, 'Restart': {},
            'ReadProperty': {**READ_OBJECT, 'element_width': 2}, 'Description': dict(object_index=APP, property_id=1),
            'ObjectType': dict(object_index=1),
            'LoadEvent': dict(object_index=APP, property_id=5, start_index=1, count=1, data=EVENT),
            'WriteProperty': dict(object_index=APP, property_id=5, start_index=1, count=1, data=b'\x01',
                                  element_width=1),
            'MemoryWrite': dict(address=1, count=1, data=b'\x01'),
            'UserMemoryWrite': dict(address=1, count=1, data=b'\x01'),
            'MemoryRead': dict(address=1, count=1), 'UserMemoryRead': dict(address=1, count=1)}

        try:
            run(flow.call(service, None, **requests[service]))
        except SimulationError:
            pass

        assert flow.report['mutation_attempted'] is mutates

    def test_a_load_event_invalidates_the_base_and_the_stamp_of_its_object(self):
        flow = connected()
        flow.base_cache.observe(APP, bytes(4))
        flow.base_cache.observe(TABLE, bytes(4))
        flow.mcb_stamps[APP], flow.mcb_stamps[TABLE] = 'a', 'b'
        flow.index = 6

        run(flow.call('LoadEvent', None, object_index=APP, property_id=5, start_index=1, count=1, data=EVENT))

        assert flow.mcb_stamps == {TABLE: 'b'} and flow.base_cache.get(TABLE) == bytes(4)
        with pytest.raises(KeyError):
            flow.base_cache.get(APP)
        assert flow.report['base_cache_events'][-1] == {'operation_index': 6, 'action': 'invalidate',
                                                       'object_index': APP}

    @pytest.mark.parametrize('service', ['Connect', 'Disconnect', 'Restart'])
    def test_a_session_service_clears_declarations_and_every_base(self, service):
        flow = connected()
        flow.declared_descriptions['x'] = 1
        flow.base_cache.observe(APP, bytes(4))
        flow.index = 3

        run(flow.call(service, b''))

        assert flow.declared_descriptions == {}
        with pytest.raises(KeyError):
            flow.base_cache.get(APP)
        assert flow.report['base_cache_events'][-1] == {'operation_index': 3, 'action': 'clear', 'service': service}

    @pytest.mark.parametrize('service', ['Identity', 'ReadProperty'])
    def test_another_service_keeps_declarations_and_bases(self, service):
        flow = connected()
        flow.declared_descriptions['x'] = 1
        flow.base_cache.observe(APP, bytes(4))
        events = len(flow.report['base_cache_events'])

        if service == 'Identity':
            run(flow.call(service, IDENTITY))
        else:
            run(flow.call(service, element_width=2, **READ_OBJECT))

        assert flow.declared_descriptions == {'x': 1} and flow.base_cache.get(APP) == bytes(4)
        assert len(flow.report['base_cache_events']) == events

    def test_a_connect_resets_the_session_level_to_fifteen(self):
        flow = workflow()
        flow.session_level = 3

        run(flow.call('Connect', b''))

        assert flow.session_level == 15

    def test_a_connect_keeps_an_unknown_session_level(self):
        flow = workflow()
        flow.session_level = None

        run(flow.call('Connect', b''))

        assert flow.session_level is None

    def test_another_service_keeps_the_session_level(self):
        flow = workflow()
        flow.session_level = 3

        run(flow.call('Identity', IDENTITY))

        assert flow.session_level == 3

    def test_a_connect_marks_the_connection_even_when_the_exchange_fails(self):
        def fail(request):
            raise ConnectionError('lost')
        flow = workflow(standard_device(hook=fail))

        with pytest.raises(ConnectionError):
            run(flow.call('Connect', b''))

        assert flow._connection_attempted is True
        assert flow.report['trace'][0]['error'] == 'ConnectionError: lost'

    @pytest.mark.parametrize('service', ['Disconnect', 'Restart'])
    def test_the_end_of_a_session_clears_the_connection_mark(self, service):
        flow = workflow()
        flow._connection_attempted = True

        run(flow.call(service, b''))

        assert flow._connection_attempted is False

    def test_a_failed_disconnect_keeps_the_connection_mark(self):
        def fail(request):
            raise ConnectionError('lost')
        flow = workflow(standard_device(hook=fail))
        flow._connection_attempted = True

        with pytest.raises(ConnectionError):
            run(flow.call('Disconnect', b''))

        assert flow._connection_attempted is True

    def test_another_service_keeps_the_connection_mark(self):
        flow = workflow()
        flow._connection_attempted = True

        run(flow.call('Identity', IDENTITY))

        assert flow._connection_attempted is True

    def test_an_exchange_that_takes_longer_than_the_timeout_is_stopped_and_traced(self):
        async def hang(request):
            await asyncio.sleep(5)
        flow = workflow(standard_device(hook=hang), timeout=.01)

        with pytest.raises(TimeoutError):
            run(flow.call('Connect', b''))

        assert flow.report['trace'][0]['error'].startswith('TimeoutError')

    def test_a_cancelled_exchange_is_traced_and_raised_again(self):
        async def cancel(request):
            raise asyncio.CancelledError()
        flow = workflow(standard_device(hook=cancel))

        with pytest.raises(asyncio.CancelledError):
            run(flow.call('Connect', b''))

        assert flow.report['trace'][0]['error'].startswith('CancelledError')

    def test_a_supported_service_without_apdu_evidence_is_refused(self):
        adapter = standard_device()
        adapter.tamper = lambda response: response.pop('_apdu')
        flow = workflow(adapter)

        with pytest.raises(SimulationError):
            run(flow.call('ReadProperty', element_width=2, **READ_OBJECT))

    def test_a_service_without_apdu_that_brings_one_is_refused(self):
        adapter = standard_device()
        adapter.tamper = lambda response: response.update(_apdu={'request_hex': '00', 'response_hex': '00'})
        flow = workflow(adapter)

        with pytest.raises(SimulationError):
            run(flow.call('Connect', b''))

    def test_a_response_apdu_for_another_request_is_refused(self):
        adapter = standard_device()
        adapter.bad_apdu = lambda apdu: {**apdu, 'request_hex': '0000'}
        flow = workflow(adapter)

        with pytest.raises(SimulationError):
            run(flow.call('ReadProperty', element_width=2, **READ_OBJECT))

    def test_the_apdu_of_the_adapter_completes_the_trace(self):
        adapter = standard_device()
        adapter.bad_apdu = lambda apdu: {**apdu, 'extra': 7}
        flow = workflow(adapter)

        run(flow.call('ReadProperty', element_width=2, **READ_OBJECT))

        assert flow.report['trace'][0]['apdu']['extra'] == 7

    def test_a_response_for_another_target_is_refused(self):
        adapter = standard_device()
        adapter.tamper = lambda response: response.update(object_index=response['object_index'] + 1)
        flow = workflow(adapter)

        with pytest.raises(SimulationError):
            run(flow.call('ReadProperty', element_width=2, **READ_OBJECT))

    def test_a_response_with_data_that_is_no_bytes_is_refused(self):
        adapter = standard_device()
        adapter.tamper = lambda response: response.update(data='text')
        flow = workflow(adapter)

        with pytest.raises(SimulationError):
            run(flow.call('Connect', b''))

    def test_the_width_of_the_described_property_decodes_the_response(self):
        flow = connected()

        data = run(flow.call('ReadProperty', **READ_OBJECT))

        assert data == bytes.fromhex('0003')

    def test_a_given_element_width_wins_over_the_description(self):
        flow = connected()

        with pytest.raises(APDUError):
            run(flow.call('ReadProperty', element_width=1, **READ_OBJECT))

    def test_an_object_type_read_always_has_width_two(self):
        flow = workflow()

        data = run(flow.call('ObjectType', object_index=1))

        assert data == bytes.fromhex('0001')

    def test_a_response_longer_than_the_response_limit_is_refused(self):
        flow = workflow(capacity=APDUCapacity(16, 7))

        with pytest.raises(APDUError):
            run(flow.call('ReadProperty', element_width=2, **READ_OBJECT))

    def test_a_request_longer_than_the_request_limit_is_refused_before_it_is_sent(self):
        adapter = standard_device()
        flow = workflow(adapter, capacity=APDUCapacity(10, 16))

        with pytest.raises(APDUError):
            run(flow.call('LoadEvent', None, object_index=APP, property_id=5, start_index=1, count=1,
                          data=EVENT))

        assert adapter.requests == []

    def test_a_memory_write_expects_a_response_only_in_verify_mode(self):
        quiet = workflow()
        verify = workflow(standard_device(memory_verify_mode=True), memory_verify_mode=True)

        run(quiet.call('MemoryWrite', b'', address=1, count=1, data=b'\x07'))
        run(verify.call('MemoryWrite', b'\x07', address=1, count=1, data=b'\x07'))

        assert quiet.report['trace'][0]['apdu']['response_expected'] is False
        assert verify.report['trace'][0]['apdu']['response_expected'] is True

    def test_the_response_data_of_a_memory_read_is_returned(self):
        adapter = standard_device()
        adapter.memory = {5: 0xaa, 6: 0xbb}
        flow = workflow(adapter)

        assert run(flow.call('MemoryRead', address=5, count=2)) == b'\xaa\xbb'


class TestSessionAccess:
    def test_a_read_needs_a_session_level_that_reaches_the_read_level(self):
        flow = connected()
        flow.descriptions[APP, 1] = PropertyDescriptionOf(read=2, write=2)
        flow.session_level = 3

        with pytest.raises(PropertyAccessError):
            flow._authorize(flow.descriptions[APP, 1], 1, 1)

    def test_a_session_level_equal_to_the_read_level_is_enough(self):
        flow = connected()
        flow.descriptions[APP, 1] = PropertyDescriptionOf(read=2, write=2)
        flow.session_level = 2

        flow._authorize(flow.descriptions[APP, 1], 1, 1)

    def test_a_write_is_checked_against_the_write_level(self):
        flow = connected()
        flow.descriptions[APP, 5] = PropertyDescriptionOf(pid=5, read=15, write=1, writable=True)
        flow.session_level = 3

        with pytest.raises(PropertyAccessError):
            flow._authorize(flow.descriptions[APP, 5], 1, 1, write=True)

    def test_a_write_to_a_read_only_property_is_refused(self):
        flow = connected()

        with pytest.raises(APDUError):
            flow._authorize(flow.descriptions[APP, 1], 1, 1, write=True)

    def test_an_unknown_session_level_allows_a_read_but_no_write(self):
        flow = connected()
        flow.session_level = None

        flow._authorize(flow.descriptions[APP, 5], 1, 1)
        with pytest.raises(PropertyAccessError):
            flow._authorize(flow.descriptions[APP, 5], 1, 1, write=True)


class TestAuthorizeSession:
    def test_an_adapter_without_free_authorization_gets_no_request(self):
        adapter = standard_device()
        flow = workflow(adapter)

        run(flow.authorize_session())

        assert adapter.requests == [] and flow.session_level == 15
        assert 'session_access_level' not in flow.report

    @pytest.mark.parametrize('level', [0, 1, 15])
    def test_the_level_of_the_answer_becomes_the_session_level(self, level):
        flow = workflow(FakeAdapter(authorize_level=level))

        run(flow.authorize_session())

        assert flow.session_level == level
        assert flow.report['session_access_level'] == {'source': 'a_authorize_free_key', 'level': level}

    def test_a_level_above_fifteen_is_refused_and_not_adopted(self):
        flow = workflow(FakeAdapter(authorize_level=16))

        with pytest.raises(SimulationError):
            run(flow.authorize_session())

        assert flow.session_level == 15

    def test_the_answer_is_read_from_its_first_byte(self):
        adapter = FakeAdapter(authorize_level=3)
        adapter.hook = lambda request: bytes([7, 200])
        flow = workflow(adapter)

        run(flow.authorize_session())

        assert flow.session_level == 7


class TestProp:
    def test_a_property_is_read_and_recorded(self):
        flow = connected()
        flow.index = 5
        before = len(flow.report['property_reads'])

        data = run(flow.prop(APP, 1))

        assert data == bytes.fromhex('0003')
        assert flow.report['property_reads'][before:] == [
            {'operation_index': 5, 'object_index': APP, 'property_id': 1, 'start_index': 1, 'count': 1,
             'element_width': 2, 'chunks': 1, 'completed': True}]

    def test_a_property_that_was_not_described_is_unknown(self):
        flow = workflow()

        with pytest.raises(KeyError):
            run(flow.prop(APP, 1))

    def test_the_session_level_is_checked_before_the_read(self):
        flow = connected()
        flow.descriptions[APP, 1] = PropertyDescriptionOf(read=1)
        flow.session_level = 2
        sent = len(flow.adapter.requests)

        with pytest.raises(PropertyAccessError):
            run(flow.prop(APP, 1))

        assert len(flow.adapter.requests) == sent

    def test_the_element_count_is_read_with_width_two_whatever_the_property_width(self):
        flow = connected()

        data = run(flow.prop(0, 71, start=0))

        assert data == b'\x00\x03'
        assert flow.report['property_reads'][-1]['element_width'] == 2

    def test_a_one_byte_property_is_counted_with_width_two_at_index_zero(self):
        flow = connected()

        assert run(flow.prop(APP, 5, start=0)) == b'\x00\x01'

    def test_an_expected_value_of_the_wrong_width_is_refused_before_the_read(self):
        flow = connected()
        sent = len(flow.adapter.requests)

        with pytest.raises(SimulationError):
            run(flow.prop(APP, 1, expected=b'\x03'))

        assert len(flow.adapter.requests) == sent

    def test_an_expected_value_that_differs_is_refused(self):
        flow = connected()

        with pytest.raises(SimulationError):
            run(flow.prop(APP, 1, expected=b'\x00\x04'))

    def test_a_long_read_is_split_by_the_response_limit_and_checked_chunk_by_chunk(self):
        flow = workflow(capacity=APDUCapacity(16, 10))
        run(flow.describe(0, 71))

        data = run(flow.prop(0, 71, start=1, count=3, expected=bytes.fromhex('000000010003')))

        assert data == bytes.fromhex('000000010003')
        assert flow.report['property_reads'][-1]['chunks'] == 2
        assert [(r['start_index'], r['count']) for r in flow.adapter.of('ReadProperty')] == [(1, 2), (3, 1)]

    def test_a_mismatch_in_a_later_chunk_is_found(self):
        flow = workflow(capacity=APDUCapacity(16, 10))
        run(flow.describe(0, 71))

        with pytest.raises(SimulationError):
            run(flow.prop(0, 71, start=1, count=3, expected=bytes.fromhex('000000010004')))

    def test_a_read_from_a_later_start_is_compared_with_the_matching_slice(self):
        flow = workflow(capacity=APDUCapacity(16, 10))
        run(flow.describe(0, 71))

        data = run(flow.prop(0, 71, start=2, count=2, expected=bytes.fromhex('00010003')))

        assert data == bytes.fromhex('00010003')

    def test_a_failed_chunk_leaves_the_read_incomplete(self):
        flow = connected()
        del flow.adapter.props[APP, 1]

        with pytest.raises(PropertyReadRefused):
            run(flow.prop(APP, 1))

        assert flow.report['property_reads'][-1]['completed'] is False

    def test_a_single_table_reference_read_is_remembered_as_the_base(self):
        flow = connected()

        run(flow.prop(APP, 7))

        assert flow.base_cache.get(APP) == bytes.fromhex('00002000')

    @pytest.mark.parametrize('pid, start, count', [(5, 1, 1), (7, 2, 1), (7, 1, 2)])
    def test_another_read_is_no_base(self, pid, start, count):
        flow = connected()
        flow.adapter.props[APP, 7] = bytes.fromhex('0000200000003000')
        flow.adapter.descriptions[APP, 7] = description(APP, 7, pdt=20, max_count=2)
        run(flow.describe(APP, 7))
        flow.base_cache.invalidate()

        run(flow.prop(APP, pid, start, count))

        with pytest.raises(KeyError):
            flow.base_cache.get(APP)


class TestDescribe:
    def test_a_description_is_stored_and_recorded(self):
        flow = workflow()
        flow.index = 2

        desc = run(flow.describe(APP, 5))

        assert flow.descriptions[APP, 5] is desc
        assert (desc.pdt, desc.writable, desc.max_count) == (17, True, 1)
        assert flow.report['property_descriptions'] == [{'operation_index': 2, **vars(desc)}]

    def test_a_description_for_another_property_than_asked_is_refused(self):
        adapter = standard_device()
        adapter.descriptions[APP, 0] = description(APP, 5, index=0)
        flow = workflow(adapter)

        with pytest.raises(SimulationError):
            run(flow.describe(APP, 0))

        assert (APP, 0) not in flow.descriptions

    def test_a_negative_description_is_raised_as_a_problem(self):
        adapter = standard_device()
        adapter.descriptions[APP, 9] = bytes([APP, 9, 0, 0, 0, 0, 0])
        flow = workflow(adapter)

        with pytest.raises(PropertyDescriptionProblem):
            run(flow.describe(APP, 9))


class TestCheckDatatype:
    @staticmethod
    def plan_writing(ref, pid, name='LdCtrlWriteProp'):
        return [operation(0, name, property_request={'object_index': ref, 'property_id': pid})]

    @staticmethod
    def described(pdt, width_pdt=None, pid=9):
        return PropertyDescriptionOf(pid=pid, pdt=pdt)

    def test_the_expected_datatype_passes_without_a_record(self):
        flow = workflow()

        flow._check_datatype(1, TABLE, 9, self.described(2), {'pdt': 2, 'width': 1})

        assert 'declared_descriptions' not in flow.report

    def test_another_code_of_the_same_width_is_accepted_for_a_property_the_plan_writes(self):
        flow = workflow(operations=self.plan_writing(1, 9))

        flow._check_datatype(1, TABLE, 9, self.described(2), {'pdt': 1, 'width': 1})

        assert flow.report['declared_descriptions'] == [
            {'object_index': TABLE, 'property_id': 9, 'declared_pdt': 1, 'device_pdt': 2}]

    def test_another_code_without_a_write_in_the_plan_is_refused(self):
        flow = workflow()

        with pytest.raises(SimulationError):
            flow._check_datatype(1, TABLE, 9, self.described(2), {'pdt': 1, 'width': 1})

    @pytest.mark.parametrize('ref, pid, name', [(2, 9, 'LdCtrlWriteProp'), (1, 8, 'LdCtrlWriteProp'),
                                                (1, 9, 'LdCtrlCompareProp')])
    def test_a_write_of_another_object_property_or_kind_does_not_admit_the_code(self, ref, pid, name):
        flow = workflow(operations=self.plan_writing(ref, pid, name))

        with pytest.raises(SimulationError):
            flow._check_datatype(1, TABLE, 9, self.described(2), {'pdt': 1, 'width': 1})

    def test_an_operation_without_property_request_is_skipped(self):
        flow = workflow(operations=[operation(0, 'LdCtrlRestart'), *self.plan_writing(1, 9)])

        flow._check_datatype(1, TABLE, 9, self.described(2), {'pdt': 1, 'width': 1})

        assert len(flow.report['declared_descriptions']) == 1

    def test_a_write_operation_without_property_request_is_skipped(self):
        flow = workflow(operations=[operation(0, 'LdCtrlWriteProp'), *self.plan_writing(1, 9)])

        flow._check_datatype(1, TABLE, 9, self.described(2), {'pdt': 1, 'width': 1})

        assert len(flow.report['declared_descriptions']) == 1

    @pytest.mark.parametrize('pid', [1, 5, 7, 13, 27])
    def test_a_property_that_the_workflow_interprets_never_admits_another_code(self, pid):
        flow = workflow(operations=self.plan_writing(1, pid))

        with pytest.raises(SimulationError):
            flow._check_datatype(1, TABLE, pid, self.described(2, pid=pid), {'pdt': 1, 'width': 1})

    def test_another_code_of_another_width_is_refused(self):
        flow = workflow(operations=self.plan_writing(1, 9))

        with pytest.raises(SimulationError):
            flow._check_datatype(1, TABLE, 9, self.described(4), {'pdt': 1, 'width': 1})

    def test_the_same_code_with_another_width_is_refused(self):
        flow = workflow(operations=self.plan_writing(1, 9))

        with pytest.raises(SimulationError):
            flow._check_datatype(1, TABLE, 9, self.described(2), {'pdt': 2, 'width': 2})

    @pytest.mark.parametrize('device, planned', [(0, 2), (2, 0)])
    def test_a_control_code_never_counts_as_the_same_width(self, device, planned):
        flow = workflow(operations=self.plan_writing(1, 9))

        with pytest.raises(SimulationError):
            flow._check_datatype(1, TABLE, 9, self.described(device), {'pdt': planned, 'width': 1})

    def test_a_runtime_property_takes_the_datatype_of_the_device_in_a_first_programming(self):
        flow = workflow()
        flow.first_programming = True

        flow._check_datatype(1, TABLE, 9, self.described(4), {'runtime': True, 'width': 2})

        assert flow.report['runtime_descriptions'] == [
            {'object_index': TABLE, 'property_id': 9, 'device_pdt': 4, 'width': 2}]

    def test_a_runtime_property_is_refused_in_a_restore(self):
        flow = workflow()

        with pytest.raises(SimulationError):
            flow._check_datatype(1, TABLE, 9, self.described(4), {'runtime': True, 'width': 2})

    def test_a_runtime_property_of_another_width_is_refused(self):
        flow = workflow()
        flow.first_programming = True

        with pytest.raises(SimulationError):
            flow._check_datatype(1, TABLE, 9, self.described(4), {'runtime': True, 'width': 1})

    def test_a_runtime_property_with_a_control_code_is_refused(self):
        flow = workflow()
        flow.first_programming = True

        with pytest.raises(SimulationError):
            flow._check_datatype(1, TABLE, 9, self.described(0), {'runtime': True, 'width': 1})


class TestProbeTargetCapacity:
    def adapter(self, value=b'\x00\x20', read=15):
        adapter = standard_device()
        adapter.descriptions[0, 56] = description(0, 56, pdt=4, read=read)
        adapter.props[0, 56] = value
        return adapter

    def test_the_probe_result_is_returned_and_recorded(self):
        flow = workflow(self.adapter())

        result = run(flow.probe_target_capacity())

        assert result.value == 32 and result.status.value == 'present'
        assert flow.report['target_capacity_probes'] == [vars(result)]

    def test_the_probe_reads_with_the_session_level(self):
        flow = workflow(self.adapter(read=1))
        flow.session_level = 2

        result = run(flow.probe_target_capacity())

        assert result.status.value == 'access_denied'

    def test_an_unknown_session_level_lets_the_probe_read_a_restricted_property(self):
        flow = workflow(self.adapter(read=1))
        flow.session_level = None

        result = run(flow.probe_target_capacity())

        assert result.status.value == 'present'

    def test_the_probe_is_bounded_by_the_timeout_of_the_workflow(self):
        async def hang(request):
            await asyncio.sleep(5)
        adapter = self.adapter()
        adapter.hook = hang
        flow = workflow(adapter, timeout=.02)

        result = run(flow.probe_target_capacity())

        assert result.status.value == 'timeout'

    def test_every_probe_adds_a_record(self):
        flow = workflow(self.adapter())

        run(flow.probe_target_capacity())
        run(flow.probe_target_capacity())

        assert len(flow.report['target_capacity_probes']) == 2


def reload_plan(ref, names=('LdCtrlUnload', 'LdCtrlLoad', 'LdCtrlLoadCompleted')):
    return [operation(i, name, {'LsmIdx': ref}) for i, name in enumerate(names)]


class ObjectContext(FakeContext):
    """An execution context that finds the interface objects itself."""

    def __init__(self, mapping, **changes):
        super().__init__(**changes)
        self.mapping = mapping

    async def discover_objects(self, flow):
        self.flows.append(flow)
        self.calls.append('discover_objects')
        return dict(self.mapping)


class TestDiscover:
    def test_the_objects_are_mapped_by_type_and_every_contract_property_is_described(self):
        flow = workflow()
        flow.index = 3

        run(flow.discover())

        assert flow.objects == {0: 0, 1: 1, 3: 2}
        assert flow.report['runtime_objects'] == [{'operation_index': 3, 'mapping': {0: 0, 1: 1, 3: 2},
                                                   'master_data_sha256': MASTER}]
        assert sorted(flow.descriptions) == [(0, 14), (0, 71), (1, 1), (1, 5), (1, 7), (2, 1), (2, 5), (2, 7)]

    def test_the_properties_are_described_in_the_order_of_reference_and_property(self):
        flow = workflow()

        run(flow.discover())

        described = [(r['object_index'], r['property_id']) for r in flow.adapter.of('Description')]
        assert described == [(0, 71), (0, 14), (0, 71), (1, 1), (1, 5), (1, 7), (2, 1), (2, 5), (2, 7)]

    def test_the_mapping_is_kept_and_the_mapped_object_is_used_for_a_reference(self):
        flow = workflow()

        run(flow.discover())

        assert flow.descriptions[2, 1].object_index == 2 and (3, 1) not in flow.descriptions

    def test_stale_descriptions_are_dropped(self):
        flow = workflow()
        flow.descriptions['stale'] = 1

        run(flow.discover())

        assert 'stale' not in flow.descriptions

    def test_a_second_discovery_must_find_the_same_mapping(self):
        flow = connected()
        flow.adapter.object_types.insert(1, 9)
        flow.adapter.props[0, 71] = bytes.fromhex('0000000900010003')

        with pytest.raises(SimulationError):
            run(flow.discover())

    def test_a_changed_mapping_is_refused_before_any_property_is_described(self):
        flow = workflow()
        flow.objects = {0: 0, 1: 1, 3: 9}

        with pytest.raises(SimulationError):
            run(flow.discover())

        assert [(r['object_index'], r['property_id']) for r in flow.adapter.of('Description')] == [(0, 71)]

    def test_a_differing_datatype_of_a_written_property_is_recorded_for_the_object_of_the_device(self):
        adapter = standard_device()
        adapter.descriptions[TABLE, 9] = description(TABLE, 9, pdt=2, writable=True)
        value = contract()
        value['properties'][1, 9] = {'pdt': 1, 'width': 1}
        ops = [operation(0, 'LdCtrlWriteProp', property_request=request_of(1, 9), inline_data_hex='01')]
        flow = workflow(adapter, operations=ops, contract_value=value)

        run(flow.discover())

        assert flow.report['declared_descriptions'] == [
            {'object_index': TABLE, 'property_id': 9, 'declared_pdt': 1, 'device_pdt': 2}]

    def test_a_second_discovery_with_the_same_mapping_is_accepted(self):
        flow = connected()

        run(flow.discover())

        assert flow.objects == {0: 0, 1: 1, 3: 2} and len(flow.report['runtime_objects']) == 2

    def test_a_context_finds_the_objects_without_the_io_list(self):
        context = ObjectContext({0: 0, 1: 1, 3: 2})
        flow = workflow(archive_context=context)

        run(flow.discover())

        assert 'discover_objects' in context.calls and flow.objects == {0: 0, 1: 1, 3: 2}
        assert context.flows[0] is flow
        assert [(r['object_index'], r['property_id']) for r in flow.adapter.of('Description')][:2] == [
            (0, 14), (0, 71)]

    def test_a_context_without_discovery_uses_the_io_list(self):
        flow = workflow(archive_context=FakeContext())

        run(flow.discover())

        assert flow.objects == {0: 0, 1: 1, 3: 2}
        assert flow.adapter.of('Description')[0]['property_id'] == 71

    def test_objects_of_a_context_that_share_an_index_are_refused(self):
        flow = workflow(archive_context=ObjectContext({0: 0, 1: 1, 3: 1}))

        with pytest.raises(SimulationError):
            run(flow.discover())

    def test_a_datatype_that_conflicts_with_the_contract_is_refused(self):
        adapter = standard_device()
        adapter.descriptions[1, 7] = description(1, 7, pdt=4)
        flow = workflow(adapter)

        with pytest.raises(SimulationError):
            run(flow.discover())

    def test_a_property_that_the_session_level_cannot_read_is_refused(self):
        adapter = standard_device()
        adapter.descriptions[1, 7] = description(1, 7, pdt=20, read=1)
        flow = workflow(adapter)
        flow.session_level = 2

        with pytest.raises(PropertyAccessError):
            run(flow.discover())

    def test_the_load_control_must_hold_one_element(self):
        adapter = standard_device()
        adapter.descriptions[1, 5] = description(1, 5, pdt=17, writable=True, max_count=2)
        flow = workflow(adapter)

        with pytest.raises(SimulationError):
            run(flow.discover())

    def test_the_load_control_must_be_writable_for_the_session_unless_writes_are_not_authorized(self):
        adapter = standard_device()
        adapter.descriptions[1, 5] = description(1, 5, pdt=17, writable=False)
        flow = workflow(adapter)

        with pytest.raises(APDUError):
            run(flow.discover())
        run(flow.discover(authorize_writes=False))

    def test_the_object_type_of_a_reference_is_checked_against_the_contract(self):
        adapter = standard_device()
        adapter.props[1, 1] = b'\x00\x09'
        flow = workflow(adapter)

        with pytest.raises(SimulationError):
            run(flow.discover())

    def test_a_property_that_the_plan_writes_must_be_writable(self):
        ops = [operation(0, 'LdCtrlWriteProp', property_request={'object_index': 1, 'property_id': 7,
                                                                  'start_index': 1, 'count': 1})]
        flow = workflow(operations=ops)

        with pytest.raises(APDUError):
            run(flow.discover())
        run(flow.discover(authorize_writes=False))

    def test_a_property_that_the_plan_only_compares_needs_no_write_right(self):
        ops = [operation(0, 'LdCtrlCompareProp', property_request={'object_index': 1, 'property_id': 7,
                                                                     'start_index': 1, 'count': 1})]
        flow = workflow(operations=ops)

        run(flow.discover())

    def test_the_range_of_a_planned_property_access_must_fit_the_description(self):
        ops = [operation(0, 'LdCtrlCompareProp', property_request={'object_index': 1, 'property_id': 7,
                                                                     'start_index': 1, 'count': 2})]
        flow = workflow(operations=ops)

        with pytest.raises(APDUError):
            run(flow.discover())

    def test_every_load_state_machine_must_be_loaded(self):
        adapter = standard_device()
        adapter.props[2, 5] = b'\x00'
        flow = workflow(adapter)

        with pytest.raises(SimulationError):
            run(flow.discover())

    def test_a_reference_that_is_no_load_state_machine_is_not_read(self):
        flow = connected()

        read = [(r['object_index'], r['property_id']) for r in flow.adapter.of('ReadProperty')]

        assert (0, 5) not in read and (1, 5) in read and (2, 5) in read

    def test_the_second_program_may_stay_unloaded_when_the_partial_job_has_a_context(self):
        adapter, value = standard_device(), contract()
        add_second_program(adapter, value)
        adapter.props[3, 5] = b'\x00'
        flow = workflow(adapter, contract_value=value, partial_context=object())

        run(flow.discover())

        assert flow.report['state_observations'] == [
            {'object_index': 3, 'object_type': 4, 'state_hex': '00', 'required_loaded': False}]

    def test_a_loaded_second_program_in_a_partial_job_leaves_no_observation(self):
        adapter, value = standard_device(), contract()
        add_second_program(adapter, value)
        flow = workflow(adapter, contract_value=value, partial_context=object())

        run(flow.discover())

        assert 'state_observations' not in flow.report

    def test_a_read_only_workflow_reports_the_state_of_the_second_program_even_when_loaded(self):
        adapter, value = standard_device(), contract()
        add_second_program(adapter, value)
        flow = workflow(adapter, contract_value=value)
        flow.observe_second_program = True

        run(flow.discover())

        assert flow.report['state_observations'][0]['state_hex'] == '01'

    def test_a_plan_that_reloads_the_second_program_allows_it_to_be_unloaded(self):
        adapter, value = standard_device(), contract()
        add_second_program(adapter, value)
        adapter.props[3, 5] = b'\x00'
        flow = workflow(adapter, contract_value=value, operations=reload_plan(4))

        run(flow.discover())

        assert flow.report['state_observations'][0]['state_hex'] == '00'

    def test_an_unloaded_second_program_is_refused_when_nothing_admits_it(self):
        adapter, value = standard_device(), contract()
        add_second_program(adapter, value)
        adapter.props[3, 5] = b'\x00'
        flow = workflow(adapter, contract_value=value)

        with pytest.raises(SimulationError):
            run(flow.discover())

    def test_an_unloaded_first_program_is_refused_even_in_a_partial_job(self):
        adapter = standard_device()
        adapter.props[2, 5] = b'\x00'
        flow = workflow(adapter, partial_context=object())

        with pytest.raises(SimulationError):
            run(flow.discover())

    def test_a_context_reads_the_load_states_itself(self):
        context = ObjectContext({0: 0, 1: 1, 3: 2}, states={1: b'\x01', 2: b'\x01'})
        flow = workflow(archive_context=context)

        run(flow.discover())

        assert ('state', 1) in context.calls and ('state', 2) in context.calls
        assert context.flows == [flow, flow, flow]
        assert 5 not in [r['property_id'] for r in flow.adapter.of('ReadProperty')]

    def test_a_context_state_that_is_not_loaded_is_refused(self):
        context = ObjectContext({0: 0, 1: 1, 3: 2}, states={2: b'\x00'})
        flow = workflow(archive_context=context)

        with pytest.raises(SimulationError):
            run(flow.discover())

    def test_the_unloaded_second_program_of_a_context_is_observed(self):
        adapter, value = standard_device(), contract()
        add_second_program(adapter, value)
        context = ObjectContext({0: 0, 1: 1, 3: 2, 4: 3}, states={3: b'\x00'})
        flow = workflow(adapter, contract_value=value, archive_context=context, partial_context=object())

        run(flow.discover())

        assert flow.report['state_observations'][0]['state_hex'] == '00'


class TestPlanReloads:
    def test_a_plan_with_unload_load_and_completion_of_the_state_machine_reloads_it(self):
        assert workflow(operations=reload_plan(4))._plan_reloads(4) is True

    @pytest.mark.parametrize('names', [('LdCtrlUnload', 'LdCtrlLoad'), ('LdCtrlLoad', 'LdCtrlLoadCompleted'),
                                       ('LdCtrlUnload', 'LdCtrlLoadCompleted'), ()], ids=safe_id)
    def test_a_plan_that_lacks_one_step_does_not_reload_it(self, names):
        assert workflow(operations=reload_plan(4, names))._plan_reloads(4) is False

    def test_the_steps_of_another_state_machine_do_not_count(self):
        ops = [*reload_plan(1, ('LdCtrlUnload', 'LdCtrlLoad')), *reload_plan(3, ('LdCtrlLoadCompleted',))]

        assert workflow(operations=ops)._plan_reloads(1) is False

    def test_an_operation_without_a_state_machine_is_skipped(self):
        ops = [operation(0, 'LdCtrlRestart'), *reload_plan(4)]

        assert workflow(operations=ops)._plan_reloads(4) is True

    def test_the_reference_is_compared_as_text(self):
        assert workflow(operations=reload_plan(14))._plan_reloads(1) is False


class TestFirstProgrammingStates:
    @staticmethod
    def new_device(state=b'\x00'):
        adapter = standard_device()
        adapter.props[1, 5] = adapter.props[2, 5] = state
        flow = workflow(adapter)
        flow.first_programming = True
        return flow

    def test_a_new_device_must_report_every_load_state_machine_unloaded(self):
        flow = self.new_device()

        run(flow.discover())

        assert flow.initial_states_checked is True

    def test_a_loaded_machine_at_the_first_connection_is_refused(self):
        flow = self.new_device()
        flow.adapter.props[2, 5] = b'\x01'

        with pytest.raises(SimulationError):
            run(flow.discover())

        assert flow.initial_states_checked is False

    def test_at_a_later_connection_the_machines_must_be_loaded(self):
        flow = self.new_device()
        run(flow.discover())
        flow.adapter.props[1, 5] = flow.adapter.props[2, 5] = b'\x01'

        run(flow.discover())

    def test_at_a_later_connection_an_unloaded_machine_is_refused(self):
        flow = self.new_device()
        run(flow.discover())

        with pytest.raises(SimulationError):
            run(flow.discover())

    def test_a_machine_that_the_plan_only_unloads_stays_unloaded_at_a_later_connection(self):
        flow = self.new_device()
        run(flow.discover())
        flow.unload_only = frozenset({3})
        flow.adapter.props[1, 5] = b'\x01'

        run(flow.discover())

    def test_a_machine_that_is_no_unload_only_one_must_be_loaded_at_a_later_connection(self):
        flow = self.new_device()
        run(flow.discover())
        flow.unload_only = frozenset({3})
        flow.adapter.props[2, 5] = b'\x01'

        with pytest.raises(SimulationError):
            run(flow.discover())

    def test_the_states_are_not_read_in_a_restore(self):
        adapter = standard_device()
        adapter.props[2, 5] = b'\x00'
        flow = workflow(adapter)
        flow.observe_second_program = True

        with pytest.raises(SimulationError):
            run(flow.discover())

    def test_a_reference_without_a_load_state_machine_is_skipped(self):
        flow = self.new_device()

        run(flow.discover())

        assert 0 not in [r['object_index'] for r in flow.adapter.of('ReadProperty') if r['property_id'] == 5]


class TestFirstProgrammingIdentities:
    @staticmethod
    def flow_with(operations, mask=0x07B0, **types):
        value = contract()
        value['types'].update(types)
        flow = workflow(operations=operations, contract_value=value, image_value=image(operations, mask_version=mask))
        return flow

    @staticmethod
    def identity_write(index=5, ref=3, pid=13, data='ffff000001'):
        return operation(index, 'LdCtrlWriteProp', {'PropId': pid},
                         property_request={'object_index': ref, 'property_id': pid, 'start_index': 1, 'count': 1},
                         inline_data_hex=data)

    def test_the_identity_before_is_the_empty_program_of_the_manufacturer(self):
        flow = self.flow_with([self.identity_write(data='0064abcdef')])

        flow._first_programming_identities()

        assert flow.identity == bytes.fromhex('07b0' '0064' 'ffffff')

    def test_the_identity_after_is_the_mask_and_the_written_program(self):
        flow = self.flow_with([self.identity_write(index=7, data='0064abcdef')])

        flow._first_programming_identities()

        assert flow.target_identity == bytes.fromhex('07b0' '0064abcdef') and flow.identity_write == 7

    def test_no_identity_write_is_refused(self):
        with pytest.raises(SimulationError):
            self.flow_with([operation(0, 'LdCtrlRestart')])._first_programming_identities()

    def test_two_identity_writes_are_refused(self):
        flow = self.flow_with([self.identity_write(index=1), self.identity_write(index=2)])

        with pytest.raises(SimulationError):
            flow._first_programming_identities()

    @pytest.mark.parametrize('ref, pid', [(1, 13), (3, 12)])
    def test_a_write_to_another_object_or_property_is_no_identity_write(self, ref, pid):
        flow = self.flow_with([self.identity_write(ref=ref, pid=pid)])

        with pytest.raises(SimulationError):
            flow._first_programming_identities()

    def test_a_write_of_another_kind_is_no_identity_write(self):
        op = self.identity_write()
        op['operation'] = 'LdCtrlCompareProp'

        with pytest.raises(SimulationError):
            self.flow_with([op])._first_programming_identities()

    def test_a_write_to_an_unknown_reference_is_no_identity_write(self):
        flow = self.flow_with([self.identity_write(ref=9)])

        with pytest.raises(SimulationError):
            flow._first_programming_identities()

    @pytest.mark.parametrize('data', ['00', '0064abcd', '0064abcdef00'])
    def test_a_program_identity_of_another_length_is_refused(self, data):
        flow = self.flow_with([self.identity_write(data=data)])

        with pytest.raises(SimulationError):
            flow._first_programming_identities()

    @pytest.mark.parametrize('mask', [None, '07B0', -1, 0x10000, True], ids=safe_id)
    def test_a_mask_version_that_is_no_16_bit_number_is_refused(self, mask):
        flow = self.flow_with([self.identity_write()], mask=mask)

        with pytest.raises(SimulationError):
            flow._first_programming_identities()

    @pytest.mark.parametrize('mask', [0, 0xFFFF])
    def test_the_bounds_of_the_mask_version_are_accepted(self, mask):
        flow = self.flow_with([self.identity_write()], mask=mask)

        flow._first_programming_identities()

        assert flow.identity[:2] == mask.to_bytes(2, 'big')

    def test_an_image_without_mask_version_is_refused(self):
        flow = self.flow_with([self.identity_write()])
        del flow.image['mask_version']

        with pytest.raises(SimulationError):
            flow._first_programming_identities()


class TestVerifySecurityMode:
    @staticmethod
    def flow_for(security, required='off'):
        flow = workflow(standard_device(security=security), image_value=image(security_mode_required=required))
        flow.index = 8
        return flow

    def test_an_image_without_requirement_sends_nothing(self):
        flow = workflow()

        run(flow.verify_security_mode())

        assert flow.adapter.requests == []

    def test_an_explicit_no_requirement_sends_nothing(self):
        flow = self.flow_for(None, required=None)

        run(flow.verify_security_mode())

        assert flow.adapter.requests == []

    def test_a_requirement_other_than_off_is_refused_before_any_request(self):
        flow = self.flow_for(None, required='on')

        with pytest.raises(SimulationError):
            run(flow.verify_security_mode())

        assert flow.adapter.requests == []

    def test_a_device_with_security_off_is_recorded(self):
        flow = self.flow_for(bytes([0, 0, 0]))

        run(flow.verify_security_mode())

        assert flow.report['security_mode_checks'] == [
            {'operation_index': 8, 'return_code': 0, 'data_hex': '0000', 'state': 'off'}]

    def test_the_return_code_and_the_data_are_recorded_from_their_own_bytes(self):
        flow = self.flow_for(bytes([0, 7, 0]))

        run(flow.verify_security_mode())

        assert flow.report['security_mode_checks'][0]['return_code'] == 0
        assert flow.report['security_mode_checks'][0]['data_hex'] == '0700'

    def test_a_device_with_security_on_is_refused_with_its_own_text(self):
        flow = self.flow_for(bytes([0, 0, 1]))

        with refused(SimulationError) as caught:
            run(flow.verify_security_mode())

        assert caught.value.args[0].source.startswith('Secure active')
        assert flow.report['security_mode_checks'][0]['state'] == 'on'

    @pytest.mark.parametrize('security', [bytes([1, 0, 0]), bytes([0, 0]), bytes([0, 0, 0, 0])], ids=safe_id)
    def test_an_answer_that_does_not_show_security_off_is_refused_as_unknown(self, security):
        flow = self.flow_for(security)

        with refused(SimulationError) as caught:
            run(flow.verify_security_mode())

        assert caught.value.args[0].source.startswith('Security state unknown')


class TestIoListMapping:
    def test_the_mapping_follows_the_io_list(self):
        flow = workflow()

        assert run(flow.io_list_mapping()) == {0: 0, 1: 1, 3: 2}

    def test_the_io_list_may_order_the_objects_differently(self):
        adapter = standard_device()
        adapter.props[0, 71] = bytes.fromhex('000000030001')
        flow = workflow(adapter)

        assert run(flow.io_list_mapping()) == {0: 0, 1: 2, 3: 1}

    def test_a_device_without_io_list_is_scanned_by_object_type(self):
        adapter = standard_device()
        adapter.descriptions[0, 71] = bytes([0, 71, 0, 0, 0, 0, 0])
        flow = workflow(adapter)

        assert run(flow.io_list_mapping()) == {0: 0, 1: 1, 3: 2}
        assert adapter.of('ObjectType') and not adapter.of('ReadProperty')

    def test_an_io_list_of_another_datatype_is_refused(self):
        adapter = standard_device()
        adapter.descriptions[0, 71] = description(0, 71, pdt=3, max_count=8)
        flow = workflow(adapter)

        with pytest.raises(SimulationError):
            run(flow.io_list_mapping())

    @pytest.mark.parametrize('max_count, accepted', [(256, True), (257, False)])
    def test_an_io_list_can_hold_at_most_256_entries(self, max_count, accepted):
        adapter = standard_device()
        adapter.descriptions[0, 71] = description(0, 71, pdt=4, max_count=max_count)
        flow = workflow(adapter)

        if accepted:
            run(flow.io_list_mapping())
        else:
            with pytest.raises(SimulationError):
                run(flow.io_list_mapping())

    def test_an_io_list_with_one_entry_is_accepted(self):
        adapter = standard_device()
        adapter.props[0, 71] = b'\x00\x00'
        flow = workflow(adapter, contract_value=contract(types={0: 0}, lsms=[], properties={}))

        assert run(flow.io_list_mapping()) == {0: 0}

    def test_an_empty_io_list_is_refused(self):
        adapter = standard_device()
        adapter.props[0, 71] = b''
        flow = workflow(adapter)

        with pytest.raises(SimulationError):
            run(flow.io_list_mapping())

    def test_a_count_above_the_described_capacity_is_refused(self):
        adapter = standard_device()
        adapter.descriptions[0, 71] = description(0, 71, pdt=4, max_count=2)
        flow = workflow(adapter)

        with pytest.raises(SimulationError):
            run(flow.io_list_mapping())

    def test_a_count_equal_to_the_described_capacity_is_accepted(self):
        adapter = standard_device()
        adapter.descriptions[0, 71] = description(0, 71, pdt=4, max_count=3)
        flow = workflow(adapter)

        assert run(flow.io_list_mapping()) == {0: 0, 1: 1, 3: 2}

    def test_a_missing_object_type_is_refused(self):
        adapter = standard_device()
        adapter.props[0, 71] = bytes.fromhex('00000001')
        flow = workflow(adapter)

        with pytest.raises(APDUError):
            run(flow.io_list_mapping())

    def test_a_property_other_than_the_description_problem_is_not_swallowed(self):
        adapter = standard_device()
        del adapter.descriptions[0, 71]
        flow = workflow(adapter)

        with pytest.raises(KeyError):
            run(flow.io_list_mapping())


class TestObjectTypeScan:
    def test_the_types_are_read_until_the_device_refuses(self):
        flow = workflow()

        assert run(flow.object_type_scan()) == [0, 1, 3]
        assert [r['object_index'] for r in flow.adapter.of('ObjectType')] == [0, 1, 2, 3]

    def test_a_scan_stops_after_256_objects(self):
        adapter = standard_device()
        adapter.object_types = [0] * 300
        flow = workflow(adapter)

        assert len(run(flow.object_type_scan())) == 256

    def test_a_device_without_objects_is_refused(self):
        adapter = standard_device()
        adapter.object_types = []
        flow = workflow(adapter)

        with pytest.raises(SimulationError):
            run(flow.object_type_scan())

    def test_a_first_object_that_is_no_device_object_is_refused(self):
        adapter = standard_device()
        adapter.object_types = [1, 3]
        flow = workflow(adapter)

        with pytest.raises(SimulationError):
            run(flow.object_type_scan())

    def test_an_error_other_than_a_refusal_ends_the_scan_with_the_error(self):
        def lost(request):
            if request['object_index'] == 1:
                raise ConnectionError('lost')
        flow = workflow(standard_device(hook=lost))

        with pytest.raises(ConnectionError):
            run(flow.object_type_scan())


class TestRefreshObjectTypes:
    def test_the_mapping_is_read_again_and_the_identity_confirmed(self):
        flow = connected()
        flow.index = 9

        run(flow.refresh_object_types())

        assert flow.report['object_cache_events'] == [{'operation_index': 9, 'mapping': {0: 0, 1: 1, 3: 2}}]
        assert flow.adapter.of('Identity')

    def test_a_mapping_that_changed_is_refused_before_the_identity_is_sent(self):
        flow = connected()
        flow.objects = {0: 0, 1: 1, 3: 9}

        with pytest.raises(SimulationError):
            run(flow.refresh_object_types())

        assert not flow.adapter.of('Identity')

    def test_another_identity_of_the_device_is_refused(self):
        flow = connected()
        flow.identity = bytes(7)

        with pytest.raises(SimulationError):
            run(flow.refresh_object_types())

    def test_a_context_with_discovery_supplies_the_mapping(self):
        context = ObjectContext({0: 0, 1: 1, 3: 2})
        flow = workflow(archive_context=context)
        flow.objects = {0: 0, 1: 1, 3: 2}

        run(flow.refresh_object_types())

        assert 'discover_objects' in context.calls and not flow.adapter.of('Description')
        assert context.flows == [flow]

    def test_a_context_without_discovery_uses_the_io_list(self):
        flow = workflow(archive_context=FakeContext())
        flow.objects = {0: 0, 1: 1, 3: 2}

        run(flow.refresh_object_types())

        assert flow.adapter.of('Description')

    def test_the_session_objects_are_not_changed(self):
        flow = connected()
        before = dict(flow.objects)

        run(flow.refresh_object_types())

        assert flow.objects == before


class TestDeviceControl:
    def test_a_workflow_without_context_has_device_control(self):
        assert workflow().device_control is True

    @pytest.mark.parametrize('flag', [True, False])
    def test_a_context_decides(self, flag):
        assert workflow(archive_context=FakeContext(device_control=flag)).device_control is flag


class TestVerifyMode:
    @staticmethod
    def started(verify=False, control=b'\x00', **options):
        adapter = standard_device(memory_verify_mode=verify)
        adapter.props[0, 14] = control
        flow = workflow(adapter, memory_verify_mode=verify, **options)
        flow.index = 4
        return flow

    def test_a_fresh_connection_with_verify_mode_off_passes_and_is_recorded(self):
        flow = self.started()

        run(flow.establish_verify_mode())

        assert flow.report['verify_mode_checks'] == [
            {'operation_index': 4, 'device_control_hex': '00', 'enabled': False}]
        assert not flow.adapter.of('WriteProperty')

    @pytest.mark.parametrize('pdt', [17, 51])
    def test_the_device_control_may_be_a_one_byte_value(self, pdt):
        flow = self.started()
        flow.adapter.descriptions[0, 14] = description(0, 14, pdt=pdt, writable=True)

        run(flow.establish_verify_mode())

    @pytest.mark.parametrize('desc', [description(0, 14, pdt=2, writable=True),
                                      description(0, 14, pdt=51, writable=True, max_count=2)], ids=safe_id)
    def test_another_description_of_the_device_control_is_refused(self, desc):
        flow = self.started()
        flow.adapter.descriptions[0, 14] = desc

        with pytest.raises(SimulationError):
            run(flow.establish_verify_mode())

    def test_a_device_control_the_session_cannot_read_is_refused(self):
        flow = self.started()
        flow.adapter.descriptions[0, 14] = description(0, 14, pdt=51, read=1)
        flow.session_level = 2

        with pytest.raises(PropertyAccessError):
            run(flow.establish_verify_mode())

    def test_a_verify_mode_that_is_already_active_is_not_hidden(self):
        flow = self.started(control=b'\x04')

        with pytest.raises(SimulationError):
            run(flow.establish_verify_mode())

        assert not flow.adapter.of('WriteProperty')

    def test_the_other_bits_of_the_device_control_do_not_count(self):
        flow = self.started(control=b'\xfb')

        run(flow.establish_verify_mode())

    def test_the_selected_verify_mode_is_switched_on_keeping_the_other_bits(self):
        flow = self.started(verify=True, control=b'\x02')

        run(flow.establish_verify_mode())

        assert flow.adapter.props[0, 14] == b'\x06'
        assert flow.adapter.of('WriteProperty')[0]['data'] == b'\x06'
        assert flow.report['verify_mode_checks'][-1] == {'operation_index': 4, 'device_control_hex': '06',
                                                         'enabled': True}

    def test_a_write_that_the_device_answers_with_other_data_is_refused(self):
        flow = self.started(verify=True)

        def other_data(request):
            if request['service'] == 'WriteProperty':
                flow.adapter.answer(request)
                return b'\x00'
        flow.adapter.hook = other_data

        with pytest.raises(SimulationError):
            run(flow.establish_verify_mode())

    def test_a_readback_that_differs_in_another_bit_is_refused(self):
        flow = self.started(verify=True)
        flow.adapter.hook = lambda r: (
            b'\x0c' if r['service'] == 'ReadProperty' and flow.adapter.of('WriteProperty') else None)

        with pytest.raises(SimulationError):
            run(flow.establish_verify_mode())

    def test_switching_on_needs_a_write_right(self):
        flow = self.started(verify=True)
        flow.adapter.descriptions[0, 14] = description(0, 14, pdt=51, writable=True, write=1)
        flow.session_level = 2

        with pytest.raises(PropertyAccessError):
            run(flow.establish_verify_mode())

        assert not flow.adapter.of('WriteProperty')

    def test_a_device_that_does_not_keep_the_write_is_refused(self):
        flow = self.started(verify=True)
        flow.adapter.hook = lambda request: (
            b'\x00' if request['service'] == 'ReadProperty' and request['property_id'] == 14
            and flow.adapter.of('WriteProperty') else None)

        with pytest.raises(SimulationError):
            run(flow.establish_verify_mode())

    def test_without_device_control_the_check_alone_runs(self):
        flow = self.started(archive_context=FakeContext(device_control=False))

        run(flow.establish_verify_mode())

        assert flow.adapter.requests == []
        assert flow.report['verify_mode_checks'] == [
            {'operation_index': 4, 'device_control_hex': None, 'enabled': False}]

    def test_without_device_control_a_verify_mode_cannot_be_selected(self):
        flow = self.started(verify=True, archive_context=FakeContext(device_control=False))

        with pytest.raises(SimulationError):
            run(flow.establish_verify_mode())

    def test_the_check_refuses_a_device_whose_mode_differs_from_the_selection(self):
        flow = self.started(control=b'\x04')
        run(flow.describe(0, 14))

        with pytest.raises(SimulationError):
            run(flow.check_verify_mode())

    def test_the_check_refuses_a_missing_verify_mode_when_it_is_selected(self):
        flow = self.started(verify=True, control=b'\x00')
        run(flow.describe(0, 14))

        with pytest.raises(SimulationError):
            run(flow.check_verify_mode())

    def test_the_check_accepts_the_selected_mode(self):
        flow = self.started(verify=True, control=b'\x04')
        run(flow.describe(0, 14))

        run(flow.check_verify_mode())

        assert flow.report['verify_mode_checks'][0]['enabled'] is True

    def test_the_check_reads_the_device_control_of_the_device_object(self):
        flow = self.started()
        run(flow.describe(0, 14))

        run(flow.check_verify_mode())

        assert [(r['object_index'], r['property_id'], r['start_index'], r['count'])
                for r in flow.adapter.of('ReadProperty')] == [(0, 14, 1, 1)]


class TestWaitState:
    @staticmethod
    def flow_for(states=(2,), policy=None, **options):
        adapter = standard_device(hook=states_hook(APP, states))
        flow = workflow(adapter, wait_policy=policy or FAST, **options)
        run(flow.describe(APP, 5))
        flow.index = 2
        return flow

    def test_a_state_that_is_reached_at_the_first_poll_completes_the_wait(self):
        flow = self.flow_for([2])
        clock = FakeClock()

        run(flow.wait_state(APP, 2, b'\x02', set(), clock=clock))

        assert flow.report['state_waits'] == [{'operation_index': 2, 'object_index': APP, 'expected': 2,
                                               'observed': ['02', '02'], 'completed': True}]
        assert clock.sleeps == [] and clock.timeouts == [FAST.timeout]

    def test_the_state_is_polled_with_a_sleep_between_the_polls(self):
        flow = self.flow_for([5, 5, 1])
        clock = FakeClock()

        run(flow.wait_state(APP, 1, b'\x05', {4, 5}, clock=clock))

        assert flow.report['state_waits'][0]['observed'] == ['05', '05', '05', '01']
        assert clock.sleeps == [FAST.interval, FAST.interval]
        assert len(flow.adapter.of('ReadProperty')) == 3

    def test_an_intermediate_state_is_allowed_while_waiting(self):
        flow = self.flow_for([4, 0])

        run(flow.wait_state(APP, 0, b'\x04', {4}, clock=FakeClock()))

    def test_an_unexpected_initial_state_is_refused_and_recorded(self):
        flow = self.flow_for()

        with pytest.raises(SimulationError):
            run(flow.wait_state(APP, 2, b'\x07', {4}, clock=FakeClock()))

        assert flow.report['state_waits'][0]['completed'] is False and not flow.adapter.of('ReadProperty')

    def test_an_initial_state_of_two_bytes_is_refused(self):
        flow = self.flow_for()

        with pytest.raises(SimulationError):
            run(flow.wait_state(APP, 2, b'\x02\x02', set(), clock=FakeClock()))

    def test_an_empty_initial_state_is_refused(self):
        flow = self.flow_for()

        with pytest.raises(SimulationError):
            run(flow.wait_state(APP, 2, b'', set(), clock=FakeClock()))

    def test_an_unexpected_state_while_waiting_is_refused(self):
        flow = self.flow_for([9])

        with pytest.raises(SimulationError):
            run(flow.wait_state(APP, 2, b'\x04', {4}, clock=FakeClock()))

        assert flow.report['state_waits'][0]['observed'] == ['04', '09']

    def test_the_polls_are_limited_and_the_failure_has_a_translated_text(self):
        flow = self.flow_for([5])
        clock = FakeClock()

        with refused(SimulationError):
            run(flow.wait_state(APP, 1, b'\x05', {5}, clock=clock))

        assert len(flow.adapter.of('ReadProperty')) == FAST.max_polls
        assert clock.sleeps == [FAST.interval] * FAST.max_polls

    def test_a_normative_wait_sleeps_to_the_end_of_the_deadline_after_the_polls(self):
        policy = WaitPolicy(timeout=30, interval=1, max_polls=3)
        flow = self.flow_for([5], policy=policy)
        clock = FakeClock()

        with refused(SimulationError):
            run(flow.wait_state(APP, 1, b'\x05', {5}, clock=clock))

        assert clock.sleeps == [1, 1, 1, 27]

    def test_a_deadline_that_has_passed_adds_no_negative_sleep(self):
        policy = WaitPolicy(timeout=30, interval=20, max_polls=2)
        flow = self.flow_for([5], policy=policy)
        clock = FakeClock()

        with refused(SimulationError):
            run(flow.wait_state(APP, 1, b'\x05', {5}, clock=clock))

        assert clock.sleeps == [20, 20, 0]

    def test_a_fast_policy_does_not_wait_for_the_deadline(self):
        flow = self.flow_for([5])
        clock = FakeClock()

        with pytest.raises(SimulationError):
            run(flow.wait_state(APP, 1, b'\x05', {5}, clock=clock))

        assert sum(clock.sleeps) == pytest.approx(FAST.max_polls * FAST.interval)

    def test_without_a_clock_the_event_loop_is_used(self):
        flow = self.flow_for([5, 1])

        run(flow.wait_state(APP, 1, b'\x05', {5}))

        assert flow.report['state_waits'][0]['completed'] is True

    def test_a_wait_that_exceeds_the_deadline_of_the_event_loop_is_stopped(self):
        policy = WaitPolicy(timeout=.05, interval=.01, max_polls=1000)
        flow = self.flow_for([5], policy=policy)

        with pytest.raises(TimeoutError):
            run(flow.wait_state(APP, 1, b'\x05', {5}))


class TestWaitStateOfAMemoryMappedContext:
    @staticmethod
    def flow_for(states):
        context = FakeContext(memory_mapped=True)
        queue = list(states)

        async def state(flow, obj):
            context.flows.append(flow)
            context.calls.append(('state', obj))
            return bytes([queue.pop(0)])
        context.state = state
        flow = workflow(archive_context=context)
        flow.index = 6
        return flow, context

    def test_a_state_that_is_already_reached_needs_no_read(self):
        flow, context = self.flow_for([])
        clock = FakeClock()

        run(flow.wait_state(APP, 1, b'\x01', {5}, clock=clock))

        record = flow.report['state_waits'][0]
        assert record['completed'] is True and record['procedure'] == 'DMP_LoadStateMachineWrite_RCo_Mem'
        assert context.calls == [] and clock.sleeps == []

    def test_the_state_is_read_after_a_sleep_until_it_is_reached(self):
        flow, context = self.flow_for([5, 1])
        clock = FakeClock()

        run(flow.wait_state(APP, 1, b'\x05', {5}, clock=clock))

        record = flow.report['state_waits'][0]
        assert record['observed'] == ['05', '05', '01'] and record['completed'] is True
        assert clock.sleeps == [flow.wait_policy.interval] * 2
        assert context.calls == [('state', APP)] * 2 and context.flows == [flow, flow]

    def test_a_state_reached_at_the_first_read_stops_after_one_sleep(self):
        flow, context = self.flow_for([1])
        clock = FakeClock()

        run(flow.wait_state(APP, 1, b'\x05', {5}, clock=clock))

        assert clock.sleeps == [flow.wait_policy.interval] and len(context.calls) == 1

    def test_at_most_two_further_reads_are_made_and_the_failure_is_translated(self):
        flow, context = self.flow_for([5, 5, 5])

        with refused(SimulationError):
            run(flow.wait_state(APP, 1, b'\x05', {5}, clock=FakeClock()))

        assert len(context.calls) == 2

    def test_an_unexpected_state_is_refused(self):
        flow, _ = self.flow_for([9])

        with pytest.raises(SimulationError):
            run(flow.wait_state(APP, 1, b'\x05', {5}, clock=FakeClock()))

    def test_a_state_of_two_bytes_is_refused(self):
        flow, context = self.flow_for([])

        async def long_state(flow, obj):
            return b'\x01\x01'
        context.state = long_state

        with pytest.raises(SimulationError):
            run(flow.wait_state(APP, 1, b'\x05', {5}, clock=FakeClock()))

    def test_an_unexpected_initial_state_is_refused_before_any_read(self):
        flow, context = self.flow_for([1])

        with pytest.raises(SimulationError):
            run(flow.wait_state(APP, 1, b'\x07', {5}, clock=FakeClock()))

        assert context.calls == []

    def test_a_context_that_is_not_memory_mapped_polls_the_property(self):
        adapter = standard_device(hook=states_hook(APP, [1]))
        flow = workflow(adapter, archive_context=FakeContext())
        run(flow.describe(APP, 5))

        run(flow.wait_state(APP, 1, b'\x05', {5}, clock=FakeClock()))

        assert adapter.of('ReadProperty')
        assert 'procedure' not in flow.report['state_waits'][0]


def ready(operations=None, adapter=None, **options):
    """A workflow for the context-free route (fixture restore) with a normative wait policy."""
    options.setdefault('wait_policy', NORMATIVE)
    return workflow(adapter, operations=standard_plan() if operations is None else operations, **options)


class FakeVirtual:
    profile_sha256 = 'cd' * 32

    def __init__(self, mode='full'):
        self.mode, self.calls = mode, []

    def validate(self, image_value, adapter, contract_value):
        self.calls.append((image_value, adapter, contract_value))
        return b'virtual-identity'


class FakePartial:
    def __init__(self, mode='partial', candidate=None, contract_value=None):
        self.mode, self.calls = mode, []
        self._candidate, self._contract = candidate, contract_value

    def candidate(self):
        return self._candidate

    def contract(self):
        return self._contract

    def validate(self, image_value, adapter, contract_value):
        self.calls.append((image_value, adapter, contract_value))


class FakeNative(FakeContext):
    """A registered execution of an offline job; `download_mode` and `real` decide how the workflow sees it."""
    download_mode = 'full'


class FakeReal(FakeNative):
    pass


class FakeModelessReal(FakeContext):
    """A real execution that does not name a download mode."""


@pytest.fixture
def registry(monkeypatch):
    """The execution registry knows `FakeNative` (offline) and `FakeReal` (real); the virtual and partial
    capabilities are replaced by fakes."""
    from knxplain.downloads import partial
    from knxplain.programming import execution_registry
    from knxplain.simulation import virtual_device
    monkeypatch.setattr(execution_registry, 'native_executions',
                        lambda: frozenset({FakeNative, FakeReal, FakeModelessReal}))
    monkeypatch.setattr(execution_registry, 'real_executions', lambda: frozenset({FakeReal, FakeModelessReal}))
    monkeypatch.setattr(partial, 'PartialExecution', FakePartial)
    monkeypatch.setattr(virtual_device, 'VirtualExecution', FakeVirtual)


class TestPreflightOfAPlan:
    def test_a_complete_plan_passes_before_any_bus_access(self):
        adapter = standard_device()
        flow = ready(adapter=adapter)

        flow.preflight()

        assert adapter.requests == [] and flow.report['trace'] == []

    def test_a_workflow_without_contract_is_refused(self):
        flow = DownloadWorkflow(image(standard_plan()), standard_device(), 1, wait_policy=NORMATIVE)

        with pytest.raises(SimulationError):
            flow.preflight()

    def test_an_invalid_operation_anywhere_in_the_plan_fails_the_whole_plan(self):
        plan = standard_plan()
        plan[2]['operation'] = 'LdCtrlUnknown'

        with pytest.raises(SimulationError):
            ready(plan).preflight()

    def test_a_partial_job_may_compare_properties(self, registry):
        compare = operation(0, 'LdCtrlCompareProp', property_request=request_of(APP_REF, 1), inline_data_hex='0003')
        flow = ready(around(compare), partial_context=FakePartial('partial'))
        flow.image['bound_load_plan']['mode'] = 'partial'

        flow.preflight()

    def test_a_restore_may_not_compare_properties(self):
        compare = operation(0, 'LdCtrlCompareProp', property_request=request_of(APP_REF, 1), inline_data_hex='0003')

        with pytest.raises(SimulationError):
            ready(around(compare)).preflight()

    def test_the_runtime_image_of_the_plan_is_checked_across_its_operations(self):
        read = operation(0, 'LdCtrlLoadImageMem', {'Address': 100, 'Size': 4})
        write = operation(0, 'LdCtrlWriteMem', {'Address': 100, 'Size': 4})
        write['runtime_image_source'] = [1]

        ready(around(read, write)).preflight()

    def test_a_runtime_image_source_without_an_earlier_read_fails_the_preflight(self):
        write = operation(0, 'LdCtrlWriteMem', {'Address': 100, 'Size': 4})
        write['runtime_image_source'] = [1]

        with pytest.raises(APDUError):
            ready(around(write)).preflight()

    def test_the_mcb_recipe_of_a_device_that_owns_the_crc_is_prepared(self, monkeypatch):
        flow = ready(contract_value=contract(mcb_crc_owner='device_on_loaded'))
        seen = []

        def prepare(plan, value):
            seen.append((plan, value))
            return {**plan, 'prepared': True}, ['record']
        monkeypatch.setattr(engine, 'prepare_mcb_plan', prepare)

        flow.preflight()

        assert flow.image['bound_load_plan']['prepared'] is True
        assert flow.report['mcb_recipe_preparations'] == ['record']
        assert seen[0][1]['mcb_crc_owner'] == 'device_on_loaded'

    def test_another_crc_owner_prepares_nothing(self, monkeypatch):
        flow = ready(contract_value=contract(mcb_crc_owner='host'))
        monkeypatch.setattr(engine, 'prepare_mcb_plan', lambda *args: pytest.fail('prepared'))

        flow.preflight()

        assert flow.report['mcb_recipe_preparations'] == []


FIXTURE_CHANGES = {
    'version': lambda i: i.update(version=i['version'] + 1),
    'address': lambda i: i.update(address='1.1.8'),
    'mask': lambda i: i['source_snapshot'].update(mask='0x07B1'),
    'manufacturer': lambda i: i['source_snapshot']['program'].update(manufacturer=101),
    'number': lambda i: i['source_snapshot']['program'].update(number=6210),
    'program version': lambda i: i['source_snapshot']['program'].update(version=17),
    'parameters': lambda i: i.update(parameters={'a': 1}),
    'changes': lambda i: i.update(changes={'a': 1}),
}


class TestFixtureRestore:
    def test_the_unchanged_restore_of_the_fixture_is_accepted(self):
        ready()._require_fixture_restore()

    @pytest.mark.parametrize('name', sorted(FIXTURE_CHANGES))
    def test_any_deviation_from_the_fixture_is_refused(self, name):
        flow = ready()
        FIXTURE_CHANGES[name](flow.image)

        with pytest.raises(SimulationError):
            flow._require_fixture_restore()

    def test_an_image_with_a_context_does_not_need_to_be_the_fixture(self, registry):
        flow = ready(archive_context=FakeNative())
        flow.image['address'] = '9.9.9'

        flow.preflight()


class TestRequirePlan:
    @staticmethod
    def plan(**changes):
        return load_plan([], **changes)

    def test_a_complete_plan_of_the_full_mode_is_accepted(self):
        ready()._require_plan(self.plan(), False)

    @pytest.mark.parametrize('changes', [{'blockers': [{'code': 'x'}]}, {'resource_binding_complete': False},
                                         {'instruction_graph_complete': False}, {'mode': 'partial'},
                                         {'mode': ''}, {'absolute_transfers': [{}]}], ids=safe_id)
    def test_an_incomplete_or_unsupported_plan_is_refused(self, changes):
        with pytest.raises(SimulationError):
            ready()._require_plan(self.plan(**changes), False)

    def test_absolute_transfers_are_allowed_with_an_archive_context(self):
        flow = ready(archive_context=FakeContext())

        flow._require_plan(self.plan(absolute_transfers=[{}]), False)

    def test_a_partial_job_may_have_blockers_and_an_incomplete_binding(self):
        flow = ready()
        flow.partial_context = FakePartial('partial')

        flow._require_plan(self.plan(blockers=[{'code': 'x'}], resource_binding_complete=False, mode='partial'), True)

    def test_a_partial_job_still_needs_the_instruction_graph(self):
        flow = ready()
        flow.partial_context = FakePartial('partial')

        with pytest.raises(SimulationError):
            flow._require_plan(self.plan(instruction_graph_complete=False, mode='partial'), True)

    def test_a_partial_job_needs_the_mode_of_its_selection(self):
        flow = ready()
        flow.partial_context = FakePartial('partial')

        with pytest.raises(SimulationError):
            flow._require_plan(self.plan(mode='full'), True)

    def test_a_virtual_device_needs_the_mode_of_its_context(self):
        flow = ready()
        flow.virtual_context = FakeVirtual('selected')

        flow._require_plan(self.plan(mode='selected'), False)
        with pytest.raises(SimulationError):
            flow._require_plan(self.plan(mode='full'), False)

    def test_a_partial_selection_wins_over_a_virtual_one(self):
        flow = ready()
        flow.partial_context, flow.virtual_context = FakePartial('a'), FakeVirtual('b')

        flow._require_plan(self.plan(mode='a'), True)


BASE_OPERATIONS = {'LdCtrlConnect', 'LdCtrlUnload', 'LdCtrlLoad', 'LdCtrlRelSegment', 'LdCtrlWriteProp',
                   'LdCtrlWriteRelMem', 'LdCtrlLoadCompleted', 'LdCtrlLoadImageProp', 'LdCtrlRestart',
                   'LdCtrlProgressText', 'LdCtrlDelay', 'LdCtrlWriteMem', 'LdCtrlCompareMem', 'LdCtrlCompareRelMem',
                   'LdCtrlDeclarePropDesc', 'LdCtrlClearCachedObjectTypes', 'LdCtrlLoadImageMem',
                   'LdCtrlLoadImageRelMem', 'LdCtrlMapError'}


class TestAllowedOperations:
    def test_a_restore_allows_the_base_operations(self):
        assert ready()._allowed_operations(load_plan([]), False) == BASE_OPERATIONS

    def test_a_first_programming_may_compare_properties(self):
        flow = ready()
        flow.first_programming = True

        assert flow._allowed_operations(load_plan([]), False) == BASE_OPERATIONS | {'LdCtrlCompareProp'}

    def test_a_partial_job_may_compare_properties_and_is_reported_as_simulation(self):
        flow = ready()
        flow.partial_context = FakePartial()

        allowed = flow._allowed_operations(load_plan([], mode='partial'), True)

        assert allowed == BASE_OPERATIONS | {'LdCtrlCompareProp'}
        assert flow.report['simulation_only'] is True and flow.report['hardware_verified'] is False
        assert flow.report['partial_mode'] == 'partial'

    def test_a_partial_job_of_a_context_keeps_the_simulation_flag_of_the_context(self):
        flow = ready(archive_context=FakeContext())
        flow.partial_context = FakePartial()
        flow.report['simulation_only'] = False

        flow._allowed_operations(load_plan([], mode='partial'), True)

        assert flow.report['simulation_only'] is False

    def test_a_context_allows_absolute_segments_task_controls_and_comparisons(self):
        flow = ready(archive_context=FakeContext())

        assert flow._allowed_operations(load_plan([]), False) == BASE_OPERATIONS | {
            'LdCtrlAbsSegment', 'LdCtrlTaskSegment', 'LdCtrlTaskPtr', 'LdCtrlTaskCtrl1', 'LdCtrlTaskCtrl2',
            'LdCtrlCompareProp', 'LdCtrlDisconnect'}

    def test_a_restore_without_context_does_not_report_a_partial_mode(self):
        flow = ready()

        flow._allowed_operations(load_plan([]), False)

        assert 'partial_mode' not in flow.report and 'simulation_only' not in flow.report


class TestSelectExecution:
    def test_the_fixture_route_returns_the_bound_plan(self):
        flow = ready()

        assert flow._select_execution(False) is flow.image['bound_load_plan']

    def test_the_fixture_route_refuses_another_device(self):
        flow = ready()
        flow.image['address'] = '2.2.2'

        with pytest.raises(SimulationError):
            flow._select_execution(False)

    def test_a_partial_job_does_not_use_the_fixture_route(self):
        flow = ready()
        flow.image['address'] = '2.2.2'

        assert flow._select_execution(True) is flow.image['bound_load_plan']

    def test_a_context_does_not_use_the_fixture_route(self):
        flow = ready(archive_context=FakeContext())
        flow.image['address'] = '2.2.2'

        assert flow._select_execution(False) is flow.image['bound_load_plan']

    def test_a_first_programming_derives_the_identities_and_is_reported_as_simulation(self):
        flow = ready([operation(0, 'LdCtrlRestart')])
        flow.first_programming = True
        flow._first_programming_identities = lambda: setattr(flow, 'identity', b'ident')

        flow._select_execution(False)

        assert flow.identity == b'ident'
        assert (flow.report['simulation_only'], flow.report['hardware_verified'],
                flow.report['operating_case']) == (True, False, 'first_programming')

    def test_a_first_programming_skips_the_fixture_route(self):
        flow = ready()
        flow.first_programming = True
        flow.image['address'] = '2.2.2'
        flow._first_programming_identities = lambda: None

        flow._select_execution(False)

    def test_a_virtual_device_is_validated_and_gives_the_identity(self, registry):
        virtual = FakeVirtual('full')
        flow = ready(virtual_context=virtual)
        flow.image['address'] = '2.2.2'

        plan = flow._select_execution(False)

        assert plan is flow.image['bound_load_plan'] and flow.identity == b'virtual-identity'
        assert virtual.calls == [(flow.image, flow.adapter, flow.contract)]
        assert flow.report['simulation_only'] is True and flow.report['hardware_verified'] is False
        assert flow.report['virtual_profile_sha256'] == 'cd' * 32 and 'partial_mode' not in flow.report

    def test_a_context_of_another_type_for_the_virtual_device_is_refused(self, registry):
        flow = ready(virtual_context=object())

        with pytest.raises(SimulationError):
            flow._select_execution(False)

    def test_a_virtual_partial_mode_replaces_the_plan(self, registry, monkeypatch):
        from knxplain.simulation import virtual_partial
        chosen = load_plan([], mode='selected')
        calls = []
        monkeypatch.setattr(virtual_partial, 'selected_plan', lambda i, mode: calls.append((i, mode)) or chosen)
        flow = ready(virtual_context=FakeVirtual('selected'))

        plan = flow._select_execution(False)

        assert plan is chosen and flow.image['bound_load_plan'] is chosen
        assert calls == [(flow.image, 'selected')] and flow.report['partial_mode'] == 'selected'


class TestArchiveContext:
    def test_an_offline_execution_is_validated_and_reported_as_simulation(self, registry):
        context = FakeNative()
        flow = ready(archive_context=context)
        flow.identity = None

        flow._validate_archive_context()

        assert flow.identity == IDENTITY and context.calls == ['validate']
        assert flow.report['simulation_only'] is True and flow.report['hardware_verified'] is False
        assert flow.report['native_profile_kind'] == 'fake'

    def test_a_real_execution_is_not_a_simulation(self, registry):
        flow = ready(archive_context=FakeReal())

        flow._validate_archive_context()

        assert flow.report['simulation_only'] is False

    def test_a_context_that_is_no_registered_execution_is_refused(self, registry):
        flow = ready(archive_context=FakeContext())

        with pytest.raises(SimulationError):
            flow._validate_archive_context()

    def test_a_virtual_context_besides_an_archive_context_is_refused(self, registry):
        flow = ready(archive_context=FakeNative(), virtual_context=FakeVirtual())

        with pytest.raises(SimulationError):
            flow._validate_archive_context()

    def test_a_memory_mapped_execution_cannot_use_the_memory_verify_mode(self, registry):
        flow = ready(archive_context=FakeNative(memory_mapped=True), memory_verify_mode=True)

        with pytest.raises(SimulationError):
            flow._validate_archive_context()

    def test_a_memory_mapped_execution_without_verify_mode_is_accepted(self, registry):
        ready(archive_context=FakeNative(memory_mapped=True))._validate_archive_context()

    def test_another_execution_may_use_the_memory_verify_mode(self, registry):
        ready(archive_context=FakeNative(), memory_verify_mode=True)._validate_archive_context()

    def test_a_partial_job_needs_a_real_execution_of_the_same_mode(self, registry):
        flow = ready(archive_context=FakeNative(), partial_context=FakePartial())

        with pytest.raises(SimulationError):
            flow._validate_archive_context()

    def test_a_real_partial_job_of_the_same_mode_is_accepted(self, registry):
        flow = ready(archive_context=FakeReal(download_mode='partial'), partial_context=FakePartial('partial'))

        flow._validate_archive_context()

    def test_the_context_validates_the_image_the_adapter_and_the_contract(self, registry):
        seen = []
        context = FakeNative()
        context.validate = lambda *args: seen.append(args) or IDENTITY
        flow = ready(archive_context=context)

        flow._validate_archive_context()

        assert seen == [(flow.image, flow.adapter, flow.contract)]


class TestRealPartial:
    def test_without_a_partial_context_nothing_is_real_partial(self, registry):
        assert ready(archive_context=FakeReal())._real_partial() is False

    def test_a_context_that_is_no_real_execution_is_no_real_partial(self, registry):
        flow = ready(archive_context=FakeNative(download_mode='partial'), partial_context=FakePartial('partial'))

        assert flow._real_partial() is False

    def test_the_mode_of_the_execution_must_match_the_selection(self, registry):
        flow = ready(archive_context=FakeReal(download_mode='full'), partial_context=FakePartial('partial'))

        assert flow._real_partial() is False

    def test_an_execution_without_mode_counts_as_full(self, registry):
        flow = ready(archive_context=FakeModelessReal(), partial_context=FakePartial('full'))

        assert flow._real_partial() is True

    def test_a_matching_real_execution_is_real_partial(self, registry):
        flow = ready(archive_context=FakeReal(download_mode='partial'), partial_context=FakePartial('partial'))

        assert flow._real_partial() is True

    def test_without_an_archive_context_it_is_no_real_partial(self, registry):
        assert ready(partial_context=FakePartial('full'))._real_partial() is False


class TestPartialContext:
    def test_the_simulator_path_lets_the_capability_validate_the_candidate(self, registry):
        partial = FakePartial()
        flow = ready(partial_context=partial)

        flow._validate_partial_context()

        assert partial.calls == [(flow.image, flow.adapter, flow.contract)]

    def test_a_partial_context_of_another_type_is_refused(self, registry):
        flow = ready(partial_context=object())

        with pytest.raises(SimulationError):
            flow._validate_partial_context()

    def test_a_virtual_context_besides_a_partial_context_is_refused(self, registry):
        flow = ready(partial_context=FakePartial(), virtual_context=FakeVirtual())

        with pytest.raises(SimulationError):
            flow._validate_partial_context()

    def test_a_real_partial_job_must_hold_the_same_candidate_and_contract(self, registry):
        context = FakeReal(download_mode='partial')
        partial = FakePartial('partial')
        flow = ready(archive_context=context, partial_context=partial)
        partial._candidate, partial._contract = copy.deepcopy(flow.image), copy.deepcopy(flow.contract)

        flow._validate_partial_context()

        assert partial.calls == []

    @pytest.mark.parametrize('changed', ['candidate', 'contract'])
    def test_a_real_partial_job_with_another_candidate_or_contract_is_refused(self, registry, changed):
        context = FakeReal(download_mode='partial')
        partial = FakePartial('partial')
        flow = ready(archive_context=context, partial_context=partial)
        partial._candidate, partial._contract = copy.deepcopy(flow.image), copy.deepcopy(flow.contract)
        if changed == 'candidate':
            partial._candidate['address'] = '9.9.9'
        else:
            partial._contract['lsms'] = []

        with pytest.raises(SimulationError):
            flow._validate_partial_context()

    def test_an_unresolved_instruction_in_the_plan_is_refused_with_a_translated_text(self, registry):
        flow = ready(partial_context=FakePartial())
        flow.image['bound_load_plan']['blockers'] = [{'code': 'something_unresolved'}]

        with refused(ValueError):
            flow._validate_partial_context()

    def test_the_template_blockers_of_a_partial_job_are_tolerated(self, registry):
        flow = ready(partial_context=FakePartial())
        flow.image['bound_load_plan']['blockers'] = [{'code': 'partial_preliminaries_required'},
                                                     {'code': 'partial_reference_baseline_required'}]

        flow._validate_partial_context()

    def test_the_preflight_validates_context_and_partial_context_in_order(self, registry):
        context, partial = FakeReal(download_mode='partial'), FakePartial('partial')
        flow = ready(archive_context=context, partial_context=partial)
        flow.image['bound_load_plan']['mode'] = 'partial'
        partial._candidate, partial._contract = copy.deepcopy(flow.image), copy.deepcopy(flow.contract)
        flow.image['bound_load_plan']['operations'][-1] = operation(6, 'LdCtrlRestart')

        flow.preflight()

        assert context.calls[0] == 'validate'


def around(*operations):
    """Connect, the given operations, restart, numbered in order."""
    plan = [operation(0, 'LdCtrlConnect'), *operations, operation(0, 'LdCtrlRestart')]
    for index, op in enumerate(plan):
        op['index'] = index
    return plan


def request_of(ref, pid, start=1, count=1):
    return {'object_index': ref, 'property_id': pid, 'start_index': start, 'count': count}


def declare(**changes):
    attributes = {'ObjIdx': TABLE, 'PropId': 9, 'PropType': 'PDT_UNSIGNED_CHAR', 'Writable': 'false',
                  'MaxElements': 1, 'ReadAccess': 15, 'WriteAccess': 15} | changes
    return operation(0, 'LdCtrlDeclarePropDesc', attributes)


def operation_checks(flow=None, **options):
    from knxplain.downloads.runtime_image import RuntimeImage
    return (flow or ready(**options)), engine._PlanChecks(RuntimeImage())


class TestCheckSessions:
    @staticmethod
    def with_transfers(*transfers, **options):
        flow = ready(**options)
        flow.image['bound_load_plan']['absolute_transfers'] = list(transfers)
        return flow

    @staticmethod
    def check(flow):
        flow._check_sessions(flow.image['bound_load_plan'], None)

    def test_a_complete_plan_passes(self):
        self.check(ready())

    def test_an_accelerated_wait_is_refused_for_every_adapter_but_the_simulator(self):
        flow = ready(wait_policy=FAST)

        with pytest.raises(SimulationError):
            self.check(flow)

    def test_an_accelerated_wait_on_the_simulator_is_reported(self):
        flow = ready(adapter=SimulatorAdapter(SimulatedSystemBDevice()), wait_policy=FAST)

        self.check(flow)

        assert flow.report['accelerated_model_timing'] is True

    def test_a_normative_wait_is_not_reported_as_accelerated(self):
        flow = ready()

        self.check(flow)

        assert 'accelerated_model_timing' not in flow.report

    def test_a_capacity_that_cannot_hold_a_memory_byte_is_refused(self):
        with pytest.raises(APDUError):
            self.check(ready(capacity=APDUCapacity(5, 16)))

    @pytest.mark.parametrize('response_limit, accepted', [(8, False), (9, True)])
    def test_the_response_limit_must_hold_a_description_response(self, response_limit, accepted):
        flow = ready(capacity=APDUCapacity(16, response_limit))

        if accepted:
            self.check(flow)
        else:
            with pytest.raises(APDUError):
                self.check(flow)

    def test_the_explicit_reconnects_of_the_sections_are_kept(self):
        plan = [operation(0, 'LdCtrlConnect'), operation(1, 'LdCtrlRestart'), operation(2, 'LdCtrlConnect'),
                operation(3, 'LdCtrlRestart')]
        flow = ready(plan)

        self.check(flow)

        assert flow.explicit_reconnects == {1}

    def test_a_restore_does_not_unload_only(self):
        flow = ready(around(operation(0, 'LdCtrlUnload', {'LsmIdx': APP_REF})))
        flow.unload_only = frozenset({9})

        with pytest.raises(APDUError):
            self.check(flow)

        assert flow.unload_only == frozenset()

    def test_a_first_programming_may_leave_a_machine_unloaded_that_the_plan_only_unloads(self):
        flow = ready(around(operation(0, 'LdCtrlUnload', {'LsmIdx': APP_REF})))
        flow.first_programming = True

        self.check(flow)

        assert flow.unload_only == frozenset({APP_REF})

    def test_the_coupled_machines_of_a_context_are_passed_on(self):
        plan = around(operation(0, 'LdCtrlUnload', {'LsmIdx': 1}), operation(0, 'LdCtrlUnload', {'LsmIdx': 3}),
                      operation(0, 'LdCtrlLoad', {'LsmIdx': 3}), operation(0, 'LdCtrlLoadCompleted', {'LsmIdx': 3}))
        flow = ready(plan, archive_context=FakeContext(coupled_lsms={3: (1,)}))

        self.check(flow)

    def test_a_runtime_image_dependency_on_a_later_operation_is_refused(self):
        op = operation(0, 'LdCtrlWriteProp', property_request=request_of(1, 9), inline_data_hex='00')
        op['runtime_image_source'] = [7]

        with pytest.raises(APDUError):
            self.check(ready(around(op)))

    def test_a_valid_absolute_transfer_passes(self):
        self.check(self.with_transfers({'data_hex': 'aabb', 'size': 2, 'address': 100}))

    @pytest.mark.parametrize('transfer', [
        {'data_hex': 'aabb', 'size': 3, 'address': 100},
        {'data_hex': '', 'size': 0, 'address': 100},
        {'data_hex': 'aa', 'size': 1, 'address': -1},
        {'data_hex': 'aa', 'size': 1, 'address': '1'},
        {'data_hex': 'aa', 'size': 1, 'address': 65536},
        {'data_hex': 'aabb', 'size': 2, 'address': 65535},
    ], ids=safe_id)
    def test_an_invalid_absolute_transfer_extent_is_refused(self, transfer):
        with pytest.raises(SimulationError):
            self.check(self.with_transfers(transfer))

    @pytest.mark.parametrize('address, size', [(0, 1), (65535, 1), (0, 65536)])
    def test_the_bounds_of_an_absolute_transfer_are_accepted(self, address, size):
        self.check(self.with_transfers({'data_hex': 'aa' * size, 'size': size, 'address': address}))

    def test_an_absolute_transfer_longer_than_the_address_space_is_refused(self):
        size = 65537

        with pytest.raises(SimulationError):
            self.check(self.with_transfers({'data_hex': 'aa' * size, 'size': size, 'address': 0}))

    def test_a_write_mask_of_another_size_is_refused_with_a_translated_text(self):
        transfer = {'data_hex': 'aabb', 'size': 2, 'address': 0, 'write_mask_hex': 'ff'}

        with refused(ValueError):
            self.check(self.with_transfers(transfer))

    def test_a_write_mask_of_the_right_size_is_accepted(self):
        self.check(self.with_transfers({'data_hex': 'aabb', 'size': 2, 'address': 0, 'write_mask_hex': 'ff00'}))

    def test_a_plan_without_absolute_transfers_key_is_accepted(self):
        flow = ready()
        del flow.image['bound_load_plan']['absolute_transfers']

        self.check(flow)

    def test_the_plan_must_start_with_a_connect(self):
        plan = [operation(0, 'LdCtrlRestart'), operation(1, 'LdCtrlConnect'), operation(2, 'LdCtrlRestart')]

        with pytest.raises(APDUError):
            self.check(ready(plan))

    def test_local_operations_before_the_connect_do_not_count(self):
        plan = [operation(0, 'LdCtrlProgressText', {'TextId': 1}), *around()]
        for index, op in enumerate(plan):
            op['index'] = index

        self.check(ready(plan))

    def test_local_operations_after_the_restart_do_not_count(self):
        plan = [*around(), operation(0, 'LdCtrlDelay', {'MilliSeconds': 1})]
        plan[-1]['index'] = 2

        self.check(ready(plan))

    def test_the_plan_must_end_with_a_restart(self):
        plan = [operation(0, 'LdCtrlConnect'), operation(1, 'LdCtrlRestart'), operation(2, 'LdCtrlDisconnect')]

        with pytest.raises(SimulationError):
            self.check(ready(plan))

    def test_a_context_may_end_with_a_restart_and_a_disconnect(self):
        plan = [operation(0, 'LdCtrlConnect'), operation(1, 'LdCtrlRestart'), operation(2, 'LdCtrlDisconnect')]

        self.check(ready(plan, archive_context=FakeContext()))

    def test_a_context_may_not_end_with_a_disconnect_alone(self):
        plan = [operation(0, 'LdCtrlConnect'), operation(1, 'LdCtrlRestart'), operation(2, 'LdCtrlConnect'),
                operation(3, 'LdCtrlDisconnect')]

        with pytest.raises(SimulationError):
            self.check(ready(plan, archive_context=FakeContext()))

    def test_the_indices_must_run_from_zero_without_gaps(self):
        plan = around()
        plan[1]['index'] = 5

        with pytest.raises(SimulationError):
            self.check(ready(plan))

    def test_the_indices_must_start_at_zero(self):
        plan = around()
        for op in plan:
            op['index'] += 1

        with pytest.raises(SimulationError):
            self.check(ready(plan))


class TestValidateOperation:
    @staticmethod
    def allowed(flow):
        return flow._allowed_operations(flow.image['bound_load_plan'], False)

    def validate(self, op, flow=None, checks=None):
        flow, fresh = operation_checks(flow)
        flow._validate_operation(op, self.allowed(flow), checks or fresh)
        return flow, checks or fresh

    def test_an_operation_outside_the_allowed_set_is_refused(self):
        with pytest.raises(SimulationError):
            self.validate(operation(0, 'LdCtrlTaskSegment'))

    def test_an_operation_with_handlers_is_refused(self):
        with pytest.raises(SimulationError):
            self.validate(operation(0, 'LdCtrlRestart', handlers=[{}]))

    def test_the_load_control_of_an_operation_is_checked_with_the_operation(self):
        with pytest.raises(SimulationError):
            self.validate(operation(0, 'LdCtrlLoad', {'LsmIdx': 9}))

    def test_the_sizes_of_the_checks_follow_the_allocations_of_the_plan(self):
        flow, checks = operation_checks()
        allowed = self.allowed(flow)

        flow._validate_operation(operation(0, 'LdCtrlRelSegment', {'LsmIdx': APP_REF, 'Size': 8, 'Mode': 0,
                                                                   'Fill': 0}), allowed, checks)

        assert checks.sizes == {APP_REF: 8}

    def test_an_operation_with_an_empty_handler_list_is_accepted(self):
        self.validate(operation(0, 'LdCtrlRestart', handlers=[]))

    def test_delays_add_up_to_the_local_limit(self):
        flow, checks = operation_checks()
        allowed = self.allowed(flow)
        for ms in (65535, 65535, 65535, 65535, 37860):
            flow._validate_operation(operation(0, 'LdCtrlDelay', {'MilliSeconds': ms}), allowed, checks)

        assert checks.delay_total == 300000
        with pytest.raises(SimulationError):
            flow._validate_operation(operation(0, 'LdCtrlDelay', {'MilliSeconds': 1}), allowed, checks)

    def test_an_invalid_delay_is_refused_with_a_translated_text(self):
        with refused(ValueError):
            self.validate(operation(0, 'LdCtrlDelay', {'MilliSeconds': 'x'}))

    def test_another_operation_adds_no_delay(self):
        _, checks = self.validate(operation(0, 'LdCtrlRestart'))

        assert checks.delay_total == 0

    def test_a_progress_text_is_checked(self):
        self.validate(operation(0, 'LdCtrlProgressText', {'TextId': 4}))
        with refused(ValueError):
            self.validate(operation(0, 'LdCtrlProgressText', {'Unknown': 4}))

    def test_an_error_mapping_is_checked(self):
        self.validate(operation(0, 'LdCtrlMapError', {'LdCtrlFilter': 0, 'OriginalError': 1, 'MappedError': 2}))
        with pytest.raises(APDUError):
            self.validate(operation(0, 'LdCtrlMapError', {'Unknown': 1}))

    def test_a_declaration_is_kept_for_the_checks_of_the_session(self):
        _, checks = self.validate(declare())

        desc = checks.declarations[TABLE, 9]
        assert (desc.object_index, desc.property_id, desc.pdt, desc.writable) == (TABLE, 9, 2, False)

    def test_an_invalid_declaration_is_refused(self):
        with pytest.raises(ValueError):
            self.validate(declare(PropType='PDT_UNKNOWN'))

    def test_a_connect_forgets_the_declarations(self):
        flow, checks = self.validate(declare())

        flow._validate_operation(operation(0, 'LdCtrlConnect'), self.allowed(flow), checks)

        assert checks.declarations == {}

    def test_another_operation_keeps_the_declarations(self):
        flow, checks = self.validate(declare())

        flow._validate_operation(operation(0, 'LdCtrlRestart'), self.allowed(flow), checks)

        assert (TABLE, 9) in checks.declarations

    def test_a_write_to_a_declared_read_only_property_is_refused(self):
        flow, checks = self.validate(declare())
        flow.contract['properties'][TABLE, 9] = {'pdt': 2, 'width': 1}
        op = operation(0, 'LdCtrlWriteProp', property_request=request_of(TABLE, 9), inline_data_hex='01')

        with pytest.raises(APDUError):
            flow._validate_operation(op, self.allowed(flow), checks)

    def test_a_write_to_a_declared_writable_property_is_accepted(self):
        flow, checks = self.validate(declare(Writable='true'))
        flow.contract['properties'][TABLE, 9] = {'pdt': 2, 'width': 1}
        op = operation(0, 'LdCtrlWriteProp', property_request=request_of(TABLE, 9), inline_data_hex='01')

        flow._validate_operation(op, self.allowed(flow), checks)

    def test_a_read_of_a_declared_property_above_the_read_level_is_refused(self):
        flow, checks = self.validate(declare(ReadAccess=1))
        flow.contract['properties'][TABLE, 9] = {'pdt': 2, 'width': 1}
        op = operation(0, 'LdCtrlLoadImageProp', property_request=request_of(TABLE, 9))

        with pytest.raises(PropertyAccessError):
            flow._validate_operation(op, self.allowed(flow), checks)

    def test_a_property_without_declaration_is_not_authorized_here(self):
        flow, checks = operation_checks()
        flow.contract['properties'][TABLE, 9] = {'pdt': 2, 'width': 1}
        op = operation(0, 'LdCtrlWriteProp', property_request=request_of(TABLE, 9), inline_data_hex='01')

        flow._validate_operation(op, self.allowed(flow), checks)

    def test_a_declaration_of_another_property_does_not_apply(self):
        flow, checks = self.validate(declare(PropId=8))
        flow.contract['properties'][TABLE, 9] = {'pdt': 2, 'width': 1}
        op = operation(0, 'LdCtrlWriteProp', property_request=request_of(TABLE, 9), inline_data_hex='01')

        flow._validate_operation(op, self.allowed(flow), checks)

    def test_a_declaration_of_another_object_does_not_apply(self):
        flow, checks = self.validate(declare(ObjIdx=3))
        flow.contract['properties'][TABLE, 9] = {'pdt': 2, 'width': 1}
        op = operation(0, 'LdCtrlWriteProp', property_request=request_of(TABLE, 9), inline_data_hex='01')

        flow._validate_operation(op, self.allowed(flow), checks)

    def test_the_prepared_attributes_replace_the_attributes(self):
        op = operation(0, 'LdCtrlDelay', {'MilliSeconds': 1}, prepared_attributes={'MilliSeconds': '7'})

        _, checks = self.validate(op)

        assert checks.delay_total == 7


class TestRuntimeImageOperations:
    @staticmethod
    def load_then(op):
        return [operation(0, 'LdCtrlLoadImageProp', property_request=request_of(TABLE, 1)), op]

    def validate(self, operations, contract_value=None):
        flow, checks = operation_checks(ready(contract_value=contract_value))
        allowed = flow._allowed_operations(flow.image['bound_load_plan'], False)
        for op in operations:
            flow._validate_operation(op, allowed, checks)
        return flow, checks

    def test_a_property_write_takes_its_bytes_from_the_earlier_read(self):
        write = operation(1, 'LdCtrlWriteProp', property_request=request_of(TABLE, 1))
        write['runtime_image_source'] = [0]

        self.validate(self.load_then(write))

    def test_the_element_width_of_the_property_sizes_the_read_image(self):
        read = operation(0, 'LdCtrlLoadImageProp', property_request=request_of(TABLE, 1))
        _, checks = self.validate([read])

        assert checks.image.size == 2

    def test_a_read_image_of_a_memory_range_counts_one_byte_per_element(self):
        read = operation(0, 'LdCtrlLoadImageMem', {'Address': 100, 'Size': 5})

        _, checks = self.validate([read])

        assert checks.image.size == 5

    def test_a_memory_write_takes_its_bytes_from_the_earlier_read(self):
        read = operation(0, 'LdCtrlLoadImageMem', {'Address': 100, 'Size': 5})
        write = operation(1, 'LdCtrlWriteMem', {'Address': 100, 'Size': 5})
        write['runtime_image_source'] = [0]

        self.validate([read, write])

    def test_a_write_without_the_earlier_read_is_refused(self):
        write = operation(1, 'LdCtrlWriteMem', {'Address': 100, 'Size': 5})
        write['runtime_image_source'] = [0]

        with pytest.raises(APDUError):
            self.validate([write])

    def test_a_read_image_of_a_property_without_contract_entry_is_refused(self):
        read = operation(0, 'LdCtrlLoadImageProp', property_request=request_of(9, 9))

        with pytest.raises(KeyError):
            self.validate([read])

    def test_the_image_read_of_a_memory_range_is_checked_against_the_capacity(self):
        read = operation(0, 'LdCtrlLoadImageMem', {'Address': 65535, 'Size': 2})

        with pytest.raises(ValueError):
            self.validate([read])

    def test_an_image_read_of_size_zero_is_refused(self):
        read = operation(0, 'LdCtrlLoadImageMem', {'Address': 100, 'Size': 0})

        with pytest.raises(APDUError):
            self.validate([read])

    def test_a_relative_image_read_needs_an_extent_in_the_image(self):
        read = operation(0, 'LdCtrlLoadImageRelMem', {'ObjIdx': APP_REF, 'Offset': 0, 'Size': 4})

        with pytest.raises(SimulationError):
            self.validate([read])

    def test_a_relative_image_read_inside_the_extent_is_accepted(self):
        flow, checks = operation_checks()
        flow.image['segments'] = [{'kind': 'relative', 'object_index': APP_REF, 'size': 8}]
        read = operation(0, 'LdCtrlLoadImageRelMem', {'ObjIdx': APP_REF, 'Offset': 0, 'Size': 4})

        flow._validate_operation(read, flow._allowed_operations(flow.image['bound_load_plan'], False), checks)

        assert checks.image.size == 4


class TestValidateLoadControl:
    @staticmethod
    def validate(op, sizes=None, **options):
        flow = ready(**options)
        sizes = {} if sizes is None else sizes
        flow._validate_load_control(op, op['operation'], op['attributes'], sizes)
        return sizes

    @pytest.mark.parametrize('name', ['LdCtrlUnload', 'LdCtrlLoad', 'LdCtrlLoadCompleted'])
    def test_a_load_event_for_a_known_object_is_accepted(self, name):
        self.validate(operation(0, name, {'LsmIdx': APP_REF}))

    @pytest.mark.parametrize('name', ['LdCtrlUnload', 'LdCtrlLoad', 'LdCtrlLoadCompleted', 'LdCtrlRelSegment'])
    def test_a_load_event_for_an_unknown_object_is_refused(self, name):
        op = operation(0, name, {'LsmIdx': 9, 'Size': 4, 'Mode': 0, 'Fill': 0})

        with pytest.raises(SimulationError):
            self.validate(op)

    def test_an_event_that_differs_from_the_planned_encoding_is_refused(self):
        op = operation(0, 'LdCtrlLoad', {'LsmIdx': APP_REF})
        op['load_event']['data_hex'] = '02' + '00' * 9

        with pytest.raises(SimulationError):
            self.validate(op)

    def test_an_absolute_segment_is_checked_against_its_event(self):
        attributes = {'LsmIdx': APP_REF, 'Address': 256, 'Size': 16, 'SegType': 0, 'Access': 0, 'MemType': 1,
                      'SegFlags': 0}

        self.validate(operation(0, 'LdCtrlAbsSegment', attributes))

    def test_an_unload_forgets_the_allocation_of_the_object(self):
        sizes = {APP_REF: 8, TABLE: 4}

        self.validate(operation(0, 'LdCtrlUnload', {'LsmIdx': APP_REF}), sizes)

        assert sizes == {TABLE: 4}

    def test_an_unload_of_an_object_without_allocation_is_accepted(self):
        assert self.validate(operation(0, 'LdCtrlUnload', {'LsmIdx': APP_REF})) == {}

    def test_a_relative_segment_records_its_size(self):
        sizes = self.validate(operation(0, 'LdCtrlRelSegment', {'LsmIdx': APP_REF, 'Size': 8, 'Mode': 0, 'Fill': 0}))

        assert sizes == {APP_REF: 8}

    @pytest.mark.parametrize('name', ['LdCtrlLoad', 'LdCtrlLoadCompleted'])
    def test_another_load_event_leaves_the_allocations(self, name):
        sizes = self.validate(operation(0, name, {'LsmIdx': APP_REF}), {APP_REF: 8})

        assert sizes == {APP_REF: 8}

    @staticmethod
    def write_rel(size=4, offset=0, data='01020304'):
        return operation(0, 'LdCtrlWriteRelMem', {'ObjIdx': APP_REF, 'Offset': offset, 'Size': size},
                         image_bindings=[{'offset': offset, 'size': size, 'data_hex': data}],
                         target={'kind': 'runtime_table_reference'})

    def test_a_relative_transfer_inside_the_allocation_is_accepted(self):
        self.validate(self.write_rel(), {APP_REF: 4})

    def test_a_relative_transfer_without_allocation_is_refused(self):
        with pytest.raises(SimulationError):
            self.validate(self.write_rel(), {TABLE: 4})

    def test_a_relative_transfer_beyond_the_allocation_is_refused_with_a_translated_text(self):
        with refused(ValueError) as caught:
            self.validate(self.write_rel(), {APP_REF: 3})

        assert caught.value.args[0].source == 'The transfer is outside the new allocation.'

    def test_the_transfer_is_planned_with_the_capacity_of_the_workflow(self):
        with pytest.raises(APDUError):
            self.validate(self.write_rel(), {APP_REF: 4}, capacity=APDUCapacity(4, 16))

    @pytest.mark.parametrize('name', ['LdCtrlWriteMem', 'LdCtrlCompareMem'])
    def test_an_absolute_memory_control_needs_no_allocation(self, name):
        self.validate(operation(0, name, {'Address': 100, 'Size': 2}, inline_data_hex='0102'))

    def test_an_absolute_memory_control_is_checked(self):
        with pytest.raises(ValueError):
            self.validate(operation(0, 'LdCtrlWriteMem', {'Address': 100, 'Size': 3}, inline_data_hex='0102'))

    def test_the_memory_control_is_planned_with_the_capacity_of_the_workflow(self):
        with pytest.raises(APDUError):
            self.validate(operation(0, 'LdCtrlWriteMem', {'Address': 100, 'Size': 2}, inline_data_hex='0102'),
                          capacity=APDUCapacity(4, 16))

    def test_a_relative_comparison_inside_the_allocation_is_accepted(self):
        op = operation(0, 'LdCtrlCompareRelMem', {'ObjIdx': APP_REF, 'Offset': 2, 'Size': 2}, inline_data_hex='0102')

        self.validate(op, {APP_REF: 4})

    def test_a_relative_comparison_without_allocation_is_refused(self):
        op = operation(0, 'LdCtrlCompareRelMem', {'ObjIdx': APP_REF, 'Offset': 0, 'Size': 2}, inline_data_hex='0102')

        with pytest.raises(SimulationError):
            self.validate(op, {TABLE: 4})

    def test_a_relative_comparison_beyond_the_allocation_is_refused(self):
        op = operation(0, 'LdCtrlCompareRelMem', {'ObjIdx': APP_REF, 'Offset': 3, 'Size': 2}, inline_data_hex='0102')

        with refused(ValueError) as caught:
            self.validate(op, {APP_REF: 4})

        assert caught.value.args[0].source == 'Relative comparison outside the allocation.'

    def test_a_relative_comparison_of_the_whole_allocation_is_accepted(self):
        op = operation(0, 'LdCtrlCompareRelMem', {'ObjIdx': APP_REF, 'Offset': 2, 'Size': 2}, inline_data_hex='0102')

        self.validate(op, {APP_REF: 4})

    def test_other_operations_are_not_checked(self):
        assert self.validate(operation(0, 'LdCtrlRestart'), {APP_REF: 4}) == {APP_REF: 4}


class TestValidateEventWire:
    @staticmethod
    def load(ref=APP_REF):
        return operation(0, 'LdCtrlLoad', {'LsmIdx': ref})

    @pytest.mark.parametrize('request_limit, accepted', [(15, False), (16, True)])
    def test_the_event_must_fit_the_request_limit(self, request_limit, accepted):
        flow = ready(capacity=APDUCapacity(request_limit, 16))

        if accepted:
            flow._validate_event_wire(self.load())
        else:
            with pytest.raises(APDUError):
                flow._validate_event_wire(self.load())

    @pytest.mark.parametrize('response_limit, accepted', [(6, False), (7, True)])
    def test_the_response_must_fit_the_response_limit(self, response_limit, accepted):
        flow = ready(capacity=APDUCapacity(16, response_limit))

        if accepted:
            flow._validate_event_wire(self.load())
        else:
            with pytest.raises(APDUError):
                flow._validate_event_wire(self.load())

    def test_the_event_of_a_planned_operation_is_checked_by_the_preflight(self):
        plan = around(self.load())

        with pytest.raises(APDUError):
            ready(plan, capacity=APDUCapacity(15, 16)).preflight()

    def test_the_object_index_of_the_event_must_fit_a_byte(self):
        op = self.load()
        op['attributes']['LsmIdx'] = '256'

        with pytest.raises(APDUError):
            ready()._validate_event_wire(op)

    @pytest.mark.parametrize('request_limit, accepted', [(14, False), (15, True)])
    def test_a_memory_mapped_event_is_a_memory_write_of_eleven_bytes(self, request_limit, accepted):
        flow = ready(archive_context=FakeContext(memory_mapped=True), capacity=APDUCapacity(request_limit, 16))

        if accepted:
            flow._validate_event_wire(self.load())
        else:
            with pytest.raises(APDUError):
                flow._validate_event_wire(self.load())

    def test_a_memory_mapped_event_depends_on_the_object_type_of_the_state_machine(self):
        flow = ready(archive_context=FakeContext(memory_mapped=True))
        flow.contract['types'][APP_REF] = 7

        with pytest.raises(ValueError):
            flow._validate_event_wire(self.load())

    def test_a_context_that_is_not_memory_mapped_sends_a_load_event(self):
        ready(archive_context=FakeContext(memory_mapped=False))._validate_event_wire(self.load())

    def test_a_memory_mapped_response_must_fit_the_response_limit(self):
        flow = ready(archive_context=FakeContext(memory_mapped=True), capacity=APDUCapacity(16, 6))

        with pytest.raises(APDUError):
            flow._validate_event_wire(self.load())


class TestValidatePropertyRequest:
    @staticmethod
    def flow_for(**properties):
        flow = ready()
        flow.contract['properties'].update({(TABLE, 9): {'pdt': 2, 'width': 1}} | properties)
        return flow

    @staticmethod
    def op(name, request=None, data='01', **fields):
        fields = {'inline_data_hex': data, **fields} if data is not None else fields
        return operation(0, name, property_request=request or request_of(TABLE, 9), **fields)

    def test_a_read_that_fits_the_capacity_is_accepted(self):
        self.flow_for()._validate_property_request(self.op('LdCtrlLoadImageProp', data=None), {})

    def test_a_read_whose_element_does_not_fit_a_response_is_refused(self):
        flow = self.flow_for(**{}) if False else ready()
        flow.contract['properties'][TABLE, 9] = {'pdt': 24, 'width': 11}

        with pytest.raises(APDUError):
            flow._validate_property_request(self.op('LdCtrlLoadImageProp', data=None), {})

    def test_the_element_width_of_the_contract_sizes_the_read(self):
        flow = ready()
        flow.contract['properties'][TABLE, 9] = {'pdt': 24, 'width': 8}

        flow._validate_property_request(self.op('LdCtrlLoadImageProp', data=None), {})

    def test_a_property_without_contract_entry_is_unknown(self):
        flow = ready()

        with pytest.raises(KeyError):
            flow._validate_property_request(self.op('LdCtrlLoadImageProp', request_of(TABLE, 99), data=None), {})

    def test_a_write_is_planned_with_its_data(self):
        self.flow_for()._validate_property_request(self.op('LdCtrlWriteProp'), {})

    def test_a_write_without_data_is_refused(self):
        with pytest.raises(APDUError):
            self.flow_for()._validate_property_request(self.op('LdCtrlWriteProp', data=None), {})

    def test_a_write_of_a_control_property_is_refused(self):
        flow = self.flow_for(**{})
        flow.contract['properties'][TABLE, 9] = {'pdt': 0, 'width': 1}

        with pytest.raises(APDUError):
            flow._validate_property_request(self.op('LdCtrlWriteProp'), {})

    def test_a_write_with_a_mask_on_the_load_control_is_refused(self):
        flow = self.flow_for()
        flow.contract['properties'][TABLE, 5] = {'pdt': 17, 'width': 1}
        op = self.op('LdCtrlWriteProp', request_of(TABLE, 5), write_mask_hex='ff')

        with pytest.raises(APDUError):
            flow._validate_property_request(op, {})

    def test_a_read_is_not_planned_as_a_write(self):
        flow = self.flow_for()
        flow.contract['properties'][TABLE, 9] = {'pdt': 0, 'width': 1}

        flow._validate_property_request(self.op('LdCtrlLoadImageProp', data=None), {})

    def test_a_comparison_needs_data_of_the_size_of_the_range(self):
        self.flow_for()._validate_property_request(self.op('LdCtrlCompareProp'), {})

    @pytest.mark.parametrize('data', ['', '0102'])
    def test_a_comparison_with_data_of_another_size_is_refused(self, data):
        with pytest.raises(SimulationError):
            self.flow_for()._validate_property_request(self.op('LdCtrlCompareProp', data=data), {})

    def test_a_comparison_over_several_elements_counts_the_width(self):
        flow = self.flow_for(**{})
        flow.contract['properties'][TABLE, 9] = {'pdt': 4, 'width': 2}
        op = self.op('LdCtrlCompareProp', request_of(TABLE, 9, 1, 2), data='01020304')

        flow._validate_property_request(op, {})

    def test_a_comparison_mask_of_another_size_is_refused(self):
        op = self.op('LdCtrlCompareProp', prepared_mask_hex='ffff')

        with pytest.raises(APDUError):
            self.flow_for()._validate_property_request(op, {})

    def test_a_declared_read_only_property_cannot_be_written(self):
        flow = self.flow_for()
        declared = {(TABLE, 9): PropertyDescriptionOf(obj=TABLE, pid=9, pdt=2, writable=False)}

        with pytest.raises(APDUError):
            flow._validate_property_request(self.op('LdCtrlWriteProp'), declared)

    def test_a_declared_read_only_property_can_be_compared(self):
        flow = self.flow_for()
        declared = {(TABLE, 9): PropertyDescriptionOf(obj=TABLE, pid=9, pdt=2, writable=False)}

        flow._validate_property_request(self.op('LdCtrlCompareProp'), declared)

    def test_a_range_outside_the_declared_capacity_is_refused(self):
        flow = self.flow_for()
        declared = {(TABLE, 9): PropertyDescriptionOf(obj=TABLE, pid=9, pdt=2, max_count=1)}

        with pytest.raises(APDUError):
            flow._validate_property_request(self.op('LdCtrlCompareProp', request_of(TABLE, 9, 1, 2),
                                                    data='0102'), declared)


class TestImageReadRequests:
    @staticmethod
    def mem(size, address=100, **fields):
        return operation(0, 'LdCtrlLoadImageMem', {'Address': address, 'Size': size}, **fields)

    @staticmethod
    def rel(size, offset=0, ref=APP_REF):
        return operation(0, 'LdCtrlLoadImageRelMem', {'ObjIdx': ref, 'Offset': offset, 'Size': size})

    def test_a_memory_range_is_read_in_chunks_of_the_capacity(self):
        flow = ready()

        requests = flow.image_read_requests(self.mem(30))

        assert [(r['service'], r['address'], r['count']) for r in requests] == [
            ('MemoryRead', 100, 12), ('MemoryRead', 112, 12), ('MemoryRead', 124, 6)]

    def test_the_chunks_follow_the_capacity_of_the_workflow(self):
        flow = ready(capacity=APDUCapacity(10, 10))

        assert [r['count'] for r in flow.image_read_requests(self.mem(14))] == [6, 6, 2]

    def test_the_prepared_attributes_win_over_the_attributes(self):
        op = self.mem(30, prepared_attributes={'Address': '200', 'Size': '4'})

        assert [(r['address'], r['count']) for r in ready().image_read_requests(op)] == [(200, 4)]

    @pytest.mark.parametrize('size', [0, 65537])
    def test_a_size_outside_the_range_is_refused(self, size):
        with pytest.raises(SimulationError):
            ready().image_read_requests(self.mem(size, address=0))

    @pytest.mark.parametrize('size', [1, 65536])
    def test_the_bounds_of_the_size_are_accepted(self, size):
        assert ready().image_read_requests(self.mem(size, address=0, prepared_attributes={'Address': 0,
                                                                                         'Size': size}))

    def test_a_user_memory_range_is_read_with_user_memory_services(self):
        op = operation(0, 'LdCtrlLoadImageMem', {'Address': 70000, 'Size': 4, 'AddressSpace': 'User'})

        requests = ready().image_read_requests(op)

        assert requests[0]['service'] == 'UserMemoryRead' and requests[0]['address'] == 70000

    def test_a_relative_range_needs_a_known_reference(self):
        flow = ready()
        flow.image['segments'] = [{'kind': 'relative', 'object_index': 9, 'size': 8}]

        with pytest.raises(SimulationError):
            flow.image_read_requests(self.rel(4, ref=9))

    def test_a_relative_range_needs_an_extent(self):
        with pytest.raises(SimulationError):
            ready().image_read_requests(self.rel(4))

    def test_an_extent_of_one_byte_is_enough_for_a_range_of_one_byte(self):
        flow = ready()
        flow.image['segments'] = [{'kind': 'relative', 'object_index': APP_REF, 'size': 1}]

        requests = flow.image_read_requests(self.rel(1), reference=bytes.fromhex('00002000'))

        assert [(r['address'], r['count']) for r in requests] == [(0x2000, 1)]

    def test_a_relative_range_is_read_from_the_given_reference(self):
        flow = ready()
        flow.image['segments'] = [{'kind': 'relative', 'object_index': APP_REF, 'size': 8}]

        requests = flow.image_read_requests(self.rel(4, offset=2), reference=bytes.fromhex('00002000'))

        assert [(r['address'], r['count']) for r in requests] == [(0x2002, 4)]

    def test_the_extent_is_the_largest_end_of_the_segments_of_the_object(self):
        flow = ready()
        flow.image['download_resources'] = {'relative_segments': [
            {'kind': 'relative', 'object_index': APP_REF, 'size': 4, 'offset': 6},
            {'kind': 'relative', 'object_index': TABLE, 'size': 100}]}
        flow.image['segments'] = [{'kind': 'relative', 'object_index': APP_REF, 'size': 3}]

        flow.image_read_requests(self.rel(10), reference=bytes.fromhex('00002000'))
        with pytest.raises(ValueError):
            flow.image_read_requests(self.rel(11), reference=bytes.fromhex('00002000'))

    def test_a_segment_of_another_kind_gives_no_extent(self):
        flow = ready()
        flow.image['segments'] = [{'kind': 'absolute', 'object_index': APP_REF, 'size': 8}]

        with pytest.raises(SimulationError):
            flow.image_read_requests(self.rel(4))

    def test_a_segment_without_kind_gives_no_extent(self):
        flow = ready()
        flow.image['segments'] = [{'object_index': APP_REF, 'size': 8}]

        with pytest.raises(SimulationError):
            flow.image_read_requests(self.rel(4))

    def test_a_range_beyond_the_extent_is_refused_with_a_translated_text(self):
        flow = ready()
        flow.image['segments'] = [{'kind': 'relative', 'object_index': APP_REF, 'size': 8}]

        with refused(ValueError):
            flow.image_read_requests(self.rel(4, offset=5), reference=bytes.fromhex('00002000'))


def memory_flow(memory=None, verify=False, **options):
    """A connected workflow over a device whose memory holds the given bytes."""
    adapter = standard_device(memory_verify_mode=verify)
    adapter.memory = dict(memory or {})
    flow = connected(adapter, memory_verify_mode=verify, **options)
    flow.adapter.requests.clear()
    return flow


def bytes_at(address, data):
    return {address + i: b for i, b in enumerate(bytes.fromhex(data))}


class TestVerifyMemory:
    def test_every_request_is_read_back_and_compared(self):
        flow = memory_flow(bytes_at(100, 'aabbcc') | bytes_at(300, 'dd'))

        run(flow.verify_memory([write_request(100, 'aabbcc'), write_request(300, 'dd')]))

        assert [(r['service'], r['address'], r['count']) for r in flow.adapter.requests] == [
            ('MemoryRead', 100, 3), ('MemoryRead', 300, 1)]

    def test_a_user_memory_write_is_read_with_the_user_memory_service(self):
        flow = memory_flow(bytes_at(70000, 'aa'))

        run(flow.verify_memory([write_request(70000, 'aa', service='UserMemoryWrite')]))

        assert flow.adapter.services() == ['UserMemoryRead']

    def test_a_byte_that_differs_is_refused(self):
        flow = memory_flow(bytes_at(100, 'aabbcd'))

        with pytest.raises(SimulationError):
            run(flow.verify_memory([write_request(100, 'aabbcc')]))

    def test_the_first_difference_stops_the_verification(self):
        flow = memory_flow(bytes_at(100, 'ff'))

        with pytest.raises(SimulationError):
            run(flow.verify_memory([write_request(100, 'aa'), write_request(300, 'dd')]))

        assert len(flow.adapter.requests) == 1

    def test_no_request_sends_nothing(self):
        flow = memory_flow()

        run(flow.verify_memory([]))

        assert flow.adapter.requests == []


class TestVerifyMemoryAfterRestart:
    MARKER = 'M-0008_A-20CD-11-777D-O000A'

    @staticmethod
    def with_marker(readback='0001', application=MARKER):
        flow = memory_flow(bytes_at(0x4BAD, readback))
        flow.image['application'] = application
        return flow

    def test_an_ordinary_write_is_verified_like_before_the_restart(self):
        flow = memory_flow(bytes_at(100, 'aabb'))

        run(flow.verify_memory_after_restart([write_request(100, 'aabb')]))

        assert flow.adapter.services() == ['MemoryRead']

    def test_an_ordinary_write_with_another_value_is_refused(self):
        flow = memory_flow(bytes_at(100, 'aabc'))

        with pytest.raises(SimulationError):
            run(flow.verify_memory_after_restart([write_request(100, 'aabb')]))

    @pytest.mark.parametrize('readback', ['0101', '0001'])
    def test_a_proven_download_marker_accepts_the_written_or_the_reset_value(self, readback):
        flow = self.with_marker(readback)

        run(flow.verify_memory_after_restart([write_request(0x4BAD, '0101')]))

    def test_a_proven_download_marker_still_refuses_another_value(self):
        flow = self.with_marker('0002')

        with pytest.raises(SimulationError):
            run(flow.verify_memory_after_restart([write_request(0x4BAD, '0101')]))

    def test_another_application_has_no_marker(self):
        flow = self.with_marker('0001', application='other')

        with pytest.raises(SimulationError):
            run(flow.verify_memory_after_restart([write_request(0x4BAD, '0101')]))

    def test_an_image_without_application_has_no_marker(self):
        flow = self.with_marker('0001')
        del flow.image['application']

        with pytest.raises(SimulationError):
            run(flow.verify_memory_after_restart([write_request(0x4BAD, '0101')]))

    def test_a_user_memory_write_is_always_verified_exactly(self):
        flow = self.with_marker('0001')
        request = write_request(0x4BAD, '0101', service='UserMemoryWrite')

        with pytest.raises(SimulationError):
            run(flow.verify_memory_after_restart([request]))

    def test_a_marker_read_is_a_single_memory_read(self):
        flow = self.with_marker('0001')

        run(flow.verify_memory_after_restart([write_request(0x4BAD, '0101')]))

        assert [(r['service'], r['address'], r['count']) for r in flow.adapter.requests] == [
            ('MemoryRead', 0x4BAD, 2)]

    def test_every_request_of_the_list_is_checked(self):
        flow = self.with_marker('0001')
        flow.adapter.memory.update(bytes_at(100, 'aa'))

        run(flow.verify_memory_after_restart([write_request(100, 'aa'), write_request(0x4BAD, '0101')]))

        assert len(flow.adapter.requests) == 2


class TestMemoryWritePolicy:
    @staticmethod
    def op(verify='true', controls=None, **fields):
        controls = {'EnableMemoryAutoVerify': False, 'EnableOptimisticWrite': False} | (controls or {})
        return operation(0, 'LdCtrlWriteMem', {'Verify': verify}, control_state=controls, **fields)

    def test_an_operation_without_control_state_uses_the_plain_option(self):
        flow = memory_flow()

        assert run(flow.memory_write_policy(operation(0, 'LdCtrlWriteMem'))) == 1
        assert flow.adapter.requests == []

    def test_an_operation_without_verify_attribute_has_option_zero(self):
        flow = memory_flow()
        op = operation(0, 'LdCtrlWriteMem', control_state={'EnableMemoryAutoVerify': True,
                                                           'EnableOptimisticWrite': True})

        assert run(flow.memory_write_policy(op)) == 0

    def test_a_write_without_verify_has_option_zero_and_changes_nothing(self):
        flow = memory_flow()

        assert run(flow.memory_write_policy(self.op(verify='false', controls={'EnableMemoryAutoVerify': True}))) == 0
        assert flow.adapter.requests == [] and flow.memory_verify_mode is False

    def test_an_optimistic_write_gets_option_two(self):
        flow = memory_flow()

        assert run(flow.memory_write_policy(self.op(controls={'EnableOptimisticWrite': True}))) == 2

    def test_a_relative_write_is_never_optimistic(self):
        flow = memory_flow()

        assert run(flow.memory_write_policy(self.op(controls={'EnableOptimisticWrite': True}), relative=True)) == 1

    def test_a_plain_verified_write_gets_option_one(self):
        assert run(memory_flow().memory_write_policy(self.op())) == 1

    def test_the_auto_verify_option_switches_the_memory_verify_mode_on(self):
        flow = memory_flow()
        flow.adapter.props[0, 14] = b'\x02'

        option = run(flow.memory_write_policy(self.op(controls={'EnableMemoryAutoVerify': True})))

        assert option == 3 and flow.memory_verify_mode is True and flow.adapter.memory_verify_mode is True
        assert flow.adapter.props[0, 14] == b'\x06'
        assert flow.adapter.of('WriteProperty')[0]['data'] == b'\x06'

    def test_the_switch_is_refused_when_the_device_answers_the_write_with_other_data(self):
        flow = memory_flow()

        def other_data(request):
            if request['service'] == 'WriteProperty':
                flow.adapter.answer(request)
                return b'\x00'
        flow.adapter.hook = other_data

        with pytest.raises(SimulationError):
            run(flow.memory_write_policy(self.op(controls={'EnableMemoryAutoVerify': True})))

    def test_the_switch_is_refused_when_the_readback_differs_in_another_bit(self):
        flow = memory_flow()
        flow.adapter.hook = lambda r: (
            b'\x0c' if r['service'] == 'ReadProperty' and flow.adapter.of('WriteProperty') else None)

        with pytest.raises(SimulationError):
            run(flow.memory_write_policy(self.op(controls={'EnableMemoryAutoVerify': True})))

    def test_the_mode_is_checked_before_and_after_the_switch(self):
        flow = memory_flow()

        run(flow.memory_write_policy(self.op(controls={'EnableMemoryAutoVerify': True})))

        reads = [(r['object_index'], r['property_id']) for r in flow.adapter.of('ReadProperty')]
        assert reads == [(0, 14)] * 4
        assert [c['enabled'] for c in flow.report['verify_mode_checks'][-2:]] == [False, True]

    def test_a_write_that_needs_no_auto_verify_switches_the_mode_off_keeping_the_other_bits(self):
        flow = memory_flow(verify=True)
        flow.adapter.props[0, 14] = b'\x07'

        option = run(flow.memory_write_policy(self.op()))

        assert option == 1 and flow.memory_verify_mode is False and flow.adapter.memory_verify_mode is False
        assert flow.adapter.props[0, 14] == b'\x03'

    def test_the_mode_in_force_changes_nothing_when_it_is_the_wanted_one(self):
        flow = memory_flow(verify=True)
        flow.adapter.props[0, 14] = b'\x04'

        assert run(flow.memory_write_policy(self.op(controls={'EnableMemoryAutoVerify': True}))) == 3
        assert not flow.adapter.of('WriteProperty')

    def test_an_unset_auto_verify_follows_the_contract(self):
        flow = memory_flow()
        flow.contract['supports_memory_verify_mode'] = True

        assert run(flow.memory_write_policy(self.op(controls={'EnableMemoryAutoVerify': None}))) == 3
        assert flow.memory_verify_mode is True

    def test_an_unset_auto_verify_without_contract_entry_follows_the_selected_mode(self):
        flow = memory_flow(verify=True)
        flow.adapter.props[0, 14] = b'\x04'

        assert run(flow.memory_write_policy(self.op(controls={'EnableMemoryAutoVerify': None}))) == 3

    def test_an_unset_auto_verify_without_support_gives_a_plain_option(self):
        flow = memory_flow()
        flow.contract['supports_memory_verify_mode'] = False

        assert run(flow.memory_write_policy(self.op(controls={'EnableMemoryAutoVerify': None}))) == 1

    def test_a_memory_mapped_execution_cannot_switch_the_mode(self):
        flow = memory_flow(archive_context=FakeContext(memory_mapped=True))

        with pytest.raises(SimulationError):
            run(flow.memory_write_policy(self.op(controls={'EnableMemoryAutoVerify': True})))

        assert flow.adapter.requests == []

    def test_a_memory_mapped_execution_may_keep_the_mode(self):
        flow = memory_flow(archive_context=FakeContext(memory_mapped=True))

        assert run(flow.memory_write_policy(self.op())) == 1

    def test_the_switch_needs_a_write_right_on_the_device_control(self):
        flow = memory_flow()
        flow.descriptions[0, 14] = PropertyDescriptionOf(obj=0, pid=14, pdt=51, writable=False)

        with pytest.raises(APDUError):
            run(flow.memory_write_policy(self.op(controls={'EnableMemoryAutoVerify': True})))

    def test_a_mode_that_the_device_does_not_show_stops_the_switch(self):
        flow = memory_flow()
        flow.adapter.props[0, 14] = b'\x04'

        with pytest.raises(SimulationError):
            run(flow.memory_write_policy(self.op(controls={'EnableMemoryAutoVerify': True})))

        assert not flow.adapter.of('WriteProperty')


class TestWriteMemory:
    def test_a_write_is_sent_and_read_back(self):
        flow = memory_flow()

        run(flow.write_memory(write_request(100, 'aabb')))

        assert flow.adapter.memory == bytes_at(100, 'aabb')
        assert flow.adapter.services() == ['ReadProperty', 'MemoryWrite', 'MemoryRead']
        assert flow.report['memory_write_options'] == [{'address': 100, 'option': 1, 'write_skipped': False}]

    def test_the_verify_mode_is_checked_before_every_write(self):
        flow = memory_flow()
        flow.adapter.props[0, 14] = b'\x04'

        with pytest.raises(SimulationError):
            run(flow.write_memory(write_request(100, 'aa')))

        assert not flow.adapter.of('MemoryWrite')

    def test_in_verify_mode_the_write_is_confirmed_by_the_device(self):
        flow = memory_flow(verify=True)
        flow.adapter.props[0, 14] = b'\x04'

        run(flow.write_memory(write_request(100, 'aabb')))

        assert flow.adapter.of('MemoryWrite')[0]['data'] == b'\xaa\xbb'
        assert flow.report['trace'][-2]['response_hex'] == 'aabb'

    def test_a_user_memory_write_uses_the_user_memory_service(self):
        flow = memory_flow()

        run(flow.write_memory(write_request(70000, 'aa', service='UserMemoryWrite')))

        assert flow.adapter.services()[1:] == ['UserMemoryWrite', 'UserMemoryRead']

    def test_an_optimistic_write_skips_a_value_that_is_already_there(self):
        flow = memory_flow(bytes_at(100, 'aabb'))

        run(flow.write_memory(write_request(100, 'aabb'), option=2))

        assert 'MemoryWrite' not in flow.adapter.services()
        assert flow.report['memory_write_options'] == [{'address': 100, 'option': 2, 'write_skipped': True}]

    def test_an_optimistic_write_writes_when_the_value_differs(self):
        flow = memory_flow(bytes_at(100, 'aabc'))

        run(flow.write_memory(write_request(100, 'aabb'), option=2))

        assert flow.adapter.memory == bytes_at(100, 'aabb')
        assert flow.report['memory_write_options'][0]['write_skipped'] is False

    def test_another_option_does_not_read_before_the_write(self):
        flow = memory_flow(bytes_at(100, 'aabb'))

        run(flow.write_memory(write_request(100, 'aabb'), option=0))

        assert flow.adapter.services() == ['ReadProperty', 'MemoryWrite', 'MemoryRead']

    def test_the_auto_verify_option_needs_the_confirmed_verify_mode(self):
        flow = memory_flow()

        with pytest.raises(SimulationError):
            run(flow.write_memory(write_request(100, 'aa'), option=3))

        assert not flow.adapter.of('MemoryWrite')

    def test_the_auto_verify_option_works_in_verify_mode(self):
        flow = memory_flow(verify=True)
        flow.adapter.props[0, 14] = b'\x04'

        run(flow.write_memory(write_request(100, 'aa'), option=3))

        assert flow.report['memory_write_options'][0]['option'] == 3

    def test_a_readback_that_differs_is_refused_after_the_write(self):
        flow = memory_flow()
        flow.adapter.hook = lambda r: b'\x00' if r['service'] == 'MemoryRead' else None

        with pytest.raises(SimulationError):
            run(flow.write_memory(write_request(100, 'aa')))

        assert 'memory_write_options' not in flow.report

    def test_a_write_that_the_device_does_not_confirm_in_verify_mode_is_refused(self):
        flow = memory_flow(verify=True)
        flow.adapter.props[0, 14] = b'\x04'

        def other_data(request):
            if request['service'] == 'MemoryWrite':
                flow.adapter.answer(request)
                return b'\x00'
        flow.adapter.hook = other_data

        with pytest.raises(SimulationError):
            run(flow.write_memory(write_request(100, 'aa')))


class TestWriteMaskedMemory:
    @staticmethod
    def masked(address, data, mask, **more):
        return write_request(address, data, write_mask_hex=mask, **more)

    def test_a_full_mask_writes_without_a_baseline_read(self):
        flow = memory_flow()

        done = run(flow.write_masked_memory(self.masked(100, 'aabb', 'ffff')))

        assert 'MemoryRead' == flow.adapter.services()[-1] and flow.adapter.services().count('MemoryRead') == 1
        assert [(r['address'], r['count'], r['data_hex'], r['expected_readback_hex']) for r in done] == [
            (100, 2, 'aabb', 'aabb')]
        assert flow.report['bytes_verified'] == 2

    def test_the_completed_requests_hold_no_mask(self):
        flow = memory_flow()

        done = run(flow.write_masked_memory(self.masked(100, 'aa', 'ff')))

        assert 'write_mask_hex' not in done[0]

    def test_a_partial_mask_keeps_the_foreign_bits_of_a_fresh_read(self):
        flow = memory_flow(bytes_at(100, '0f'))

        done = run(flow.write_masked_memory(self.masked(100, 'a5', 'f0')))

        assert done[0]['data_hex'] == 'af' and flow.adapter.memory[100] == 0xaf
        assert done[0]['expected_readback_hex'] == 'af'
        assert flow.adapter.services()[0:2] == ['MemoryRead', 'ReadProperty']

    def test_the_baseline_is_read_from_the_range_of_the_run(self):
        flow = memory_flow(bytes_at(100, '0f0f'))

        run(flow.write_masked_memory(self.masked(100, 'a5a5', 'ff0f')))

        assert (flow.adapter.requests[0]['address'], flow.adapter.requests[0]['count']) == (100, 2)

    def test_a_zero_mask_run_is_skipped_and_each_other_run_is_written_alone(self):
        flow = memory_flow()

        done = run(flow.write_masked_memory(self.masked(100, 'aabbccdd', 'ff00ffff')))

        assert [(r['address'], r['count'], r['data_hex']) for r in done] == [(100, 1, 'aa'), (102, 2, 'ccdd')]
        assert 101 not in flow.adapter.memory and flow.report['bytes_verified'] == 3

    def test_a_mask_of_zero_everywhere_writes_nothing(self):
        flow = memory_flow()

        assert run(flow.write_masked_memory(self.masked(100, 'aa', '00'))) == []
        assert flow.adapter.requests == []

    def test_the_option_is_passed_to_the_write(self):
        flow = memory_flow(bytes_at(100, 'aa'))

        run(flow.write_masked_memory(self.masked(100, 'aa', 'ff'), option=2))

        assert flow.report['memory_write_options'][0] == {'address': 100, 'option': 2, 'write_skipped': True}

    def test_the_baseline_read_failure_stops_before_the_write(self):
        flow = memory_flow()

        def lost(request):
            if request['service'] == 'MemoryRead':
                raise ConnectionError('lost')
        flow.adapter.hook = lost

        with pytest.raises(ConnectionError):
            run(flow.write_masked_memory(self.masked(100, 'a5', 'f0')))

        assert not flow.adapter.of('MemoryWrite')

    def test_the_original_request_is_not_changed(self):
        flow = memory_flow()
        request = self.masked(100, 'a5', 'ff')

        run(flow.write_masked_memory(request))

        assert request == self.masked(100, 'a5', 'ff')


def mcb_element(size=4, control=0, crc=0x1234, access=0xff):
    return size.to_bytes(4, 'big') + bytes([control, access]) + crc.to_bytes(2, 'big')


def mcb_flow(*elements, max_count=2, **options):
    """A connected workflow whose application object holds the memory control table and a 10-byte allocation."""
    raw = b''.join(elements or (mcb_element(),))
    adapter = standard_device()
    adapter.descriptions[APP, 27] = description(APP, 27, pdt=24, writable=True, max_count=max_count)
    adapter.props[APP, 27] = raw
    value = contract(**options.pop('contract_changes', {}))
    value['properties'][APP_REF, 27] = {'pdt': 24, 'width': 8}
    flow = connected(adapter, contract_value=value, **options)
    size = sum(int.from_bytes(raw[i:i + 4], 'big') for i in range(0, len(raw), 8))
    flow.allocations[APP] = (0x2000, size, bytes.fromhex('00002000'))
    flow.index = 7
    return flow


class TestLoadedMcb:
    def test_the_descriptors_of_a_loaded_object_are_captured_with_their_ranges(self):
        flow = mcb_flow()

        raw = run(flow.loaded_mcb(APP))

        assert raw == mcb_element()
        assert flow.mcb_stamps == {APP: {'count': 1, 'raw': mcb_element()}}
        assert flow.report['device_mcb_stamps'] == [{
            'operation_index': 7, 'object_index': APP, 'count': 1, 'data_hex': mcb_element().hex(),
            'ranges': [{'element': 1, 'offset': 0, 'address': 0x2000, 'size': 4, 'crc16_hex': '1234',
                        'mutable_after_load': False, 'usable_for_differential_stamp': True}],
            'source': 'device_after_loaded', 'independent_payload_crc_verified': False}]

    def test_the_ranges_of_several_elements_follow_each_other(self):
        flow = mcb_flow(mcb_element(4), mcb_element(6, control=1, crc=0xabcd))

        run(flow.loaded_mcb(APP))

        ranges = flow.report['device_mcb_stamps'][0]['ranges']
        assert [(r['element'], r['offset'], r['address'], r['size']) for r in ranges] == [
            (1, 0, 0x2000, 4), (2, 4, 0x2004, 6)]
        assert ranges[1]['mutable_after_load'] is True and ranges[1]['crc16_hex'] == 'abcd'

    def test_the_table_reference_is_read_again_and_must_equal_the_allocation(self):
        flow = mcb_flow()
        flow.allocations[APP] = (0x3000, 4, bytes.fromhex('00003000'))

        with pytest.raises(SimulationError):
            run(flow.loaded_mcb(APP))

    def test_the_ranges_start_at_the_base_that_was_read(self):
        flow = mcb_flow()
        flow.adapter.props[APP, 7] = bytes.fromhex('00004000')
        flow.allocations[APP] = (0x2000, 4, bytes.fromhex('00004000'))

        run(flow.loaded_mcb(APP))

        assert flow.report['device_mcb_stamps'][0]['ranges'][0]['address'] == 0x4000

    def test_an_allocation_that_the_segments_do_not_cover_is_refused(self):
        flow = mcb_flow()
        flow.allocations[APP] = (0x2000, 8, bytes.fromhex('00002000'))

        with pytest.raises(ValueError):
            run(flow.loaded_mcb(APP))

    def test_a_wire_type_other_than_generic_eight_is_refused(self):
        flow = mcb_flow()
        flow.descriptions[APP, 27] = PropertyDescriptionOf(pid=27, pdt=11, max_count=2)

        with pytest.raises(SimulationError):
            run(flow.loaded_mcb(APP))

    def test_an_empty_table_is_refused(self):
        flow = mcb_flow()
        flow.adapter.props[APP, 27] = b''

        with pytest.raises(SimulationError):
            run(flow.loaded_mcb(APP))

    @pytest.mark.parametrize('elements, accepted', [(2, True), (3, False)])
    def test_the_count_may_reach_the_described_capacity(self, elements, accepted):
        flow = mcb_flow(*[mcb_element(4)] * elements)

        if accepted:
            run(flow.loaded_mcb(APP))
        else:
            with pytest.raises(SimulationError):
                run(flow.loaded_mcb(APP))

    def test_the_intended_descriptors_must_match_the_device(self):
        flow = mcb_flow()
        flow.written_properties[APP, 27, 1] = mcb_element(4, crc=0)

        assert run(flow.loaded_mcb(APP)) == mcb_element()

    def test_other_descriptors_than_the_intended_ones_are_refused(self):
        flow = mcb_flow()
        flow.written_properties[APP, 27, 1] = mcb_element(5)

        with refused(ValueError):
            run(flow.loaded_mcb(APP))

    def test_the_intended_descriptors_must_cover_every_element(self):
        flow = mcb_flow(mcb_element(4), mcb_element(6))
        flow.written_properties[APP, 27, 1] = mcb_element(4)

        with pytest.raises(SimulationError):
            run(flow.loaded_mcb(APP))

    def test_the_intended_descriptors_may_come_element_by_element(self):
        flow = mcb_flow(mcb_element(4), mcb_element(6))
        flow.written_properties[APP, 27, 2] = mcb_element(6)
        flow.written_properties[APP, 27, 1] = mcb_element(4)

        run(flow.loaded_mcb(APP))

    def test_the_intended_descriptors_may_come_in_one_run(self):
        flow = mcb_flow(mcb_element(4), mcb_element(6))
        flow.written_properties[APP, 27, 1] = mcb_element(4) + mcb_element(6)

        run(flow.loaded_mcb(APP))

    def test_a_run_that_starts_later_places_its_elements_by_start_index(self):
        flow = mcb_flow(mcb_element(4), mcb_element(6), mcb_element(2), max_count=3)
        flow.written_properties[APP, 27, 1] = mcb_element(4)
        flow.written_properties[APP, 27, 2] = mcb_element(6) + mcb_element(2)

        run(flow.loaded_mcb(APP))

    def test_the_writes_of_other_properties_and_objects_are_no_intention(self):
        flow = mcb_flow()
        flow.written_properties[APP, 9, 1] = b'\x01'
        flow.written_properties[TABLE, 27, 1] = mcb_element(99)

        run(flow.loaded_mcb(APP))

    def test_a_later_capture_is_compared_with_the_stamp_and_adds_no_stamp(self):
        flow = mcb_flow()
        stamp = {'count': 1, 'raw': mcb_element()}

        run(flow.loaded_mcb(APP, previous=stamp))

        assert flow.mcb_stamps == {} and flow.report['device_mcb_stamps'] == []

    def test_a_stamp_with_another_count_is_refused(self):
        flow = mcb_flow()

        with pytest.raises(SimulationError):
            run(flow.loaded_mcb(APP, previous={'count': 2, 'raw': mcb_element()}))

    def test_an_immutable_checksum_that_changed_is_refused(self):
        flow = mcb_flow()

        with refused(ValueError):
            run(flow.loaded_mcb(APP, previous={'count': 1, 'raw': mcb_element(crc=0x9999)}))

    def test_a_mutable_checksum_may_change(self):
        flow = mcb_flow(mcb_element(control=1))

        run(flow.loaded_mcb(APP, previous={'count': 1, 'raw': mcb_element(control=1, crc=0x9999)}))

    def test_an_empty_stamp_counts_as_no_stamp(self):
        flow = mcb_flow()

        run(flow.loaded_mcb(APP, previous={}))

        assert flow.mcb_stamps == {}


class TestFinalCheck:
    @staticmethod
    def calls(flow):
        return [(r['service'], r.get('object_index'), r.get('property_id')) for r in flow.adapter.requests]

    def test_every_load_state_machine_must_be_loaded(self):
        flow = memory_flow()

        run(flow.final_check())

        assert self.calls(flow) == [('ReadProperty', TABLE, 5), ('ReadProperty', APP, 5)]

    def test_a_machine_that_is_not_loaded_is_refused(self):
        flow = memory_flow()
        flow.adapter.props[APP, 5] = b'\x00'

        with pytest.raises(SimulationError):
            run(flow.final_check())

    def test_a_machine_that_the_plan_only_unloads_must_be_unloaded(self):
        flow = memory_flow()
        flow.unload_only = frozenset({TABLE})
        flow.adapter.props[TABLE, 5] = b'\x00'

        run(flow.final_check())

        flow.adapter.props[TABLE, 5] = b'\x01'
        with pytest.raises(SimulationError):
            run(flow.final_check())

    def test_the_second_program_of_a_partial_job_has_the_state_of_the_preliminaries(self, monkeypatch):
        from knxplain.downloads import partial_runtime

        async def retention(engine_flow):
            return None
        monkeypatch.setattr(partial_runtime, 'verify_retention', retention)
        adapter, value = standard_device(), contract()
        add_second_program(adapter, value)
        adapter.props[3, 5] = b'\x00'
        flow = workflow(adapter, contract_value=value, partial_context=object())
        run(flow.discover())
        flow.report['partial_preliminaries'] = {'ap2_state': 0}

        run(flow.final_check())

        flow.report['partial_preliminaries'] = {'ap2_state': 1}
        with pytest.raises(SimulationError):
            run(flow.final_check())

    def test_a_partial_job_checks_the_first_program_as_loaded(self, monkeypatch):
        from knxplain.downloads import partial_runtime
        seen = []

        async def retention(engine_flow):
            seen.append(engine_flow)
        monkeypatch.setattr(partial_runtime, 'verify_retention', retention)
        flow = memory_flow(partial_context=object())
        flow.adapter.props[APP, 5] = b'\x00'

        with pytest.raises(SimulationError):
            run(flow.final_check())

        assert seen == []

    def test_a_context_reads_the_states_itself(self):
        context = FakeContext()
        flow = memory_flow(archive_context=context)
        context.calls.clear()
        context.flows.clear()

        run(flow.final_check())

        assert context.calls == [('state', TABLE), ('state', APP)] and flow.adapter.requests == []
        assert context.flows == [flow, flow]

    def test_a_context_state_that_differs_is_refused(self):
        context = FakeContext()
        flow = memory_flow(archive_context=context)
        context.states = {TABLE: b'\x01', APP: b'\x02'}

        with pytest.raises(SimulationError):
            run(flow.final_check())

    def test_the_context_state_of_an_unload_only_machine_is_unloaded(self):
        context = FakeContext()
        flow = memory_flow(archive_context=context)
        context.states = {TABLE: b'\x00', APP: b'\x01'}
        flow.unload_only = frozenset({TABLE})

        run(flow.final_check())

    def test_absolute_writes_are_verified_with_the_last_value_of_each_byte(self):
        flow = memory_flow(bytes_at(100, 'ff'))
        flow.absolute_requests = [write_request(100, '00'), write_request(100, 'ff')]

        run(flow.final_check())

        assert [(r['service'], r['address'], r['count']) for r in flow.adapter.of('MemoryRead')] == [
            ('MemoryRead', 100, 1)]

    def test_an_absolute_write_that_the_device_lost_is_refused(self):
        flow = memory_flow(bytes_at(100, '00'))
        flow.absolute_requests = [write_request(100, 'ff')]

        with pytest.raises(SimulationError):
            run(flow.final_check())

    def test_without_absolute_writes_no_memory_is_read(self):
        flow = memory_flow()

        run(flow.final_check())

        assert not flow.adapter.of('MemoryRead')

    def test_a_download_marker_is_accepted_after_the_restart(self):
        flow = memory_flow(bytes_at(0x4BAD, '0001'))
        flow.image['application'] = 'M-0008_A-20CD-11-777D-O000A'
        flow.absolute_requests = [write_request(0x4BAD, '0101')]

        run(flow.final_check())

    def test_a_relative_transfer_is_verified_against_its_table_reference(self):
        flow = memory_flow(bytes_at(0x2000, 'aabb'))
        flow.transfers = [(APP, bytes.fromhex('00002000'), [write_request(0x2000, 'aabb')])]

        run(flow.final_check())

        assert self.calls(flow)[2:] == [('ReadProperty', APP, 7), ('MemoryRead', None, None)]

    def test_a_table_reference_that_moved_is_refused_before_the_memory_is_read(self):
        flow = memory_flow(bytes_at(0x2000, 'aabb'))
        flow.transfers = [(APP, bytes.fromhex('00009000'), [write_request(0x2000, 'aabb')])]

        with pytest.raises(SimulationError):
            run(flow.final_check())

        assert not flow.adapter.of('MemoryRead')

    def test_a_written_property_is_read_back(self):
        flow = memory_flow()
        flow.written_properties[APP, 1, 1] = b'\x00\x03'

        run(flow.final_check())

        assert self.calls(flow)[2:] == [('ReadProperty', APP, 1)]

    def test_a_written_property_that_changed_is_refused(self):
        flow = memory_flow()
        flow.written_properties[APP, 1, 1] = b'\x00\x09'

        with pytest.raises(SimulationError):
            run(flow.final_check())

    def test_the_mcb_that_the_device_generates_is_not_compared_with_the_recipe(self):
        flow = memory_flow(contract_value=contract(mcb_crc_owner='device_on_loaded'))
        flow.written_properties[APP, 27, 1] = mcb_element(9)

        run(flow.final_check())

        assert len(flow.adapter.requests) == 2

    def test_the_mcb_of_another_owner_is_compared(self):
        flow = mcb_flow(contract_changes={'mcb_crc_owner': 'host'})
        flow.adapter.requests.clear()
        flow.written_properties[APP, 27, 1] = mcb_element(9)

        with pytest.raises(SimulationError):
            run(flow.final_check())

    def test_a_property_after_the_skipped_mcb_is_still_compared(self):
        flow = memory_flow(contract_value=contract(mcb_crc_owner='device_on_loaded'))
        flow.written_properties[APP, 27, 1] = mcb_element(9)
        flow.written_properties[APP, 1, 1] = b'\x00\x09'

        with pytest.raises(SimulationError):
            run(flow.final_check())

    def test_an_image_property_after_the_skipped_mcb_is_still_compared(self):
        flow = memory_flow(contract_value=contract(mcb_crc_owner='device_on_loaded'))
        flow.report['read_image_properties'] = [
            {'object_index': APP, 'property_id': 27, 'start_index': 1, 'count': 1, 'data_hex': '00' * 8},
            {'object_index': APP, 'property_id': 1, 'start_index': 1, 'count': 1, 'data_hex': '0009'}]

        with pytest.raises(SimulationError):
            run(flow.final_check())

    def test_a_written_property_is_read_with_its_own_property_and_start_index(self):
        flow = memory_flow()
        flow.adapter.props[APP, 1] = b'\x00\x03\x00\x04'
        flow.adapter.descriptions[APP, 1] = description(APP, 1, pdt=4, max_count=2)
        run(flow.describe(APP, 1))
        flow.written_properties[APP, 1, 2] = b'\x00\x04'
        flow.written_properties[APP, 5, 1] = b'\x01'

        run(flow.final_check())

        reads = [(r['property_id'], r['start_index']) for r in flow.adapter.of('ReadProperty')
                 if r['property_id'] != 5 or r['start_index'] != 1]
        assert (1, 2) in reads

    def test_a_property_of_the_other_owner_policy_is_still_read_when_it_is_not_the_mcb(self):
        flow = memory_flow(contract_value=contract(mcb_crc_owner='device_on_loaded'))
        flow.written_properties[APP, 1, 1] = b'\x00\x09'

        with pytest.raises(SimulationError):
            run(flow.final_check())

    def test_a_stamp_is_checked_against_a_new_capture(self):
        flow = mcb_flow()
        flow.adapter.requests.clear()
        flow.mcb_stamps[APP] = {'count': 1, 'raw': mcb_element()}

        run(flow.final_check())

        assert flow.mcb_stamps[APP] == {'count': 1, 'raw': mcb_element()}

    def test_a_stamp_that_changed_is_refused(self):
        flow = mcb_flow()
        flow.mcb_stamps[APP] = {'count': 1, 'raw': mcb_element(crc=0x9999)}

        with pytest.raises(ValueError):
            run(flow.final_check())

    def test_the_properties_read_for_the_image_are_compared_again(self):
        flow = memory_flow()
        flow.report['read_image_properties'] = [
            {'object_index': APP, 'property_id': 1, 'start_index': 1, 'count': 1, 'data_hex': '0003'}]

        run(flow.final_check())

        assert self.calls(flow)[2:] == [('ReadProperty', APP, 1)]

    def test_an_image_property_that_changed_is_refused(self):
        flow = memory_flow()
        flow.report['read_image_properties'] = [
            {'object_index': APP, 'property_id': 1, 'start_index': 1, 'count': 1, 'data_hex': '0009'}]

        with pytest.raises(SimulationError):
            run(flow.final_check())

    def test_an_image_mcb_of_a_device_that_owns_the_crc_is_skipped(self):
        flow = memory_flow(contract_value=contract(mcb_crc_owner='device_on_loaded'))
        flow.report['read_image_properties'] = [
            {'object_index': APP, 'property_id': 27, 'start_index': 1, 'count': 1, 'data_hex': '00' * 8}]

        run(flow.final_check())

        assert len(flow.adapter.requests) == 2

    def test_an_image_mcb_of_another_owner_is_compared(self):
        flow = mcb_flow()
        flow.adapter.requests.clear()
        flow.report['read_image_properties'] = [
            {'object_index': APP, 'property_id': 27, 'start_index': 1, 'count': 1, 'data_hex': '00' * 8}]

        with pytest.raises(SimulationError):
            run(flow.final_check())

    def test_a_partial_job_verifies_its_retention_last(self, monkeypatch):
        from knxplain.downloads import partial_runtime
        order = []

        async def retention(engine_flow):
            order.append(len(engine_flow.adapter.requests))
        monkeypatch.setattr(partial_runtime, 'verify_retention', retention)
        flow = memory_flow(partial_context=object())

        run(flow.final_check())

        assert order == [2]

    def test_a_virtual_device_verifies_its_retention_last(self, monkeypatch):
        from knxplain.simulation import virtual_partial
        order = []

        async def retention(engine_flow):
            order.append(len(engine_flow.adapter.requests))
        monkeypatch.setattr(virtual_partial, 'verify_retention', retention)
        flow = memory_flow(virtual_context=object())

        run(flow.final_check())

        assert order == [2]

    def test_a_workflow_without_either_context_verifies_no_retention(self, monkeypatch):
        from knxplain.downloads import partial_runtime
        from knxplain.simulation import virtual_partial

        async def fail(engine_flow):
            pytest.fail('retention')
        monkeypatch.setattr(partial_runtime, 'verify_retention', fail)
        monkeypatch.setattr(virtual_partial, 'verify_retention', fail)

        run(memory_flow().final_check())


class TestRecordError:
    def test_the_error_is_stored_with_the_operation_index(self):
        flow = workflow()
        flow.index = 3

        flow.record_error(ValueError('broken'))

        assert flow.report['error'] == {'operation_index': 3, 'type': 'ValueError', 'message': 'broken'}

    def test_the_last_trace_entry_gets_the_error(self):
        flow = workflow()
        run(flow.call('Connect', b''))

        flow.record_error(ValueError('broken'))

        assert flow.report['trace'][-1]['error'] == 'ValueError: broken'

    def test_an_error_that_the_trace_entry_already_has_is_kept(self):
        flow = workflow()
        flow.report['trace'].append({'service': 'Connect', 'error': 'TimeoutError: slow'})

        flow.record_error(ValueError('broken'))

        assert flow.report['trace'][-1]['error'] == 'TimeoutError: slow'

    def test_only_the_last_trace_entry_is_changed(self):
        flow = workflow()
        flow.report['trace'] = [{'service': 'A'}, {'service': 'B'}]

        flow.record_error(ValueError('broken'))

        assert 'error' not in flow.report['trace'][0]

    def test_an_empty_trace_is_not_a_problem(self):
        flow = workflow()

        flow.record_error(ValueError('broken'))

        assert flow.report['trace'] == []


class TestCleanup:
    def test_a_workflow_that_never_connected_sends_nothing_and_keeps_the_adapter(self):
        adapter = standard_device()
        flow = workflow(adapter)

        run(flow.cleanup())

        assert adapter.requests == [] and adapter.close_calls == 0

    def test_a_connected_workflow_disconnects_and_closes_the_adapter(self):
        adapter = standard_device()
        flow = workflow(adapter)
        run(flow.call('Connect', b''))
        flow.report['success'] = True
        flow.base_cache.observe(APP, bytes(4))

        run(flow.cleanup())

        assert adapter.services() == ['Connect', 'Disconnect'] and adapter.close_calls == 1
        assert flow._connection_attempted is False and flow.report['success'] is True
        assert 'cleanup_error' not in flow.report
        with pytest.raises(KeyError):
            flow.base_cache.get(APP)

    def test_a_disconnect_that_fails_is_reported_and_the_adapter_is_still_closed(self):
        def lost(request):
            if request['service'] == 'Disconnect':
                raise ConnectionError('lost')
        adapter = standard_device(hook=lost)
        flow = workflow(adapter)
        flow._connection_attempted = True
        flow.report['success'] = True

        run(flow.cleanup())

        assert flow.report['success'] is False and flow.report['cleanup_error'] == 'ConnectionError: lost'
        assert adapter.close_calls == 1 and flow._connection_attempted is False

    def test_a_disconnect_that_the_device_answers_with_data_is_reported(self):
        adapter = standard_device()
        adapter.tamper = lambda response: response.update(data=b'x')
        flow = workflow(adapter)
        flow._connection_attempted = True
        flow.report['success'] = True

        run(flow.cleanup())

        assert flow.report['success'] is False and flow.report['cleanup_error'].startswith('SimulationError')
        assert adapter.close_calls == 1

    def test_an_adapter_that_cannot_close_is_reported(self):
        adapter = standard_device()
        adapter.close_error = RuntimeError('stuck')
        flow = workflow(adapter)
        flow._connection_attempted = True
        flow.report['success'] = True

        run(flow.cleanup())

        assert flow.report['success'] is False and flow.report['cleanup_error'] == 'RuntimeError: stuck'
        assert flow._connection_attempted is False

    def test_the_cache_is_cleared_even_when_the_adapter_cannot_close(self):
        adapter = standard_device()
        adapter.close_error = RuntimeError('stuck')
        flow = workflow(adapter)
        flow._connection_attempted = True
        flow.base_cache.observe(APP, bytes(4))

        run(flow.cleanup())

        with pytest.raises(KeyError):
            flow.base_cache.get(APP)

    def test_a_cancelled_disconnect_is_raised_again_after_the_adapter_is_closed(self):
        def cancel(request):
            raise asyncio.CancelledError()
        adapter = standard_device(hook=cancel)
        flow = workflow(adapter)
        flow._connection_attempted = True
        flow.report['success'] = True

        with pytest.raises(asyncio.CancelledError):
            run(flow.cleanup())

        assert adapter.close_calls == 1 and flow.report['success'] is False
        assert flow.report['cleanup_error'].startswith('CancelledError')

    def test_the_disconnect_is_sent_with_an_empty_answer(self):
        adapter = standard_device()
        flow = workflow(adapter)
        flow._connection_attempted = True

        run(flow.cleanup())

        assert adapter.requests == [{'service': 'Disconnect'}]


class TestRun:
    def test_a_complete_plan_runs_to_the_end_and_disconnects(self):
        adapter = standard_device()
        flow = ready(adapter=adapter)

        report = run(flow.run())

        assert report is flow.report
        assert report['success'] is True and report['error'] is None
        assert report['completed_operations'] == [0, 1, 2, 3, 4, 5, 6]
        assert report['bytes_verified'] == 4 and report['mutation_attempted'] is True
        assert report['state_uncertain'] is False and report['request_count'] == len(report['trace'])
        assert adapter.services()[-1] == 'Disconnect' and adapter.close_calls == 1
        assert adapter.memory == bytes_at(0x2000, '01020304')

    def test_the_session_is_opened_twice_without_an_explicit_reconnect(self):
        adapter = standard_device()

        run(ready(adapter=adapter).run())

        assert adapter.services().count('Connect') == 2 and adapter.services().count('Restart') == 1

    def test_a_workflow_runs_only_once(self):
        flow = ready()
        run(flow.run())
        count = len(flow.report['trace'])

        with pytest.raises(SimulationError):
            run(flow.run())

        assert len(flow.report['trace']) == count

    def test_a_failed_preflight_is_reported_without_any_bus_access(self):
        adapter = standard_device()
        flow = ready(adapter=adapter)
        flow.image['address'] = '9.9.9'

        report = run(flow.run())

        assert report['success'] is False and report['error']['type'] == 'SimulationError'
        assert adapter.requests == [] and adapter.close_calls == 0
        assert report['state_uncertain'] is False and report['completed_operations'] == []
        assert report['request_count'] == 0

    def test_an_error_after_a_write_leaves_the_state_uncertain_and_releases_the_session(self):
        def lost(request):
            if request['service'] == 'MemoryWrite':
                raise ConnectionError('lost')
        adapter = standard_device(hook=lost)
        flow = ready(adapter=adapter)

        report = run(flow.run())

        assert report['success'] is False and report['state_uncertain'] is True
        assert report['error'] == {'operation_index': 4, 'type': 'ConnectionError', 'message': 'lost'}
        assert report['completed_operations'] == [0, 1, 2, 3]
        assert adapter.services()[-1] == 'Disconnect' and adapter.close_calls == 1

    def test_an_error_before_any_write_leaves_the_state_certain(self):
        adapter = standard_device()
        adapter.identity = bytes(7)
        flow = ready(adapter=adapter)

        report = run(flow.run())

        assert report['success'] is False and report['mutation_attempted'] is False
        assert report['state_uncertain'] is False and report['error']['operation_index'] == 0
        assert adapter.services() == ['Connect', 'Identity', 'Disconnect']

    def test_a_cancelled_run_records_the_error_and_cleans_up(self):
        calls = []

        def cancel_first(request):
            calls.append(request['service'])
            if len(calls) == 2:
                raise asyncio.CancelledError()
        adapter = standard_device(hook=cancel_first)
        flow = ready(adapter=adapter)

        with pytest.raises(asyncio.CancelledError):
            run(flow.run())

        assert flow.report['error']['type'] == 'CancelledError' and flow.report['success'] is False
        assert adapter.close_calls == 1 and flow.report['request_count'] == len(flow.report['trace'])

    def test_a_cleanup_that_fails_turns_a_good_run_into_a_failure(self):
        adapter = standard_device()
        adapter.close_error = RuntimeError('stuck')
        flow = ready(adapter=adapter)

        report = run(flow.run())

        assert report['success'] is False and report['cleanup_error'] == 'RuntimeError: stuck'
        assert report['state_uncertain'] is True and report['error'] is None

    def test_the_operations_run_in_the_order_of_the_plan(self):
        order = []
        flow = ready()
        original = flow._run_operation

        async def recorder(op):
            order.append(op['index'])
            await original(op)
        flow._run_operation = recorder

        run(flow.run())

        assert order == [0, 1, 2, 3, 4, 5, 6]


class TestRunOperation:
    def test_the_index_is_set_and_the_operation_is_listed_as_completed(self):
        flow = workflow()

        run(flow._run_operation(operation(5, 'LdCtrlProgressText', {'TextId': 1})))

        assert flow.index == 5 and flow.report['completed_operations'] == [5]

    def test_the_prepared_attributes_are_the_ones_the_handler_gets(self):
        flow = workflow()
        op = operation(1, 'LdCtrlProgressText', {'TextId': 1}, prepared_attributes={'TextId': '7'})

        run(flow._run_operation(op))

        assert flow.report['progress_contexts'] == [{'operation_index': 1, 'text_id': 7}]

    def test_an_operation_without_handler_does_nothing(self):
        adapter = standard_device()
        flow = workflow(adapter)

        run(flow._run_operation(operation(2, 'LdCtrlTaskSegment', {'LsmIdx': APP_REF})))

        assert adapter.requests == [] and flow.report['completed_operations'] == [2]

    def test_a_task_control_runs_through_the_context(self):
        context = ObjectContext({0: 0, 1: 1, 3: 2})
        adapter = standard_device()
        adapter.props[APP, 5] = b'\x02'
        flow = workflow(adapter, archive_context=context)
        run(flow.discover())
        flow.index = 0

        run(flow._run_operation(operation(4, 'LdCtrlTaskPtr', {'LsmIdx': APP_REF})))

        assert ('event', 4) in context.calls
        assert flow.report['state_waits'][-1]['object_index'] == APP
        assert flow.report['state_waits'][-1]['expected'] == 2 and flow.report['state_waits'][-1]['completed']

    def test_another_operation_of_a_context_uses_its_handler(self):
        context = FakeContext()
        flow = workflow(archive_context=context)

        run(flow._run_operation(operation(1, 'LdCtrlProgressText', {'TextId': 1})))

        assert flow.report['progress_contexts'] == [{'operation_index': 1, 'text_id': 1}]

    def test_a_compare_error_that_the_plan_ignores_still_completes_the_operation(self):
        flow = memory_flow(bytes_at(100, 'ff'))
        op = operation(3, 'LdCtrlCompareMem', {'Address': 100, 'Size': 1}, inline_data_hex='00',
                       error_policy=[{'Cause': 'CompareMismatch', 'Ignore': 'true'}])

        run(flow._run_operation(op))

        assert flow.report['completed_operations'] == [3]
        assert flow.report['ignored_control_errors'][0]['cause'] == 'CompareMismatch'

    def test_a_compare_error_that_the_plan_does_not_ignore_stops_the_operation(self):
        flow = memory_flow(bytes_at(100, 'ff'))
        op = operation(3, 'LdCtrlCompareMem', {'Address': 100, 'Size': 1}, inline_data_hex='00')

        with pytest.raises(ValueError):
            run(flow._run_operation(op))

        assert flow.report['completed_operations'] == []

    def test_a_runtime_image_source_is_filled_from_the_earlier_read_with_the_width_of_the_property(self):
        adapter = standard_device()
        adapter.descriptions[TABLE, 1] = description(TABLE, 1, pdt=4, writable=True)
        flow = connected(adapter)
        read = operation(0, 'LdCtrlLoadImageProp', property_request=request_of(TABLE, 1))
        write = operation(1, 'LdCtrlWriteProp', property_request=request_of(TABLE, 1))
        write['runtime_image_source'] = [0]

        run(flow._run_operation(read))
        run(flow._run_operation(write))

        assert adapter.of('WriteProperty')[0]['data'] == b'\x00\x01'

    def test_a_runtime_image_source_without_a_property_has_the_width_one(self):
        flow = memory_flow(bytes_at(100, 'aabb'))
        read = operation(0, 'LdCtrlLoadImageMem', {'Address': 100, 'Size': 2})
        write = operation(1, 'LdCtrlWriteMem', {'Address': 100, 'Size': 2})
        write['runtime_image_source'] = [0]

        run(flow._run_operation(read))
        flow.adapter.memory.update(bytes_at(100, 'ffff'))
        run(flow._run_operation(write))

        assert (flow.adapter.memory[100], flow.adapter.memory[101]) == (0xaa, 0xbb)


def event_hook(obj, response, polls):
    """The load event of `obj` answers `response`, and the next reads of its state give `polls`."""
    queue = list(polls)

    def hook(request):
        if request['service'] == 'LoadEvent' and request['object_index'] == obj:
            return bytes([response])
        if request['service'] == 'ReadProperty' and (request['object_index'], request['property_id']) == (obj, 5):
            return bytes([queue.pop(0) if len(queue) > 1 else queue[0]])
        return None
    return hook


def attributes(op):
    return op['attributes']


class TestLdConnect:
    @staticmethod
    def adapter(**changes):
        adapter = standard_device(**changes)
        adapter.free_authorize, adapter.authorize_level = True, 15
        return adapter

    def test_the_session_is_opened_authorized_checked_discovered_and_the_verify_mode_established(self):
        adapter = self.adapter(security=bytes([0, 0, 0]))
        flow = workflow(adapter, image_value=image(security_mode_required='off'))

        run(flow._ld_connect(None, None))

        services = adapter.services()
        assert services[:5] == ['Connect', 'Identity', 'Authorize', 'SecurityModeRead', 'Description']
        assert flow.objects == {0: 0, 1: 1, 3: 2}
        assert (adapter.requests[-1]['object_index'], adapter.requests[-1]['property_id']) == (0, 14)
        assert flow.report['verify_mode_checks'] and flow._connection_attempted is True

    def test_an_identity_that_the_device_does_not_report_stops_the_connect(self):
        adapter = standard_device()
        adapter.identity = bytes(7)
        flow = workflow(adapter)

        with pytest.raises(SimulationError):
            run(flow._ld_connect(None, None))

        assert adapter.services() == ['Connect', 'Identity']

    def test_a_device_with_security_on_is_not_discovered(self):
        adapter = standard_device(security=bytes([0, 0, 1]))
        flow = workflow(adapter, image_value=image(security_mode_required='off'))

        with pytest.raises(SimulationError):
            run(flow._ld_connect(None, None))

        assert 'Description' not in adapter.services()

    def test_a_partial_job_begins_after_the_discovery(self, monkeypatch):
        from knxplain.downloads import partial_runtime
        seen = []

        async def begin(engine_flow):
            seen.append((dict(engine_flow.objects), len(engine_flow.report['verify_mode_checks'])))
        monkeypatch.setattr(partial_runtime, 'begin', begin)
        flow = workflow(partial_context=object())

        run(flow._ld_connect(None, None))

        assert seen == [({0: 0, 1: 1, 3: 2}, 0)]

    def test_a_virtual_device_verifies_its_retention_after_the_discovery(self, monkeypatch):
        from knxplain.simulation import virtual_partial
        seen = []

        async def retention(engine_flow):
            seen.append((dict(engine_flow.objects), len(engine_flow.report['verify_mode_checks'])))
        monkeypatch.setattr(virtual_partial, 'verify_retention', retention)
        flow = workflow(virtual_context=object())

        run(flow._ld_connect(None, None))

        assert seen == [({0: 0, 1: 1, 3: 2}, 0)]

    def test_without_a_context_no_partial_step_runs(self, monkeypatch):
        from knxplain.downloads import partial_runtime
        from knxplain.simulation import virtual_partial

        async def fail(engine_flow):
            pytest.fail('context step')
        monkeypatch.setattr(partial_runtime, 'begin', fail)
        monkeypatch.setattr(virtual_partial, 'verify_retention', fail)

        run(workflow()._ld_connect(None, None))

    def test_a_context_prepares_the_online_state_before_the_verify_mode(self):
        context = FakeContext()
        seen = []

        async def prepare(engine_flow):
            seen.append((len(engine_flow.report['verify_mode_checks']), bool(engine_flow.objects)))
        context.prepare_online = prepare
        flow = workflow(archive_context=context)

        run(flow._ld_connect(None, None))

        assert seen == [(0, True)]

    def test_a_context_without_online_preparation_is_accepted(self):
        run(workflow(archive_context=FakeContext())._ld_connect(None, None))

    @pytest.mark.parametrize('handler', ['_ld_connect', '_ld_disconnect'])
    def test_an_answer_with_data_to_a_connect_or_disconnect_is_refused(self, handler):
        adapter = standard_device()
        adapter.tamper = lambda response: response.update(data=b'x') if response['service'] in {
            'Connect', 'Disconnect'} else None
        flow = workflow(adapter)

        with pytest.raises(SimulationError):
            run(getattr(flow, handler)(None, None))

    def test_the_disconnect_handler_sends_a_disconnect(self):
        adapter = standard_device()
        flow = workflow(adapter)

        run(flow._ld_disconnect(None, None))

        assert adapter.services() == ['Disconnect']


class TestSmallHandlers:
    def test_a_progress_text_is_listed_with_its_operation(self):
        flow = workflow()
        flow.index = 4

        run(flow._ld_progress_text(None, {'TextId': '9', 'MessageRef': 'ref'}))

        assert flow.report['progress_contexts'] == [{'operation_index': 4, 'text_id': 9, 'message_ref': 'ref'}]

    def test_a_delay_waits_for_the_milliseconds_and_is_recorded(self, monkeypatch):
        slept = []

        async def sleep(seconds):
            slept.append(seconds)
        monkeypatch.setattr(asyncio, 'sleep', sleep)
        flow = workflow()
        flow.index = 6

        run(flow._ld_delay(None, {'MilliSeconds': '1500'}))

        assert slept == [1.5]
        assert flow.report['recipe_delays'] == [{'operation_index': 6, 'milliseconds': 1500, 'completed': True}]

    def test_a_delay_that_is_cancelled_stays_incomplete(self, monkeypatch):
        async def sleep(seconds):
            raise asyncio.CancelledError()
        monkeypatch.setattr(asyncio, 'sleep', sleep)
        flow = workflow()

        with pytest.raises(asyncio.CancelledError):
            run(flow._ld_delay(None, {'MilliSeconds': '10'}))

        assert flow.report['recipe_delays'][0]['completed'] is False

    @staticmethod
    def mapping(filt, original, mapped):
        return {'LdCtrlFilter': str(filt), 'OriginalError': str(original), 'MappedError': str(mapped)}

    def test_an_error_mapping_is_stored(self):
        flow = workflow()

        run(flow._ld_map_error(None, self.mapping(0, 1, 2)))

        assert flow.error_maps == [(0, 1, 2)]

    def test_a_mapping_to_the_same_code_is_not_stored(self):
        flow = workflow()

        run(flow._ld_map_error(None, self.mapping(0, 1, 1)))

        assert flow.error_maps == []

    def test_a_new_mapping_replaces_the_old_one_of_the_same_filter_and_error(self):
        flow = workflow()
        run(flow._ld_map_error(None, self.mapping(0, 1, 2)))
        run(flow._ld_map_error(None, self.mapping(0, 1, 3)))

        assert flow.error_maps == [(0, 1, 3)]

    def test_a_mapping_back_to_the_original_removes_the_old_one(self):
        flow = workflow()
        run(flow._ld_map_error(None, self.mapping(0, 1, 2)))
        run(flow._ld_map_error(None, self.mapping(0, 1, 1)))

        assert flow.error_maps == []

    def test_mappings_of_another_filter_or_error_are_kept(self):
        flow = workflow()
        run(flow._ld_map_error(None, self.mapping(0, 1, 2)))
        run(flow._ld_map_error(None, self.mapping(5, 1, 2)))
        run(flow._ld_map_error(None, self.mapping(0, 4, 2)))

        assert flow.error_maps == [(0, 1, 2), (5, 1, 2), (0, 4, 2)]

    def test_clearing_the_cached_object_types_reads_the_mapping_again(self):
        flow = connected()

        run(flow._ld_clear_cached_object_types(None, None))

        assert len(flow.report['object_cache_events']) == 1


class TestLdDeclarePropDesc:
    @staticmethod
    def attrs(**changes):
        return {'ObjIdx': str(APP_REF), 'PropId': '1', 'PropType': 'PDT_UNSIGNED_INT', 'Writable': 'false',
                'MaxElements': '1', 'ReadAccess': '15', 'WriteAccess': '15'} | {k: str(v) for k, v in changes.items()}

    def test_a_declaration_that_the_device_supports_is_stored_for_the_object_of_the_device(self):
        flow = connected()

        run(flow._ld_declare_prop_desc(None, self.attrs()))

        declared = flow.declared_descriptions[APP, 1]
        assert flow.descriptions[APP, 1] is declared
        assert (declared.object_index, declared.property_id, declared.pdt) == (APP, 1, 4)

    def test_the_levels_are_the_stricter_ones_of_the_declaration_and_the_device(self):
        adapter = standard_device()
        adapter.descriptions[APP, 1] = description(APP, 1, pdt=4, read=15, write=2)
        flow = connected(adapter)

        run(flow._ld_declare_prop_desc(None, self.attrs(ReadAccess=3, WriteAccess=4)))

        declared = flow.declared_descriptions[APP, 1]
        assert (declared.read_level, declared.write_level) == (3, 2)

    def test_the_levels_of_a_stricter_device_win_for_reads_too(self):
        flow = connected()
        flow.adapter.descriptions[APP, 1] = description(APP, 1, pdt=4, read=1, write=15)

        run(flow._ld_declare_prop_desc(None, self.attrs(ReadAccess=3, WriteAccess=4)))

        declared = flow.declared_descriptions[APP, 1]
        assert (declared.read_level, declared.write_level) == (1, 4)

    def test_another_datatype_than_the_device_reports_is_refused(self):
        flow = connected()

        with pytest.raises(SimulationError):
            run(flow._ld_declare_prop_desc(None, self.attrs(PropType='PDT_UNSIGNED_CHAR')))

        assert flow.declared_descriptions == {}

    @pytest.mark.parametrize('elements, accepted', [(1, True), (2, False)])
    def test_the_declared_capacity_may_not_exceed_the_device(self, elements, accepted):
        flow = connected()

        if accepted:
            run(flow._ld_declare_prop_desc(None, self.attrs(MaxElements=elements)))
        else:
            with pytest.raises(SimulationError):
                run(flow._ld_declare_prop_desc(None, self.attrs(MaxElements=elements)))

    def test_a_writable_declaration_needs_a_writable_property_of_the_device(self):
        flow = connected()

        with pytest.raises(SimulationError):
            run(flow._ld_declare_prop_desc(None, self.attrs(Writable='true')))

    def test_a_writable_declaration_of_a_writable_property_is_accepted(self):
        flow = connected()

        run(flow._ld_declare_prop_desc(None, self.attrs(PropId=5, PropType='PDT_FUNCTION', Writable='true')
                                       | {'PropType': 'PDT_GENERIC_01'}))

        assert flow.declared_descriptions[APP, 5].writable is True

    def test_a_read_only_declaration_of_a_writable_property_is_accepted(self):
        flow = connected()

        run(flow._ld_declare_prop_desc(None, self.attrs(PropId=5, Writable='false') | {'PropType': 'PDT_GENERIC_01'}))

        assert flow.declared_descriptions[APP, 5].writable is False

    def test_a_declaration_for_an_object_type_covers_every_object_of_that_type(self):
        flow = connected()
        attrs = self.attrs()
        del attrs['ObjIdx']
        attrs['ObjType'] = '1'

        run(flow._ld_declare_prop_desc(None, attrs))

        assert list(flow.declared_descriptions) == [(TABLE, 1)]


class TestLdLoadImageMem:
    def test_a_memory_range_is_read_and_remembered_for_the_image(self):
        flow = memory_flow(bytes_at(100, 'aabbccddeeff00112233445566778899'))
        flow.index = 3
        op = operation(3, 'LdCtrlLoadImageMem', {'Address': 100, 'Size': 16})

        run(flow._ld_load_image_mem(op, attributes(op)))

        data = bytes.fromhex('aabbccddeeff00112233445566778899')
        assert flow.report['runtime_image_reads'] == [{'operation_index': 3, 'data_hex': data.hex()}]
        assert flow.runtime_image.values[('memory', 'Standard'), 100] == b'\xaa'
        assert len(flow.adapter.of('MemoryRead')) == 2

    def test_a_relative_range_is_read_from_the_table_reference_of_its_object(self):
        flow = memory_flow(bytes_at(0x2002, 'aabb'))
        flow.image['segments'] = [{'kind': 'relative', 'object_index': APP_REF, 'size': 8}]
        op = operation(3, 'LdCtrlLoadImageRelMem', {'ObjIdx': APP_REF, 'Offset': 2, 'Size': 2})

        run(flow._ld_load_image_mem(op, attributes(op)))

        assert [(r['object_index'], r['property_id']) for r in flow.adapter.of('ReadProperty')] == [(APP, 7)]
        assert flow.adapter.of('MemoryRead')[0]['address'] == 0x2002
        assert flow.report['runtime_image_reads'][0]['data_hex'] == 'aabb'

    def test_an_absolute_range_reads_no_table_reference(self):
        flow = memory_flow(bytes_at(100, 'aa'))
        op = operation(3, 'LdCtrlLoadImageMem', {'Address': 100, 'Size': 1})

        run(flow._ld_load_image_mem(op, attributes(op)))

        assert not flow.adapter.of('ReadProperty')

    def test_a_chunk_that_the_device_does_not_answer_stops_the_read(self):
        flow = memory_flow()

        def lost(request):
            if request['service'] == 'MemoryRead':
                raise ConnectionError('lost')
        flow.adapter.hook = lost
        op = operation(3, 'LdCtrlLoadImageMem', {'Address': 100, 'Size': 4})

        with pytest.raises(ConnectionError):
            run(flow._ld_load_image_mem(op, attributes(op)))

        assert 'runtime_image_reads' not in flow.report


class TestLdTask:
    def test_a_task_control_is_sent_by_the_context_and_waits_for_the_loading_state(self):
        context = ObjectContext({0: 0, 1: 1, 3: 2})
        adapter = standard_device()
        adapter.props[APP, 5] = b'\x02'
        flow = workflow(adapter, archive_context=context)
        run(flow.discover())
        op = operation(8, 'LdCtrlTaskCtrl1', {'LsmIdx': APP_REF})

        run(flow._ld_task(op, attributes(op)))

        assert ('event', 8) in context.calls and context.flows[-1] is flow
        assert flow.report['state_waits'][-1]['expected'] == 2

    def test_a_response_state_that_is_not_loading_is_refused(self):
        context = ObjectContext({0: 0, 1: 1, 3: 2})

        async def event(engine_flow, op):
            return b'\x01'
        context.event = event
        flow = workflow(archive_context=context)
        run(flow.discover())
        op = operation(8, 'LdCtrlTaskCtrl1', {'LsmIdx': APP_REF})

        with pytest.raises(SimulationError):
            run(flow._ld_task(op, attributes(op)))


def state_op(name, ref=APP_REF, index=1, **more):
    attrs = {'LsmIdx': ref} | more
    return operation(index, name, attrs)


class TestLdState:
    @staticmethod
    def flow_for(adapter=None, **options):
        flow = connected(adapter, **options)
        flow.adapter.requests.clear()
        flow.index = 1
        return flow

    @pytest.mark.parametrize('name, code, state', [('LdCtrlUnload', 4, 0), ('LdCtrlLoad', 1, 2),
                                                   ('LdCtrlLoadCompleted', 2, 1)])
    def test_the_load_event_is_sent_to_the_object_and_the_state_awaited(self, name, code, state):
        flow = self.flow_for()
        op = state_op(name)

        run(flow._ld_state(op, attributes(op)))

        event = flow.adapter.of('LoadEvent')[0]
        assert (event['object_index'], event['property_id'], event['start_index'], event['count']) == (APP, 5, 1, 1)
        assert event['data'][0] == code and len(event['data']) == 10
        assert flow.report['state_waits'][-1]['expected'] == state

    def test_an_absolute_segment_waits_for_the_loading_state(self):
        flow = self.flow_for()
        op = state_op('LdCtrlAbsSegment', Address=256, Size=16, SegType=0, Access=0, MemType=1, SegFlags=0)

        run(flow._ld_state(op, attributes(op)))

        assert flow.report['state_waits'][-1]['expected'] == 2 and flow.adapter.of('LoadEvent')[0]['data'][0] == 3

    def test_the_planned_event_must_equal_the_encoded_one(self):
        flow = self.flow_for()
        op = state_op('LdCtrlLoad')
        op['load_event']['data_hex'] = '02' + '00' * 9

        with pytest.raises(SimulationError):
            run(flow._ld_state(op, attributes(op)))

        assert not flow.adapter.of('LoadEvent')

    def test_an_unload_is_awaited_through_the_unloading_state_and_forgets_the_allocation(self):
        flow = self.flow_for()
        flow.adapter.hook = event_hook(APP, 4, [4, 0])
        flow.allocations[APP] = (0x2000, 4, bytes(4))
        flow.allocations[TABLE] = (0x1000, 4, bytes(4))
        op = state_op('LdCtrlUnload')

        run(flow._ld_state(op, attributes(op)))

        assert flow.report['state_waits'][-1]['observed'] == ['04', '04', '00']
        assert list(flow.allocations) == [TABLE]

    def test_a_load_completion_is_awaited_through_the_completing_state(self):
        flow = self.flow_for()
        flow.adapter.hook = event_hook(APP, 5, [5, 1])
        op = state_op('LdCtrlLoadCompleted')

        run(flow._ld_state(op, attributes(op)))

        assert flow.report['state_waits'][-1]['observed'] == ['05', '05', '01']

    def test_the_unloading_state_is_not_allowed_while_loading(self):
        flow = self.flow_for()
        flow.adapter.hook = event_hook(APP, 4, [4])
        op = state_op('LdCtrlLoad')

        with pytest.raises(SimulationError):
            run(flow._ld_state(op, attributes(op)))

    def test_the_completing_state_is_not_allowed_while_unloading(self):
        flow = self.flow_for()
        flow.adapter.hook = event_hook(APP, 5, [5])
        op = state_op('LdCtrlUnload')

        with pytest.raises(SimulationError):
            run(flow._ld_state(op, attributes(op)))

    def test_a_load_or_completion_keeps_the_allocation(self):
        flow = self.flow_for()
        flow.allocations[APP] = (0x2000, 4, bytes(4))

        for name in ('LdCtrlLoad', 'LdCtrlLoadCompleted'):
            op = state_op(name)
            run(flow._ld_state(op, attributes(op)))

        assert APP in flow.allocations

    def test_a_relative_segment_records_its_allocation(self):
        flow = self.flow_for()
        op = state_op('LdCtrlRelSegment', Size=8, Mode=0, Fill=0)

        run(flow._ld_state(op, attributes(op)))

        assert flow.allocations[APP] == (0x2000, 8, bytes.fromhex('00002000'))

    def test_the_completion_verifies_the_transfers_of_its_object_first(self):
        flow = self.flow_for(memory_flow(bytes_at(0x2000, 'aabb')).adapter)
        flow.transfers = [(APP, bytes(4), [write_request(0x2000, 'aabb')]),
                          (TABLE, bytes(4), [write_request(0x1000, 'ffff')])]
        op = state_op('LdCtrlLoadCompleted')

        run(flow._ld_state(op, attributes(op)))

        reads = flow.adapter.of('MemoryRead')
        assert [r['address'] for r in reads] == [0x2000]
        assert flow.adapter.services().index('MemoryRead') < flow.adapter.services().index('LoadEvent')

    def test_a_transfer_that_the_device_lost_stops_the_completion(self):
        flow = self.flow_for()
        flow.transfers = [(APP, bytes(4), [write_request(0x2000, 'aabb')])]
        op = state_op('LdCtrlLoadCompleted')

        with pytest.raises(SimulationError):
            run(flow._ld_state(op, attributes(op)))

        assert not flow.adapter.of('LoadEvent')

    def test_another_event_does_not_verify_transfers(self):
        flow = self.flow_for()
        flow.transfers = [(APP, bytes(4), [write_request(0x2000, 'aabb')])]
        op = state_op('LdCtrlLoad')

        run(flow._ld_state(op, attributes(op)))

        assert not flow.adapter.of('MemoryRead')

    def test_a_context_loads_its_data_before_the_completion_event(self):
        context = ObjectContext({0: 0, 1: 1, 3: 2})
        adapter = standard_device()
        adapter.props[APP, 5] = b'\x01'
        flow = workflow(adapter, archive_context=context)
        run(flow.discover())
        context.calls.clear()
        op = state_op('LdCtrlLoadCompleted', index=9)

        async def event(engine_flow, operation_):
            context.calls.append(('event', operation_['index']))
            return b'\x01'
        context.event = event
        flow.index = 9

        run(flow._ld_state(op, attributes(op)))

        assert context.calls == [('load_data', 9), ('event', 9)]
        assert not adapter.of('LoadEvent')

    def test_a_context_sends_the_other_events_itself_and_loads_no_data(self):
        context = ObjectContext({0: 0, 1: 1, 3: 2})
        adapter = standard_device()
        adapter.props[APP, 5] = b'\x02'
        flow = workflow(adapter, archive_context=context)
        run(flow.discover())
        context.calls.clear()
        context.flows.clear()
        op = state_op('LdCtrlLoad', index=4)

        run(flow._ld_state(op, attributes(op)))

        assert context.calls == [('event', 4)] and not adapter.of('LoadEvent')
        assert context.flows == [flow]

    def test_a_context_gets_the_workflow_for_the_data_of_the_completion(self):
        context = ObjectContext({0: 0, 1: 1, 3: 2})
        flow = workflow(standard_device(), archive_context=context)
        run(flow.discover())
        context.flows.clear()
        context.event_state = b'\x01'
        op = state_op('LdCtrlLoadCompleted', index=9)
        flow.index = 9

        run(flow._ld_state(op, attributes(op)))

        assert context.flows == [flow, flow]

    def test_a_load_event_of_a_context_is_not_awaited_through_the_completing_state(self):
        context = ObjectContext({0: 0, 1: 1, 3: 2})
        adapter = standard_device()
        flow = workflow(adapter, archive_context=context)
        run(flow.discover())
        adapter.props[APP, 5] = b'\x02'

        async def event(engine_flow, op):
            return b'\x05'
        context.event = event
        op = state_op('LdCtrlLoad', index=4)

        with pytest.raises(SimulationError):
            run(flow._ld_state(op, attributes(op)))

    def test_the_completing_state_is_not_allowed_while_loading(self):
        flow = self.flow_for()
        flow.adapter.hook = event_hook(APP, 5, [5, 2])
        op = state_op('LdCtrlLoad')

        with pytest.raises(SimulationError):
            run(flow._ld_state(op, attributes(op)))

    def test_the_memory_control_table_of_a_device_that_owns_the_crc_is_captured_at_the_completion(self):
        adapter = standard_device()
        adapter.descriptions[APP, 27] = description(APP, 27, pdt=24, writable=True, max_count=2)
        adapter.props[APP, 27] = mcb_element()
        value = contract(mcb_crc_owner='device_on_loaded')
        value['properties'][APP_REF, 27] = {'pdt': 24, 'width': 8}
        flow = self.flow_for(adapter, contract_value=value)
        flow.allocations[APP] = (0x2000, 4, bytes.fromhex('00002000'))
        op = state_op('LdCtrlLoadCompleted')

        run(flow._ld_state(op, attributes(op)))

        assert APP in flow.mcb_stamps

    @pytest.mark.parametrize('owner, described', [('host', True), ('device_on_loaded', False)])
    def test_no_table_is_captured_for_another_owner_or_without_description(self, owner, described):
        adapter = standard_device()
        adapter.descriptions[APP, 27] = description(APP, 27, pdt=24, writable=True, max_count=2)
        adapter.props[APP, 27] = mcb_element()
        value = contract(mcb_crc_owner=owner)
        if described:
            value['properties'][APP_REF, 27] = {'pdt': 24, 'width': 8}
        flow = self.flow_for(adapter, contract_value=value)
        op = state_op('LdCtrlLoadCompleted')

        run(flow._ld_state(op, attributes(op)))

        assert flow.mcb_stamps == {}

    def test_a_load_does_not_capture_the_table(self):
        adapter = standard_device()
        adapter.descriptions[APP, 27] = description(APP, 27, pdt=24, writable=True, max_count=2)
        adapter.props[APP, 27] = mcb_element()
        value = contract(mcb_crc_owner='device_on_loaded')
        value['properties'][APP_REF, 27] = {'pdt': 24, 'width': 8}
        flow = self.flow_for(adapter, contract_value=value)
        op = state_op('LdCtrlLoad')

        run(flow._ld_state(op, attributes(op)))

        assert flow.mcb_stamps == {}


REF_2000 = bytes.fromhex('00002000')


class TestRelativeAllocation:
    @staticmethod
    def flow_for(reference='00002000', **options):
        flow = connected(**options)
        flow.adapter.props[APP, 7] = bytes.fromhex(reference)
        return flow

    @staticmethod
    def attrs(size=8, mode=0, ref=APP_REF):
        return {'LsmIdx': str(ref), 'Size': str(size), 'Mode': str(mode), 'Fill': '0'}

    def test_the_base_is_read_and_recorded(self):
        flow = self.flow_for()

        run(flow._relative_allocation(APP, self.attrs()))

        assert flow.allocations[APP] == (0x2000, 8, bytes.fromhex('00002000'))

    @pytest.mark.parametrize('reference', ['00000000', '00100000', '00200000'], ids=safe_id)
    def test_a_base_outside_the_memory_is_refused(self, reference):
        flow = self.flow_for(reference)

        with pytest.raises(SimulationError):
            run(flow._relative_allocation(APP, self.attrs()))

        assert flow.allocations == {}

    def test_a_base_at_the_end_of_the_memory_is_refused_even_for_an_empty_allocation(self):
        flow = self.flow_for('00100000')

        with pytest.raises(SimulationError):
            run(flow._relative_allocation(APP, self.attrs(size=0)))

    @pytest.mark.parametrize('reference', ['00000001', '000fffff'])
    def test_the_bounds_of_the_base_are_accepted(self, reference):
        flow = self.flow_for(reference)

        run(flow._relative_allocation(APP, self.attrs(size=1)))

    @pytest.mark.parametrize('size, accepted', [(0x100000 - 0x2000, True), (0x100000 - 0x2000 + 1, False)])
    def test_the_allocation_must_end_inside_the_memory(self, size, accepted):
        flow = self.flow_for()

        if accepted:
            run(flow._relative_allocation(APP, self.attrs(size=size)))
        else:
            with pytest.raises(SimulationError):
                run(flow._relative_allocation(APP, self.attrs(size=size)))

    @pytest.mark.parametrize('base, accepted', [(0x2000 + 8, True), (0x2000 - 8, True), (0x2000 + 7, False),
                                                (0x2000 - 7, False), (0x2000, False)])
    def test_an_allocation_may_not_overlap_another_object(self, base, accepted):
        flow = self.flow_for(base.to_bytes(4, 'big').hex())
        flow.allocations[TABLE] = (0x2000, 8, bytes(4))

        if accepted:
            run(flow._relative_allocation(APP, self.attrs()))
        else:
            with pytest.raises(SimulationError):
                run(flow._relative_allocation(APP, self.attrs()))

    def test_an_allocation_that_the_object_still_holds_overlaps_in_a_restore(self):
        flow = self.flow_for()
        flow.allocations[APP] = (0x2000, 8, bytes(4))

        with pytest.raises(SimulationError):
            run(flow._relative_allocation(APP, self.attrs()))

    def test_the_old_allocation_of_the_object_itself_is_ignored_in_a_partial_job(self):
        flow = self.flow_for(partial_context=object())
        flow.allocations[APP] = (0x2000, 8, bytes(4))
        flow.partial_baseline[APP] = {'reference': REF_2000, 'requests': [write_request(0x2000, '00' * 8)]}

        run(flow._relative_allocation(APP, self.attrs()))

    def test_another_object_still_overlaps_in_a_partial_job(self):
        flow = self.flow_for(partial_context=object())
        flow.allocations[TABLE] = (0x2000, 8, bytes(4))
        flow.partial_baseline[APP] = {'reference': REF_2000, 'requests': [write_request(0x2000, '00' * 8)]}

        with pytest.raises(SimulationError):
            run(flow._relative_allocation(APP, self.attrs()))

    @staticmethod
    def partial(reference='00002000', data='00' * 8, **options):
        flow = TestRelativeAllocation.flow_for(partial_context=object(), **options)
        flow.partial_baseline[APP] = {'reference': bytes.fromhex(reference), 'requests': [write_request(0x2000, data)]}
        return flow

    def test_a_partial_job_keeps_the_allocation_and_verifies_the_baseline(self):
        flow = self.partial()

        run(flow._relative_allocation(APP, self.attrs()))

        assert flow.allocations[APP][:2] == (0x2000, 8)
        assert [(r['address'], r['count']) for r in flow.adapter.of('MemoryRead')] == [(0x2000, 8)]

    def test_a_partial_job_refuses_a_relocated_allocation(self):
        flow = self.partial(reference='00003000')

        with pytest.raises(SimulationError):
            run(flow._relative_allocation(APP, self.attrs()))

    def test_a_partial_job_refuses_a_filling_allocation(self):
        flow = self.partial()

        with pytest.raises(SimulationError):
            run(flow._relative_allocation(APP, self.attrs(mode=1)))

    def test_a_partial_job_refuses_another_size(self):
        flow = self.partial()

        with pytest.raises(SimulationError):
            run(flow._relative_allocation(APP, self.attrs(size=7)))

    def test_a_partial_job_refuses_a_baseline_that_the_device_no_longer_holds(self):
        flow = self.partial(data='ff' * 8)

        with pytest.raises(SimulationError):
            run(flow._relative_allocation(APP, self.attrs()))

    def test_the_size_is_the_sum_of_all_baseline_requests(self):
        flow = TestRelativeAllocation.flow_for(partial_context=object())
        flow.partial_baseline[APP] = {'reference': bytes.fromhex('00002000'),
                                      'requests': [write_request(0x2000, '00' * 5), write_request(0x2005, '00' * 3)]}

        run(flow._relative_allocation(APP, self.attrs()))

    def test_a_table_rebuild_may_change_the_allocation(self):
        flow = self.partial(reference='00003000')
        flow.image['table_configuration'] = {'x': 1}

        run(flow._relative_allocation(APP, self.attrs(ref=TABLE, mode=1, size=7)))

        assert flow.allocations[APP][:2] == (0x2000, 7)
        assert not flow.adapter.of('MemoryRead')

    @pytest.mark.parametrize('kind, accepted', [(1, True), (2, True), (9, True), (3, False), (4, False),
                                                (10, False), (0, False)])
    def test_a_table_rebuild_is_limited_to_the_object_types_of_the_tables(self, kind, accepted):
        flow = self.partial(reference='00003000')
        flow.image['table_configuration'] = {'x': 1}
        flow.contract['types'][TABLE] = kind

        if accepted:
            run(flow._relative_allocation(APP, self.attrs(ref=TABLE, mode=1, size=7)))
        else:
            with pytest.raises(SimulationError):
                run(flow._relative_allocation(APP, self.attrs(ref=TABLE, mode=1, size=7)))

    def test_a_table_rebuild_needs_a_table_object_type(self):
        flow = self.partial(reference='00003000')
        flow.image['table_configuration'] = {'x': 1}

        with pytest.raises(SimulationError):
            run(flow._relative_allocation(APP, self.attrs()))

    def test_an_object_type_of_a_table_without_table_configuration_is_no_rebuild(self):
        flow = self.partial(reference='00003000')

        with pytest.raises(SimulationError):
            run(flow._relative_allocation(APP, self.attrs(ref=TABLE)))

    def test_an_empty_table_configuration_is_no_rebuild(self):
        flow = self.partial(reference='00003000')
        flow.image['table_configuration'] = {}

        with pytest.raises(SimulationError):
            run(flow._relative_allocation(APP, self.attrs(ref=TABLE)))


REFERENCE = bytes.fromhex('00002000')


def write_rel(size=4, offset=0, data='01020304', **more):
    return operation(0, 'LdCtrlWriteRelMem', {'ObjIdx': APP_REF, 'Offset': offset, 'Size': size},
                     image_bindings=[{'offset': offset, 'size': size, 'data_hex': data, **more}],
                     target={'kind': 'runtime_table_reference'})


class TestLdWriteRelMem:
    @staticmethod
    def flow_for(size=4, **options):
        flow = memory_flow(**options)
        flow.allocations[APP] = (0x2000, size, REFERENCE)
        flow.index = 4
        return flow

    def test_the_data_is_written_to_the_allocation_and_remembered_for_the_final_check(self):
        flow = self.flow_for()
        op = write_rel()

        run(flow._ld_write_rel_mem(op, attributes(op)))

        assert flow.adapter.memory == bytes_at(0x2000, '01020304')
        assert len(flow.transfers) == 1 and flow.transfers[0][:2] == (APP, REFERENCE)
        assert [(r['address'], r['data_hex']) for r in flow.transfers[0][2]] == [(0x2000, '01020304')]
        assert flow.report['bytes_verified'] == 4

    def test_the_table_reference_is_read_again_before_the_transfer(self):
        flow = self.flow_for()
        op = write_rel()

        run(flow._ld_write_rel_mem(op, attributes(op)))

        services = flow.adapter.services()
        assert services.index('ReadProperty') < services.index('MemoryWrite')
        assert flow.adapter.requests[0]['property_id'] == 7

    def test_a_table_reference_that_moved_stops_the_transfer(self):
        flow = self.flow_for()
        flow.adapter.props[APP, 7] = bytes.fromhex('00009000')
        op = write_rel()

        with pytest.raises(SimulationError):
            run(flow._ld_write_rel_mem(op, attributes(op)))

        assert not flow.adapter.of('MemoryWrite') and flow.transfers == []

    def test_a_long_transfer_is_split_by_the_capacity(self):
        flow = self.flow_for(size=20)
        op = write_rel(size=20, data='aa' * 20)

        run(flow._ld_write_rel_mem(op, attributes(op)))

        assert [(r['address'], r['count']) for r in flow.transfers[0][2]] == [(0x2000, 12), (0x200c, 8)]

    def test_a_transfer_at_an_offset_is_written_at_the_base_plus_the_offset(self):
        flow = self.flow_for(size=8)
        op = write_rel(size=4, offset=4)

        run(flow._ld_write_rel_mem(op, attributes(op)))

        assert flow.adapter.memory == bytes_at(0x2004, '01020304')

    def test_a_transfer_beyond_the_allocation_is_refused_before_any_write(self):
        flow = self.flow_for(size=3)
        op = write_rel()

        with pytest.raises(ValueError):
            run(flow._ld_write_rel_mem(op, attributes(op)))

        assert not flow.adapter.of('MemoryWrite')

    def test_an_object_without_allocation_is_unknown(self):
        flow = self.flow_for()
        flow.allocations.clear()
        op = write_rel()

        with pytest.raises(KeyError):
            run(flow._ld_write_rel_mem(op, attributes(op)))

    def test_the_foreign_bits_of_a_masked_binding_are_kept(self):
        flow = self.flow_for(size=1)
        flow.adapter.memory = bytes_at(0x2000, '0f')
        op = write_rel(size=1, data='a5', write_mask_hex='f0')

        run(flow._ld_write_rel_mem(op, attributes(op)))

        assert flow.adapter.memory[0x2000] == 0xaf

    def test_a_write_without_verify_reports_the_option_zero(self):
        flow = self.flow_for(size=2)
        op = write_rel(size=2, data='aabb')
        op['control_state'] = {'EnableMemoryAutoVerify': True, 'EnableOptimisticWrite': True}
        op['attributes']['Verify'] = 'false'

        run(flow._ld_write_rel_mem(op, attributes(op)))

        assert flow.report['memory_write_options'][0]['option'] == 0

    def test_the_write_option_of_the_plan_is_used(self):
        flow = self.flow_for(size=2)
        flow.adapter.memory = bytes_at(0x2000, 'aabb')
        op = write_rel(size=2, data='aabb')
        op['control_state'] = {'EnableMemoryAutoVerify': False, 'EnableOptimisticWrite': True}
        op['attributes']['Verify'] = 'true'

        run(flow._ld_write_rel_mem(op, attributes(op)))

        assert flow.report['memory_write_options'][0]['option'] == 1


class TestLdWriteMem:
    @staticmethod
    def write(size=3, address=100, data='aabbcc', **more):
        return operation(0, 'LdCtrlWriteMem', {'Address': address, 'Size': size}, inline_data_hex=data, **more)

    def test_the_data_is_written_and_remembered_for_the_final_check(self):
        flow = memory_flow()
        op = self.write()

        run(flow._ld_write_mem(op, attributes(op)))

        assert flow.adapter.memory == bytes_at(100, 'aabbcc')
        assert [(r['address'], r['data_hex']) for r in flow.absolute_requests] == [(100, 'aabbcc')]

    def test_a_long_write_is_split_by_the_capacity(self):
        flow = memory_flow()
        op = self.write(size=20, data='11' * 20)

        run(flow._ld_write_mem(op, attributes(op)))

        assert [(r['address'], r['count']) for r in flow.absolute_requests] == [(100, 12), (112, 8)]

    def test_the_requests_of_several_writes_add_up(self):
        flow = memory_flow()
        for address in (100, 200):
            op = self.write(address=address)
            run(flow._ld_write_mem(op, attributes(op)))

        assert [r['address'] for r in flow.absolute_requests] == [100, 200]

    def test_the_option_of_the_plan_decides_whether_a_known_value_is_written(self):
        flow = memory_flow(bytes_at(100, 'aabbcc'))
        op = self.write()
        op['control_state'] = {'EnableMemoryAutoVerify': False, 'EnableOptimisticWrite': True}
        op['attributes']['Verify'] = 'true'

        run(flow._ld_write_mem(op, attributes(op)))

        assert not flow.adapter.of('MemoryWrite')
        assert flow.report['memory_write_options'][0] == {'address': 100, 'option': 2, 'write_skipped': True}

    def test_a_write_that_the_capacity_cannot_hold_is_refused(self):
        flow = memory_flow()
        flow.capacity = APDUCapacity(4, 16)
        op = self.write()

        with pytest.raises(APDUError):
            run(flow._ld_write_mem(op, attributes(op)))


class TestLdCompareMem:
    @staticmethod
    def compare(data='aabb', address=100, **fields):
        attrs = {'Address': address, 'Size': len(data) // 2} | fields.pop('attrs', {})
        return operation(0, 'LdCtrlCompareMem', attrs, inline_data_hex=data, **fields)

    def test_equal_memory_matches_and_is_recorded(self):
        flow = memory_flow(bytes_at(100, 'aabb'))
        flow.index = 5
        op = self.compare()

        run(flow._ld_compare_mem(op, attributes(op)))

        assert flow.report['memory_comparisons'] == [{'operation_index': 5, 'matched': True}]

    def test_a_difference_raises_a_compare_error_with_the_default_text(self):
        from knxplain.downloads.error_policy import ControlError
        flow = memory_flow(bytes_at(100, 'aabc'))
        op = self.compare()

        with pytest.raises(ControlError) as caught:
            run(flow._ld_compare_mem(op, attributes(op)))

        assert caught.value.cause == 'CompareMismatch' and caught.value.args == ('Memory comparison mismatch',)
        assert 'memory_comparisons' not in flow.report

    def test_the_text_of_the_plan_is_used_for_the_error(self):
        from knxplain.downloads.error_policy import ControlError
        flow = memory_flow(bytes_at(100, '00bb'))
        op = self.compare(error_messages={'CompareMismatch': {'text': 'custom'}})

        with pytest.raises(ControlError) as caught:
            run(flow._ld_compare_mem(op, attributes(op)))

        assert caught.value.args == ('custom',)

    def test_a_plan_with_other_messages_keeps_the_default_text(self):
        from knxplain.downloads.error_policy import ControlError
        flow = memory_flow(bytes_at(100, '00bb'))
        op = self.compare(error_messages={'Other': {'text': 'custom'}})

        with pytest.raises(ControlError) as caught:
            run(flow._ld_compare_mem(op, attributes(op)))

        assert caught.value.args == ('Memory comparison mismatch',)

    def test_a_message_entry_without_text_keeps_the_default_text(self):
        from knxplain.downloads.error_policy import ControlError
        flow = memory_flow(bytes_at(100, '00bb'))
        op = self.compare(error_messages={'CompareMismatch': {}})

        with pytest.raises(ControlError) as caught:
            run(flow._ld_compare_mem(op, attributes(op)))

        assert caught.value.args == ('Memory comparison mismatch',)

    def test_only_the_bits_of_the_mask_are_compared(self):
        flow = memory_flow(bytes_at(100, 'a5'))
        op = self.compare('af', attrs={'Mask': 'f0'})

        run(flow._ld_compare_mem(op, attributes(op)))

    def test_a_masked_bit_that_differs_is_a_mismatch(self):
        flow = memory_flow(bytes_at(100, '0f'))
        op = self.compare('bf', attrs={'Mask': 'f0'})

        with pytest.raises(ValueError):
            run(flow._ld_compare_mem(op, attributes(op)))

    def test_a_zero_mask_chunk_is_skipped_and_the_next_chunk_is_still_compared(self):
        flow = memory_flow(bytes_at(100, '11' * 20))
        flow.adapter.memory[119] = 0x22
        op = self.compare('11' * 20, attrs={'Mask': '00' * 12 + 'ff' * 8})

        with pytest.raises(ValueError):
            run(flow._ld_compare_mem(op, attributes(op)))

        assert [r['address'] for r in flow.adapter.of('MemoryRead')] == [112]

    def test_a_zero_mask_run_is_not_read(self):
        flow = memory_flow()
        op = self.compare('ffff', attrs={'Mask': '0000'})

        run(flow._ld_compare_mem(op, attributes(op)))

        assert flow.adapter.requests == []
        assert flow.report['memory_comparisons'][0]['matched'] is True

    def test_a_long_range_is_read_in_chunks_and_every_chunk_is_compared(self):
        flow = memory_flow(bytes_at(100, '11' * 20))
        flow.adapter.memory[119] = 0x22
        op = self.compare('11' * 20)

        with pytest.raises(ValueError):
            run(flow._ld_compare_mem(op, attributes(op)))

        assert len(flow.adapter.of('MemoryRead')) == 2

    def test_a_relative_comparison_reads_at_the_base_of_the_allocation(self):
        flow = memory_flow(bytes_at(0x2002, 'aabb'))
        flow.allocations[APP] = (0x2000, 8, REFERENCE)
        op = operation(0, 'LdCtrlCompareRelMem', {'ObjIdx': APP_REF, 'Offset': 2, 'Size': 2}, inline_data_hex='aabb')

        run(flow._ld_compare_mem(op, attributes(op)))

        assert flow.adapter.of('MemoryRead')[0]['address'] == 0x2002
        assert (flow.adapter.requests[0]['object_index'], flow.adapter.requests[0]['property_id']) == (APP, 7)

    def test_a_relative_comparison_stops_when_the_table_reference_moved(self):
        flow = memory_flow(bytes_at(0x2002, 'aabb'))
        flow.allocations[APP] = (0x2000, 8, bytes.fromhex('00009000'))
        op = operation(0, 'LdCtrlCompareRelMem', {'ObjIdx': APP_REF, 'Offset': 2, 'Size': 2}, inline_data_hex='aabb')

        with pytest.raises(SimulationError):
            run(flow._ld_compare_mem(op, attributes(op)))

    def test_a_relative_comparison_beyond_the_allocation_is_refused(self):
        flow = memory_flow(bytes_at(0x2002, 'aabb'))
        flow.allocations[APP] = (0x2000, 3, REFERENCE)
        op = operation(0, 'LdCtrlCompareRelMem', {'ObjIdx': APP_REF, 'Offset': 2, 'Size': 2}, inline_data_hex='aabb')

        with pytest.raises(ValueError):
            run(flow._ld_compare_mem(op, attributes(op)))

    def test_an_absolute_comparison_needs_no_allocation_or_table_reference(self):
        flow = memory_flow(bytes_at(100, 'aabb'))
        op = self.compare()

        run(flow._ld_compare_mem(op, attributes(op)))

        assert not flow.adapter.of('ReadProperty')


class TestLdWriteProp:
    @staticmethod
    def flow_for(**options):
        adapter = standard_device()
        adapter.descriptions[TABLE, 1] = description(TABLE, 1, pdt=4, writable=True)
        flow = connected(adapter, **options)
        flow.adapter.requests.clear()
        flow.index = 6
        return flow

    @staticmethod
    def write(data='0007', index=6):
        return operation(index, 'LdCtrlWriteProp', property_request=request_of(TABLE, 1), inline_data_hex=data)

    def test_the_property_is_written_and_read_back(self):
        flow = self.flow_for()
        op = self.write()

        run(flow._ld_write_prop(op, attributes(op)))

        assert flow.adapter.props[TABLE, 1] == b'\x00\x07'
        assert flow.written_properties == {(TABLE, 1, 1): b'\x00\x07'}

    def test_the_identity_stays_in_a_restore(self):
        flow = self.flow_for()
        flow.identity_write, flow.target_identity = 6, b'new'
        op = self.write()

        run(flow._ld_write_prop(op, attributes(op)))

        assert flow.identity == IDENTITY

    def test_the_identity_changes_with_the_identity_write_of_a_first_programming(self):
        flow = self.flow_for()
        flow.first_programming, flow.identity_write, flow.target_identity = True, 6, b'new'
        op = self.write()

        run(flow._ld_write_prop(op, attributes(op)))

        assert flow.identity == b'new'

    def test_another_write_of_a_first_programming_keeps_the_identity(self):
        flow = self.flow_for()
        flow.first_programming, flow.identity_write, flow.target_identity = True, 9, b'new'
        op = self.write()

        run(flow._ld_write_prop(op, attributes(op)))

        assert flow.identity == IDENTITY

    def test_a_failed_write_keeps_the_identity(self):
        flow = self.flow_for()
        flow.first_programming, flow.identity_write, flow.target_identity = True, 6, b'new'
        flow.adapter.descriptions[TABLE, 1] = description(TABLE, 1, pdt=4, writable=False)
        run(flow.describe(TABLE, 1))
        op = self.write()

        with pytest.raises(APDUError):
            run(flow._ld_write_prop(op, attributes(op)))

        assert flow.identity == IDENTITY


class TestLdCompareProp:
    @staticmethod
    def compare(data='0003', **fields):
        attrs = fields.pop('attrs', {})
        return operation(0, 'LdCtrlCompareProp', attrs, property_request=request_of(APP_REF, 1),
                         inline_data_hex=data, **fields)

    def test_an_equal_property_matches_and_is_recorded_with_the_object_of_the_device(self):
        flow = connected()
        flow.index = 6
        op = self.compare()

        run(flow._ld_compare_prop(op, attributes(op)))

        assert flow.report['partial_comparisons'] == [{'operation_index': 6, 'object_index': APP, 'property_id': 1,
                                                       'start_index': 1, 'count': 1, 'matched': True}]
        assert op['property_request']['object_index'] == APP_REF

    def test_a_difference_raises_a_compare_error_with_the_default_text(self):
        from knxplain.downloads.error_policy import ControlError
        flow = connected()
        op = self.compare('0004')

        with pytest.raises(ControlError) as caught:
            run(flow._ld_compare_prop(op, attributes(op)))

        assert caught.value.cause == 'CompareMismatch' and caught.value.args == ('Property comparison mismatch',)
        assert 'partial_comparisons' not in flow.report

    def test_the_text_of_the_plan_is_used_for_the_error(self):
        from knxplain.downloads.error_policy import ControlError
        flow = connected()
        op = self.compare('0004', error_messages={'CompareMismatch': {'text': 'custom'}})

        with pytest.raises(ControlError) as caught:
            run(flow._ld_compare_prop(op, attributes(op)))

        assert caught.value.args == ('custom',)

    def test_other_messages_keep_the_default_text(self):
        from knxplain.downloads.error_policy import ControlError
        flow = connected()
        op = self.compare('0004', error_messages={'Other': {'text': 'custom'}})

        with pytest.raises(ControlError) as caught:
            run(flow._ld_compare_prop(op, attributes(op)))

        assert caught.value.args == ('Property comparison mismatch',)

    def test_a_message_without_text_keeps_the_default_text(self):
        from knxplain.downloads.error_policy import ControlError
        flow = connected()
        op = self.compare('0004', error_messages={'CompareMismatch': {}})

        with pytest.raises(ControlError) as caught:
            run(flow._ld_compare_prop(op, attributes(op)))

        assert caught.value.args == ('Property comparison mismatch',)

    def test_only_the_bytes_of_the_mask_are_compared(self):
        flow = connected()
        op = self.compare('0099', attrs={'Mask': 'ff00'})

        run(flow._ld_compare_prop(op, attributes(op)))

    def test_a_byte_of_the_mask_that_differs_is_a_mismatch(self):
        flow = connected()
        op = self.compare('0099', attrs={'Mask': 'ffff'})

        with pytest.raises(ValueError):
            run(flow._ld_compare_prop(op, attributes(op)))

    def test_a_mask_of_another_size_is_refused(self):
        flow = connected()
        op = self.compare('0003', attrs={'Mask': 'ff'})

        with pytest.raises(APDUError):
            run(flow._ld_compare_prop(op, attributes(op)))

    def test_every_element_of_the_range_is_read_and_compared(self):
        flow = connected()
        flow.adapter.props[APP, 1] = b'\x00\x03\x00\x04'
        flow.adapter.descriptions[APP, 1] = description(APP, 1, pdt=4, max_count=2)
        run(flow.describe(APP, 1))
        op = operation(0, 'LdCtrlCompareProp', property_request=request_of(APP_REF, 1, 1, 2),
                       inline_data_hex='00030004')

        run(flow._ld_compare_prop(op, attributes(op)))

        assert flow.report['partial_comparisons'][0]['count'] == 2
        assert flow.adapter.of('ReadProperty')[-1]['count'] == 2

    def test_the_range_of_the_request_is_read(self):
        flow = connected()
        flow.adapter.props[APP, 1] = b'\x00\x03\x00\x04'
        flow.adapter.descriptions[APP, 1] = description(APP, 1, pdt=4, max_count=2)
        run(flow.describe(APP, 1))
        op = operation(0, 'LdCtrlCompareProp', property_request=request_of(APP_REF, 1, 2, 1), inline_data_hex='0004')

        run(flow._ld_compare_prop(op, attributes(op)))

        assert flow.adapter.of('ReadProperty')[-1]['start_index'] == 2


class TestLdLoadImageProp:
    @staticmethod
    def read(ref=APP_REF, pid=1, start=1, count=1):
        return operation(0, 'LdCtrlLoadImageProp', property_request=request_of(ref, pid, start, count))

    def test_the_property_is_read_and_listed_with_the_object_of_the_device(self):
        flow = connected()
        op = self.read()

        run(flow._ld_load_image_prop(op, attributes(op)))

        assert flow.report['read_image_properties'] == [{
            'object_index': APP, 'property_id': 1, 'start_index': 1, 'count': 1, 'data_hex': '0003',
            'source': 'device_read'}]

    def test_the_bytes_are_remembered_for_later_operations(self):
        flow = connected()
        op = self.read()

        run(flow._ld_load_image_prop(op, attributes(op)))

        assert flow.runtime_image.values == {(('property', APP_REF, 1), 1): b'\x00\x03'}

    def test_several_elements_are_remembered_with_their_width(self):
        flow = connected()
        flow.adapter.props[APP, 1] = b'\x00\x03\x00\x04'
        flow.adapter.descriptions[APP, 1] = description(APP, 1, pdt=4, max_count=2)
        run(flow.describe(APP, 1))
        op = self.read(count=2)

        run(flow._ld_load_image_prop(op, attributes(op)))

        assert flow.runtime_image.values == {(('property', APP_REF, 1), 1): b'\x00\x03',
                                             (('property', APP_REF, 1), 2): b'\x00\x04'}

    def test_a_property_that_the_device_does_not_hold_stops_the_read(self):
        flow = connected()
        del flow.adapter.props[APP, 1]
        op = self.read()

        with pytest.raises(PropertyReadRefused):
            run(flow._ld_load_image_prop(op, attributes(op)))

        assert flow.report['read_image_properties'] == []

    @staticmethod
    def mcb_session(owner='device_on_loaded', stamp_crc=0x1234, device_crc=0x1234):
        flow = mcb_flow(mcb_element(crc=device_crc), contract_changes={'mcb_crc_owner': owner})
        flow.mcb_stamps[APP] = {'count': 1, 'raw': mcb_element(crc=stamp_crc)}
        return flow

    def test_a_table_that_matches_its_stamp_is_accepted(self):
        flow = self.mcb_session()
        op = self.read(pid=27)

        run(flow._ld_load_image_prop(op, attributes(op)))

        assert flow.report['read_image_properties'][0]['data_hex'] == mcb_element().hex()

    def test_a_table_with_another_immutable_checksum_is_refused(self):
        flow = self.mcb_session(stamp_crc=0x9999)
        op = self.read(pid=27)

        with refused(ValueError):
            run(flow._ld_load_image_prop(op, attributes(op)))

        assert flow.report['read_image_properties'] == []

    def test_the_stamp_is_compared_from_the_offset_of_the_start_element(self):
        flow = mcb_flow(mcb_element(4, crc=1), mcb_element(6, crc=2), contract_changes={
            'mcb_crc_owner': 'device_on_loaded'})
        flow.mcb_stamps[APP] = {'count': 2, 'raw': mcb_element(4, crc=1) + mcb_element(6, crc=2)}
        op = self.read(pid=27, start=2)

        run(flow._ld_load_image_prop(op, attributes(op)))

    def test_a_stamp_of_the_second_element_that_differs_is_refused(self):
        flow = mcb_flow(mcb_element(4, crc=1), mcb_element(6, crc=2), contract_changes={
            'mcb_crc_owner': 'device_on_loaded'})
        flow.mcb_stamps[APP] = {'count': 2, 'raw': mcb_element(4, crc=1) + mcb_element(6, crc=7)}
        op = self.read(pid=27, start=2)

        with pytest.raises(ValueError):
            run(flow._ld_load_image_prop(op, attributes(op)))

    def test_only_the_elements_of_the_read_are_compared_with_the_stamp(self):
        flow = mcb_flow(mcb_element(4, crc=1), mcb_element(6, crc=2), contract_changes={
            'mcb_crc_owner': 'device_on_loaded'})
        flow.mcb_stamps[APP] = {'count': 2, 'raw': mcb_element(4, crc=1) + mcb_element(6, crc=2)}
        op = self.read(pid=27, start=1, count=1)

        run(flow._ld_load_image_prop(op, attributes(op)))

    def test_a_table_of_another_owner_is_not_compared_with_a_stamp(self):
        flow = self.mcb_session(owner='host', stamp_crc=0x9999)
        op = self.read(pid=27)

        run(flow._ld_load_image_prop(op, attributes(op)))

    def test_a_table_without_stamp_is_not_compared(self):
        flow = self.mcb_session(stamp_crc=0x9999)
        flow.mcb_stamps.clear()
        op = self.read(pid=27)

        run(flow._ld_load_image_prop(op, attributes(op)))

    def test_another_property_is_not_compared_with_a_stamp(self):
        flow = self.mcb_session(stamp_crc=0x9999)
        op = self.read(pid=1)

        run(flow._ld_load_image_prop(op, attributes(op)))


class TestLdRestart:
    @staticmethod
    def reads_of_final_check(flow):
        return [(r['object_index'], r['property_id']) for r in flow.adapter.of('ReadProperty')
                if r['property_id'] == 5]

    def test_the_final_check_runs_before_and_after_the_restart_and_the_session_is_reopened(self):
        flow = memory_flow()
        flow.index = 6

        run(flow._ld_restart(None, None))

        services = flow.adapter.services()
        restart = services.index('Restart')
        assert services[restart + 1:restart + 3] == ['Connect', 'Identity']
        assert services.count('Restart') == services.count('Connect') == 1
        assert self.reads_of_final_check(flow).count((APP, 5)) >= 2
        assert [r['property_id'] for r in flow.adapter.requests[:restart]] == [5, 5]

    def test_an_explicit_reconnect_ends_after_the_restart(self):
        flow = memory_flow()
        flow.index = 6
        flow.explicit_reconnects = {6}

        run(flow._ld_restart(None, None))

        assert flow.adapter.services()[-1] == 'Restart' and 'Connect' not in flow.adapter.services()

    def test_the_reconnect_of_another_index_does_not_apply(self):
        flow = memory_flow()
        flow.index = 6
        flow.explicit_reconnects = {5}

        run(flow._ld_restart(None, None))

        assert 'Connect' in flow.adapter.services()

    def test_a_failed_first_final_check_sends_no_restart(self):
        flow = memory_flow()
        flow.adapter.props[APP, 5] = b'\x00'

        with pytest.raises(SimulationError):
            run(flow._ld_restart(None, None))

        assert 'Restart' not in flow.adapter.services()

    def test_the_second_final_check_must_pass_too(self):
        flow = memory_flow()
        flow.index = 6
        flow.adapter.hook = lambda r: (
            b'\x00' if r['service'] == 'ReadProperty' and (r['object_index'], r['property_id']) == (APP, 5)
            and 'Restart' in flow.adapter.services() and flow.adapter.services().count('Description') > 7 else None)

        with pytest.raises(SimulationError):
            run(flow._ld_restart(None, None))

    def test_the_reconnect_authorizes_the_session_when_the_adapter_offers_it(self):
        adapter = standard_device()
        adapter.free_authorize, adapter.authorize_level = True, 15
        flow = connected(adapter)
        flow.adapter.requests.clear()
        flow.index = 6

        run(flow._ld_restart(None, None))

        services = adapter.services()
        assert services[services.index('Identity') + 1] == 'Authorize'

    @pytest.mark.parametrize('service', ['Restart', 'Connect'])
    def test_an_answer_with_data_to_a_restart_or_reconnect_is_refused(self, service):
        flow = memory_flow()
        flow.index = 6
        flow.adapter.tamper = lambda response: response.update(data=b'x') if response['service'] == service else None

        with pytest.raises(SimulationError):
            run(flow._ld_restart(None, None))

    def test_the_identity_after_the_restart_must_be_the_one_of_the_workflow(self):
        flow = memory_flow()
        flow.index = 6
        flow.adapter.hook = lambda r: bytes(7) if r['service'] == 'Identity' else None

        with pytest.raises(SimulationError):
            run(flow._ld_restart(None, None))

        assert 'Description' not in flow.adapter.services()

    def test_the_reconnect_establishes_the_verify_mode(self):
        flow = memory_flow()
        flow.index = 6

        run(flow._ld_restart(None, None))

        assert len(flow.report['verify_mode_checks']) == 1

    def test_the_operation_table_maps_every_handler(self):
        assert set(DownloadWorkflow._OPERATIONS) == {
            'LdCtrlConnect', 'LdCtrlDisconnect', 'LdCtrlProgressText', 'LdCtrlDelay', 'LdCtrlMapError',
            'LdCtrlClearCachedObjectTypes', 'LdCtrlDeclarePropDesc', 'LdCtrlLoadImageMem', 'LdCtrlLoadImageRelMem',
            'LdCtrlUnload', 'LdCtrlLoad', 'LdCtrlRelSegment', 'LdCtrlLoadCompleted', 'LdCtrlAbsSegment',
            'LdCtrlWriteRelMem', 'LdCtrlWriteMem', 'LdCtrlCompareMem', 'LdCtrlCompareRelMem', 'LdCtrlWriteProp',
            'LdCtrlCompareProp', 'LdCtrlLoadImageProp', 'LdCtrlRestart'}

    @pytest.mark.parametrize('name, handler', [
        ('LdCtrlLoadImageRelMem', '_ld_load_image_mem'), ('LdCtrlLoadImageMem', '_ld_load_image_mem'),
        ('LdCtrlUnload', '_ld_state'), ('LdCtrlLoad', '_ld_state'), ('LdCtrlRelSegment', '_ld_state'),
        ('LdCtrlLoadCompleted', '_ld_state'), ('LdCtrlAbsSegment', '_ld_state'),
        ('LdCtrlCompareMem', '_ld_compare_mem'), ('LdCtrlCompareRelMem', '_ld_compare_mem'),
        ('LdCtrlConnect', '_ld_connect'), ('LdCtrlRestart', '_ld_restart'), ('LdCtrlDelay', '_ld_delay')])
    def test_each_operation_name_uses_its_handler(self, name, handler):
        assert DownloadWorkflow._OPERATIONS[name] is getattr(DownloadWorkflow, handler)
