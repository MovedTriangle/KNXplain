"""Source-derived regression requirements. See docs/specs/knx-specifications/data/knx-download-requirements.json.

Initial drafting only until the lock manifest is created. After locking, changes
require explicit user approval, including changes to expected values or skips.
Blocked-rule tests prove refusal; they do not prove missing protocol behavior.
"""
from fixture_data import current_fixture_archive
import asyncio
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace

import pytest

from knxplain.transport import apdu as apdu
from knxplain.downloads.plan import encode_load_event
from knxplain.downloads.runtime import PropertyDescription, WaitPolicy
from knxplain.simulation.download import SimulatedSystemBDevice, SimulationError, simulation_input
from knxplain.simulation.adapter.simulator import _Rehearsal, simulate_archive
from knxplain.configuration.layout import validate_segment_crc
from knxplain.configuration.communication_tables import CommunicationTables, GroupObject
from knxplain.configuration.group_objects import FLAGS
from knxplain.configuration.object_size import size_code
from knxplain.configuration.table_formats import fixed_flags
from knxplain.configuration.table_formats.base import TableBytes, _memory_entry, parse_object
from knxplain.configuration.table_formats.system300 import System300
from knxplain.configuration.table_formats.system_b import SystemB
from knxplain.i18n import english
from knxplain.products.application import bundled_mask_definition
from knxplain.projects.editing import EditError
from knxplain.projects.object_flags import set_object_flags

ARCHIVE = current_fixture_archive(Path('tests/fixtures/specification/1.1.7.zip').resolve())


def prop(**changes):
    return {'service': 'ReadProperty', 'object_index': 4, 'property_id': 7, 'start_index': 1, 'count': 1, **changes}


@lru_cache(maxsize=1)
def simulation_report():
    return asyncio.run(simulate_archive(ARCHIVE.read_bytes()))


def test_lsm_unload_001():
    assert encode_load_event('LdCtrlUnload', {'LsmIdx': '4'})['data_hex'] == '04000000000000000000'


def test_lsm_start_001():
    assert encode_load_event('LdCtrlLoad', {'LsmIdx': '4'})['data_hex'] == '01000000000000000000'


def test_lsm_complete_001():
    assert encode_load_event('LdCtrlLoadCompleted', {'LsmIdx': '4'})['data_hex'] == '02000000000000000000'


def test_lsm_control_001():
    assert PropertyDescription(4, 5, 1, 0, True, 1, 15, 15).width == 1
    event = encode_load_event('LdCtrlLoad', {'LsmIdx': '4'})
    assert len(bytes.fromhex(event['data_hex'])) == 10


def test_lsm_reply_001():
    request = prop(service='LoadEvent', property_id=5, data=bytes.fromhex('01000000000000000000'))
    assert apdu.decode_response(request, bytes.fromhex('03d60405100102')) == b'\x02'
    with pytest.raises(apdu.APDUError): apdu.decode_response(request, bytes.fromhex('03d6040510010200'))


def test_lsm_time_001():
    assert WaitPolicy().timeout >= 30
    assert WaitPolicy().normative_transition_deadline
    assert not WaitPolicy(.25, .01, 100).normative_transition_deadline


def test_lsm_time_002(monkeypatch):
    # Independent virtual elapsed time: a small poll budget must not cause an
    # early transition failure. No wall-clock 30-second sleep is needed.
    import knxplain.simulation.adapter.simulator as runtime
    clock = {'now': 0.0, 'deadline': None, 'reads': 0}
    class Deadline:
        def __init__(self, seconds): clock['deadline'] = clock['now'] + seconds
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return False
    async def sleep(seconds):
        clock['now'] += seconds
        if clock['now'] >= clock['deadline']: raise TimeoutError('virtual deadline')
    async def read(*args):
        clock['reads'] += 1
        return b'\x04'
    fake = SimpleNamespace(timeout=Deadline, sleep=sleep, get_running_loop=lambda: SimpleNamespace(time=lambda: clock['now']))
    engine = SimpleNamespace(report={'state_waits': []}, index=1, wait_policy=WaitPolicy(30, .01, 1), prop=read)
    monkeypatch.setattr(runtime, 'asyncio', fake)
    with pytest.raises(TimeoutError): asyncio.run(_Rehearsal.wait_state(engine, 4, 0, b'\x04', {4}))
    assert clock['now'] == 30 and clock['reads'] == 1


def test_lsm_states_001():
    async def scenario():
        values = iter((b'\x04', b'\x00'))
        async def read(*args): return next(values)
        engine = SimpleNamespace(report={'state_waits': []}, index=1, wait_policy=WaitPolicy(), prop=read)
        await _Rehearsal.wait_state(engine, 4, 0, b'\x04', {4})
        assert engine.report['state_waits'][0]['observed'] == ['04', '04', '00']
    asyncio.run(scenario())


def test_lsm_states_002():
    async def scenario():
        async def read(*args): return b'\x01'
        engine = SimpleNamespace(report={'state_waits': []}, index=30, wait_policy=WaitPolicy(), prop=read)
        await _Rehearsal.wait_state(engine, 4, 1, b'\x05', {5})
        assert engine.report['state_waits'][0]['completed']
    asyncio.run(scenario())


def test_lsm_error_001():
    async def scenario():
        async def read(*args): raise AssertionError('No read after terminal error response')
        engine = SimpleNamespace(report={'state_waits': []}, index=1, wait_policy=WaitPolicy(), prop=read)
        with pytest.raises(SimulationError): await _Rehearsal.wait_state(engine, 4, 0, b'\x03', {4})
    asyncio.run(scenario())


def test_alloc_encoding_001():
    assert encode_load_event('LdCtrlRelSegment', {'LsmIdx': '4', 'Size': '207', 'Mode': '1', 'Fill': '255'})['data_hex'] == '030b000000cf01ff0000'
    with pytest.raises(ValueError): encode_load_event('LdCtrlRelSegment', {'LsmIdx': '4', 'Size': '207', 'Mode': '2', 'Fill': '0'})


def model_loading():
    device = SimulatedSystemBDevice()
    device.connected = True
    device.states[4] = 2
    return device


def test_alloc_preserve_001():
    device = model_loading()
    base = device.bases[4]
    device.memory.update({base: 0x12, base+1: 0x34})
    result = device._dispatch({'service': 'LoadEvent', 'object_index': 4, 'data': bytes.fromhex('030b0000000200ff0000')})
    assert result == b'\x02' and bytes(device.allocations[4][1]) == b'\x12\x34'


def test_alloc_fill_001():
    device = model_loading()
    device.memory[device.bases[4]] = 0x12
    device._dispatch({'service': 'LoadEvent', 'object_index': 4, 'data': bytes.fromhex('030b0000000201ff0000')})
    assert bytes(device.allocations[4][1]) == b'\xff\xff'


def test_alloc_loading_001():
    device = SimulatedSystemBDevice()
    device.connected = True
    assert device._dispatch({'service': 'LoadEvent', 'object_index': 4, 'data': bytes.fromhex('030b0000000200000000')}) == b'\x01'
    assert not device.allocations


def read_reference(device):
    return device._dispatch(prop(object_index=4, property_id=7))


def test_alloc_unload_001():
    device = model_loading()
    device._dispatch({'service': 'LoadEvent', 'object_index': 4, 'data': bytes.fromhex('030b0000000200000000')})
    device._dispatch({'service': 'LoadEvent', 'object_index': 4, 'data': bytes.fromhex('04000000000000000000')})
    assert read_reference(device) == bytes(4) and 4 not in device.allocations


def test_alloc_failure_001():
    device = model_loading()
    device._dispatch({'service': 'LoadEvent', 'object_index': 4, 'data': bytes.fromhex('030b0000000200000000')})
    device.bases[4] = 0xfffff
    device._dispatch({'service': 'LoadEvent', 'object_index': 4, 'data': bytes.fromhex('030b0000000200000000')})
    assert read_reference(device) == bytes(4)


def test_alloc_repeat_001():
    device = model_loading()
    for size in (2, 3):
        device._dispatch({'service': 'LoadEvent', 'object_index': 4, 'data': bytes([3, 11, 0, 0, 0, size, 0, 0, 0, 0])})
    assert len(device.allocations[4][1]) == 3
    assert int.from_bytes(read_reference(device), 'big') == device.bases[4]


def test_property_header_001():
    assert apdu.encode_request(prop(object_index=5, property_id=13, count=2, start_index=0xabc)) == bytes.fromhex('03d5050d2abc')


def test_property_reply_001():
    packet = bytearray.fromhex('03d6040710010000fffc')
    assert apdu.decode_response(prop(), bytes(packet), element_width=4) == bytes.fromhex('0000fffc')
    for index in (2, 3, 4, 5):
        changed = bytearray(packet); changed[index] ^= 1
        with pytest.raises(apdu.APDUError): apdu.decode_response(prop(), bytes(changed), element_width=4)


def test_property_zero_001():
    request = prop(start_index=0, count=4)
    assert apdu.decode_response(request, bytes.fromhex('03d6040710000006'), element_width=4) == b'\x00\x06'
    with pytest.raises(apdu.APDUError): apdu.property_read_requests(4, 7, 0, 4, element_width=4, capacity=apdu.APDUCapacity())


def test_property_chunks_001():
    requests = apdu.property_read_requests(4, 27, 1, 8, element_width=10, capacity=apdu.APDUCapacity(6, 26))
    assert [(r['start_index'], r['count']) for r in requests] == [(1, 2), (3, 2), (5, 2), (7, 2)]


def test_property_counts_001():
    parts = apdu.property_read_requests(4, 27, 1, 31, element_width=1, capacity=apdu.APDUCapacity(16, 255))
    assert [r['count'] for r in parts] == [15, 15, 1]
    with pytest.raises(apdu.APDUError): apdu.encode_request(prop(count=16))


def test_description_target_001():
    assert apdu.decode_response({'service': 'Description', 'object_index': 4, 'property_id': 5}, bytes.fromhex('03d9040507800001ff')) == bytes.fromhex('040507800001ff')
    with pytest.raises(apdu.APDUError): apdu.decode_response({'service': 'Description', 'object_index': 4, 'property_id': 0, 'property_index': 1}, bytes.fromhex('03d9040507800001ff'))


def test_description_legacy_001():
    # Application Layer §3.4.3.1 p57 footnote4 explicitly says MUST NOT evaluate bit6.
    raw = bytes.fromhex('03d9040507c00001ff')
    data = apdu.decode_response({'service': 'Description', 'object_index': 4, 'property_id': 5}, raw)
    desc = PropertyDescription.parse(data)
    assert desc.pdt == 0 and desc.writable and desc.max_count == 1


def test_description_missing_001():
    with pytest.raises(apdu.APDUError): apdu.decode_response({'service': 'Description', 'object_index': 4, 'property_id': 5}, bytes.fromhex('03d904050100000000'))


def test_pdt_width_001():
    for pdt, width in ((0, 1), (4, 2), (9, 4), (21, 5), (24, 8), (26, 10)):
        assert PropertyDescription(4, 27, 1, pdt, False, 1, 15, 15).width == width


def test_property_access_001():
    d = PropertyDescription(4, 13, 1, 21, False, 1, 15, 0)
    d.authorize(1, 1)
    with pytest.raises(apdu.APDUError): d.authorize(1, 1, write=True)
    with pytest.raises(apdu.APDUError): d.authorize(2, 1)


def test_io_list_001():
    device = SimulatedSystemBDevice(object_indices={1: 5, 2: 4, 3: 3, 4: 2, 5: 1})
    device.connected = True
    assert device._dispatch(prop(object_index=0, property_id=71, start_index=0)) == b'\x00\x06'
    assert device._dispatch(prop(object_index=0, property_id=71, start_index=1, count=6)) == bytes.fromhex('000000040003000900020001')


def test_memory_header_001():
    assert apdu.encode_request({'service': 'MemoryRead', 'address': 0xfffc, 'count': 4}) == bytes.fromhex('0204fffc')
    assert apdu.encode_request({'service': 'UserMemoryRead', 'address': 0x12345, 'count': 12}) == bytes.fromhex('02c01c2345')


def test_memory_negative_001():
    with pytest.raises(apdu.APDUError): apdu.decode_response({'service': 'MemoryRead', 'address': 0xfffc, 'count': 4}, bytes.fromhex('0240fffc'))


def test_memory_verify_001():
    message = {'service': 'MemoryWrite', 'address': 0xfffc, 'count': 4, 'data': b'1234'}
    assert apdu.encode_response(message, b'') is None
    assert apdu.decode_response(message, None) == b''
    assert apdu.encode_response(message, b'1234', verify_mode=True) == bytes.fromhex('0244fffc31323334')
    assert apdu.decode_response(message, bytes.fromhex('0244fffc31323334'), verify_mode=True) == b'1234'


def test_memory_services_001():
    from knxplain.downloads.resources import resolve_relative_transfer
    op = {'operation': 'LdCtrlWriteRelMem', 'attributes': {'Offset': '0', 'Size': '8'},
          'target': {'kind': 'runtime_table_reference', 'object_index': 4},
          'image_bindings': [{'offset': 0, 'size': 8, 'data_hex': '0001020304050607'}]}
    result = resolve_relative_transfer(op, bytes.fromhex('0000fffc'), allocated_size=8)
    assert [(r['service'], r['address'], r['count']) for r in result] == [('MemoryWrite', 65532, 4), ('UserMemoryWrite', 65536, 4)]


def test_reference_bits_001():
    from knxplain.downloads.resources import resolve_relative_transfer
    op = {'operation': 'LdCtrlWriteRelMem', 'attributes': {'Offset': '0', 'Size': '1'}, 'image_bindings': []}
    for reference in ('00000000', '00100000', 'ffffffff'):
        with pytest.raises(ValueError): resolve_relative_transfer(op, bytes.fromhex(reference), allocated_size=1)


def test_mcb_001():
    # The device/wire PDT stays eight bytes even when the recipe buffer is ten.
    _, contract = simulation_input(ARCHIVE.read_bytes())
    assert contract['properties'][4, 27] == {'pdt': 24, 'width': 8}
    desc = PropertyDescription(4, 27, 1, 24, True, 8, 15, 15)
    with pytest.raises(apdu.APDUError):
        desc.validate_write_data(bytes(10), 1)


def test_crc_001():
    # Direct FALSE and serially augmented FFFF are different conventions.
    # Captured absolute Gira0705 data retain FALSE; System-B uses device stamps.
    from knxplain.configuration.crc import crc16_ccitt_false, crc16_ccitt_aug, crc16_ccitt_augmented_register
    assert crc16_ccitt_false(b'123456789') == 0x29b1
    assert crc16_ccitt_aug(b'123456789') == crc16_ccitt_augmented_register(b'123456789') == 0xe5cc
    validate_segment_crc(b'123456789', {'size': 9, 'crc16': 0x29b1})
    with pytest.raises(ValueError): validate_segment_crc(b'123456789', {'size': 9, 'crc16': 0xe5cc})
    assert simulation_report()['mcb_crc_owner'] == 'device_on_loaded'
    assert 'CRC-001' not in simulation_report()['specification_blockers']


def test_connection_001():
    assert 'CONNECTION-001' in simulation_report()['specification_blockers']
    assert not simulation_report()['spec_conformant'] and not simulation_report()['written']


def test_apdu_cap_001():
    assert 'APDU-CAP-001' in simulation_report()['specification_blockers']
    assert simulation_report()['apdu_capacity']['source'] == 'configured_simulator'


def test_image_001():
    assert 'IMAGE-001' in simulation_report()['specification_blockers']
    assert not simulation_report()['download_ready'] and not simulation_report()['restore_ready']


def test_sdk_load_image_001():
    # Check the implemented read direction, explicitly as a synthetic experiment.
    r = asyncio.run(simulate_archive(ARCHIVE.read_bytes()))
    assert r['success'] and not r['spec_conformant']
    for index in (34, 35, 36, 37):
        operations = [t for t in r['trace'] if t['operation_index'] == index]
        assert operations and all(t['service'] == 'ReadProperty' for t in operations)
    assert len(r['read_image_properties']) == 4


def test_sdk_write_prop_001():
    from knxplain.downloads.system_b import prepare_mcb_recipe
    image, _ = simulation_input(ARCHIVE.read_bytes())
    recipes = [op for op in image['bound_load_plan']['operations']
               if op['operation'] == 'LdCtrlWriteProp' and op['attributes'].get('PropId') == '27']
    assert len(recipes) == 8
    for op in recipes:
        raw = bytes.fromhex(op['inline_data_hex'])
        assert len(raw) == 10
        assert prepare_mcb_recipe(raw, count=1) == raw[:8]
    result = simulation_report()
    assert result['success'] and not result['written']
    assert all(len(bytes.fromhex(op['data'])) == 8 for op in result['trace']
               if op['service'] == 'WriteProperty' and op.get('property_id') == 27)


@pytest.mark.parametrize('state', [0, 1, 2, 3])
@pytest.mark.parametrize('command', [0, 5])
def test_lsm_ignore_001(state, command):
    device = SimulatedSystemBDevice()
    device.connected = True
    device.states[4] = state
    assert device._dispatch({'service': 'LoadEvent', 'object_index': 4, 'data': bytes([command]) + bytes(9)}) == bytes([state])


@pytest.mark.parametrize('state,expected', [(0, 2), (1, 2), (2, 2), (3, 3)])
def test_lsm_restartload_001(state, expected):
    device = SimulatedSystemBDevice()
    device.connected = True
    device.states[4] = state
    assert device._dispatch({'service': 'LoadEvent', 'object_index': 4, 'data': bytes.fromhex('01000000000000000000')}) == bytes([expected])


@pytest.mark.parametrize('state', [0, 1, 3])
def test_lsm_complete_002(state):
    device = SimulatedSystemBDevice()
    device.connected = True
    device.states[4] = state
    assert device._dispatch({'service': 'LoadEvent', 'object_index': 4, 'data': bytes.fromhex('02000000000000000000')}) == bytes([state])


def test_mcb_loading_001():
    device = SimulatedSystemBDevice()
    device.connected = True
    message = prop(service='WriteProperty', property_id=27, data=bytes(10))
    with pytest.raises(SimulationError): device._dispatch(message)
    assert (4, 27, 1) not in device.properties


def test_memory_mode_001():
    # Codec Verify Mode support does not prove discovery of device Verify Mode.
    assert 'MEMORY-MODE-001' in simulation_report()['specification_blockers']
    assert not simulation_report()['spec_conformant']


# Group object tables of all supported masks (docs/specs/knx-specifications/knx-mask-flag-specification-audit.md, decisions K1-K6, A1-A2)

def _mask_app(mask):
    return SimpleNamespace(mask_version=int(mask[3:7], 16), mask_definition=bundled_mask_definition(mask),
                           address_table_max=None, association_table_max=None)


def _group_object(number, active=False, flags=None, priority=3, size=0):
    return GroupObject(number, active, {**dict.fromkeys(FLAGS, False), **(flags or {})}, priority, size)


@pytest.mark.parametrize('size,code', [('14 Bytes', 14), ('15 Bytes', 21), ('49 Bytes', 55), ('50 Bytes', 56),
                                       ('248 Bytes', 254), ('252 Bytes', 255), ('249 Bytes', 0)])
def test_objtab_size_001(size, code):
    assert size_code(size) == code
    if code in range(21, 56):
        base = TableBytes(b'', b'', bytes.fromhex('0001' + '4700'), {})
        objects = (_group_object(0), _group_object(1, True, size=code))
        written = SystemB().format(_mask_app('MV-07B0'), CommunicationTables(objects, (), (), frozenset()), base)
        assert written.objects[2:] == bytes((0x03, code))
        assert f'value field type {code} by KNX instead of the code 0' in english(written.warnings[0])


def test_objtab_size_002():
    assert _memory_entry(_group_object(3, True, size=14), bytes(3), 0, 0x20)[2] == 14
    with pytest.raises(ValueError, match='Größencode 15'):
        _memory_entry(_group_object(3, True, size=15), bytes(3), 0, 0x20)


def test_objtab_prio_001():
    raw = TableBytes(b'\0\0', b'\0\0', bytes.fromhex('0001' + '1000'), {})
    tables = SystemB().parse(_mask_app('MV-07B0'), raw)
    assert tables.objects[1].priority == 0 and tables.warnings == ()
    assert _memory_entry(_group_object(0, True, priority=0), bytes(3), 0x80, 0x20)[1] & 3 == 0


def test_objtab_segment_001():
    assert parse_object(0, 0xA7, 0, False, read_on_init=False).flags['read_on_init'] is False
    assert parse_object(0, 0xA7, 0, False).flags['read_on_init'] is True
    assert _memory_entry(_group_object(0, True, {'read_on_init': False}), b'\0\x20\0', 0, 0x20)[1] & 0x20


def test_objtab_segment_002():
    base = TableBytes(b'', b'', bytes.fromhex('00ff00010001' '00df00010001'), {})
    objects = (_group_object(0), _group_object(1, True, {'read_on_init': False}), _group_object(2, False, {'read_on_init': True}))
    written = System300().format(_mask_app('MV-0300'), CommunicationTables(objects, (), (), frozenset()), base)
    assert written.objects[1] & 0x20 and not written.objects[7] & 0x20


@pytest.mark.parametrize('mask,fixed', [
    ('MV-07B0', set()), ('MV-0010', {'update', 'transmit', 'read_on_init'}), ('MV-0012', {'update', 'read_on_init'}),
    ('MV-1012', {'update', 'read_on_init'}), ('MV-0020', {'read_on_init'}), ('MV-0705', {'read_on_init'}),
    ('MV-0300-01000001000000000000', {'read_on_init'}), ('MV-0300-01000000000000000000', {'read_on_init'}),
    ('MV-0300', set())])
def test_objtab_fixed_001(mask, fixed):
    assert fixed_flags(_mask_app(mask)) == frozenset(fixed)
    off = dict.fromkeys(FLAGS, False)
    raw = {'devices': {'d': {'communication_object_ids': ['o']}},
           'communication_objects': {'o': {'number': 1, 'flags': dict(off)}}}
    for flag in FLAGS:
        change = {**off, flag: True}
        if flag in fixed:
            with pytest.raises(EditError):
                set_object_flags(raw, 'd', 'o', change, off, fixed=frozenset(fixed))
        else:
            assert set_object_flags(raw, 'd', 'o', change, off, fixed=frozenset(fixed))[0]['communication_objects']['o']['flags'][flag]


def test_objtab_type_reserved_001():
    # Conflict kept by decision K5: the reserved type bits 7/6 stay as the device holds them, like ETS.
    assert _memory_entry(_group_object(0, True, size=7), b'\0\0\xc0', 0, 0x20)[2] == 0xC7


def test_sysb_order_001():
    # Conflict kept by decision K6: the ETS mask procedure completes the association table (LSM 2) before the
    # address table (LSM 1); CFG §3.5.2 loads the address table first. knxplain executes the mask procedure as is.
    procedure = next(p for p in bundled_mask_definition('MV-07B0').iter() if p.tag.endswith('Procedure')
                     and p.get('ProcedureType') == 'Load' and p.get('ProcedureSubType') == 'all')
    completed = [int(c.get('LsmIdx')) for c in procedure if c.tag.endswith('LdCtrlLoadCompleted')]
    assert completed.index(2) < completed.index(1)
