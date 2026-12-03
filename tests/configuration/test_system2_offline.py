"""System 2 (BCU2, LSM style) offline execution over the ETS mask procedure, chosen by ManagementModel Bcu2.

Synthetic products and peers (family_products.static_bcu/linked_bcu); no hardware evidence and no bus access. The
LSM 1/2 coupling of the simulated BCU2 is a synthetic assumption (docs/developer/status.md).
"""
import asyncio

import pytest

from family_archives import archive, offline_job
from family_products import LINKED, PROGRAM, linked_bcu, static_bcu

FLAGS = ('update', 'transmit', 'read_on_init', 'write', 'read', 'communication')
OBJECT_TABLE = 318  # static_bcu: count, RAM flag pointer, then (value pointer, config, type) per object 0..2


def changed_flags():
    return dict.fromkeys(FLAGS, False) | {'communication': True, 'write': True, 'transmit': True}


def configured(family, mask):
    return archive(*family(mask), table_configuration={'links': LINKED, 'flags': {'2': changed_flags()}})


def executed(raw):
    """Offline execution on the simulated device; returns the backend with its device."""
    from knxplain.programming.offline import OfflineProgrammingBackend, OfflineSystem2Execution
    context = OfflineSystem2Execution(raw)
    backend = OfflineProgrammingBackend(context)
    report = asyncio.run(backend.execute(context, lambda audit: None))
    assert report['success'], report.get('error')
    return context, backend


def memory(snapshot):
    regions = {}
    for kind in ('segments', 'table_segments', 'procedure_segments'):
        for segment in snapshot.get(kind, []):
            regions.update({segment['address'] + i: b for i, b in enumerate(bytes.fromhex(segment['data_hex']))})
    return regions


def test_registry_selects_the_system2_execution_for_bcu2():
    from knxplain.programming.execution_registry import execution_for
    assert execution_for('Bcu2', real=False).__name__ == 'OfflineSystem2Execution'
    with pytest.raises(ValueError, match='keine reale Ausführung'):
        execution_for('Bcu2', real=True)


@pytest.mark.parametrize('mask', ['MV-0020', 'MV-0021'])
def test_link_and_flag_change_run_offline_and_the_fresh_capture_equals_the_image(mask):
    context, report = offline_job(configured(static_bcu, mask))
    assert type(context).__name__ == 'OfflineSystem2Execution'
    assert report['simulation_only'] and not report['hardware_verified']
    assert report['native_profile_kind'] == 'bcu2_property_lsms'
    assert {r['object_index'] for r in report['trace'] if r['service'] == 'LoadEvent'} == {1, 2, 3}
    identities = {r['response_hex'] for r in report['trace'] if r['service'] == 'Identity'}
    assert identities == {mask[3:].lower() + PROGRAM.hex()}
    _, backend = executed(configured(static_bcu, mask))
    fresh, image = asyncio.run(backend.acquire(backend.context)), context.candidate()
    assert fresh['tables'] == image['tables'] and fresh['tables']['links'] == LINKED
    assert memory(fresh) == memory(image)


def test_the_flag_change_rewrites_only_the_configuration_byte_of_the_object():
    """Against the same link change without flags: the K-flag rule (unlinked object 0) applies to both runs. In
    both runs the new link 1/0/2 is the first link of object 2 and therefore sending in reserved slot 2."""
    links_only = archive(*static_bcu('MV-0020'), table_configuration={'links': LINKED, 'flags': {}})
    context, backend = executed(links_only)
    before = memory(asyncio.run(backend.acquire(context)))
    context, backend = executed(configured(static_bcu, 'MV-0020'))
    after = memory(asyncio.run(backend.acquire(context)))
    assert sorted(a for a in before if before[a] != after[a]) == [OBJECT_TABLE + 2 + 2 * 3 + 1]
    # 1/0/1 keeps its captured sending slot 1, the new 1/0/2 is the first link of object 2 and sends from slot 2
    assert bytes(after[298 + i] for i in range(7)) == bytes.fromhex('03' + 'fe00' + '0101' + '0202')


@pytest.mark.parametrize('mask', ['MV-0020', 'MV-0021'])
def test_moved_dynamic_tables_run_offline_and_the_fresh_capture_follows_the_device_pointer(mask):
    """Dynamic sibling of the static_bcu case: the link change moves the association table from 0x11B to 0x11D."""
    context, report = offline_job(configured(linked_bcu, mask))
    assert report['simulation_only'] and not report['hardware_verified']
    _, backend = executed(configured(linked_bcu, mask))
    fresh, image = asyncio.run(backend.acquire(backend.context)), context.candidate()
    assert fresh['tables'] == image['tables'] and fresh['tables']['links'] == LINKED
    assert fresh['tables']['association_location'] == 0x11D
    extents = [(s['object_index'], s['address'], s['size'], s['extent_source']) for s in fresh['table_segments']]
    assert extents == [(1, 278, 7, 'device_pointer'), (2, 285, 18, 'device_pointer')]
    assert extents == [(s['object_index'], s['address'], s['size'], s['extent_source'])
                       for s in image['table_segments']]
    assert memory(fresh) == memory(image)


def test_a_fresh_capture_with_reserved_slots_is_the_source_of_a_second_change():
    """Capture, change, execute, capture again, then a second change built from that fresh capture."""
    from knxplain.configuration.image import build_image, verify_image
    app, _ = linked_bcu('MV-0020')
    _, backend = executed(configured(linked_bcu, 'MV-0020'))
    fresh = asyncio.run(backend.acquire(backend.context))
    assert 0xFE in bytes.fromhex(fresh['tables']['association_hex'])[1::2]  # a reserved slot without address
    sha = fresh['source_sha256']
    second = build_image(app, fresh, {}, address='1.1.1', product_sha256=sha,
                         table_configuration={'links': [[1, '1/0/1']], 'flags': {}})
    verify_image(app, second, address='1.1.1', product_sha256=sha)
    assert second['tables']['links'] == [[1, '1/0/1']] and second['tables']['association_location'] == 0x11B
    assert second['bound_load_plan']['blockers'] == []


def archived_image(raw):
    import io, json, zipfile
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        return json.loads(archive.read('offline-image.json'))


def test_static_rebuild_masks_the_invalidated_bytes_and_dynamic_rebuild_masks_none():
    """InvalidateRange runs on the static path only (S2:1630, :1896). static_bcu: MaxGA 4, MaxZ 4; the rebuilt
    address table ends at 285, the association table (three reserved slots) at 305."""
    static = archived_image(configured(static_bcu, 'MV-0020'))
    masks = {s['address']: s.get('write_mask_hex') for s in static['segments'] + static['table_segments']}
    assert masks[278] == 'ff' * 7 + '00' * 4 + 'ff' * 9
    assert masks[298] == 'ff' * 7 + '00' * 2 + 'ff' * 11
    dynamic = archived_image(configured(linked_bcu, 'MV-0020'))
    assert all('write_mask_hex' not in s for s in dynamic['segments'] + dynamic['table_segments'])


def test_a_differing_preset_count_byte_stays_and_the_image_records_the_warning():
    """Rule 51: the product data presets count 5 for three objects, ETS keeps the byte and warns (S2:1740)."""
    import base64
    import hashlib
    from xml.etree import ElementTree as E
    from knxplain.configuration.image import build_image, verify_image
    from knxplain.configuration.reader import read_configuration
    from family_products import Management, WirePeer
    app, peer = static_bcu('MV-0020')
    segment = next(e for e in app.program.iter() if e.get('Id') == 'OT')
    E.SubElement(segment, 'Data').text = base64.b64encode(bytes([5]) + bytes(10)).decode()
    sha = hashlib.sha256(b'preset').hexdigest()
    snapshot = asyncio.run(read_configuration(Management(WirePeer(app.mask_version, peer)), '1.1.1', app, sha))
    image = build_image(app, snapshot, {}, address='1.1.1', product_sha256=sha,
                        table_configuration={'links': LINKED, 'flags': {}})
    verify_image(app, image, address='1.1.1', product_sha256=sha)
    assert memory(image)[OBJECT_TABLE] == 5
    assert image['warnings'] == ['Die Gruppenobjekttabelle behält die vorbelegte Anzahl 5 des Produkts, '
                                 'die Applikation hat 3 Objekte.']
    assert all('warnings' not in change for change in image['changes'])


def test_a_device_pointer_that_disagrees_with_the_captured_0x111_byte_is_refused():
    from knxplain.configuration.errors import ConfigurationReadError
    from knxplain.configuration.reader import read_configuration
    from family_products import Management, WirePeer
    app, peer = linked_bcu('MV-0020')
    peer.patch(0x111, b'\x1d')  # PID 7 of object 2 still names 0x11B
    with pytest.raises(ConfigurationReadError, match='0x111'):
        asyncio.run(read_configuration(Management(WirePeer(app.mask_version, peer)), '1.1.1', app, 'a' * 64))


def test_the_association_pointer_0x111_moves_on_the_device_with_dynamic_tables():
    context, backend = executed(configured(linked_bcu, 'MV-0020'))
    assert context.candidate()['tables']['association_location'] == 0x11D
    assert backend.device.memory.memory[0x111] == 0x1D
    backend.device.connected = True
    assert backend.device.execute({'service': 'ReadProperty', 'object_index': 2, 'property_id': 7, 'start_index': 1,
                                   'count': 1}) == bytes.fromhex('011d')


def test_simulated_load_completion_sets_unloaded_table_lsms_to_loaded():
    from knxplain.simulation.system2 import System2Device, System2Execution
    device = System2Device(System2Execution(configured(linked_bcu, 'MV-0020')))
    device.execute({'service': 'Connect'})
    for obj in (1, 2, 3):
        device.execute({'service': 'LoadEvent', 'object_index': obj, 'property_id': 5, 'data': bytes([4]) + bytes(9)})
    device.execute({'service': 'LoadEvent', 'object_index': 3, 'property_id': 5, 'data': bytes([1]) + bytes(9)})
    assert device.states == {1: 0, 2: 0, 3: 2}
    device.execute({'service': 'LoadEvent', 'object_index': 3, 'property_id': 5, 'data': bytes([2]) + bytes(9)})
    assert device.states == {1: 1, 2: 1, 3: 1}


def connected_device(states):
    from knxplain.simulation.system2 import System2Device, System2Execution
    device = System2Device(System2Execution(configured(static_bcu, 'MV-0020')))
    device.execute({'service': 'Connect'})
    device.states.update(states)
    return device


def write(device, address, data):
    return device.execute({'service': 'MemoryWrite', 'address': address, 'count': len(data), 'data': data})


def test_a_procedure_write_after_load_completion_is_accepted():
    device = connected_device({1: 1, 2: 1, 3: 1})
    write(device, 281, b'\x07')
    assert device.memory.memory[281] == 7


@pytest.mark.parametrize('states,address', [({3: 0}, 281), ({3: 2}, 281), ({1: 1, 2: 1, 3: 1}, 279)],
                         ids=['payload-before-load', 'payload-while-loading', 'address-outside-the-procedure'])
def test_an_out_of_order_or_foreign_bcu2_write_is_refused(states, address):
    from knxplain.downloads.engine import SimulationError
    device = connected_device(states)
    before = device.memory.memory[address]
    with pytest.raises(SimulationError, match='Maskenprozedur'):
        write(device, address, b'\x07')
    assert device.memory.memory[address] == before


def bcu2_sections():
    ops = [('LdCtrlConnect', None), ('LdCtrlUnload', 1), ('LdCtrlUnload', 3), ('LdCtrlLoad', 3),
           ('LdCtrlLoadCompleted', 3), ('LdCtrlRestart', None)]
    return [{'index': i, 'operation': name, 'attributes': {} if lsm is None else {'LsmIdx': str(lsm)}}
            for i, (name, lsm) in enumerate(ops)]


def test_an_unload_only_lsm_needs_a_declared_coupling_before_restart():
    from knxplain.downloads.sessions import validate_sections
    from knxplain.transport.apdu import APDUError
    with pytest.raises(APDUError, match='unfinished load phases'):
        validate_sections(bcu2_sections())
    with pytest.raises(APDUError, match='unfinished load phases'):
        validate_sections(bcu2_sections(), coupled={3: (2,)})
    assert validate_sections(bcu2_sections(), coupled={3: (1, 2)}) == set()


def test_the_final_memory_check_expects_the_last_written_value_per_address():
    from knxplain.downloads.engine import last_written
    requests = [{'service': 'MemoryWrite', 'address': 269, 'count': 1, 'data_hex': '00'},
                {'service': 'MemoryWrite', 'address': 268, 'count': 3, 'data_hex': 'aabbcc'},
                {'service': 'MemoryWrite', 'address': 269, 'count': 1, 'data_hex': 'ff'}]
    assert [r['data_hex'] for r in last_written(requests)] == ['aaffcc', 'ff']
    requests[1]['expected_readback_hex'] = 'aabbcc'
    assert all(r.get('expected_readback_hex', r['data_hex']) == r['data_hex'] for r in last_written(requests))


def test_0025_without_a_product_procedure_is_refused_with_the_existing_blocker():
    """Fixed tables: 0025 has no mask procedure, so only a product segment can hold 0x111."""
    from knxplain.programming.job import context_for
    with pytest.raises(ValueError, match='mask_without_load_procedure'):
        context_for(archive(*static_bcu('MV-0025')), {}, '', simulated=True)


def test_dynamic_0025_without_a_captured_0x111_byte_is_refused_at_capture():
    from knxplain.configuration.errors import ConfigurationReadError
    from knxplain.configuration.reader import read_configuration
    from family_products import Management, WirePeer
    app, peer = linked_bcu('MV-0025')
    with pytest.raises(ConfigurationReadError, match='0x111 wurde nicht ausgelesen'):
        asyncio.run(read_configuration(Management(WirePeer(app.mask_version, peer)), '1.1.1', app, 'a' * 64))


@pytest.mark.parametrize('family,mask', [(linked_bcu, 'MV-0020'), (static_bcu, 'MV-0025')])
def test_real_system2_execution_stays_refused(family, mask):
    from knxplain.programming.job import context_for
    with pytest.raises(ValueError, match=f'0x{mask[3:]}.*nicht freigegeben'):
        context_for(archive(*family(mask)), {}, '', simulated=False)
