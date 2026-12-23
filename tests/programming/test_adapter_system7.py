"""The real System 7 boundary over a fake tunnel in memory: what it sends, what it refuses and what it journals.

Each refusal of a write is checked together with the telegrams that the fake tunnel received. The archive is the
synthetic 0705 product of `simulation.system7_data`.
"""
import copy
import hashlib
from types import SimpleNamespace
from xml.etree import ElementTree

import pytest
from xknx.telegram import apci

from configuration.conftest import NS, refused
from configuration.image_snapshots import ref
from downloads.ids import safe_id
from knxplain.configuration import decoding
from knxplain.downloads.engine import DownloadWorkflow, SimulationError
from knxplain.programming.adapter import system7 as module
from knxplain.programming.adapter import system_b
from knxplain.programming.adapter.system7 import RealSystem7Adapter, RealSystem7Execution
from knxplain.simulation.system7 import System7Device, System7Execution
from knxplain.transport import apdu as wire
from knxplain.transport.apdu import APDUCapacity, APDUError, PropertyDescriptionProblem
from programming.adapter_data import ARCHIVE_SHA, LOAD, LOCAL, SERIAL, UNLOAD, Tunnel, run
from simulation.system7_data import OBJECT_REF, system7_archive

ADDRESS = '1.1.5'
IDENTITY = bytes.fromhex('0705008300b00b')
TYPES = {0: 0, 1: 1, 2: 2, 3: 3}
WRITES = (apci.PropertyValueWrite, apci.MemoryWrite, apci.UserMemoryWrite, apci.Restart)


@pytest.fixture(autouse=True)
def fresh_caches():
    decoding._CACHE.clear()


class Job:
    """Stands in for `RealSystem7Execution` while the adapter is tested."""

    def __init__(self, *, transfers=None, operations=None, snapshot=None):
        self.serial_number, self.approved_archive_sha256 = SERIAL, ARCHIVE_SHA
        self.identity_bytes = IDENTITY
        self.approve_full_download = self.approve_basic_restart = True
        self.transfers = [{'address': 0x100, 'data_hex': '11223344'},
                          {'address': 0x4000, 'data_hex': '5566'}] if transfers is None else transfers
        self.operations = [
            {'attributes': {}},
            {'attributes': {'LsmIdx': '1'}, 'load_event': {'data_hex': UNLOAD.hex()}},
            {'attributes': {'LsmIdx': '3'}, 'load_event': {'data_hex': LOAD.hex()}},
        ] if operations is None else operations
        self.snapshot = {'application_object': 3} if snapshot is None else snapshot

    def contract(self):
        return {'types': dict(TYPES)}

    def candidate(self):
        return {'address': ADDRESS,
                'bound_load_plan': {'absolute_transfers': self.transfers, 'operations': self.operations}}

    def source(self):
        return None, {'source_snapshot': self.snapshot}


def tunnel():
    return Tunnel(mask=0x0705, program=IDENTITY[2:], io_list=[0, 1, 2, 3], address=ADDRESS, application=3)


def build(job=None, fake=None, *, allow_mutations=True, validated=True, journal=None):
    job, fake, entries = job or Job(), fake or tunnel(), []
    adapter = RealSystem7Adapter(fake, job, gateway='gw', journal=journal or entries.append,
                                 allow_mutations=allow_mutations)
    adapter.validated = validated
    return adapter, fake, entries


def call(adapter, service, **fields):
    return run(adapter.exchange({'service': service, **fields}))


def connected(job=None, fake=None, **options):
    adapter, fake, journal = build(job, fake, **options)
    call(adapter, 'Connect')
    return adapter, fake, journal


def observed(obj=1, **options):
    adapter, fake, journal = connected(**options)
    call(adapter, 'ObjectType', object_index=obj)
    return adapter, fake, journal


def load_event(adapter, data=UNLOAD, obj=1, pid=5, start=1, count=1):
    return call(adapter, 'LoadEvent', object_index=obj, property_id=pid, start_index=start, count=count, data=data)


def write_memory(adapter, address, data):
    return call(adapter, 'MemoryWrite', address=address, count=len(data), data=data)


def writes(fake):
    return [p for p in fake.sent if type(p) in WRITES]


class TestSession:
    def test_the_journal_starts_with_an_empty_intent(self):
        _, fake, journal = build()

        assert journal == [{'address': ADDRESS, 'serial_number': SERIAL, 'archive_sha256': ARCHIVE_SHA, 'gateway': 'gw',
                            'local_address': LOCAL, 'mutations': [], 'restart_attempted': False,
                            'restart_dispatched': False, 'state_uncertain': False}]
        assert fake.sent == [] and fake.opened == []

    def test_a_new_adapter_is_read_only_and_unvalidated(self):
        adapter = RealSystem7Adapter(tunnel(), Job(), gateway='gw', journal=lambda entry: None)

        assert adapter.allow_mutations is False and adapter.validated is False
        assert adapter.failed is False and adapter.closed is False and adapter.restarted is False
        assert adapter.free_authorize is True

    def test_connect_opens_one_connection_to_the_address_of_the_image(self):
        adapter, fake, _ = build()

        response = call(adapter, 'Connect')

        assert response == {'service': 'Connect', 'data': b''} and fake.opened == [ADDRESS]

    def test_a_second_connect_is_refused(self):
        adapter, fake, _ = connected()

        with pytest.raises(SimulationError):
            call(adapter, 'Connect')

        assert fake.opened == [ADDRESS] and adapter.failed

    def test_disconnect_leaves_the_connection_and_forgets_the_object_types(self):
        adapter, fake, _ = observed()

        response = call(adapter, 'Disconnect')

        assert response == {'service': 'Disconnect', 'data': b''} and fake.left == 1
        assert adapter.observed_types == {} and adapter.connection is None and adapter.manager_context is None

    def test_disconnect_works_without_a_connection_and_after_a_failure(self):
        adapter, fake, _ = build()
        adapter.failed = adapter.closed = True

        call(adapter, 'Disconnect')

        assert fake.left == 0

    def test_a_request_without_a_connection_is_refused(self):
        adapter, fake, _ = build()

        with pytest.raises(SimulationError):
            call(adapter, 'MemoryRead', address=256, count=1)

        assert fake.sent == []

    @pytest.mark.parametrize('spoil', [
        lambda a, t: a.close(),
        lambda a, t: setattr(a, 'validated', False),
        lambda a, t: setattr(t.connection_manager, 'connected_since', 'epoch-2'),
        lambda a, t: setattr(t, 'current_address', '1.1.254'),
        lambda a, t: setattr(a.context, 'approve_full_download', False),
        lambda a, t: setattr(a.context, 'approve_basic_restart', False),
        lambda a, t: setattr(a, 'failed', True),
    ], ids=['closed', 'unvalidated', 'new-tunnel-session', 'new-local-address', 'no-download-approval',
            'no-restart-approval', 'failed-before'])
    def test_a_broken_session_sends_nothing_and_stays_failed(self, spoil):
        adapter, fake, journal = observed()
        spoil(adapter, fake)

        with pytest.raises(SimulationError):
            load_event(adapter)

        assert len(fake.sent) == 1 and journal[-1]['mutations'] == [] and adapter.failed

    def test_a_tunnel_that_was_not_connected_at_construction_is_refused(self):
        fake = tunnel()
        fake.connection_manager.connected_since = None
        adapter, _, _ = build(fake=fake)

        with pytest.raises(SimulationError):
            call(adapter, 'Connect')

        assert fake.opened == []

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


class TestReading:
    def test_a_memory_read_returns_both_telegrams(self):
        adapter, fake, journal = connected(allow_mutations=False)

        response = call(adapter, 'MemoryRead', address=0x0203, count=2)

        assert response == {'service': 'MemoryRead', 'address': 0x0203, 'count': 2, 'data': b'',
                            '_apdu': {'request_hex': '02020203', 'response_hex': '024202030000'}}
        assert len(fake.sent) == 1 and len(journal) == 1

    def test_authorize_uses_only_the_free_key(self):
        adapter, fake, _ = connected()

        response = call(adapter, 'Authorize', key=0x12345678)

        assert response == {'service': 'Authorize', 'key': 0x12345678, 'data': b'\x03'}
        assert [p.key for p in fake.sent] == [0xFFFFFFFF]

    @pytest.mark.parametrize('request_fields', [
        ('Description', (('object_index', 0), ('property_id', 56))),
        ('ReadProperty', (('object_index', 1), ('property_id', 7), ('start_index', 1), ('count', 1))),
    ], ids=['description', 'property'])
    def test_property_reads_reach_the_device(self, request_fields):
        service, fields = request_fields
        adapter, fake, _ = connected(allow_mutations=False)

        response = call(adapter, service, **dict(fields))

        assert response['_apdu']['response_hex'] and len(fake.sent) == 1

    def test_a_response_of_another_device_is_refused(self):
        adapter, fake, _ = connected()
        fake.source = '1.1.8'

        with pytest.raises(SimulationError):
            call(adapter, 'MemoryRead', address=256, count=1)

        assert adapter.failed

    def test_a_response_of_another_service_is_refused(self):
        adapter, fake, _ = connected()
        fake.override = lambda p: apci.AuthorizeResponse(level=0)

        with pytest.raises(SimulationError):
            call(adapter, 'MemoryRead', address=256, count=1)

    def test_a_request_is_limited_to_the_apdu_length_of_16(self):
        adapter, fake, _ = connected()
        call(adapter, 'MemoryRead', address=256, count=12)

        with pytest.raises(APDUError):
            write_memory(adapter, 256, bytes(13))

        assert len(fake.sent) == 1

    def test_a_codec_disagreement_sends_nothing(self, monkeypatch):
        adapter, fake, _ = connected()
        monkeypatch.setattr(apci.APCI, 'from_knx', staticmethod(lambda raw: apci.MemoryRead(address=1, count=1)))

        with pytest.raises(SimulationError):
            call(adapter, 'MemoryRead', address=256, count=1)

        assert fake.sent == []

    def test_a_secure_capable_device_is_refused(self):
        adapter, fake, _ = connected()

        with refused():
            call(adapter, 'SecurityModeRead')

        assert fake.sent == [] and adapter.failed

    @pytest.mark.parametrize('service', ['WriteProperty', 'UserMemoryRead', 'UserMemoryWrite', 'Reset',
                                         'IndividualAddressWrite'])
    def test_an_unsupported_service_sends_nothing(self, service):
        adapter, fake, _ = connected()

        with pytest.raises(SimulationError):
            call(adapter, service, object_index=1, property_id=5, start_index=1, count=1, address=256, data=b'\x11')

        assert fake.sent == []


class TestIdentity:
    def test_mask_serial_number_and_program_are_read_and_returned(self):
        adapter, fake, _ = connected()

        response = call(adapter, 'Identity')

        assert response == {'service': 'Identity', 'data': IDENTITY}
        assert [(type(p).__name__, getattr(p, 'object_index', None), getattr(p, 'property_id', None),
                 getattr(p, 'start_index', None), getattr(p, 'count', None)) for p in fake.sent] == [
            ('DeviceDescriptorRead', None, None, None, None), ('PropertyValueRead', 0, 11, 1, 1),
            ('PropertyValueRead', 3, 13, 1, 1)]
        assert fake.sent[0].descriptor == 0

    @pytest.mark.parametrize('descriptor,value', [(1, 0x0705), (0, 0x07B0)], ids=['descriptor', 'mask'])
    def test_another_mask_is_refused_before_anything_else_is_read(self, descriptor, value):
        reply = apci.DeviceDescriptorResponse(descriptor=descriptor, value=value)
        adapter, fake, _ = connected()
        fake.override = lambda p: reply if type(p) is apci.DeviceDescriptorRead else None

        with pytest.raises(SimulationError):
            call(adapter, 'Identity')

        assert len(fake.sent) == 1

    @pytest.mark.parametrize('pid,field,value', [
        (11, 'object_index', 1), (11, 'property_id', 12), (11, 'start_index', 2), (11, 'count', 2),
        (11, 'data', bytes(6)),
        (13, 'object_index', 4), (13, 'property_id', 14), (13, 'start_index', 2), (13, 'count', 2),
        (13, 'data', bytes(5)),
    ], ids=safe_id)
    def test_a_wrong_serial_number_or_program_answer_is_refused(self, pid, field, value):
        adapter, fake, _ = connected()

        def answer(payload):
            if type(payload) is apci.PropertyValueRead and payload.property_id == pid:
                reply = fake.answer(payload)
                setattr(reply, field, value)
                return reply

        fake.override = answer
        with pytest.raises(SimulationError):
            call(adapter, 'Identity')

    @pytest.mark.parametrize('app_object', [None, 2, 9, '3'], ids=['missing', 'other-type', 'unknown', 'text'])
    def test_the_reading_must_name_the_application_object_of_the_profile(self, app_object):
        snapshot = {} if app_object is None else {'application_object': app_object}
        adapter, fake, _ = connected(Job(snapshot=snapshot))

        with pytest.raises(SimulationError):
            call(adapter, 'Identity')

        assert len(fake.sent) == 2


class TestObjectType:
    def test_a_confirmed_object_type_is_remembered(self):
        adapter, fake, _ = connected()

        response = call(adapter, 'ObjectType', object_index=2)

        assert adapter.observed_types == {2: 2} and response['_apdu']['response_hex'] == '03d6020110010002'

    @pytest.mark.parametrize('field,value', [
        ('object_index', 1), ('property_id', 2), ('start_index', 2), ('count', 2), ('data', b'\x00\x01'),
    ], ids=safe_id)
    def test_another_answer_is_refused_and_not_remembered(self, field, value):
        adapter, fake, _ = connected()

        def answer(payload):
            reply = fake.answer(payload)
            setattr(reply, field, value)
            return reply

        fake.override = answer
        with pytest.raises(SimulationError):
            call(adapter, 'ObjectType', object_index=2)

        assert adapter.observed_types == {}

    def test_an_object_outside_the_profile_is_refused(self):
        fake = tunnel()
        fake.io_list = [0, 1, 2, 3, 4]
        adapter, _, _ = connected(fake=fake)

        with pytest.raises(SimulationError):
            call(adapter, 'ObjectType', object_index=4)


class TestLoadEvents:
    @pytest.mark.parametrize('obj,data', [(1, UNLOAD), (3, LOAD)], ids=['unload', 'load'])
    def test_a_planned_event_is_journalled_and_sent(self, obj, data):
        adapter, fake, journal = observed(obj)

        load_event(adapter, data, obj=obj)

        assert journal[-1]['mutations'] == [{'service': 'LoadEvent', 'object_index': obj, 'property_id': 5,
                                             'count': 1, 'data_hex': data.hex()}]
        assert journal[-1]['state_uncertain'] is True
        assert [(p.object_index, p.property_id, p.data) for p in writes(fake)] == [(obj, 5, data)]

    def test_the_prepared_event_replaces_the_planned_one(self):
        prepared = bytes([3, 0, 0x40]) + bytes(7)
        job = Job(operations=[{'attributes': {'LsmIdx': '1'}, 'load_event': {'data_hex': UNLOAD.hex()},
                               'prepared_load_event': {'data_hex': prepared.hex()}}])
        adapter, fake, _ = observed(job=job)
        load_event(adapter, prepared)

        with pytest.raises(SimulationError):
            load_event(adapter, UNLOAD)

        assert len(writes(fake)) == 1

    @pytest.mark.parametrize('request_fields', [
        (('data', LOAD),), (('obj', 2),), (('pid', 6),), (('start', 2),), (('count', 2),),
    ], ids=['event-of-another-object', 'other-object', 'other-property', 'other-start', 'other-count'])
    def test_another_event_is_not_sent(self, request_fields):
        adapter, fake, journal = observed()
        call(adapter, 'ObjectType', object_index=2)

        with pytest.raises(SimulationError):
            load_event(adapter, **dict(request_fields))

        assert writes(fake) == [] and journal[-1]['mutations'] == [] and adapter.failed

    def test_an_event_of_an_unobserved_object_is_not_sent(self):
        adapter, fake, _ = observed(3)

        with pytest.raises(SimulationError):
            load_event(adapter)

        assert writes(fake) == []

    def test_an_event_of_a_new_connection_needs_the_object_type_again(self):
        adapter, fake, _ = observed()
        call(adapter, 'Disconnect')
        call(adapter, 'Connect')

        with pytest.raises(SimulationError):
            load_event(adapter)

        assert writes(fake) == []

    @pytest.mark.parametrize('data', [UNLOAD[:9], UNLOAD + b'\0', 'mutable'],
                             ids=['nine-bytes', 'eleven-bytes', 'mutable'])
    def test_the_event_is_exactly_ten_immutable_bytes(self, data):
        adapter, _, journal = observed()
        data = bytearray(UNLOAD) if data == 'mutable' else data
        adapter.controls = {(1, bytes(data))}
        request = {'service': 'LoadEvent', 'object_index': 1, 'property_id': 5, 'start_index': 1, 'count': 1,
                   'data': data}

        with pytest.raises(SimulationError):
            adapter.authorize_control(request)

        assert journal[-1]['mutations'] == []

    def test_the_journal_receives_copies(self):
        adapter, _, journal = observed()

        load_event(adapter)

        assert journal[0]['mutations'] == []

    @pytest.mark.parametrize('allow', [False, 1], ids=['read-only', 'not-true'])
    def test_a_read_only_adapter_sends_no_event(self, allow):
        adapter, fake, journal = observed(allow_mutations=allow)

        with pytest.raises(SimulationError):
            load_event(adapter)

        assert writes(fake) == [] and len(journal) == 1

    def test_a_failing_journal_stops_the_telegram(self):
        def journal(entry):
            if entry['mutations']:
                raise OSError('disk full')

        adapter, fake, _ = observed(journal=journal)

        with pytest.raises(OSError):
            load_event(adapter)

        assert writes(fake) == []


class TestMemoryWrites:
    @pytest.mark.parametrize('address,data', [
        (0x100, '11223344'), (0x101, '2233'), (0x103, '44'), (0x4000, '5566'),
    ], ids=['whole', 'middle', 'last', 'second-block'])
    def test_approved_bytes_are_journalled_and_sent_without_an_answer(self, address, data):
        adapter, fake, journal = connected()

        response = write_memory(adapter, address, bytes.fromhex(data))

        assert journal[-1]['mutations'] == [{'service': 'MemoryWrite', 'address': address, 'count': len(data) // 2,
                                             'data_hex': data}]
        assert journal[-1]['state_uncertain'] is True
        assert response['_apdu']['response_hex'] is None and fake.waits == [True]
        assert [(p.address, p.data.hex()) for p in writes(fake)] == [(address, data)]

    @pytest.mark.parametrize('address,data', [
        (0xFF, '0011'), (0x103, '4400'), (0x104, '00'), (0x100, '12'), (0x102, '3345'),
    ], ids=['before', 'over-the-end', 'behind', 'other-byte', 'other-last-byte'])
    def test_other_bytes_are_not_sent(self, address, data):
        adapter, fake, journal = connected()

        with pytest.raises(SimulationError):
            write_memory(adapter, address, bytes.fromhex(data))

        assert writes(fake) == [] and journal[-1]['mutations'] == []

    def test_the_memory_mapped_load_control_is_never_written(self):
        adapter, fake, _ = connected(Job(transfers=[{'address': 260, 'data_hex': '01'}]))

        with pytest.raises(SimulationError):
            write_memory(adapter, 260, b'\x01')

        assert writes(fake) == []

    @pytest.mark.parametrize('allow', [False, 1], ids=['read-only', 'not-true'])
    def test_a_read_only_adapter_writes_nothing(self, allow):
        adapter, fake, journal = connected(allow_mutations=allow)

        with pytest.raises(SimulationError):
            write_memory(adapter, 0x100, b'\x11')

        assert writes(fake) == [] and len(journal) == 1

    @pytest.mark.parametrize('count,data', [(2, b'\x11'), (0, b'')], ids=['count-differs', 'empty'])
    def test_the_data_must_be_present_and_match_the_count(self, count, data):
        adapter, _, journal = connected()

        with pytest.raises(SimulationError):
            adapter.authorize_memory({'address': 0x100, 'count': count, 'data': data})

        assert journal[-1]['mutations'] == []

    def test_a_failing_journal_stops_the_telegram(self):
        def journal(entry):
            if entry['mutations']:
                raise OSError('disk full')

        adapter, fake, _ = connected(journal=journal)

        with pytest.raises(OSError):
            write_memory(adapter, 0x100, b'\x11')

        assert writes(fake) == []


class TestRestart:
    def test_one_basic_restart_is_journalled_before_and_after_and_not_awaited(self):
        adapter, fake, journal = observed()

        response = call(adapter, 'Restart', note=1)

        assert response == {'service': 'Restart', 'note': 1, 'data': b''}
        assert [(e['restart_attempted'], e['restart_dispatched'], e['state_uncertain']) for e in journal[1:]] == [
            (True, False, True), (True, True, True)]
        assert type(fake.sent[-1]) is apci.Restart and fake.waits == [False]
        assert fake.left == 1 and adapter.connection is None and adapter.observed_types == {}
        assert adapter.restarted is True

    def test_a_second_restart_is_not_sent(self):
        adapter, fake, _ = connected()
        call(adapter, 'Restart')
        adapter.connection = fake

        with pytest.raises(SimulationError):
            call(adapter, 'Restart')

        assert len(fake.sent) == 1

    @pytest.mark.parametrize('allow', [False, 1], ids=['read-only', 'not-true'])
    def test_a_read_only_adapter_sends_no_restart(self, allow):
        adapter, fake, journal = connected(allow_mutations=allow)

        with pytest.raises(SimulationError):
            call(adapter, 'Restart')

        assert fake.sent == [] and len(journal) == 1 and not adapter.restarted

    def test_a_failing_journal_stops_the_restart(self):
        def journal(entry):
            if entry['restart_attempted']:
                raise OSError('disk full')

        adapter, fake, _ = connected(journal=journal)

        with pytest.raises(OSError):
            call(adapter, 'Restart')

        assert fake.sent == []


def execution(**changes):
    raw = system7_archive()
    values = {'archive': raw, 'serial_number': SERIAL, 'approved_archive_sha256': hashlib.sha256(raw).hexdigest(),
              'approve_full_download': True, 'approve_basic_restart': True}
    return RealSystem7Execution(**(values | changes))


class PropertyControlled(System7Device):
    """A 0705 whose load state machines answer over PID 5, as the real boundary writes them."""

    def _property_controls(self, app):
        return True


class DeviceTunnel(Tunnel):
    """The fake tunnel in front of the System 7 model of the archive."""

    def __init__(self, context):
        super().__init__(mask=0x0705, address=context.candidate()['address'])
        self.device = PropertyControlled(System7Execution(context.archive))

    async def send_data(self, payload, wait_for_ack=True):
        await super().send_data(payload, wait_for_ack)
        if type(payload) is apci.Restart:
            self.device.execute({'service': 'Restart'})
        else:
            self.forward(payload)

    def forward(self, payload):
        """The answer of the model to one telegram; None for a memory write without Verify Mode."""
        request = wire.decode_request(bytes(payload.to_knx()), limit=16)
        data = self.device.execute(request)
        answer = wire.encode_response(request, data, limit=16)
        return None if answer is None else apci.APCI.from_knx(answer)

    async def request(self, payload):
        self.sent.append(payload)
        if type(payload) is apci.DeviceDescriptorRead:
            reply = apci.DeviceDescriptorResponse(descriptor=0, value=self.mask)
        elif type(payload) is apci.AuthorizeRequest:
            reply = apci.AuthorizeResponse(level=2)
        elif type(payload) is apci.PropertyValueRead and payload.property_id == 11:
            reply = self.property_response(payload, bytes.fromhex(SERIAL))
        elif type(payload) is apci.PropertyValueRead and payload.property_id == 56:
            reply = self.property_response(payload, b'\0\x37')  # 55, the length field of a long frame
        else:
            self.device.connected = True
            reply = self.forward(payload)
        return SimpleNamespace(source_address=self.source, payload=reply)


class TestFullDownload:
    def test_the_plan_is_written_through_the_adapter_and_restarts_once(self, monkeypatch):
        async def sleep(seconds):
            pass

        monkeypatch.setattr(module.asyncio, 'sleep', sleep)
        context = execution(parameters=((ref('byte'), '42'),))
        fake, journal = DeviceTunnel(context), []
        adapter = RealSystem7Adapter(fake, context, gateway='gw', journal=journal.append, allow_mutations=True)
        engine = DownloadWorkflow(context.candidate(), adapter, 3, contract=context.contract(),
                                  archive_context=context, capacity=APDUCapacity(16, 16))

        report = run(engine.run())

        assert report['success'], report.get('error')
        assert report['target_max_apdu_length'] == 55
        assert report['fresh_baseline_verified_before_mutation'] is True
        assert sum(type(p) is apci.Restart for p in fake.sent) == 1
        assert {m['service'] for m in journal[-1]['mutations']} == {'LoadEvent', 'MemoryWrite'}
        assert journal[-1]['restart_dispatched'] is True


class TestExecution:
    def test_the_defaults_approve_nothing(self):
        context = RealSystem7Execution(b'archive')

        assert context.serial_number == '' and context.approved_archive_sha256 == ''
        assert context.approve_full_download is False and context.approve_basic_restart is False
        assert context.memory_mapped is False and context.native_profile_kind == 'm112_property_lsms'

    def test_the_identity_is_the_one_of_the_reading(self):
        assert execution().identity_bytes == IDENTITY

    def test_the_contract_maps_the_load_state_machines_to_properties_without_verify_mode(self):
        contract = execution().contract()

        assert contract['supports_memory_verify_mode'] is False
        assert all(contract['properties'][ref, 5] == {'pdt': 0, 'width': 1} for ref in (1, 2, 3))

    @staticmethod
    def with_features(monkeypatch, *configurations):
        """Replaces the mask definition by configurations of (legacy version or None, flag values)."""
        app, original = System7Execution.source(execution())
        app = copy.copy(app)
        definition = copy.deepcopy(app.mask_definition)
        for node in [n for n in definition if n.tag.endswith('HawkConfigurationData')
                     and n.get('LegacyVersion') is None]:
            features = node.find('{*}Features')
            for flag in [f for f in features if f.get('Name') == 'PropertyMappedLsms']:
                features.remove(flag)
            legacy, values = configurations[-1]
            for value in values:
                ElementTree.SubElement(features, f'{{{NS}}}Feature', Name='PropertyMappedLsms', Value=value)
        for legacy, values in configurations[:-1]:
            node = ElementTree.Element(f'{{{NS}}}HawkConfigurationData', LegacyVersion=legacy)
            features = ElementTree.SubElement(node, f'{{{NS}}}Features')
            for value in values:
                ElementTree.SubElement(features, f'{{{NS}}}Feature', Name='PropertyMappedLsms', Value=value)
            definition.insert(0, node)
        app.mask_definition = definition
        monkeypatch.setattr(RealSystem7Execution, 'source', lambda self: (app, original))

    @pytest.mark.parametrize('values', [(), ('0',), ('1', '1')], ids=['missing', 'off', 'twice'])
    def test_another_profile_than_property_mapped_load_controls_is_refused(self, monkeypatch, values):
        context = execution()
        self.with_features(monkeypatch, (None, values))

        with pytest.raises(SimulationError):
            context.contract()

    def test_a_legacy_configuration_does_not_count(self, monkeypatch):
        context = execution()
        self.with_features(monkeypatch, ('1', ['0']), (None, ['1']))

        assert context.contract()['types'] == TYPES

    def test_the_object_table_segment_is_named_by_the_product(self):
        assert execution().object_table_ids == {f'{OBJECT_REF}0180'}

    def test_the_compared_memory_leaves_out_the_object_table(self):
        source = execution().source()[1]['source_snapshot']

        regions = execution().snapshot_regions(source, source)

        assert sorted(address for address, *_ in regions) == [0x100, 0x4000, 0x4040]

    @staticmethod
    def tables(*entries):
        return {'segments': [{'id': segment_id, 'address': address, 'size': 1, 'data_hex': data}
                             for segment_id, address, data in entries]}

    def test_an_object_table_that_reads_back_as_expected_is_accepted(self):
        table = f'{OBJECT_REF}0180'
        context = execution()

        context.check_group_objects(self.tables((table, 2, '01'), (table, 1, '02'), ('other', 3, '03')),
                                    self.tables((table, 1, '02'), (table, 2, '01'), ('other', 3, 'ff')))

    def test_an_object_table_that_reads_back_differently_is_refused(self):
        table = f'{OBJECT_REF}0180'

        with refused():
            execution().check_group_objects(self.tables((table, 1, '00')), self.tables((table, 1, '01')))


class TestValidate:
    @staticmethod
    def adapter_for(context):
        fake = DeviceTunnel(context)
        return RealSystem7Adapter(fake, context, gateway='gw', journal=lambda e: None), fake

    def test_a_valid_job_returns_the_identity_and_unlocks_the_adapter(self):
        context = execution()
        adapter, fake = self.adapter_for(context)

        identity = context.validate(context.candidate(), adapter, context.contract())

        assert identity == IDENTITY and adapter.validated is True and fake.sent == []

    def refuse(self, context, expected=None, *, adapter=None, image=None, contract=None):
        own, fake = self.adapter_for(context)
        adapter = adapter or own
        with refused() as caught:
            context.validate(image or context.candidate(), adapter,
                             context.contract() if contract is None else contract)
        if expected:
            assert caught.value.args[0].source == expected.source
        assert adapter.validated is False and fake.sent == []

    def test_the_scope_check_gets_the_application_the_image_and_the_approved_values(self, monkeypatch):
        checked = []
        context = execution(parameters=((ref('byte'), '42'),))
        adapter, _ = self.adapter_for(context)
        monkeypatch.setattr(module, 'validate_job_scope', lambda *args: checked.append(args))

        context.validate(context.candidate(), adapter, context.contract())

        app, image, parameters, serial_number = checked[0]
        assert (app.id, image, parameters, serial_number) == (
            context.source()[0].id, context.candidate(), ((ref('byte'), '42'),), SERIAL)

    def test_the_adapter_of_another_job_is_refused(self):
        context = execution()

        self.refuse(context, system_b.needs_own_adapter(), adapter=self.adapter_for(execution())[0])

    def test_a_subclass_of_the_adapter_is_refused(self):
        context = execution()
        other = type('Other', (RealSystem7Adapter,), {})(DeviceTunnel(context), context, gateway='gw',
                                                         journal=lambda e: None)

        self.refuse(context, system_b.needs_own_adapter(), adapter=other)

    @pytest.mark.parametrize('approval', [
        ('approve_full_download', False), ('approve_basic_restart', False), ('approve_full_download', 1),
        ('approve_basic_restart', 1),
    ], ids=['download', 'restart', 'download-not-true', 'restart-not-true'])
    def test_a_missing_approval_is_refused(self, approval):
        self.refuse(execution(**dict([approval])))

    def test_an_archive_changed_after_the_approval_is_refused(self):
        self.refuse(execution(approved_archive_sha256='0' * 64), system_b.archive_changed())

    def test_another_image_is_refused(self):
        context = execution()

        self.refuse(context, system_b.image_deviates(), image={**context.candidate(), 'address': '1.1.8'})

    def test_another_contract_is_refused(self):
        self.refuse(execution(), system_b.image_deviates(), contract={'types': {}})

    def test_an_image_outside_the_job_scope_is_refused(self, monkeypatch):
        context = execution(serial_number='')

        self.refuse(context)


class Engine:
    """The calls that the preparation of the workflow makes to the device."""

    def __init__(self, context, *, capacity=b'\x00\x10', description=None, types=None, objects=None):
        self.image, self.report, self.calls = context.candidate(), {}, []
        self.contract = {'types': dict(TYPES)}
        self.capacity, self.types = capacity, types or {ref: kind.to_bytes(2, 'big') for ref, kind in TYPES.items()}
        self.description = SimpleNamespace(pdt=4, width=2) if description is None else description

    async def describe(self, obj, pid):
        self.calls.append(('Description', obj, pid))
        if isinstance(self.description, Exception):
            raise self.description
        return self.description

    async def prop(self, obj, pid):
        self.calls.append(('ReadProperty', obj, pid))
        return self.capacity

    async def call(self, service, data=b'', **fields):
        self.calls.append((service, data, fields))
        return self.types[fields['object_index']] if service == 'ObjectType' else data


class TestPreparation:
    def test_every_object_type_of_the_profile_and_of_the_reading_is_checked(self):
        context = execution()
        engine = Engine(context)

        mapping = run(context.discover_objects(engine))

        assert mapping == {0: 0, 1: 1, 2: 2, 3: 3}
        assert [fields['object_index'] for _, _, fields in engine.calls] == [0, 1, 2, 3]

    def test_an_object_beyond_the_profile_is_read_from_the_device(self, monkeypatch):
        context = execution()
        snapshot = {'object_types': [[3, 3], [9, 50002]]}
        engine = Engine(context)
        engine.types[9] = (50002).to_bytes(2, 'big')
        monkeypatch.setattr(RealSystem7Execution, 'source', lambda self: (None, {'source_snapshot': snapshot}))

        run(context.discover_objects(engine))

        assert [fields['object_index'] for _, _, fields in engine.calls] == [0, 1, 2, 3, 9]

    def test_a_reading_without_object_types_checks_the_profile_only(self, monkeypatch):
        context = execution()
        engine = Engine(context)
        monkeypatch.setattr(RealSystem7Execution, 'source', lambda self: (None, {'source_snapshot': {}}))

        run(context.discover_objects(engine))

        assert len(engine.calls) == 4

    def test_another_object_type_than_the_profile_is_refused(self):
        context = execution()
        engine = Engine(context)
        engine.types[2] = b'\x00\x07'

        with pytest.raises(SimulationError):
            run(context.discover_objects(engine))

        assert len(engine.calls) == 3

    @pytest.mark.parametrize('ref,kind', [(3, 4), (9, 50002)], ids=['profile-object', 'other-object'])
    def test_another_object_type_than_the_reading_is_refused(self, monkeypatch, ref, kind):
        context = execution()
        engine = Engine(context)
        engine.types[9] = b'\x00\x01'
        monkeypatch.setattr(RealSystem7Execution, 'source',
                            lambda self: (None, {'source_snapshot': {'object_types': [[ref, kind]]}}))

        with refused() as caught:
            run(context.discover_objects(engine))

        assert caught.value.args[0].source == system_b.object_list_changed().source

    @pytest.mark.parametrize('capacity', [15, 254])
    def test_the_capacity_of_the_device_is_read(self, capacity):
        context = execution()
        engine = Engine(context, capacity=capacity.to_bytes(2, 'big'))

        assert run(context.target_capacity(engine)) == capacity

        assert engine.report['target_max_apdu_source'] == 'pid56'
        assert engine.calls == [('Description', 0, 56), ('ReadProperty', 0, 56)]

    def test_a_device_without_the_property_gets_the_standard_frame(self):
        context = execution()
        engine = Engine(context, description=PropertyDescriptionProblem('absent'))

        assert run(context.target_capacity(engine)) == 15

        assert engine.report['target_max_apdu_source'] == 'standard_frame_without_pid56'
        assert engine.calls == [('Description', 0, 56)]

    @pytest.mark.parametrize('pdt,width', [(3, 2), (4, 1)], ids=['datatype', 'width'])
    def test_an_unexpected_description_is_refused(self, pdt, width):
        context = execution()
        engine = Engine(context, description=SimpleNamespace(pdt=pdt, width=width))

        with pytest.raises(SimulationError):
            run(context.target_capacity(engine))

        assert len(engine.calls) == 1

    @pytest.mark.parametrize('capacity', [14, 255])
    def test_a_capacity_outside_the_limits_stops_the_preparation(self, capacity):
        context = execution()
        engine = Engine(context, capacity=capacity.to_bytes(2, 'big'))

        with pytest.raises(SimulationError):
            run(context.prepare_online(engine))

        assert 'target_max_apdu_length' not in engine.report and len(engine.calls) == 2

    def test_a_device_that_reports_the_standard_frame_is_accepted(self):
        context = execution()
        engine = Engine(context, capacity=(15).to_bytes(2, 'big'))

        run(context.prepare_online(engine))

        assert engine.report['fresh_baseline_verified_before_mutation'] is True

    def test_a_reading_without_table_segments_compares_the_segments(self, monkeypatch):
        context = execution()
        engine = Engine(context)
        snapshot = {'segments': [{'address': 0x100, 'data_hex': '0102'}]}
        image = {**context.candidate(), 'source_snapshot': snapshot}
        monkeypatch.setattr(RealSystem7Execution, 'source', lambda self: (None, image))
        monkeypatch.setattr(System7Execution, 'prepare_online', self.no_online_tasks)

        run(context.prepare_online(engine))

        assert engine.calls[2:] == [('MemoryRead', b'\x01\x02', {'address': 0x100, 'count': 2})]

    @staticmethod
    async def no_online_tasks(context, engine):
        pass

    @pytest.mark.parametrize('capacity', [16, 254])
    def test_the_reading_is_compared_with_the_device_before_anything_is_written(self, capacity):
        context = execution()
        engine = Engine(context, capacity=capacity.to_bytes(2, 'big'))
        snapshot = context.source()[1]['source_snapshot']

        run(context.prepare_online(engine))

        reads = [(f['address'], data.hex()) for service, data, f in engine.calls[2:] if service == 'MemoryRead']
        assert len(reads) == len(engine.calls) - 2
        assert all(f['count'] == len(data) <= 11 for _, data, f in engine.calls[2:])
        for segment in snapshot['segments'] + snapshot['table_segments']:
            parts = [data for address, data in reads
                     if segment['address'] <= address < segment['address'] + segment['size']]
            assert ''.join(parts) == segment['data_hex']
        assert reads[0][0] == 0x100 and reads[1][0] == 0x10B
        assert engine.report['target_max_apdu_length'] == capacity
        assert engine.report['fresh_baseline_verified_before_mutation'] is True
