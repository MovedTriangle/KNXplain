"""System 1 (BCU1, TP 0010-0013 and PL 1011-1013) offline execution over the ETS mask procedure, chosen by
ManagementModel Bcu1.

Synthetic products and peers (family_products.linked_bcu/system1_full); no hardware evidence and no bus access. The
simulated BCU1 has no load state machines and no interface objects; its assumptions are listed in
docs/developer/status.md.
"""
import asyncio

import pytest

from family_archives import archive, offline_job
from family_products import LINKED, PROGRAM, linked_bcu, system1_full

FLAGS = ('update', 'transmit', 'read_on_init', 'write', 'read', 'communication')
RESPONDER = 0x8000


def changed_flags():
    return dict.fromkeys(FLAGS, False) | {'communication': True, 'write': True, 'transmit': True}


def pl_responder(mask):
    """linked_bcu with bit 15 set on the address table entry 1/0/1 (0x0801) of a PL mask."""
    app, peer = linked_bcu(mask)
    peer.patch(281, b'\x88')
    return app, peer


def configured(family, mask):
    return archive(*family(mask), table_configuration={'links': LINKED, 'flags': {'2': changed_flags()}})


def executed(raw):
    from knxplain.programming.offline import OfflineProgrammingBackend, OfflineSystem1Execution
    context = OfflineSystem1Execution(raw)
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


def archived_image(raw):
    import io, json, zipfile
    with zipfile.ZipFile(io.BytesIO(raw)) as packed:
        return json.loads(packed.read('offline-image.json'))


@pytest.mark.parametrize('mask', ['MV-0012', 'MV-1012'])
def test_dynamic_rebuild_excludes_the_bytes_up_to_the_nominal_association_end(mask):
    """S1:1583/1621: nominal association table 0x11B > 0x119, so ETS invalidates 0x119 up to 0x11B + 1 + 2*4 = 0x124.
    The rebuilt tables end at 0x122 (address table 0x116..0x11A, three reserved slots 0x11B..0x121)."""
    raw = archive(*linked_bcu(mask), table_configuration={'links': [[1, '1/0/1']], 'flags': {}})
    image = archived_image(raw)
    excluded = sorted(s['address'] + i for s in image['segments'] + image['table_segments']
                      for i, m in enumerate(bytes.fromhex(s.get('write_mask_hex', '')) or b'') if m == 0)
    assert excluded == [0x122, 0x123]
    assert offline_job(raw)[1]['success']


@pytest.mark.parametrize('family,mask', [(linked_bcu, 'MV-0012'), (pl_responder, 'MV-1012')], ids=['0012', '1012'])
def test_link_and_flag_change_run_offline_and_the_fresh_capture_equals_the_image(family, mask):
    context, report = offline_job(configured(family, mask))
    assert type(context).__name__ == 'OfflineSystem1Execution'
    assert report['simulation_only'] and not report['hardware_verified']
    assert report['native_profile_kind'] == 'bcu1_memory'
    services = {r['service'] for r in report['trace']}
    assert services <= {'Connect', 'Identity', 'MemoryRead', 'MemoryWrite', 'Restart', 'Disconnect'}
    assert {r['response_hex'] for r in report['trace'] if r['service'] == 'Identity'} == {mask[3:].lower() + PROGRAM.hex()}
    _, backend = executed(configured(family, mask))
    fresh, image = asyncio.run(backend.acquire(backend.context)), context.candidate()
    assert fresh['tables'] == image['tables'] and fresh['tables']['links'] == LINKED
    assert fresh['tables']['association_location'] == 0x11D and backend.device.memory.memory[0x111] == 0x1D
    assert [(s['address'], s['size'], s['extent_source']) for s in fresh['table_segments']] == \
        [(278, 7, 'device_pointer'), (285, 18, 'device_pointer')]
    assert memory(fresh) == memory(image)
    assert fresh['application_state_evidence'] == {'resource': 'ApplicationRunStatus', 'before': '30', 'after': '30'}


def group_words(tables):
    entries = bytes.fromhex(tables['address_hex'])[3:]
    return [int.from_bytes(entries[i:i + 2], 'big') for i in range(0, len(entries), 2)]


def test_an_unchanged_pl_download_writes_and_reads_back_the_responder_bit():
    context, backend = executed(archive(*pl_responder('MV-1012')))
    fresh = asyncio.run(backend.acquire(context))
    assert group_words(fresh['tables']) == [0x0801 | RESPONDER]
    assert fresh['tables'] == context.candidate()['tables']


@pytest.mark.parametrize('links,words', [
    (LINKED, [0x0801 | RESPONDER, 0x0802]),  # kept address keeps bit 15, new address has none
    ([[1, '1/0/3']], [0x0803]),  # the responder address leaves the table, the new one has no bit
], ids=['kept-and-new', 'removed'])
def test_a_pl_link_change_carries_responder_bits_of_kept_addresses_over_from_the_capture(links, words):
    """Project links carry no acknowledge information, so the rebuild takes bit 15 from the capture."""
    raw = archive(*pl_responder('MV-1012'), table_configuration={'links': links, 'flags': {}})
    context, backend = executed(raw)
    fresh = asyncio.run(backend.acquire(context))
    assert group_words(fresh['tables']) == group_words(context.candidate()['tables']) == words
    assert fresh['tables'] == context.candidate()['tables'] and memory(fresh) == memory(context.candidate())


def fixed_tables(mask):
    """system1_full with RunError 0x10D = FF, the value the procedure ends with (it lies in the product segment H)."""
    app, peer = system1_full(mask)
    peer.patch(269, b'\xff')
    return app, peer


@pytest.mark.parametrize('mask', ['MV-0012', 'MV-1012'])
def test_fixed_tables_in_product_segments_run_offline_and_the_fresh_capture_equals_the_image(mask):
    """Every byte the procedure writes from the image lies in a product segment; no procedure capture needed."""
    context, _ = offline_job(archive(*fixed_tables(mask)))
    _, backend = executed(archive(*fixed_tables(mask)))
    fresh, image = asyncio.run(backend.acquire(backend.context)), context.candidate()
    assert fresh['tables'] == image['tables'] and memory(fresh) == memory(image)


def test_a_fresh_capture_with_reserved_slots_is_the_source_of_a_second_change():
    from knxplain.configuration.image import build_image, verify_image
    app, _ = linked_bcu('MV-0012')
    context, backend = executed(configured(linked_bcu, 'MV-0012'))
    fresh = asyncio.run(backend.acquire(context))
    assert 0xFE in bytes.fromhex(fresh['tables']['association_hex'])[1::2]
    sha = fresh['source_sha256']
    second = build_image(app, fresh, {}, address='1.1.1', product_sha256=sha,
                         table_configuration={'links': [[1, '1/0/1']], 'flags': {}})
    verify_image(app, second, address='1.1.1', product_sha256=sha)
    assert second['tables']['links'] == [[1, '1/0/1']] and second['tables']['association_location'] == 0x11B
    assert second['bound_load_plan']['blockers'] == []


def connected_device():
    from knxplain.simulation.system1 import System1Device, System1Execution
    device = System1Device(System1Execution(configured(linked_bcu, 'MV-0012')))
    device.execute({'service': 'Connect'})
    return device


def write(device, address, data):
    return device.execute({'service': 'MemoryWrite', 'address': address, 'count': len(data), 'data': data})


def test_a_write_inside_the_procedure_and_the_mask_segment_is_accepted():
    device = connected_device()
    device.memory.memory[281] = 0
    write(device, 281, b'\x08')  # the image byte: high byte of 1/0/1 (0x0801)
    assert device.memory.memory[281] == 8


def test_the_inline_ram_clear_of_the_procedure_is_accepted():
    device = connected_device()
    write(device, 206, bytes(9))
    assert [device.memory.memory[a] for a in range(206, 215)] == [0] * 9


@pytest.mark.parametrize('address,data', [(279, b'\x07'), (96, b'\x00'), (206, b'\x01'), (511, b'\x07'), (281, b'\x09')],
                         ids=['individual-address', 'run-status', 'ram-not-the-inline-data', 'segment-not-procedure',
                              'not-the-image-byte'])
def test_a_write_outside_the_mask_procedure_is_refused(address, data):
    from knxplain.downloads.engine import SimulationError
    device = connected_device()
    before = device.memory.memory.get(address)
    with pytest.raises(SimulationError, match='Maskenprozedur'):
        write(device, address, data)
    assert device.memory.memory.get(address) == before


@pytest.mark.parametrize('service', ['ReadProperty', 'Description', 'LoadEvent', 'WriteProperty'])
def test_the_bcu1_model_has_no_interface_objects(service):
    from knxplain.downloads.engine import SimulationError
    device = connected_device()
    with pytest.raises(SimulationError, match='keine Interface-Objekte'):
        device.execute({'service': service, 'object_index': 0, 'property_id': 14, 'start_index': 1, 'count': 1,
                        'data': bytes(10)})


def test_the_run_status_keeps_its_captured_value_through_the_download():
    _, backend = executed(configured(linked_bcu, 'MV-0012'))
    assert backend.device.memory.memory[96] == 0x30


@pytest.mark.parametrize('mask', ['MV-0012', 'MV-1012'])
def test_real_system1_execution_stays_refused(mask):
    from knxplain.programming.job import context_for
    with pytest.raises(ValueError, match=f'0x{mask[3:]}.*nicht freigegeben'):
        context_for(archive(*linked_bcu(mask)), {}, '', simulated=False)
