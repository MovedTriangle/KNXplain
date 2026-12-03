"""The real System B adapter over a socket-free tunnel on the simulated device. No real bus, no hardware proof."""
from fixture_data import current_archive, current_archive_path, current_fixture_archive
import asyncio
import copy
import hashlib
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from fixture_data import fixture_path
from xknx.telegram import IndividualAddress, apci

from knxplain.downloads.engine import DownloadWorkflow
from knxplain.programming.adapter.system_b import RealSystemBAdapter, RealSystemBExecution
from knxplain.simulation.system_b import SystemBDevice, SystemBExecution
from knxplain.transport import apdu as wire

pytestmark = pytest.mark.e2e

ARCHIVE =current_archive_path('1.1.11')  # Busch-Jaeger, mask 07B0
SERIAL = '0007f62e0e28'
MUTATING = {'LoadEvent', 'WriteProperty', 'MemoryWrite', 'UserMemoryWrite', 'Restart', 'RestartModel'}
RUNNER = None


@pytest.fixture(autouse=True)
def runner():
    """One fresh event loop per test: the tunnel keeps its connection between the calls of a test, and no pending task or
    closed loop leaks into the next test."""
    global RUNNER
    with asyncio.Runner() as RUNNER:
        yield
    RUNNER = None


def run(coroutine):
    return RUNNER.run(coroutine)


def real_context(name='1.1.11', **changes):
    raw = current_archive(name)
    values = dict(archive=raw, parameters=(), serial_number=SERIAL, approved_archive_sha256=hashlib.sha256(raw).hexdigest(),
                  approve_full_download=True, approve_basic_restart=True)
    return RealSystemBExecution(**(values | changes))


class Tunnel:
    """What xknx offers the adapter, backed by the simulated device. Records everything the adapter sends."""

    def __init__(self, ctx, *, mask=0x07B0, serial=SERIAL, program=None, object_indices=None, access=None,
                 free_level=15):
        self.device = SystemBDevice(SystemBExecution(ctx.archive, ctx.parameters), object_indices=object_indices)
        # access: (read level, write level) every description reports, like the real 1.1.7 (3, 2). free_level: the
        # level A_Authorize with the free key grants; None leaves A_Authorize unanswered by this fake.
        self.access, self.free_level = access, free_level
        self.address = ctx.candidate()['address']
        self.mask, self.serial, self.program = mask, bytes.fromhex(serial), program
        self.current_address = IndividualAddress('1.1.255')
        self.connection_manager = SimpleNamespace(connected_since='fixture-only')
        self.management = self
        self.sent = []

    @asynccontextmanager
    async def connection(self, address):
        assert str(address) == self.address
        await self.device.exchange({'service': 'Connect'})
        try:
            yield self
        finally:
            if self.device.connected:
                await self.device.exchange({'service': 'Disconnect'})

    def reply(self, payload):
        return SimpleNamespace(source_address=IndividualAddress(self.address), payload=payload)

    object_types = None
    pdts = {}  # (object, PID) -> the datatype code the device reports instead of the model's

    def without_io_list(self, payload):
        """PID 71 is absent (negative description and value answers). PID 1 answers per object up to the last."""
        if type(payload) is apci.PropertyDescriptionRead and (payload.object_index, payload.property_id) == (0, 71):
            return apci.PropertyDescriptionResponse(object_index=0, property_id=71, property_index=0, type_=0,
                                                    max_count=0, access=0)
        if type(payload) is not apci.PropertyValueRead:
            return None
        if (payload.object_index, payload.property_id) == (0, 71):
            return apci.PropertyValueResponse(object_index=0, property_id=71, start_index=payload.start_index,
                                              count=0, data=b'')
        if payload.property_id == 1:
            index = payload.object_index
            if index >= len(self.object_types):
                return apci.PropertyValueResponse(object_index=index, property_id=1, start_index=1, count=0, data=b'')
            return apci.PropertyValueResponse(object_index=index, property_id=1, start_index=1, count=1,
                                              data=self.object_types[index].to_bytes(2, 'big'))
        return None

    async def request(self, payload):
        self.sent.append(payload)
        if type(payload) is apci.DeviceDescriptorRead:
            return self.reply(apci.DeviceDescriptorResponse(descriptor=0, value=self.mask))
        if type(payload) is apci.PropertyValueRead and (payload.object_index, payload.property_id) == (0, 11):
            return self.reply(apci.PropertyValueResponse(object_index=0, property_id=11, start_index=1, count=1, data=self.serial))
        if self.program is not None and type(payload) is apci.PropertyValueRead and (payload.object_index, payload.property_id) == (4, 13):
            return self.reply(apci.PropertyValueResponse(object_index=4, property_id=13, start_index=1, count=1, data=self.program))
        if type(payload) is apci.AuthorizeRequest:
            assert payload.key == 0xFFFFFFFF and self.free_level is not None
            return self.reply(apci.AuthorizeResponse(level=self.free_level))
        if self.object_types is not None:  # A5 Step 3: a device without PID_IO_LIST, like Busch-Jaeger 1.1.11
            answer = self.without_io_list(payload)
            if answer is not None:
                return self.reply(answer)
        response = await self.device.exchange(wire.decode_request(bytes(payload.to_knx()), limit=16))
        reply = apci.APCI.from_knx(bytes.fromhex(response['_apdu']['response_hex']))
        if self.access is not None and type(reply) is apci.PropertyDescriptionResponse:
            reply.access = self.access[0] << 4 | self.access[1]
        if type(reply) is apci.PropertyDescriptionResponse and (reply.object_index, reply.property_id) in self.pdts:
            reply.type_ = reply.type_ & 0x80 | self.pdts[reply.object_index, reply.property_id]
        return self.reply(reply)

    async def send_data(self, payload, wait_for_ack=True):
        self.sent.append(payload)
        if type(payload) is apci.Restart:
            await self.device.exchange({'service': 'RestartModel'})  # the model's name for the basic restart
        else:
            await self.device.exchange(wire.decode_request(bytes(payload.to_knx()), limit=16))

    def reached_device(self):
        """Everything that could change the device."""
        return [c['service'] for c in self.device.calls if c['service'] in MUTATING]


def build(ctx=None, *, allow_mutations=True, **tunnel_options):
    ctx = ctx or real_context()
    tunnel, journal = Tunnel(ctx, **tunnel_options), []
    adapter = RealSystemBAdapter(tunnel, ctx, gateway='127.0.0.1', journal=journal.append, allow_mutations=allow_mutations)
    return ctx, tunnel, adapter, journal


def ready(**options):
    """A validated, connected adapter that has read nothing yet."""
    ctx, tunnel, adapter, journal = build(**options)
    ctx.validate(ctx.candidate(), adapter, ctx.contract())
    run(adapter.exchange({'service': 'Connect'}))
    return ctx, tunnel, adapter, journal


def call(adapter, **request):
    return run(adapter.exchange(request))


def read(adapter, obj, pid, start=1, count=1):
    return call(adapter, service='ReadProperty', object_index=obj, property_id=pid, start_index=start, count=count)


def learn_mapping(adapter):
    """Read the IO list the way the workflow does, so that the adapter can derive the object mapping itself."""
    read(adapter, 0, 71, start=0)
    count = int.from_bytes(adapter.last_read[(0, 71, 0)], 'big')
    for start in range(1, count + 1, 4):  # small chunks, as the APDU limit of 16 bytes demands
        read(adapter, 0, 71, start=start, count=min(4, count + 1 - start))
    assert adapter.mapping


def event_request(adapter, object_index=None, data=None):
    ref, planned = sorted(adapter.events, key=lambda e: (e[0], e[1]))[0]
    return dict(service='LoadEvent', object_index=adapter.mapping[ref] if object_index is None else object_index,
                property_id=5, start_index=1, count=1, data=planned if data is None else data)


@pytest.mark.parametrize('name,has_pid_27', [('1.1.11', False), ('1.1.7', True)])  # Busch-Jaeger, Schneider
def test_a_full_download_runs_through_the_adapter_and_restarts_once(name, has_pid_27) -> None:
    ctx, tunnel, adapter, journal = build(real_context(name))
    engine = DownloadWorkflow(ctx.candidate(), adapter, 3, contract=ctx.contract(), archive_context=ctx,
                              capacity=wire.APDUCapacity(16, 16))
    report = run(engine.run())
    assert report['success'], report['error']
    assert report['hardware_verified'] is False
    assert report['native_profile_kind'] == 'system_b_native'
    assert sum(type(p) is apci.Restart for p in tunnel.sent) == 1
    mutations = adapter.audit['mutations']
    services = {m['service'] for m in mutations}
    assert {'LoadEvent', 'WriteProperty', 'UserMemoryWrite'} <= services and services <= {'LoadEvent', 'WriteProperty', 'MemoryWrite', 'UserMemoryWrite'}
    assert sum(1 for m in mutations if m.get('property_id') == 14) == 2  # verify mode set, then cleared
    assert any(m.get('property_id') == 13 for m in mutations)
    assert any(m.get('property_id') == 27 for m in mutations) is has_pid_27
    assert journal[0]['mutations'] == [] and journal[-1]['restart_dispatched'] is True


def test_a_device_with_real_access_levels_is_downloaded_after_a_free_authorize() -> None:
    # A4 on 1.1.7: descriptions report read level 3 and write level 2; A_Authorize with FFFFFFFF grants level 0
    ctx, tunnel, adapter, _ = build(real_context('1.1.7'), access=(3, 2), free_level=0)
    engine = DownloadWorkflow(ctx.candidate(), adapter, 3, contract=ctx.contract(), archive_context=ctx,
                              capacity=wire.APDUCapacity(16, 16))
    report = run(engine.run())
    assert report['success'], report['error']
    authorizations = [p for p in tunnel.sent if type(p) is apci.AuthorizeRequest]
    connects = [e for e in report['trace'] if e['service'] == 'Connect']
    assert len(authorizations) == len(connects) >= 2  # once per connection, also after the restart
    assert report['session_access_level']['level'] == 0


def test_an_unloaded_second_program_is_loaded_like_ets() -> None:
    # A4 on 1.1.7: AP2 (object type 4, runtime 5) reports Unloaded; the ETS plan loads it with an empty program id
    ctx, tunnel, adapter, _ = build(real_context('1.1.7'), access=(3, 2), free_level=0)
    tunnel.device.states[5] = 0
    engine = DownloadWorkflow(ctx.candidate(), adapter, 3, contract=ctx.contract(), archive_context=ctx,
                              capacity=wire.APDUCapacity(16, 16))
    report = run(engine.run())
    assert report['success'], report['error']
    assert tunnel.device.states[5] == 1
    assert report['state_observations'] == [{'object_index': 5, 'object_type': 4, 'state_hex': '00',
                                             'required_loaded': False}]


def scanned_run(source):
    ctx, tunnel, adapter, journal = build(real_context('1.1.11'))
    tunnel.object_types = list(adapter.snapshot['io_list'])
    if source is not None:
        adapter.snapshot['io_list_source'] = source
    engine = DownloadWorkflow(ctx.candidate(), adapter, 3, contract=ctx.contract(), archive_context=ctx,
                              capacity=wire.APDUCapacity(16, 16))
    return run(engine.run()), tunnel, adapter


def test_a_device_without_io_list_is_downloaded_after_the_object_type_scan() -> None:
    # A5 Step 3, Busch-Jaeger 1.1.11: the reading names the scan, the job scans the same list before any write
    report, tunnel, adapter = scanned_run('object_type_scan')
    assert report['success'], report['error']
    assert adapter.audit['mutations']
    scanned = [p.object_index for p in tunnel.sent if type(p) is apci.PropertyValueRead and p.property_id == 1]
    assert scanned[:len(adapter.snapshot['io_list']) + 1] == list(range(len(adapter.snapshot['io_list']) + 1))
    assert not any(type(p) is apci.PropertyValueRead and p.property_id == 71 and p.start_index == 1
                   for p in tunnel.sent)


def declared_run(pdts):
    ctx, tunnel, adapter, _ = build(real_context('1.1.11'))
    tunnel.pdts = pdts
    engine = DownloadWorkflow(ctx.candidate(), adapter, 3, contract=ctx.contract(), archive_context=ctx,
                              capacity=wire.APDUCapacity(16, 16))
    return run(engine.run()), tunnel, ctx


def test_a_property_with_another_datatype_of_the_same_width_is_downloaded() -> None:
    # A5 Step 3, 1.1.11: Resources 4.3.3 and the mask give PID 52 of the device object as PDT_GENERIC_01 (17),
    # the device describes it as PDT_UNSIGNED_CHAR (2); one byte either way
    report, _, ctx = declared_run({(0, 52): 2})
    assert ctx.contract()['properties'][0, 52] == {'pdt': 17, 'width': 1}
    assert report['success'], report['error']
    assert {'object_index': 0, 'property_id': 52, 'declared_pdt': 17, 'device_pdt': 2} in report['declared_descriptions']


def test_a_property_of_another_width_is_still_refused() -> None:
    report, tunnel, _ = declared_run({(0, 52): 4})
    assert report['success'] is False and 'datatype' in report['error']['message']
    assert tunnel.reached_device() == []


def test_a_load_control_is_never_compatible_with_another_type() -> None:
    report, tunnel, _ = declared_run({(4, 5): 2})  # PDT_CONTROL reported as a one-byte type
    assert report['success'] is False and tunnel.reached_device() == []


def test_a_scan_the_reading_does_not_name_writes_nothing() -> None:
    report, tunnel, adapter = scanned_run(None)
    assert report['success'] is False and tunnel.reached_device() == [] and adapter.audit['mutations'] == []


def test_the_adapter_journal_is_an_intent_log_without_outcome_fields() -> None:
    # A4: success and written were never set, so a verified job showed success: false in its adapter journal
    _, _, adapter, journal = build()
    assert 'success' not in journal[0] and 'written' not in journal[0]
    assert set(adapter.audit) >= {'mutations', 'restart_attempted', 'restart_dispatched', 'state_uncertain'}


def test_the_preview_names_the_second_program_load() -> None:
    from knxplain.programming.service import state_notes
    ctx = real_context('1.1.7')
    notes = state_notes(ctx.candidate(), ctx.contract())
    assert len(notes) == 1 and 'AP2, Objekt 5' in notes[0] and 'leerer Programmkennung' in notes[0]


def test_the_preview_names_the_program_id_written_to_an_expected_second_program() -> None:
    # A5 Step 3, Busch-Jaeger 1.1.11: the product expects AP2 0007312042; the patched write keeps that id
    from knxplain.programming.service import state_notes
    ctx = real_context('1.1.11')
    notes = state_notes(ctx.candidate(), ctx.contract())
    assert len(notes) == 1 and '0007312042' in notes[0] and 'leer' not in notes[0]


def test_another_unloaded_object_still_stops_before_any_write() -> None:
    ctx, tunnel, adapter, _ = build(real_context('1.1.7'), access=(3, 2), free_level=0)
    tunnel.device.states[4] = 0
    engine = DownloadWorkflow(ctx.candidate(), adapter, 3, contract=ctx.contract(), archive_context=ctx,
                              capacity=wire.APDUCapacity(16, 16))
    report = run(engine.run())
    assert report['success'] is False and tunnel.reached_device() == []


def test_without_authorize_answer_the_device_is_left_untouched() -> None:
    ctx, tunnel, adapter, _ = build(real_context('1.1.7'), access=(3, 2), free_level=None)
    engine = DownloadWorkflow(ctx.candidate(), adapter, 3, contract=ctx.contract(), archive_context=ctx,
                              capacity=wire.APDUCapacity(16, 16))
    report = run(engine.run())
    assert report['success'] is False and report['mutation_attempted'] is False
    assert tunnel.reached_device() == [] and adapter.audit['mutations'] == []


def test_a_changed_object_list_stops_before_the_first_write() -> None:
    """The device lists its table objects in another order than the reading: nothing is written, nothing restarts."""
    ctx, tunnel, adapter, journal = build(real_context('1.1.7'), object_indices={1: 2, 2: 1, 3: 3, 4: 4, 5: 5})
    engine = DownloadWorkflow(ctx.candidate(), adapter, 3, contract=ctx.contract(), archive_context=ctx,
                              capacity=wire.APDUCapacity(16, 16))
    report = run(engine.run())
    assert not report['success'] and 'Objektliste des Geräts weicht von der Auslesung ab' in str(report['error'])
    assert tunnel.reached_device() == [] and adapter.audit['mutations'] == []
    assert not any(type(p) is apci.Restart for p in tunnel.sent) and journal[-1]['mutations'] == []


def test_another_object_count_withdraws_the_checked_object_list() -> None:
    _, _, adapter, _ = ready()
    learn_mapping(adapter)
    adapter.observe({'object_index': 0, 'property_id': 71, 'start_index': 0, 'count': 1}, (7).to_bytes(2, 'big'))
    with pytest.raises(ValueError, match='Objektliste'):
        adapter.record({'service': 'WriteProperty', 'object_index': 0, 'property_id': 86})


def test_a_reading_without_an_io_list_asks_for_a_new_reading() -> None:
    _, _, adapter, _ = ready()
    adapter.snapshot = {key: value for key, value in adapter.snapshot.items() if key != 'io_list'}
    with pytest.raises(ValueError, match='enthält keine Objektauflösung'):
        learn_mapping(adapter)


def test_no_mutation_is_recorded_before_the_object_list_is_checked() -> None:
    _, tunnel, adapter, _ = ready()
    with pytest.raises(ValueError, match='Objektliste'):
        adapter.record({'service': 'WriteProperty', 'object_index': 0, 'property_id': 86})
    assert adapter.audit['mutations'] == [] and tunnel.reached_device() == []


@pytest.mark.parametrize('mode,answer', [('off', '000000'), ('on', '000001')])
def test_the_security_mode_query_is_a_plain_read_of_the_real_adapter(mode, answer) -> None:
    _, tunnel, adapter, journal = ready()
    tunnel.device.security_mode = mode
    reply = call(adapter, service='SecurityModeRead')
    assert [p for p in tunnel.sent if type(p) is apci.FunctionPropertyExtStateRead] == [
        apci.FunctionPropertyExtStateRead(17, 1, 51, b'\0\0')]
    assert reply['_apdu'] == {'request_hex': '01d50011001033' + '0000', 'response_hex': '01d60011001033' + answer}
    assert adapter.audit['mutations'] == [] and tunnel.reached_device() == [] and journal[-1]['mutations'] == []


@pytest.mark.parametrize('service', ['MasterReset', 'ConfirmedRestart', 'IndividualAddressWrite', 'MemoryExtendedWrite'])
def test_resets_and_address_writes_are_never_sent(service) -> None:
    _, tunnel, adapter, _ = ready()
    with pytest.raises(ValueError, match='Unsupported real service'):
        call(adapter, service=service, address=0x100, count=1, data=b'\x01')
    assert tunnel.reached_device() == []


def test_device_control_needs_a_fresh_read_and_may_only_change_the_verify_bit() -> None:
    _, tunnel, adapter, _ = ready()
    request = dict(service='WriteProperty', object_index=0, property_id=14, start_index=1, count=1, data=b'\x04')
    with pytest.raises(ValueError, match='fresh read'):
        call(adapter, **request)
    adapter.failed = False
    read(adapter, 0, 14)
    with pytest.raises(ValueError, match='verify mode bit'):
        call(adapter, **{**request, 'data': b'\x06'})
    assert tunnel.reached_device() == []


def test_device_control_write_of_the_verify_bit_after_a_read_is_accepted_once() -> None:
    _, tunnel, adapter, _ = ready()
    learn_mapping(adapter)  # every write needs the object list checked against the reading first
    read(adapter, 0, 14)
    call(adapter, service='WriteProperty', object_index=0, property_id=14, start_index=1, count=1, data=b'\x04')
    assert tunnel.reached_device() == ['WriteProperty'] and adapter.memory_verify_mode is True
    adapter.failed = False
    with pytest.raises(ValueError, match='fresh read'):  # the read is used up by the first write
        call(adapter, service='WriteProperty', object_index=0, property_id=14, start_index=1, count=1, data=b'\x00')


def test_a_property_write_outside_the_plan_is_refused() -> None:
    _, tunnel, adapter, _ = ready()
    learn_mapping(adapter)
    with pytest.raises(ValueError, match='liegt außerhalb des Plans'):
        call(adapter, service='WriteProperty', object_index=0, property_id=51, start_index=1, count=1, data=b'\x01')
    assert tunnel.reached_device() == []


def test_a_planned_property_write_with_other_bytes_is_refused() -> None:
    _, tunnel, adapter, _ = ready()
    learn_mapping(adapter)
    op = adapter.property_ops[0]
    planned = op['property_request']
    from knxplain.downloads.property_transfers import data_bytes
    raw = bytearray(data_bytes(op))
    raw[0] ^= 0xFF
    with pytest.raises(ValueError, match='liegt außerhalb des Plans'):
        call(adapter, service='WriteProperty', object_index=adapter.mapping[planned['object_index']],
             property_id=planned['property_id'], start_index=planned['start_index'], count=planned['count'], data=bytes(raw))
    assert tunnel.reached_device() == []


def test_the_pid_27_of_an_object_without_a_plan_record_is_refused() -> None:
    _, tunnel, adapter, _ = ready()
    learn_mapping(adapter)
    with_record = {op['property_request']['object_index'] for op in adapter.property_ops if op['property_request']['property_id'] == 27}
    free = [obj for ref, obj in adapter.mapping.items() if ref not in with_record]
    assert free, 'the fixture has an object without a PID 27 record'
    with pytest.raises(ValueError, match='liegt außerhalb des Plans'):
        call(adapter, service='WriteProperty', object_index=free[0], property_id=27, start_index=1, count=1, data=bytes(8))
    assert tunnel.reached_device() == []


def test_a_load_event_before_any_object_was_observed_is_refused() -> None:
    _, tunnel, adapter, _ = ready()
    with pytest.raises(ValueError, match='load-control event'):
        call(adapter, service='LoadEvent', object_index=1, property_id=5, start_index=1, count=1, data=bytes(10))
    assert tunnel.reached_device() == []


@pytest.mark.parametrize('bad_event', [lambda adapter: event_request(adapter, object_index=max(adapter.mapping.values()) + 1),
                                       lambda adapter: event_request(adapter, data=bytes(10))],
                         ids=['unmapped object', 'other data than planned'])
def test_a_load_event_needs_the_planned_data_and_a_mapped_object(bad_event) -> None:
    _, tunnel, adapter, _ = ready()
    learn_mapping(adapter)
    with pytest.raises(ValueError, match='load-control event'):
        call(adapter, **bad_event(adapter))
    assert tunnel.reached_device() == []


def test_memory_is_not_written_without_an_observed_base() -> None:
    _, tunnel, adapter, _ = ready()
    learn_mapping(adapter)
    with pytest.raises(ValueError, match='geplanten Abbildbereiche'):  # no PID 7 observed: no base, no write
        call(adapter, service='MemoryWrite', address=0x1000, count=1, data=b'\x01')
    assert tunnel.reached_device() == []


def planned_memory_write():
    """The adapter after PID 7 of a segment object was observed, and the first memory write the plan allows there.

    The simulated device reports no segment base outside a load sequence, so the observed base is set directly. The plan
    has no public view, so its first region is taken from the adapter.
    """
    _, tunnel, adapter, _ = ready()
    learn_mapping(adapter)
    op, size = next((o, s) for o, s in adapter.memory_ops if s is not None)
    obj = adapter.mapping[int(op.get('prepared_attributes', op['attributes'])['ObjIdx'])]
    adapter.bases[obj] = (0x20000).to_bytes(4, 'big')
    planned = next(adapter._planned_memory())
    good = bytes.fromhex(planned['data_hex'])[:4]
    return tunnel, adapter, dict(service=planned['service'], address=planned['address'], count=4, data=good)


def test_the_exact_bytes_of_the_plan_are_written_with_an_observed_base() -> None:
    tunnel, adapter, request = planned_memory_write()
    adapter.authorize(request)
    assert adapter.audit['mutations'][-1]['data_hex'] == request['data'].hex()
    assert tunnel.reached_device() == []


@pytest.mark.parametrize('change', [lambda r: dict(r, data=bytes([r['data'][0] ^ 0xFF]) + r['data'][1:]),
                                    lambda r: dict(r, address=r['address'] - 0x10000)], ids=['other bytes', 'other address'])
def test_memory_outside_the_planned_regions_is_refused_with_an_observed_base(change) -> None:
    tunnel, adapter, request = planned_memory_write()
    with pytest.raises(ValueError, match='geplanten Abbildbereiche'):
        adapter.authorize(change(request))
    assert tunnel.reached_device() == []


@pytest.mark.parametrize('options,message', [
    (dict(mask=0x07B1), 'Mask mismatch'),
    (dict(serial='0007f62e0e29'), 'serial identity mismatch'),
    (dict(program=bytes(5)), 'Program identity mismatch')])
def test_a_device_that_is_not_the_approved_one_stops_before_any_write(options, message) -> None:
    ctx, tunnel, adapter, _ = build(**options)
    ctx.validate(ctx.candidate(), adapter, ctx.contract())
    call(adapter, service='Connect')
    with pytest.raises(ValueError, match=message):
        call(adapter, service='Identity')
    assert tunnel.reached_device() == []


def test_the_workflow_does_not_write_to_a_device_with_another_program() -> None:
    ctx, tunnel, adapter, _ = build(program=bytes(5))
    engine = DownloadWorkflow(ctx.candidate(), adapter, 3, contract=ctx.contract(), archive_context=ctx,
                              capacity=wire.APDUCapacity(16, 16))
    report = run(engine.run())
    assert not report['success'] and not report['mutation_attempted'] and tunnel.reached_device() == []


def test_the_restart_is_single_use_and_only_the_basic_restart_exists() -> None:
    _, tunnel, adapter, _ = ready()
    call(adapter, service='Restart')
    assert [type(p) for p in tunnel.sent if type(p) is apci.Restart] == [apci.Restart]
    adapter.failed = False
    with pytest.raises(ValueError):
        call(adapter, service='Restart')
    assert sum(type(p) is apci.Restart for p in tunnel.sent) == 1


@pytest.mark.parametrize('mutation', [
    lambda adapter: event_request(adapter),
    lambda adapter: dict(service='WriteProperty', object_index=0, property_id=14, start_index=1, count=1, data=b'\x04'),
    lambda adapter: dict(service='MemoryWrite', address=0x1000, count=1, data=b'\x01'),
    lambda adapter: dict(service='Restart')], ids=['LoadEvent', 'WriteProperty', 'MemoryWrite', 'Restart'])
def test_read_only_preflight_forbids_every_mutation(mutation) -> None:
    _, tunnel, adapter, _ = ready(allow_mutations=False)
    learn_mapping(adapter)
    with pytest.raises(ValueError, match='Read-only'):
        call(adapter, **mutation(adapter))
    assert tunnel.reached_device() == []


def test_nothing_is_exchanged_after_a_failure() -> None:
    _, tunnel, adapter, _ = ready()
    with pytest.raises(ValueError):
        call(adapter, service='MasterReset')
    sent = len(tunnel.sent)
    with pytest.raises(ValueError, match='Failed download'):
        read(adapter, 0, 14)
    assert len(tunnel.sent) == sent


def test_an_unvalidated_adapter_cannot_connect() -> None:
    _, tunnel, adapter, _ = build()
    with pytest.raises(ValueError, match='not been validated'):
        call(adapter, service='Connect')
    assert tunnel.reached_device() == [] and tunnel.sent == []


@pytest.mark.parametrize('changes', [dict(approve_full_download=False), dict(approve_basic_restart=False),
                                     dict(approved_archive_sha256='wrong')],
                         ids=['full download not approved', 'basic restart not approved', 'other archive hash'])
def test_an_unapproved_adapter_cannot_be_validated(changes) -> None:
    other, tunnel, other_adapter, _ = build(real_context(**changes))
    with pytest.raises(ValueError):
        other.validate(other.candidate(), other_adapter, other.contract())
    assert tunnel.reached_device() == [] and tunnel.sent == []


def test_an_adapter_cannot_be_used_after_the_tunnel_session_changed() -> None:
    ctx, tunnel, adapter, _ = build()
    ctx.validate(ctx.candidate(), adapter, ctx.contract())
    tunnel.connection_manager = SimpleNamespace(connected_since='another session')
    with pytest.raises(ValueError, match='Tunnel session changed'):
        call(adapter, service='Connect')
    assert tunnel.reached_device() == [] and tunnel.sent == []


def test_the_real_backend_drives_a_system_b_job_with_the_system_b_adapter(monkeypatch) -> None:
    """The backend picks the adapter of the execution; a System 7 adapter would fail validation before any write."""
    from knxplain.programming import backend as backend_module
    from knxplain.programming.adapter.system7 import RealSystem7Adapter, RealSystem7Execution
    from knxplain.programming.execution_registry import real_adapter_for
    assert real_adapter_for(real_context()) is RealSystemBAdapter
    led = current_fixture_archive(fixture_path('archives/led-parameter-write/corrected-task-candidate.zip')).read_bytes()
    assert real_adapter_for(RealSystem7Execution(led)) is RealSystem7Adapter
    used = []
    original = backend_module.DownloadWorkflow
    def spy(image, adapter, *args, **kwargs):
        used.append(type(adapter))
        return original(image, adapter, *args, **kwargs)
    monkeypatch.setattr(backend_module, 'DownloadWorkflow', spy)
    ctx = real_context('1.1.7')
    journal = []
    report = run(backend_module.ProgrammingBackend(Tunnel(ctx), '192.0.2.10').execute(ctx, journal.append))
    assert used == [RealSystemBAdapter] and report['success'], report.get('error')
    assert journal[-1]['restart_dispatched'] is True


def test_the_scope_check_is_shared_with_the_other_executor_and_keeps_tables_and_address() -> None:
    ctx = real_context()
    image = copy.deepcopy(ctx.candidate())
    image['tables'] = {'changed': True}
    with pytest.raises(ValueError, match='eigene Adresse'):
        ctx.validate_scope(image)
    with pytest.raises(ValueError, match='zwölfstellige Seriennummer'):
        real_context(serial_number='nope').validate_scope(ctx.candidate())
