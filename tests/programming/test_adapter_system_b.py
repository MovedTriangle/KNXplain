"""The real System B boundary over a fake tunnel in memory: what it sends, what it refuses and what it journals.

Each refusal of a write is checked together with the telegrams that the fake tunnel received.
"""
import hashlib

import pytest
from xknx.telegram import apci
from xknx.telegram.apci import ReturnCode

from configuration.conftest import refused
from downloads.ids import safe_id
from knxplain.downloads.engine import SimulationError
from knxplain.programming.adapter import system_b as module
from knxplain.programming.adapter.system_b import RealSystemBAdapter, RealSystemBExecution
from knxplain.transport.apdu import APDUCapacity, APDUError
from programming.adapter_data import (ADDRESS, APPLICATION, ARCHIVE_SHA, IDENTITY_B, IO_LIST, LOAD, LOCAL, PROGRAM,
                                      SERIAL, UNLOAD, Job, Tunnel, plan_operation, property_op, run,
                                      system_b_operations)
from simulation.systemb_data import fake_app

WRITES = (apci.PropertyValueWrite, apci.MemoryWrite, apci.UserMemoryWrite, apci.Restart)


def build(job=None, tunnel=None, *, allow_mutations=True, validated=True, journal=None, **options):
    job, tunnel, entries = job or Job(), tunnel or Tunnel(), []
    adapter = RealSystemBAdapter(tunnel, job, gateway='gw', journal=journal or entries.append,
                                 allow_mutations=allow_mutations, **options)
    adapter.validated = validated
    return adapter, tunnel, entries


def call(adapter, service, **fields):
    return run(adapter.exchange({'service': service, **fields}))


def connected(job=None, tunnel=None, **options):
    adapter, tunnel, journal = build(job, tunnel, **options)
    call(adapter, 'Connect')
    return adapter, tunnel, journal


def read(adapter, obj, pid, start=1, count=1):
    return call(adapter, 'ReadProperty', object_index=obj, property_id=pid, start_index=start, count=count)


def read_io_list(adapter, total=len(IO_LIST)):
    read(adapter, 0, 71, start=0)
    for start in range(1, total + 1, 4):
        read(adapter, 0, 71, start=start, count=min(4, total + 1 - start))


def mapped(job=None, tunnel=None, **options):
    """Connected, and the object list and the segment base of the application object are read."""
    adapter, tunnel, journal = connected(job, tunnel, **options)
    read_io_list(adapter)
    read(adapter, APPLICATION, 7)
    return adapter, tunnel, journal


def load_event(adapter, data=UNLOAD, obj=APPLICATION, pid=5, start=1, count=1):
    return call(adapter, 'LoadEvent', object_index=obj, property_id=pid, start_index=start, count=count, data=data)


def write_property(adapter, pid, start, data, *, obj=APPLICATION, count=1):
    return call(adapter, 'WriteProperty', object_index=obj, property_id=pid, start_index=start, count=count, data=data)


def write_memory(adapter, address, data, service='MemoryWrite'):
    return call(adapter, service, address=address, count=len(data), data=data)


def set_device_control(adapter, old=b'\x00', new=b'\x04'):
    adapter.xknx.values[0, 14] = old
    read(adapter, 0, 14)
    return write_property(adapter, 14, 1, new, obj=0)


def writes(tunnel):
    return [p for p in tunnel.sent if type(p) in WRITES]


class TestSession:
    def test_the_journal_starts_with_an_empty_intent(self):
        _, tunnel, journal = build()

        assert journal == [{'address': ADDRESS, 'serial_number': SERIAL, 'archive_sha256': ARCHIVE_SHA, 'gateway': 'gw',
                            'local_address': LOCAL, 'mutations': [], 'restart_attempted': False,
                            'restart_dispatched': False, 'state_uncertain': False}]
        assert tunnel.sent == [] and tunnel.opened == []

    def test_an_adapter_without_approval_of_mutations_is_read_only_by_default(self):
        adapter = RealSystemBAdapter(Tunnel(), Job(), gateway='gw', journal=lambda entry: None)

        assert adapter.allow_mutations is False and adapter.capacity == APDUCapacity(16, 16)

    def test_connect_opens_one_connection_to_the_address_of_the_image(self):
        adapter, tunnel, _ = build()

        response = call(adapter, 'Connect', note=1)

        assert response == {'service': 'Connect', 'note': 1, 'data': b''} and tunnel.opened == [ADDRESS]

    def test_a_second_connect_is_refused(self):
        adapter, tunnel, _ = connected()

        with pytest.raises(SimulationError):
            call(adapter, 'Connect')

        assert tunnel.opened == [ADDRESS] and adapter.failed

    def test_disconnect_leaves_the_connection_and_forgets_what_was_read(self):
        adapter, tunnel, _ = mapped()

        response = call(adapter, 'Disconnect', note=1)

        assert response == {'service': 'Disconnect', 'note': 1, 'data': b''} and tunnel.left == 1
        assert adapter.connection is None and adapter.manager_context is None
        assert adapter.mapping == {} and adapter.bases == {} and not adapter.io_list_matches

    def test_disconnect_without_a_connection_is_accepted(self):
        adapter, tunnel, _ = build()

        call(adapter, 'Disconnect')

        assert tunnel.left == 0

    def test_disconnect_still_works_after_a_failure_and_after_close(self):
        adapter, tunnel, _ = connected()
        with pytest.raises(SimulationError):
            call(adapter, 'Reset')
        adapter.close()

        call(adapter, 'Disconnect')

        assert tunnel.left == 1

    def test_a_request_without_a_connection_is_refused(self):
        adapter, tunnel, _ = build()

        with pytest.raises(SimulationError):
            call(adapter, 'MemoryRead', address=256, count=1)

        assert tunnel.sent == []

    @pytest.mark.parametrize('spoil', [
        lambda a, t: a.close(),
        lambda a, t: setattr(a, 'validated', False),
        lambda a, t: setattr(t.connection_manager, 'connected_since', 'epoch-2'),
        lambda a, t: setattr(t, 'current_address', '1.1.254'),
        lambda a, t: setattr(a.context, 'allowed', False),
        lambda a, t: setattr(a, 'failed', True),
    ], ids=['closed', 'unvalidated', 'new-tunnel-session', 'new-local-address', 'approval-withdrawn', 'failed-before'])
    def test_a_broken_session_sends_nothing_and_stays_failed(self, spoil):
        adapter, tunnel, journal = mapped()
        sent = len(tunnel.sent)
        spoil(adapter, tunnel)

        with (pytest.raises(SimulationError) if adapter.context.allowed else refused()):
            load_event(adapter)

        assert len(tunnel.sent) == sent and journal[-1]['mutations'] == [] and adapter.failed

    def test_a_tunnel_that_was_not_connected_at_construction_is_refused(self):
        tunnel = Tunnel()
        tunnel.connection_manager.connected_since = None
        adapter, _, _ = build(tunnel=tunnel)

        with pytest.raises(SimulationError):
            call(adapter, 'Connect')

        assert tunnel.opened == []

    def test_an_interrupted_exchange_also_fails_the_adapter(self):
        adapter, tunnel, _ = connected()

        def interrupt(payload):
            raise KeyboardInterrupt

        tunnel.override = interrupt
        with pytest.raises(KeyboardInterrupt):
            read(adapter, 0, 71, start=0)

        assert adapter.failed

    @pytest.mark.parametrize('service', ['Reset', 'MasterReset', 'IndividualAddressWrite'])
    def test_an_unsupported_service_sends_nothing(self, service):
        adapter, tunnel, _ = connected()

        with pytest.raises(SimulationError):
            call(adapter, service)

        assert tunnel.sent == []


class TestReading:
    def test_a_memory_read_returns_both_telegrams(self):
        adapter, tunnel, _ = connected()

        response = call(adapter, 'MemoryRead', address=0x0203, count=2)

        assert response == {'service': 'MemoryRead', 'address': 0x0203, 'count': 2, 'data': b'',
                            '_apdu': {'request_hex': '02020203', 'response_hex': '024202030000'}}
        assert [type(p) for p in tunnel.sent] == [apci.MemoryRead]

    @pytest.mark.parametrize('request_fields', [
        ('UserMemoryRead', (('address', 0x10000), ('count', 1))),
        ('Description', (('object_index', 0), ('property_id', 71))),
        ('SecurityModeRead', ()),
    ], ids=['user-memory', 'description', 'security-mode'])
    def test_every_read_service_reaches_the_device_once(self, request_fields):
        service, fields = request_fields
        adapter, tunnel, journal = connected(allow_mutations=False)
        replies = {apci.UserMemoryRead: lambda p: apci.UserMemoryResponse(address=p.address, data=b'\0'),
                   apci.FunctionPropertyExtStateRead: lambda p: apci.FunctionPropertyExtStateResponse(
                       interface_object_type=17, object_instance=1, property_id=51, return_code=ReturnCode.E_SUCCESS,
                       data=b'\0')}
        tunnel.override = lambda p: replies[type(p)](p) if type(p) in replies else None

        response = call(adapter, service, **dict(fields))

        assert response['_apdu']['response_hex'] and len(tunnel.sent) == 1 and len(journal) == 1

    def test_authorize_uses_only_the_free_key(self):
        adapter, tunnel, _ = connected()

        response = call(adapter, 'Authorize', key=0x12345678)

        assert response['data'] == b'\x03' and [p.key for p in tunnel.sent] == [0xFFFFFFFF]

    def test_a_response_of_another_device_is_refused(self):
        adapter, tunnel, _ = connected()
        tunnel.source = '1.1.8'

        with pytest.raises(SimulationError):
            call(adapter, 'MemoryRead', address=256, count=1)

        assert adapter.failed

    def test_a_response_of_another_service_is_refused(self):
        adapter, tunnel, _ = connected()
        tunnel.override = lambda p: apci.AuthorizeResponse(level=0)

        with pytest.raises(SimulationError):
            call(adapter, 'MemoryRead', address=256, count=1)

    def test_a_request_is_limited_to_the_apdu_length_of_16(self):
        adapter, tunnel, _ = connected()
        call(adapter, 'MemoryRead', address=256, count=12)
        with pytest.raises(APDUError):
            write_memory(adapter, 256, bytes(13))

        assert len(tunnel.sent) == 1

    def test_a_codec_disagreement_sends_nothing(self, monkeypatch):
        adapter, tunnel, _ = connected()
        monkeypatch.setattr(apci.APCI, 'from_knx', staticmethod(lambda raw: apci.MemoryRead(address=1, count=1)))

        with pytest.raises(SimulationError):
            call(adapter, 'MemoryRead', address=256, count=1)

        assert tunnel.sent == []


class TestIdentity:
    def test_mask_serial_number_and_program_are_read_and_returned(self):
        adapter, tunnel, _ = connected()

        response = call(adapter, 'Identity')

        assert response == {'service': 'Identity', 'data': IDENTITY_B}
        assert [(type(p).__name__, getattr(p, 'object_index', None), getattr(p, 'property_id', None),
                 getattr(p, 'start_index', None), getattr(p, 'count', None)) for p in tunnel.sent] == [
            ('DeviceDescriptorRead', None, None, None, None), ('PropertyValueRead', 0, 11, 1, 1),
            ('PropertyValueRead', APPLICATION, 13, 1, 1)]
        assert tunnel.sent[0].descriptor == 0

    @pytest.mark.parametrize('descriptor,value', [(1, 0x07B0), (0, 0x0705)], ids=['descriptor', 'mask'])
    def test_another_mask_is_refused_before_anything_else_is_read(self, descriptor, value):
        reply = apci.DeviceDescriptorResponse(descriptor=descriptor, value=value)
        adapter, tunnel, _ = connected()
        tunnel.override = lambda p: reply if type(p) is apci.DeviceDescriptorRead else None

        with pytest.raises(SimulationError):
            call(adapter, 'Identity')

        assert len(tunnel.sent) == 1

    @pytest.mark.parametrize('pid,field,value', [
        (11, 'object_index', 1), (11, 'property_id', 12), (11, 'start_index', 2), (11, 'count', 2),
        (11, 'data', bytes(6)),
        (13, 'object_index', 4), (13, 'property_id', 14), (13, 'start_index', 2), (13, 'count', 2),
        (13, 'data', bytes(5)),
    ], ids=safe_id)
    def test_a_wrong_serial_number_or_program_answer_is_refused(self, pid, field, value):
        adapter, tunnel, _ = connected()

        def answer(payload):
            if type(payload) is apci.PropertyValueRead and payload.property_id == pid:
                reply = tunnel.answer(payload)
                setattr(reply, field, value)
                return reply

        tunnel.override = answer
        with pytest.raises(SimulationError):
            call(adapter, 'Identity')

    @pytest.mark.parametrize('app_object', [None, '5'], ids=['missing', 'text'])
    def test_a_reading_without_an_application_object_is_refused(self, app_object):
        snapshot = {'io_list': IO_LIST} if app_object is None else {'application_object': app_object}
        adapter, tunnel, _ = connected(Job(snapshot=snapshot))

        with pytest.raises(SimulationError):
            call(adapter, 'Identity')

        assert len(tunnel.sent) == 2


class TestObjectList:
    def test_the_complete_list_maps_the_profile_references_to_runtime_objects(self):
        adapter, _, _ = connected()

        read_io_list(adapter)

        assert adapter.mapping == {0: 0, 4: APPLICATION} and adapter.io_list_matches
        assert adapter.io_list == dict(enumerate(IO_LIST, 1))

    def test_a_part_of_the_list_maps_nothing(self):
        adapter, _, _ = connected()

        read(adapter, 0, 71, start=0)
        read(adapter, 0, 71, start=1, count=4)

        assert adapter.mapping == {} and not adapter.io_list_matches

    def test_a_list_without_its_count_maps_nothing(self):
        adapter, _, _ = connected()

        read(adapter, 0, 71, start=1, count=4)
        read(adapter, 0, 71, start=5, count=2)

        assert not adapter.io_list_matches

    def test_another_object_count_drops_the_list_read_before(self):
        adapter, tunnel, _ = mapped()
        tunnel.io_list = IO_LIST + [8]

        read(adapter, 0, 71, start=0)

        assert adapter.io_count == 7 and adapter.io_list == {} and adapter.mapping == {}
        assert not adapter.io_list_matches

    def test_the_same_object_count_keeps_the_list(self):
        adapter, _, _ = mapped()

        read(adapter, 0, 71, start=0)

        assert adapter.mapping == {0: 0, 4: APPLICATION} and adapter.io_list_matches

    @pytest.mark.parametrize('recorded,source', [
        (None, 'The object list of the device is not'),
        ((0, 1, 2, 9, 3, 11), 'differs from the reading'),
    ], ids=['outdated-reading', 'another-list'])
    def test_a_list_that_the_reading_does_not_confirm_is_refused(self, recorded, source):
        snapshot = {'application_object': APPLICATION} | ({'io_list': list(recorded)} if recorded else {})
        adapter, tunnel, _ = connected(Job(snapshot=snapshot))

        with refused() as caught:
            read_io_list(adapter)

        expected = module.outdated_reading() if recorded is None else module.object_list_changed()
        assert caught.value.args[0].source == expected.source
        assert adapter.mapping == {} and adapter.failed and writes(tunnel) == []

    def test_another_property_71_than_the_one_of_object_0_is_no_object_list(self):
        adapter, _, _ = connected(Job(snapshot={}))

        read(adapter, 1, 71, start=1)

        assert adapter.mapping == {}

    @staticmethod
    def scan(kinds, *, source='object_type_scan', total=None):
        """Reads the object types 0..total the way the workflow does for a device without PID_IO_LIST."""
        job = Job(snapshot={'io_list': list(IO_LIST), 'io_list_source': source})
        adapter, tunnel, _ = connected(job)

        def answer(payload):
            if type(payload) is apci.PropertyValueRead and payload.object_index >= len(kinds):
                return apci.PropertyValueResponse(object_index=payload.object_index, property_id=1, count=0,
                                                  start_index=1, data=b'')

        tunnel.override = answer
        tunnel.io_list = kinds
        for index in range((len(kinds) if total is None else total) + 1):
            call(adapter, 'ObjectType', object_index=index)
        return adapter

    def test_a_scan_that_confirms_the_reading_maps_the_objects(self):
        adapter = self.scan(IO_LIST)

        assert adapter.mapping == {0: 0, 4: APPLICATION} and adapter.io_list_matches

    @pytest.mark.parametrize('kinds', [tuple(IO_LIST[:-1]), (*IO_LIST, 8), (0, 1, 2, 9, 3, 11)],
                             ids=['fewer', 'more', 'other-order'])
    def test_a_scan_that_differs_from_the_reading_is_refused(self, kinds):
        with refused() as caught:
            self.scan(list(kinds))

        assert caught.value.args[0].source == module.object_list_changed().source

    def test_an_end_before_every_object_was_scanned_is_refused(self):
        job = Job(snapshot={'io_list': [0, 1], 'io_list_source': 'object_type_scan'})
        adapter, tunnel, _ = connected(job)
        tunnel.override = lambda p: apci.PropertyValueResponse(object_index=2, property_id=1, count=0, start_index=1,
                                                               data=b'')
        with refused():
            call(adapter, 'ObjectType', object_index=2)

    def test_object_types_of_a_reading_with_an_object_list_change_nothing(self):
        adapter = self.scan(IO_LIST, source=None)

        assert adapter.mapping == {} and adapter.scanned == {}

    def test_a_scanned_reading_refuses_a_device_with_an_object_list(self):
        job = Job(snapshot={'io_list': list(IO_LIST), 'io_list_source': 'object_type_scan'})
        adapter, _, _ = connected(job)

        with refused() as caught:
            read(adapter, 0, 71, start=0)

        assert caught.value.args[0].source == module.object_list_changed().source


class TestLoadEvents:
    @pytest.mark.parametrize('data', [UNLOAD, LOAD], ids=['unload', 'load'])
    def test_a_planned_event_is_journalled_and_sent_to_the_runtime_object(self, data):
        adapter, tunnel, journal = mapped()

        response = load_event(adapter, data)

        assert journal[-1]['mutations'] == [{'service': 'LoadEvent', 'object_index': APPLICATION, 'property_id': 5,
                                             'count': 1, 'data_hex': data.hex()}]
        assert journal[-1]['state_uncertain'] is True
        assert [(p.object_index, p.property_id, p.data) for p in writes(tunnel)] == [(APPLICATION, 5, data)]
        assert response['_apdu']['request_hex'] == '03d705051001' + data.hex()

    @pytest.mark.parametrize('request_fields', [
        (('data', bytes([2]) + bytes(9)),), (('obj', 4),), (('pid', 6),), (('start', 2),), (('count', 2),),
    ], ids=['other-event', 'reference-index', 'other-property', 'other-start', 'other-count'])
    def test_another_event_is_not_sent(self, request_fields):
        adapter, tunnel, journal = mapped()

        with pytest.raises(SimulationError):
            load_event(adapter, **dict(request_fields))

        assert writes(tunnel) == [] and journal[-1]['mutations'] == [] and adapter.failed

    def test_an_event_of_an_unmapped_reference_is_skipped_and_the_others_stay_allowed(self):
        operations = [plan_operation('LdCtrlUnload', {'LsmIdx': '7'}, load_event={'data_hex': UNLOAD.hex()}),
                      *system_b_operations()]
        adapter, tunnel, _ = mapped(Job(operations))

        load_event(adapter)

        assert len(writes(tunnel)) == 1

    def test_no_event_is_sent_before_the_object_list_was_read(self):
        adapter, tunnel, _ = connected()

        with pytest.raises(SimulationError):
            load_event(adapter)

        assert writes(tunnel) == []

    def test_an_event_of_an_object_whose_base_was_not_read_is_sent(self):
        adapter, tunnel, _ = connected()
        read_io_list(adapter)

        load_event(adapter)

        assert len(writes(tunnel)) == 1

    def test_an_event_drops_the_segment_base_of_its_object(self):
        adapter, tunnel, _ = mapped()
        load_event(adapter)

        with refused():
            write_memory(adapter, 0x1000, b'\x11')

        assert len(writes(tunnel)) == 1

    def test_a_read_only_adapter_sends_no_event(self):
        adapter, tunnel, journal = mapped(allow_mutations=False)

        with pytest.raises(SimulationError):
            load_event(adapter)

        assert writes(tunnel) == [] and len(journal) == 1

    def test_only_true_allows_mutations(self):
        adapter, tunnel, _ = mapped(allow_mutations=1)

        with pytest.raises(SimulationError):
            load_event(adapter)

        assert writes(tunnel) == []

    def test_a_failing_journal_stops_the_telegram(self):
        entries = []

        def journal(entry):
            if entry['mutations']:
                raise OSError('disk full')
            entries.append(entry)

        adapter, tunnel, _ = mapped(journal=journal)

        with pytest.raises(OSError):
            load_event(adapter)

        assert writes(tunnel) == [] and adapter.failed

    def test_the_journal_receives_copies(self):
        adapter, _, journal = mapped()

        load_event(adapter)

        assert journal[0]['mutations'] == []


class TestPropertyWrites:
    @pytest.mark.parametrize('start,count,data', [
        (2, 3, 'a1a2b1b2c1c2'), (2, 1, 'a1a2'), (3, 1, 'b1b2'), (4, 1, 'c1c2'), (3, 2, 'b1b2c1c2'),
    ], ids=['all', 'first', 'middle', 'last', 'tail'])
    def test_planned_elements_are_sent(self, start, count, data):
        adapter, tunnel, journal = mapped()

        write_property(adapter, 52, start, bytes.fromhex(data), count=count)

        assert journal[-1]['mutations'] == [{'service': 'WriteProperty', 'object_index': APPLICATION,
                                             'property_id': 52, 'start_index': start, 'count': count,
                                             'data_hex': data}]
        assert [p.data.hex() for p in writes(tunnel)] == [data]

    @pytest.mark.parametrize('pid,start,count,data,obj', [
        (52, 1, 1, 'a1a2', APPLICATION), (52, 5, 1, 'a1a2', APPLICATION), (52, 4, 2, 'c1c2c1c2', APPLICATION),
        (52, 2, 1, 'a1', APPLICATION), (52, 2, 1, 'a1a2b1b2', APPLICATION), (52, 2, 1, 'a1a3', APPLICATION),
        (52, 3, 1, 'a1a2', APPLICATION), (53, 2, 1, 'a1a2', APPLICATION), (52, 2, 1, 'a1a2', 4),
        (13, 1, 1, '0083001235', APPLICATION),
    ], ids=['before', 'after', 'over-the-end', 'short', 'long', 'other-byte', 'element-moved', 'other-property',
            'reference-index', 'other-program'])
    def test_anything_else_is_not_sent(self, pid, start, count, data, obj):
        adapter, tunnel, journal = mapped()

        with refused():
            write_property(adapter, pid, start, bytes.fromhex(data), count=count, obj=obj)

        assert writes(tunnel) == [] and journal[-1]['mutations'] == []

    def test_a_later_operation_of_the_plan_is_found(self):
        adapter, tunnel, _ = mapped()

        write_property(adapter, 13, 1, PROGRAM)

        assert len(writes(tunnel)) == 1

    @pytest.mark.parametrize('data,accepted', [
        ('a1a2b1b2', True), ('a1f2b1b2', True), ('a1a3b1b2', False), ('a1a2b1b3', False), ('b1a2b1b2', False),
    ], ids=['planned', 'masked-bits-differ', 'masked-byte', 'last-byte', 'first-byte'])
    def test_only_the_bits_of_the_write_mask_are_compared(self, data, accepted):
        mask = bytes.fromhex('ff0fffff')
        job = Job([property_op(52, 1, 2, bytes.fromhex('a1a2b1b2'), mask=mask)])
        adapter, tunnel, _ = mapped(job)
        request = bytes.fromhex(data)

        if accepted:
            write_property(adapter, 52, 1, request, count=2)
        else:
            with refused():
                write_property(adapter, 52, 1, request, count=2)

        assert len(writes(tunnel)) == int(accepted)

    def test_a_property_of_an_unmapped_object_is_not_sent(self):
        adapter, tunnel, _ = mapped(Job([property_op(52, 1, 1, b'\x01', obj=7)]))

        with refused():
            write_property(adapter, 52, 1, b'\x01', obj=7)

        assert writes(tunnel) == []

    def test_the_mcb_recipe_is_prepared_like_in_the_workflow(self):
        record = bytes.fromhex('0000000400000000')
        job = Job([property_op(27, 1, 1, record + b'\0\0')],
                  contract={'types': {0: 0, 4: 3}, 'mcb_crc_owner': 'device_on_loaded',
                            'properties': {(4, 27): {'pdt': 24, 'width': 8}}})
        adapter, tunnel, _ = mapped(job)

        write_property(adapter, 27, 1, record)

        assert [p.data for p in writes(tunnel)] == [record]

    def test_without_the_device_owned_crc_the_recipe_stays_as_planned(self):
        record = bytes.fromhex('0000000400000000')
        adapter, tunnel, _ = mapped(Job([property_op(27, 1, 1, record + b'\0\0')]))

        with refused():
            write_property(adapter, 27, 1, record)

        assert writes(tunnel) == []


class TestDeviceControl:
    def test_the_verify_mode_bit_is_set_after_a_fresh_read(self):
        adapter, tunnel, journal = mapped()

        set_device_control(adapter, b'\x21', b'\x25')

        assert journal[-1]['mutations'] == [{'service': 'WriteProperty', 'object_index': 0, 'property_id': 14,
                                             'count': 1, 'data_hex': '25'}]
        assert adapter.memory_verify_mode is True and len(writes(tunnel)) == 1

    def test_the_verify_mode_bit_is_cleared_again(self):
        adapter, _, _ = mapped()
        set_device_control(adapter)

        set_device_control(adapter, b'\x04', b'\x00')

        assert adapter.memory_verify_mode is False

    def test_nothing_is_written_before_the_object_list_was_checked(self):
        adapter, tunnel, journal = connected()

        with refused(SimulationError) as caught:
            set_device_control(adapter)

        assert caught.value.args[0].source == module.object_list_unchecked().source
        assert writes(tunnel) == [] and journal[-1]['mutations'] == []

    @pytest.mark.parametrize('new', ['00', '01', '05', '0c'])
    def test_another_change_than_the_verify_mode_bit_is_not_sent(self, new):
        adapter, tunnel, _ = mapped()

        with pytest.raises(SimulationError):
            set_device_control(adapter, b'\x00', bytes.fromhex(new))

        assert writes(tunnel) == []

    def test_a_write_without_a_read_is_not_sent(self):
        adapter, tunnel, _ = mapped()

        with pytest.raises(SimulationError):
            write_property(adapter, 14, 1, b'\x04', obj=0)

        assert writes(tunnel) == []

    def test_one_read_allows_one_write(self):
        adapter, tunnel, _ = mapped()
        set_device_control(adapter)

        with pytest.raises(SimulationError):
            write_property(adapter, 14, 1, b'\x00', obj=0)

        assert len(writes(tunnel)) == 1

    def test_a_read_of_another_element_does_not_count(self):
        adapter, tunnel, _ = mapped()
        read(adapter, 0, 14, start=2)

        with pytest.raises(SimulationError):
            write_property(adapter, 14, 1, b'\x04', obj=0)

        assert writes(tunnel) == []

    @pytest.mark.parametrize('old,start,count,data', [
        (b'\x00\x00', 1, 1, b'\x04'), (b'\x00', 2, 1, b'\x04'), (b'\x00', 1, 2, b'\x04'),
        (b'\x00', 1, 1, b'\x04\x00'),
    ], ids=['long-answer', 'other-start', 'other-count', 'long-data'])
    def test_only_one_byte_at_element_one_is_written(self, old, start, count, data):
        adapter, tunnel, _ = mapped()
        tunnel.values[0, 14] = old
        read(adapter, 0, 14)

        with pytest.raises(SimulationError):
            write_property(adapter, 14, start, data, obj=0, count=count)

        assert writes(tunnel) == []


class TestMemoryWrites:
    def test_a_relative_block_is_written_at_the_base_read_from_the_device(self):
        adapter, tunnel, journal = mapped()

        response = write_memory(adapter, 0x1000, bytes.fromhex('11223344'))

        assert journal[-1]['mutations'] == [{'service': 'MemoryWrite', 'address': 0x1000, 'count': 4,
                                             'data_hex': '11223344'}]
        assert response['_apdu'] == {'request_hex': '0284100011223344', 'response_hex': None}
        assert [type(p) for p in writes(tunnel)] == [apci.MemoryWrite] and tunnel.waits == [True]

    def test_with_the_verify_mode_the_echo_of_the_device_is_the_answer(self):
        adapter, tunnel, _ = mapped()
        set_device_control(adapter)

        response = write_memory(adapter, 0x1000, b'\x11\x22')

        assert response['_apdu']['response_hex'] == '024210001122' and tunnel.waits == []

    @pytest.mark.parametrize('address,data', [
        (0x1000, '11'), (0x1001, '2233'), (0x1003, '44'), (0x0100, '55667788'), (0x0103, '88'),
    ], ids=['first', 'middle', 'last', 'absolute', 'absolute-last'])
    def test_a_part_of_a_planned_block_is_sent(self, address, data):
        adapter, tunnel, _ = mapped()

        write_memory(adapter, address, bytes.fromhex(data))

        assert [(p.address, p.data.hex()) for p in writes(tunnel)] == [(address, data)]

    @pytest.mark.parametrize('address,data', [
        (0x0FFF, '0011'), (0x1003, '4400'), (0x1004, '00'), (0x1000, '12'), (0x1002, '3345'), (0x00FF, '55'),
        (0x0200, '11223344'),
    ], ids=['before', 'over-the-end', 'behind', 'other-byte', 'other-last-byte', 'before-absolute', 'unplanned'])
    def test_bytes_outside_the_plan_are_not_sent(self, address, data):
        adapter, tunnel, journal = mapped()

        with refused():
            write_memory(adapter, address, bytes.fromhex(data))

        assert writes(tunnel) == [] and journal[-1]['mutations'] == []

    def test_the_service_must_be_the_planned_one(self):
        adapter, tunnel, _ = mapped()

        with refused():
            write_memory(adapter, 0x1000, b'\x11', service='UserMemoryWrite')

        assert writes(tunnel) == []

    def test_a_block_above_64_kib_uses_the_user_memory(self):
        tunnel = Tunnel()
        tunnel.values[APPLICATION, 7] = (0x10000).to_bytes(4, 'big')
        adapter, tunnel, journal = mapped(tunnel=tunnel)

        write_memory(adapter, 0x10000, b'\x11\x22', service='UserMemoryWrite')

        assert journal[-1]['mutations'][0]['service'] == 'UserMemoryWrite' and len(writes(tunnel)) == 1

    def test_without_the_base_of_the_segment_only_absolute_blocks_are_written(self):
        adapter, tunnel, _ = connected()
        read_io_list(adapter)

        write_memory(adapter, 0x0100, b'\x55')
        with refused():
            write_memory(adapter, 0x1000, b'\x11')

        assert len(writes(tunnel)) == 1

    def test_every_absolute_block_of_the_plan_is_allowed(self):
        blocks = [plan_operation('LdCtrlWriteMem', {'Address': address, 'Size': '1'}, inline_data_hex='55')
                  for address in ('256', '512')]
        adapter, tunnel, _ = mapped(Job(blocks))

        write_memory(adapter, 0x0200, b'\x55')

        assert len(writes(tunnel)) == 1

    @pytest.mark.parametrize('start,count', [(2, 1), (1, 2)], ids=['other-element', 'two-elements'])
    def test_only_a_read_of_the_single_table_reference_gives_the_base(self, start, count):
        adapter, tunnel, _ = connected()
        read_io_list(adapter)
        read(adapter, APPLICATION, 7, start=start, count=count)

        assert adapter.bases == {}

    def test_the_base_of_the_reference_index_is_not_used_for_the_runtime_object(self):
        tunnel = Tunnel()
        tunnel.values[4, 7] = (0x1000).to_bytes(4, 'big')
        adapter, tunnel, _ = connected(tunnel=tunnel)
        read_io_list(adapter)
        read(adapter, 4, 7)

        with refused():
            write_memory(adapter, 0x1000, b'\x11')

        assert writes(tunnel) == []

    def test_the_prepared_attributes_of_the_plan_win(self):
        segment = plan_operation('LdCtrlRelSegment', {'LsmIdx': '9', 'Size': '1'},
                                 prepared_attributes={'LsmIdx': '4', 'Size': '2'})
        memory = plan_operation('LdCtrlWriteRelMem', {'ObjIdx': '9', 'Offset': '0', 'Size': '1'},
                                prepared_attributes={'ObjIdx': '4', 'Offset': '0', 'Size': '2'},
                                target={'kind': 'runtime_table_reference'},
                                image_bindings=[{'offset': 0, 'size': 2, 'data_hex': '1122'}])
        adapter, tunnel, _ = mapped(Job([segment, memory]))

        write_memory(adapter, 0x1000, b'\x11\x22')

        assert len(writes(tunnel)) == 1

    @pytest.mark.parametrize('data,accepted', [
        ('11', True), ('1f', True), ('21', False),
    ], ids=['planned', 'masked-bits-differ', 'masked-bits'])
    def test_only_the_bits_of_the_binding_mask_are_compared(self, data, accepted):
        memory = plan_operation('LdCtrlWriteMem', {'Address': '256', 'Size': '1'},
                                image_bindings=[{'offset': 256, 'size': 1, 'data_hex': '11', 'write_mask_hex': 'f0'}])
        adapter, tunnel, _ = mapped(Job([memory]))

        if accepted:
            write_memory(adapter, 0x0100, bytes.fromhex(data))
        else:
            with refused():
                write_memory(adapter, 0x0100, bytes.fromhex(data))

        assert len(writes(tunnel)) == int(accepted)

    def test_a_write_must_lie_inside_one_planned_telegram(self):
        memory = plan_operation('LdCtrlWriteMem', {'Address': '256', 'Size': '20'}, inline_data_hex=bytes(20).hex())
        adapter, tunnel, _ = mapped(Job([memory]))
        write_memory(adapter, 0x0100, bytes(12))

        with refused():
            write_memory(adapter, 0x010A, bytes(4))

        assert len(writes(tunnel)) == 1

    def test_the_capacity_of_the_adapter_splits_the_plan(self):
        adapter, tunnel, _ = mapped(capacity=APDUCapacity(6, 6))

        with refused():
            write_memory(adapter, 0x0100, bytes.fromhex('55667788'))

        assert writes(tunnel) == []

    def test_a_count_that_differs_from_the_data_is_refused(self):
        adapter, _, journal = mapped()

        with pytest.raises(SimulationError):
            adapter.authorize({'service': 'MemoryWrite', 'address': 0x0100, 'count': 2, 'data': b'\x55'})

        assert journal[-1]['mutations'] == []


class TestRestart:
    def test_one_basic_restart_is_journalled_before_and_after_and_not_awaited(self):
        adapter, tunnel, journal = mapped()

        response = call(adapter, 'Restart', note=1)

        assert response == {'service': 'Restart', 'note': 1, 'data': b''}
        assert [(e['restart_attempted'], e['restart_dispatched'], e['state_uncertain']) for e in journal[1:]] == [
            (True, False, True), (True, True, True)]
        assert type(tunnel.sent[-1]) is apci.Restart and tunnel.waits == [False]
        assert tunnel.left == 1 and adapter.connection is None and adapter.mapping == {}

    def test_a_second_restart_is_not_sent(self):
        adapter, tunnel, _ = connected()
        call(adapter, 'Restart')
        adapter.connection = tunnel

        with pytest.raises(SimulationError):
            call(adapter, 'Restart')

        assert len(tunnel.sent) == 1

    def test_a_read_only_adapter_sends_no_restart(self):
        adapter, tunnel, journal = connected(allow_mutations=False)

        with pytest.raises(SimulationError):
            call(adapter, 'Restart')

        assert tunnel.sent == [] and len(journal) == 1 and not adapter.restarted

    def test_a_failing_journal_stops_the_restart(self):
        def journal(entry):
            if entry['restart_attempted']:
                raise OSError('disk full')

        adapter, tunnel, _ = connected(journal=journal)

        with pytest.raises(OSError):
            call(adapter, 'Restart')

        assert tunnel.sent == []

    @pytest.mark.parametrize('restarted,pauses', [(False, ()), (True, (1,))], ids=['first', 'after-restart'])
    def test_the_reconnect_after_the_restart_waits_one_second(self, monkeypatch, restarted, pauses):
        waited = []

        async def sleep(seconds):
            waited.append(seconds)

        monkeypatch.setattr(module.asyncio, 'sleep', sleep)
        adapter, _, _ = build()
        adapter.restarted = restarted

        call(adapter, 'Connect')

        assert waited == list(pauses)


def execution(**changes):
    values = {'archive': b'archive', 'serial_number': SERIAL,
              'approved_archive_sha256': hashlib.sha256(b'archive').hexdigest(),
              'approve_full_download': True, 'approve_basic_restart': True}
    return RealSystemBExecution(**(values | changes))


class TestExecution:
    @pytest.fixture(autouse=True)
    def job(self, monkeypatch):
        """A reading, its image and contract. The scope check is the real one."""
        app = fake_app(app_id='M-0083_A-0012-34-0000', number='18', version='52')
        segment = {'id': 's1', 'address': 256, 'data_hex': '0102'}
        snapshot = {'segments': [segment], 'application_object': APPLICATION, 'io_list': IO_LIST}
        self.image = {'address': ADDRESS, 'source_snapshot': snapshot, 'segments': [dict(segment)],
                      'parameters': {}, 'changes': [], 'bound_load_plan': {'operations': []}}
        monkeypatch.setattr(RealSystemBExecution, 'source', lambda s: (app, {'source_snapshot': snapshot}))
        monkeypatch.setattr(RealSystemBExecution, 'candidate', lambda s: {**self.image})
        monkeypatch.setattr(RealSystemBExecution, 'contract', lambda s: {'types': {0: 0}})

    @staticmethod
    def adapter_for(context):
        tunnel = Tunnel()
        return RealSystemBAdapter(tunnel, context, gateway='gw', journal=lambda e: None), tunnel

    def validate(self, context, image=None, adapter=None, contract=None):
        adapter = adapter or self.adapter_for(context)[0]
        return context.validate(image or context.candidate(), adapter,
                                context.contract() if contract is None else contract)

    def test_the_defaults_approve_nothing(self):
        context = RealSystemBExecution(b'archive')

        assert (context.serial_number, context.approved_archive_sha256, context.download_mode,
                context.approved_download_mode) == ('', '', 'full', '')
        assert context.approve_full_download is False and context.approve_basic_restart is False
        assert context.native_profile_kind == 'system_b_native' and not context.approved()

    @pytest.mark.parametrize('mode,full,restart,approved_mode,expected', [
        ('full', True, True, '', True),
        ('full', True, False, '', False),
        ('full', False, True, '', False),
        ('full', 1, True, '', False),
        ('full', True, 1, '', False),
        ('full', True, True, 'par', False),
        ('par', False, True, 'par', True),
        ('par', False, False, 'par', False),
        ('par', True, True, 'par', False),
        ('par', False, True, 'grp', False),
        ('par', False, True, '', False),
    ], ids=safe_id)
    def test_the_approval_names_exactly_the_download_scope(self, mode, full, restart, approved_mode, expected):
        context = execution(download_mode=mode, approve_full_download=full, approve_basic_restart=restart,
                            approved_download_mode=approved_mode)

        assert context.approved() is expected

    def test_a_valid_job_returns_the_identity_and_unlocks_the_adapter(self):
        context = execution()
        adapter, tunnel = self.adapter_for(context)

        identity = self.validate(context, adapter=adapter)

        assert identity == context.identity_bytes == bytes.fromhex('07b00083001234')
        assert adapter.validated and tunnel.sent == []

    def refuse(self, context, expected, **arguments):
        adapter, tunnel = self.adapter_for(context)
        with refused() as caught:
            self.validate(context, **{'adapter': adapter, **arguments})
        assert caught.value.args[0].source == expected.source
        assert adapter.validated is False and tunnel.sent == []

    def test_the_scope_check_gets_the_application_the_image_and_the_approved_values(self, monkeypatch):
        checked = []
        monkeypatch.setattr(module, 'validate_job_scope', lambda *args: checked.append(args))
        context = execution(parameters=(('p', '1'),))

        self.validate(context)

        assert checked == [(context.source()[0], context.candidate(), (('p', '1'),), SERIAL)]

    def test_the_adapter_of_another_job_is_refused(self):
        context = execution()
        other = self.adapter_for(execution())[0]

        self.refuse(context, module.needs_own_adapter(), adapter=other)

        assert other.validated is False

    def test_a_subclass_of_the_adapter_is_refused(self):
        context = execution()
        other = type('Other', (RealSystemBAdapter,), {})(Tunnel(), context, gateway='gw', journal=lambda e: None)

        self.refuse(context, module.needs_own_adapter(), adapter=other)

        assert other.validated is False

    def test_a_missing_approval_is_refused(self):
        context = execution(approve_basic_restart=False)
        adapter, tunnel = self.adapter_for(context)

        with refused():
            self.validate(context, adapter=adapter)

        assert adapter.validated is False and tunnel.sent == []

    def test_an_archive_changed_after_the_approval_is_refused(self):
        self.refuse(execution(approved_archive_sha256='0' * 64), module.archive_changed())

    def test_another_image_is_refused(self):
        context = execution()

        self.refuse(context, module.image_deviates(), image={**context.candidate(), 'address': '1.1.8'})

    def test_another_contract_is_refused(self):
        self.refuse(execution(), module.image_deviates(), contract={'types': {}})

    def test_an_image_outside_the_job_scope_is_refused(self):
        self.image['segments'] = [{'id': 's1', 'address': 256, 'data_hex': '0103'}]
        context = execution()
        adapter, tunnel = self.adapter_for(context)

        with refused():
            self.validate(context, adapter=adapter)

        assert adapter.validated is False and tunnel.sent == []
