from fixture_data import current_archive, current_fixture_archive
from fixture_data import fixture_path
import asyncio
from contextlib import asynccontextmanager
import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest
from xknx.telegram import IndividualAddress, apci

from knxplain.transport import apdu as wire
from knxplain.downloads.engine import DownloadWorkflow
from knxplain.programming.adapter.system7 import RealSystem7Execution, RealSystem7Adapter
from knxplain.simulation.system7 import System7Device, memory_control

pytestmark = pytest.mark.e2e

ARCHIVE =current_fixture_archive(fixture_path('archives/led-parameter-write/corrected-task-candidate.zip'))
KEY = 'M-0083_A-006E-43-AEDC_P-63_R-1172'


def context(**changes):
    raw = ARCHIVE.read_bytes()
    values = dict(archive=raw, parameters=((KEY, '192'),), serial_number='00837b821459',
        approved_archive_sha256=hashlib.sha256(raw).hexdigest(),
        approve_full_download=True, approve_basic_restart=True)
    return RealSystem7Execution(**(values | changes))


class Tunnel:
    def __init__(self, ctx):
        self.device = System7Device(ctx)
        self.current_address = IndividualAddress('1.1.255')
        self.connection_manager = SimpleNamespace(connected_since='fixture-only')
        self.management = self
        self.sent = []
        self.serial = bytes.fromhex(ctx.serial_number)
        self.address = ctx.candidate()['address']

    @asynccontextmanager
    async def connection(self, address):
        assert str(address) == self.address
        self.device.execute({'service': 'Connect'})
        try:
            yield self
        finally:
            self.device.execute({'service': 'Disconnect'})

    async def request(self, payload):
        self.sent.append(payload)
        if type(payload) is apci.AuthorizeRequest:
            assert payload.key == 0xFFFFFFFF
            reply = apci.AuthorizeResponse(level=0)
        elif type(payload) is apci.DeviceDescriptorRead:
            reply = apci.DeviceDescriptorResponse(descriptor=0, value=0x705)
        elif type(payload) is apci.PropertyValueRead and payload.property_id == 11:
            reply = apci.PropertyValueResponse(object_index=0, property_id=11, start_index=1, count=1, data=self.serial)
        elif type(payload) is apci.PropertyValueRead and payload.property_id == 56:
            reply = apci.PropertyValueResponse(object_index=0, property_id=56, start_index=1, count=1, data=b'\0\x37')
        else:
            request = wire.decode_request(bytes(payload.to_knx()), limit=16)
            assert request.get('property_id') != 71, 'Real System7 must not invent an IO_LIST'
            if type(payload) is apci.PropertyValueWrite:
                assert payload.property_id == 5 and len(payload.data) == 10
                self.device.execute({'service': 'MemoryWrite', 'address': 260, 'count': 11,
                    'data': memory_control(payload.data, payload.object_index)})
                response = bytes([self.device.states[payload.object_index]])
            else:
                response = self.device.execute(request)
            if request['service'] == 'Description' and request['property_id'] == 5:
                response = response[:3] + b'\x80' + response[4:]
            raw = wire.encode_response(request, response, limit=16)
            reply = apci.APCI.from_knx(raw)
        return SimpleNamespace(source_address=IndividualAddress(self.address), payload=reply)

    async def send_data(self, payload, wait_for_ack=True):
        self.sent.append(payload)
        if type(payload) is apci.Restart:
            assert wait_for_ack is False
            self.device.execute({'service': 'Restart'})
        else:
            assert type(payload) is apci.MemoryWrite
            self.device.execute(wire.decode_request(bytes(payload.to_knx()), limit=16))


def scenario(ctx=None):
    ctx = ctx or context()
    tunnel = Tunnel(ctx)
    journal = []
    adapter = RealSystem7Adapter(tunnel, ctx, gateway='127.0.0.1', journal=journal.append, allow_mutations=True)
    engine = DownloadWorkflow(ctx.candidate(), adapter, 2, contract=ctx.contract(), archive_context=ctx,
                              capacity=wire.APDUCapacity(16, 16))
    return ctx, tunnel, adapter, engine, journal


def test_complete_real_adapter_contract_runs_against_socket_free_device_without_io_list():
    ctx, tunnel, adapter, engine, journal = scenario()
    report = asyncio.run(engine.run())
    assert report['success'], report['error']
    assert not report['simulation_only']  # The adapter contract is exercised, not actual hardware.
    assert not report['hardware_verified']
    assert report['fresh_baseline_verified_before_mutation']
    assert tunnel.device.memory.memory[18778] == 192
    assert sum(type(p) is apci.Restart for p in tunnel.sent) == 1
    assert all(type(p) in {apci.AuthorizeRequest, apci.DeviceDescriptorRead, apci.PropertyValueRead,
        apci.PropertyDescriptionRead, apci.PropertyValueWrite, apci.MemoryRead, apci.MemoryWrite, apci.Restart} for p in tunnel.sent)
    assert report['native_profile_kind'] == 'm112_property_lsms'
    assert any(type(p) is apci.PropertyValueWrite and p.property_id == 5 for p in tunnel.sent)
    assert not any(type(p) is apci.MemoryWrite and p.address == 260 for p in tunnel.sent)
    assert journal[0]['mutations'] == []
    assert any(r['mutations'] for r in journal)


class TunnelWithoutMaxApdu(Tunnel):
    """Gira 2160 00 (1.1.4, ETS capture 2026-12-09): object 0 has no PID 56. The description is negative."""

    async def request(self, payload):
        if type(payload) is apci.PropertyDescriptionRead and payload.property_id == 56:
            self.sent.append(payload)
            reply = apci.PropertyDescriptionResponse(object_index=0, property_id=56, property_index=0, type_=0,
                                                     max_count=0, access=0)
            return SimpleNamespace(source_address=IndividualAddress(self.address), payload=reply)
        assert not (type(payload) is apci.PropertyValueRead and payload.property_id == 56)
        return await super().request(payload)


class TunnelWithSmallMaxApdu(Tunnel):
    async def request(self, payload):
        if type(payload) is apci.PropertyValueRead and payload.property_id == 56:
            self.sent.append(payload)
            reply = apci.PropertyValueResponse(object_index=0, property_id=56, start_index=1, count=1, data=b'\0\x0f')
            return SimpleNamespace(source_address=IndividualAddress(self.address), payload=reply)
        return await super().request(payload)


class TunnelWithWriteLevelTwo(TunnelWithoutMaxApdu):
    """Gira 2160 00 (1.1.4, job e4831c6b): PID 5 has write level 2. ETS sends A_Authorize FFFFFFFF and gets 0."""

    async def request(self, payload):
        response = await super().request(payload)
        reply = response.payload
        if type(reply) is apci.PropertyDescriptionResponse and reply.property_id == 5:
            reply.access = 0xF2
        return response


def run_with(tunnel_type):
    ctx = context()
    tunnel = tunnel_type(ctx)
    adapter = RealSystem7Adapter(tunnel, ctx, gateway='127.0.0.1', journal=[].append, allow_mutations=True)
    engine = DownloadWorkflow(ctx.candidate(), adapter, 2, contract=ctx.contract(), archive_context=ctx,
                              capacity=wire.APDUCapacity(16, 16))
    return asyncio.run(engine.run()), tunnel


def test_a_device_without_max_apdu_length_runs_with_the_standard_frame():
    """ETS reads PID 56, gets no value and writes 16-octet load controls and 12-byte memory blocks (C9 capture)."""
    report, tunnel = run_with(TunnelWithoutMaxApdu)
    assert report['success'], report['error']
    assert report['target_max_apdu_length'] == 16
    assert report['target_max_apdu_source'] == 'standard_frame_without_pid56'
    assert any(type(p) is apci.PropertyDescriptionRead and p.property_id == 56 for p in tunnel.sent)


def test_load_controls_with_write_level_two_use_the_free_key_authorization():
    report, tunnel = run_with(TunnelWithWriteLevelTwo)
    assert report['success'], report['error']
    assert report['session_access_level'] == {'source': 'a_authorize_free_key', 'level': 0}
    first_write = next(i for i, p in enumerate(tunnel.sent) if type(p) is apci.PropertyValueWrite)
    authorizations = [i for i, p in enumerate(tunnel.sent) if type(p) is apci.AuthorizeRequest]
    assert authorizations and authorizations[0] < first_write


def test_a_device_reporting_pid56_keeps_the_reported_length():
    report, _ = run_with(Tunnel)
    assert report['success'], report['error']
    assert (report['target_max_apdu_length'], report['target_max_apdu_source']) == (0x37, 'pid56')


def test_a_too_small_max_apdu_length_stops_before_any_write():
    report, tunnel = run_with(TunnelWithSmallMaxApdu)
    assert not report['success']
    assert not any(type(p) in {apci.PropertyValueWrite, apci.MemoryWrite, apci.Restart} for p in tunnel.sent)


def test_an_object_type_other_than_the_reading_stops_before_the_first_write(monkeypatch):
    """The reading checked object type 7 at object 1; the device reports type 1 there: nothing is written."""
    original = RealSystem7Execution.source

    def source(self):
        app, image = original(self)
        snapshot = {**image['source_snapshot'], 'object_resolution': 'object_type', 'object_types': [[1, 7]]}
        return app, {**image, 'source_snapshot': snapshot}
    monkeypatch.setattr(RealSystem7Execution, 'source', source)
    ctx, tunnel, adapter, engine, journal = scenario()
    report = asyncio.run(engine.run())
    assert not report['success'] and 'Objektliste des Geräts weicht von der Auslesung ab' in str(report['error'])
    assert not any(type(p) in {apci.PropertyValueWrite, apci.MemoryWrite, apci.Restart} for p in tunnel.sent)
    assert all(r['mutations'] == [] for r in journal)


def test_the_security_mode_query_gets_a_clear_refusal_and_reaches_no_device():
    _, tunnel, adapter, engine, _ = scenario()
    engine.preflight()

    async def query():
        await adapter.exchange({'service': 'Connect'})
        await adapter.exchange({'service': 'SecurityModeRead'})
    with pytest.raises(ValueError, match='KNX Data Secure.*System-7'):
        asyncio.run(query())
    assert not any(type(p) is apci.FunctionPropertyExtStateRead for p in tunnel.sent)
    assert adapter.audit['mutations'] == []


@pytest.mark.parametrize('changes', [dict(approve_full_download=False), dict(approve_basic_restart=False),
    dict(approved_archive_sha256='wrong')])
def test_approval_or_identity_scope_failure_prevents_connection(changes):
    _, tunnel, _, engine, _ = scenario(context(**changes))
    report = asyncio.run(engine.run())
    assert not report['success'] and not report['mutation_attempted']
    assert tunnel.sent == []


def test_wrong_live_serial_stops_before_load_control():
    _, tunnel, _, engine, _ = scenario()
    tunnel.serial = bytes.fromhex('008300000001')
    report = asyncio.run(engine.run())
    assert not report['success'] and not report['mutation_attempted']
    assert not any(type(p) in {apci.MemoryWrite, apci.PropertyValueWrite} for p in tunnel.sent)


def test_changed_live_memory_stops_before_unload():
    _, tunnel, _, engine, _ = scenario()
    tunnel.device.memory.memory[18778] = 2
    report = asyncio.run(engine.run())
    assert not report['success'] and not report['mutation_attempted']
    assert not any(type(p) in {apci.MemoryWrite, apci.PropertyValueWrite} for p in tunnel.sent)


def test_an_adapter_that_has_not_passed_preflight_refuses_connect_and_sends_nothing():
    _, tunnel, adapter, engine, _ = scenario()
    with pytest.raises(ValueError):
        asyncio.run(adapter.exchange({'service': 'Connect'}))
    assert tunnel.sent == []


def test_a_memory_write_outside_the_approved_addresses_is_refused():
    _, _, adapter, engine, _ = scenario()
    engine.preflight()
    with pytest.raises(ValueError):
        adapter.authorize_memory({'address': 0x100, 'count': 1, 'data': b'\x01'})


def test_a_memory_write_with_other_bytes_than_approved_at_an_approved_address_is_refused():
    _, _, adapter, engine, _ = scenario()
    engine.preflight()
    with pytest.raises(ValueError):
        adapter.authorize_memory({'address': 18778, 'count': 1, 'data': b'\x02'})


def test_unknown_delivery_never_repeats_a_memory_write():
    _, tunnel, _, engine, journal = scenario()
    original = tunnel.send_data
    writes = []
    async def lost(payload, wait_for_ack=True):
        await original(payload, wait_for_ack)
        if type(payload) is apci.MemoryWrite:
            writes.append(payload)
            raise TimeoutError('confirmation lost')
    tunnel.send_data = lost
    report = asyncio.run(engine.run())
    assert not report['success'] and report['state_uncertain']
    assert len(writes) == 1 and journal[-1]['state_uncertain']


def test_read_only_live_preflight_cannot_send_load_controls_or_restart():
    _, tunnel, adapter, engine, journal = scenario()
    adapter.allow_mutations = False
    report = asyncio.run(engine.run())
    assert not report['success'] and report['error']['type'] == 'SimulationError'
    assert report['error']['message'] == 'Read-only real preflight forbids mutations'
    assert not any(type(p) in {apci.MemoryWrite, apci.Restart} for p in tunnel.sent)
    assert journal[-1]['mutations'] == []


def test_wrong_actual_interface_type_stops_before_any_write():
    _, tunnel, _, engine, _ = scenario()
    original = tunnel.request
    async def wrong_type(payload):
        response = await original(payload)
        if type(payload) is apci.PropertyValueRead and payload.object_index == 2 and payload.property_id == 1:
            response.payload.data = b'\0\x09'
        return response
    tunnel.request = wrong_type
    report = asyncio.run(engine.run())
    assert not report['success'] and not report['mutation_attempted']
    assert not any(type(p) is apci.MemoryWrite for p in tunnel.sent)


def test_lost_restart_confirmation_does_not_restart_twice_or_replay_download():
    _, tunnel, _, engine, journal = scenario()
    original = tunnel.send_data
    async def lost(payload, wait_for_ack=True):
        await original(payload, wait_for_ack)
        if type(payload) is apci.Restart:
            raise TimeoutError('restart delivery uncertain')
    tunnel.send_data = lost
    report = asyncio.run(engine.run())
    assert not report['success'] and report['state_uncertain']
    assert sum(type(p) is apci.Restart for p in tunnel.sent) == 1
    assert journal[-1]['restart_attempted']


def test_mdt_property_lsms_use_product_task_identity_after_resource_enum_translation():
    ctx = context()
    image = ctx.candidate()
    task = next(op for op in image['bound_load_plan']['operations']
                if op['operation'] == 'LdCtrlTaskSegment' and op['attributes']['LsmIdx'] == '3')
    assert task['prepared_load_event']['data_hex'] == '03024400010083006e43'
    assert image['source_snapshot']['program'] == {'manufacturer': 131, 'number': 110, 'version': 67}


@pytest.mark.parametrize('resource_value,expected_tail', [('1', '00020000ff'), ('2', '0083006e43')])
def test_task_resource_style_and_runtime_enum_are_distinct(resource_value, expected_tail):
    from knxplain.configuration.image import build_image
    from knxplain.downloads.load_rules import resources
    ctx = context()
    app, original = ctx.source()
    resource = next(r for r in resources(app) if r.get('Name') == 'ManagementStyle')
    next(iter(resource)).set('StartAddress', resource_value)
    image = build_image(app, original['source_snapshot'], dict(ctx.parameters),
                        address='1.1.10', product_sha256=original['product_sha256'])
    task = next(op for op in image['bound_load_plan']['operations']
                if op['operation'] == 'LdCtrlTaskSegment' and op['attributes']['LsmIdx'] == '3')
    assert task['prepared_load_event']['data_hex'] == '0302440001' + expected_tail


def reversal_context(**changes):
    raw = current_fixture_archive(fixture_path('archives/led-parameter-write/return-led-candidate.zip')).read_bytes()
    return context(**(dict(archive=raw, parameters=((KEY, '1'),),
                           approved_archive_sha256=hashlib.sha256(raw).hexdigest()) | changes))


def test_explicit_led_reversal_changes_only_the_selected_byte():
    ctx, tunnel, adapter, engine, journal = scenario(reversal_context())
    before = dict(tunnel.device.memory.memory)
    report = asyncio.run(engine.run())
    assert report['success'], report['error']
    assert tunnel.device.memory.memory[18778] == 1
    assert [(address, value, tunnel.device.memory.memory.get(address))
            for address, value in before.items()
            if tunnel.device.memory.memory.get(address) != value] == [(18778, 192, 1)]
    assert any(type(p) is apci.Restart for p in tunnel.sent)


def test_the_scope_comes_from_the_reading_and_not_from_a_fixed_device() -> None:
    ctx = context(serial_number='008300000001')
    ctx.validate_scope(ctx.candidate())
    assert ctx.identity_bytes == bytes.fromhex('0705') + (131).to_bytes(2, 'big') + (110).to_bytes(2, 'big') + bytes([67])


def changed_image():
    import copy
    image = copy.deepcopy(context().candidate())
    segment = image['segments'][0]
    data = bytearray(bytes.fromhex(segment['data_hex']))
    index = next(i for i in range(len(data)) if segment['address'] + i != 18778)
    data[index] ^= 0xFF
    segment['data_hex'] = data.hex()
    return image


def test_bytes_outside_the_requested_parameters_are_refused() -> None:
    with pytest.raises(ValueError, match='ändert Bits außerhalb der angeforderten Parameter'):
        context().validate_scope(changed_image())


def test_the_image_must_carry_exactly_the_requested_parameters() -> None:
    import copy
    image = copy.deepcopy(context().candidate())
    image['parameters'] = {KEY: '1'}
    with pytest.raises(ValueError, match='nicht genau die angeforderten Parameter'):
        context().validate_scope(image)


@pytest.mark.usefixtures('unproven_07b0')
def test_real_programming_is_refused_for_a_mask_without_a_complete_real_executor() -> None:
    from knxplain.programming.job import context_for
    raw = current_archive('1.1.7')  # a 07B0 device
    with pytest.raises(ValueError, match='Maske 0x07B0 ist noch nicht freigegeben'):
        context_for(raw, {}, '00837b821459', simulated=False)


def test_a_malformed_serial_number_is_refused_before_any_connection() -> None:
    with pytest.raises(ValueError, match='zwölfstellige Seriennummer'):
        context(serial_number='not-a-serial').validate_scope(context().candidate())


def test_load_control_requires_object_type_observed_on_the_current_connection():
    _, tunnel, adapter, engine, journal = scenario()
    engine.preflight()
    obj, data = next(iter(adapter.controls))
    async def run():
        await adapter.exchange({'service': 'Connect'})
        before = len(tunnel.sent)
        with pytest.raises(ValueError, match='observed object type'):
            await adapter.exchange({'service': 'LoadEvent', 'object_index': obj,
                                    'property_id': 5, 'start_index': 1, 'count': 1, 'data': data})
        assert len(tunnel.sent) == before
        await adapter.disconnect()
    asyncio.run(run())
    assert journal[-1]['mutations'] == []


@pytest.mark.parametrize('service', ['WriteProperty', 'UserMemoryWrite', 'MasterReset',
                                    'IndividualAddressWrite', 'RestartMasterReset'])
def test_services_outside_system7_scope_never_reach_the_connection(service):
    _, tunnel, adapter, engine, journal = scenario()
    engine.preflight()
    async def run():
        await adapter.exchange({'service': 'Connect'})
        with pytest.raises(ValueError, match='Unsupported real service'):
            await adapter.exchange({'service': service})
        await adapter.disconnect()
    asyncio.run(run())
    assert tunnel.sent == [] and journal[-1]['mutations'] == []


def test_approved_memory_subrange_is_allowed_but_crossing_its_boundary_is_not():
    _, _, adapter, engine, _ = scenario()
    engine.preflight()
    start = min(adapter.desired)
    adapter.authorize_memory({'address': start, 'count': 1, 'data': bytes([adapter.desired[start]])})
    with pytest.raises(ValueError, match='outside approved'):
        adapter.authorize_memory({'address': start - 1, 'count': 2,
                                 'data': bytes([0, adapter.desired[start]])})


@pytest.mark.parametrize('field,value', [('descriptor', 0x07B0), ('program', bytes(5))])
def test_wrong_live_mask_or_program_stops_before_mutation(field, value):
    _, tunnel, _, engine, _ = scenario()
    original = tunnel.request
    async def changed(payload):
        response = await original(payload)
        if field == 'descriptor' and type(payload) is apci.DeviceDescriptorRead:
            response.payload.value = value
        if field == 'program' and type(payload) is apci.PropertyValueRead and payload.property_id == 13:
            response.payload.data = value
        return response
    tunnel.request = changed
    report = asyncio.run(engine.run())
    assert not report['success'] and not report['mutation_attempted']


def test_object_observations_expire_on_disconnect():
    _, _, adapter, engine, journal = scenario()
    engine.preflight()
    unload = {'service': 'LoadEvent', 'object_index': 1, 'property_id': 5, 'start_index': 1, 'count': 1, 'data': bytes([4]) + bytes(9)}
    async def run():
        await adapter.exchange({'service': 'Connect'})
        await adapter.exchange({'service': 'ObjectType', 'object_index': 1})
        await adapter.exchange(unload)  # observed on this connection: accepted
        await adapter.exchange({'service': 'Disconnect'})
        await adapter.exchange({'service': 'Connect'})
        with pytest.raises(ValueError, match='observed object type'):
            await adapter.exchange(unload)
        await adapter.disconnect()
    asyncio.run(run())
    assert len(journal[-1]['mutations']) == 1


def test_verify_mode_capability_does_not_enable_unimplemented_pid14_writes():
    # The physical property-LSM executor deliberately retains readback verification.
    assert context().contract()['supports_memory_verify_mode'] is False


def table_context():
    """MDT 1.1.1 (0705) with the transmit flag of object 7 changed; the archive carries the table configuration."""
    import io
    import zipfile
    from knxplain.configuration.archive import package_image
    from knxplain.configuration.image import build_image
    from configuration.test_communication_table_image import captured_flags, source
    from configuration.test_programming_table_scope import SERIAL, flag_configuration
    raw = current_archive('1.1.1')
    app, old = RealSystem7Execution(raw).source()
    configuration = flag_configuration(7, captured_flags(source('1.1.1')[2], 7))(old['source_snapshot'])
    image = build_image(app, old['source_snapshot'], {}, address=old['address'], product_sha256=old['product_sha256'],
                        load_context=old.get('load_context'), table_configuration=configuration)
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        packed = package_image(image, archive.read('product.knxprod'), archive.read('reading.json'))
    return RealSystem7Execution(packed, serial_number=SERIAL, approved_archive_sha256=hashlib.sha256(packed).hexdigest(),
                                approve_full_download=True, approve_basic_restart=True)


def readback(image, *, tables):
    """A fresh reading of the device: the captured one, with the table-carrying parts of `image` written over it."""
    import copy
    snapshot = copy.deepcopy(image['source_snapshot'])
    for key in ('segments', 'table_segments', 'tables', 'group_object_table'):
        if key in image and (tables or key != 'segments'):
            snapshot[key] = copy.deepcopy(image[key])
    return snapshot


def test_real_system7_readback_accepts_changed_tables():
    from knxplain.programming.job import check_snapshot
    ctx = table_context()
    image = ctx.candidate()
    assert image['segments'] != image['source_snapshot']['segments']
    check_snapshot(ctx, readback(image, tables=True), desired=True)


def test_real_system7_readback_rejects_old_object_table():
    from knxplain.programming.job import check_snapshot
    ctx = table_context()
    image = ctx.candidate()
    old = readback(image, tables=True)
    old['segments'] = image['source_snapshot']['segments']
    with pytest.raises(ValueError, match='Die Gruppenobjekttabelle hat sich verändert.'):
        check_snapshot(ctx, old, desired=True)


def test_real_system7_fresh_baseline_covers_object_table_segment():
    ctx = table_context()
    _, tunnel, _, engine, _ = scenario(ctx)
    asyncio.run(engine.run())
    first_write = next(i for i, p in enumerate(tunnel.sent) if type(p) in {apci.PropertyValueWrite, apci.MemoryWrite, apci.Restart})
    reads = [p for p in tunnel.sent[:first_write] if type(p) is apci.MemoryRead]
    segment = next(s for s in ctx.candidate()['source_snapshot']['segments'] if s['id'] in ctx.object_table_ids)
    covered = {p.address + i for p in reads for i in range(p.count)}
    assert set(range(segment['address'], segment['address'] + segment['size'])) <= covered


def test_real_system7_readback_rejects_one_flipped_object_table_byte():
    from knxplain.programming.job import check_snapshot
    ctx = table_context()
    flipped = readback(ctx.candidate(), tables=True)
    segment = next(s for s in flipped['segments'] if s['id'] in ctx.object_table_ids)
    data = bytearray.fromhex(segment['data_hex'])
    data[-1] ^= 0x01
    segment['data_hex'] = data.hex()
    with pytest.raises(ValueError, match='Die Gruppenobjekttabelle hat sich verändert.'):
        check_snapshot(ctx, flipped, desired=True)
