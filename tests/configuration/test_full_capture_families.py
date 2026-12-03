"""Full offline-capable capture for every mask family with group communication.

Synthetic products and protocol peers only (family_products); no hardware evidence.
"""
import asyncio
import hashlib

import pytest

from knxplain.configuration.decoding import decode_snapshot
from knxplain.configuration.errors import ConfigurationReadError
from knxplain.configuration.reader import read_configuration
from knxplain.devices.masks.catalog import MaskCatalog
from family_products import (ASSOCIATION, M112_OBJECTS, MEMORY_OBJECTS, PL_ADDRESS, PROPERTY_OBJECTS,
                             SYSTEM_B_OBJECTS, ADDRESS, Management, WirePeer, capture, padded, system1, system2,
                             system300, system300_legacy, system7, system_b)


def segment(snapshot, identifier):
    return next(s for s in snapshot['segments'] if s['id'] == identifier)


def table_segments(snapshot):
    return {s['object_index']: (s['address'], bytes.fromhex(s['data_hex'])) for s in snapshot['table_segments']}


@pytest.mark.parametrize('mask', ['MV-0011', 'MV-1011'])
def test_system1_captures_tables_object_segment_pointer_byte_and_run_status(mask):
    snapshot = capture(*system1(mask))
    address = PL_ADDRESS if mask == 'MV-1011' else ADDRESS
    assert table_segments(snapshot) == {1: (278, padded(address)), 2: (384, padded(ASSOCIATION))}
    assert snapshot['tables']['layout'] == 'memory'
    assert (snapshot['tables']['address_location'], snapshot['tables']['association_location']) == (278, 384)
    assert bytes.fromhex(segment(snapshot, 'OT')['data_hex']) == MEMORY_OBJECTS
    assert bytes.fromhex(segment(snapshot, 'SYS')['data_hex'])[0x11] == 0x80
    assert snapshot['application_state_evidence'] == {'resource': 'ApplicationRunStatus', 'before': '30', 'after': '30'}
    assert 'application_load_state_before' not in snapshot


def test_system2_lsm_captures_tables_object_segment_and_load_state():
    snapshot = capture(*system2())
    assert table_segments(snapshot) == {1: (512, padded(ADDRESS)), 2: (768, padded(ASSOCIATION))}
    assert bytes.fromhex(segment(snapshot, 'OT')['data_hex']) == MEMORY_OBJECTS
    assert snapshot['application_load_state_before'] == snapshot['application_load_state_after'] == '01'


def test_system2_simple_management_is_rejected_with_its_reason():
    app, peer = system2(style_byte=0x80)
    with pytest.raises(ConfigurationReadError, match='LSM') as failure:
        asyncio.run(read_configuration(Management(WirePeer(app.mask_version, peer)), '1.1.1', app, 'a' * 64))
    assert failure.value.snapshot['complete'] is False


def test_system7_0701_captures_tables_object_segment_and_memory_load_state():
    snapshot = capture(*system7())
    assert table_segments(snapshot) == {1: (16384, padded(ADDRESS)), 2: (16640, padded(ASSOCIATION))}
    assert bytes.fromhex(segment(snapshot, 'OT')['data_hex']) == M112_OBJECTS
    assert snapshot['application_state_evidence'] == {'resource': 'ApplicationLoadStatus', 'before': '01', 'after': '01'}


def test_system300_legacy_descriptor_captures_table_memory_at_the_product_locations():
    snapshot = capture(*system300_legacy())
    assert table_segments(snapshot) == {1: (278, padded(ADDRESS)), 2: (384, padded(ASSOCIATION))}
    assert (snapshot['tables']['address_location'], snapshot['tables']['association_location']) == (278, 384)
    assert bytes.fromhex(segment(snapshot, 'OT')['data_hex']) == MEMORY_OBJECTS
    assert snapshot['application_load_state_before'] == '01'


def test_system300_property_descriptor_captures_object_table_property():
    snapshot = capture(*system300())
    group = snapshot['group_object_table']
    assert (group['object_index'], group['property_id'], group['count']) == (1, 51, 8)
    assert bytes.fromhex(group['data_hex']) == PROPERTY_OBJECTS
    assert group['sha256'] == hashlib.sha256(PROPERTY_OBJECTS).hexdigest()
    assert snapshot['tables']['layout'] == 'property' and snapshot['table_segments'] == []
    assert snapshot['application_load_state_before'] == '01'


def test_system_b_17b0_captures_group_object_table():
    snapshot = capture(*system_b())
    group = snapshot['group_object_table']
    assert (group['object_index'], group['property_id'], group['count']) == (3, 23, 8)
    assert bytes.fromhex(group['data_hex']) == SYSTEM_B_OBJECTS
    assert snapshot['application_load_state_before'] == '01'
    assert sorted((r['before']['object_index'], r['before']['property_id'])
                  for r in snapshot['resource_properties']) == [(4, 13), (5, 13)]


def test_a_changed_table_after_the_capture_is_rejected():
    app, peer = system7()
    original = peer.memory

    async def memory(address, count, max_apdu=15):
        raw = await original(address, count, max_apdu)
        if address == 4096:
            peer.data[16384] = padded(bytes.fromhex('03110109011235'))
        return raw
    peer.memory = memory
    with pytest.raises(ConfigurationReadError, match='Tabellen'):
        asyncio.run(read_configuration(Management(WirePeer(app.mask_version, peer)), '1.1.1', app, 'a' * 64))


def test_a_changed_state_evidence_is_rejected_offline():
    from knxplain.configuration.decoding import SnapshotError
    app, peer = system1('MV-0011')
    snapshot = capture(app, peer)
    snapshot['application_state_evidence']['after'] = '00'
    with pytest.raises(SnapshotError):
        decode_snapshot(app, snapshot, address='1.1.1', product_sha256='a' * 64)


APPLICATION_MASKS = [(0x0010, None), (0x0011, None), (0x0012, None), (0x0013, None), (0x1011, None),
                     (0x1012, None), (0x1013, None), (0x0020, None), (0x0021, None), (0x0025, None),
                     (0x0700, None), (0x0701, None), (0x0705, None), (0x2705, None), (0x5705, None),
                     (0x0300, '01000000000000000000'), (0x0300, '01000001000000000000'),
                     (0x07B0, None), (0x17B0, None), (0x27B0, None), (0x57B0, None)]


@pytest.mark.parametrize('mask,descriptor', APPLICATION_MASKS)
def test_masks_with_table_resources_and_a_formatter_offer_offline_download(mask, descriptor):
    profile = MaskCatalog().resolve(mask, management_descriptor=descriptor)
    assert profile.supports('communication_tables') and profile.supports('offline_download')


@pytest.mark.parametrize('mask', [0x0300, 0x0900, 0x0910, 0x1900, 0x2920, 0x0310, 0x0001])
def test_masks_without_application_tables_offer_no_offline_download(mask):
    profile = MaskCatalog().resolve(mask)
    assert not profile.supports('communication_tables') and not profile.supports('offline_download')


def test_a_bcu1_snapshot_with_forged_load_state_fields_is_rejected():
    from knxplain.configuration.decoding import SnapshotError
    app, peer = system1('MV-0011')
    snapshot = capture(app, peer)
    del snapshot['application_state_evidence']
    snapshot.update(application_load_state_before='01', application_load_state_after='01')
    with pytest.raises(SnapshotError, match='Zustandsnachweis'):
        decode_snapshot(app, snapshot, address='1.1.1', product_sha256='a' * 64)


def test_a_property_lsm_snapshot_with_a_family_state_form_is_rejected():
    from knxplain.configuration.decoding import SnapshotError
    app, peer = system2()
    snapshot = capture(app, peer)
    del snapshot['application_load_state_before'], snapshot['application_load_state_after']
    snapshot['application_state_evidence'] = {'resource': 'ApplicationLoadStatus', 'before': '01', 'after': '01'}
    with pytest.raises(SnapshotError, match='Zustandsnachweis'):
        decode_snapshot(app, snapshot, address='1.1.1', product_sha256='a' * 64)


def test_a_snapshot_of_another_family_is_rejected():
    from knxplain.configuration.decoding import SnapshotError
    app, peer = system7()
    snapshot = capture(app, peer)
    snapshot['mask_family'] = 'system1'
    with pytest.raises(SnapshotError, match='anderen Maskenfamilie'):
        decode_snapshot(app, snapshot, address='1.1.1', product_sha256='a' * 64)


def test_table_memory_without_the_tables_just_read_is_refused():
    app, peer = system7()
    original = peer.memory

    async def memory(address, count, max_apdu=15):
        if (address, count) == (16640, 9):  # only the read of the whole product extent differs
            return padded(bytes.fromhex('0201040207'))
        return await original(address, count, max_apdu)
    peer.memory = memory
    with pytest.raises(ConfigurationReadError, match='Tabellenspeicher'):
        asyncio.run(read_configuration(Management(WirePeer(app.mask_version, peer)), '1.1.1', app, 'a' * 64))


def test_a_table_without_its_product_code_segment_is_refused():
    from knxplain.configuration.communication_capture import table_extents
    app, _ = system7()
    app.program.find('Static/AssociationTable').set('CodeSegment', 'MISSING')
    with pytest.raises(ConfigurationReadError, match='AssociationTable'):
        table_extents(app, {'segments': []})


def test_a_short_table_memory_answer_is_refused():
    app, peer = system7()
    original = peer.memory

    async def memory(address, count, max_apdu=15):
        raw = await original(address, count, max_apdu)
        return raw[:-1] if (address, count) == (16384, 9) else raw
    peer.memory = memory
    with pytest.raises(ConfigurationReadError):
        asyncio.run(read_configuration(Management(WirePeer(app.mask_version, peer)), '1.1.1', app, 'a' * 64))
