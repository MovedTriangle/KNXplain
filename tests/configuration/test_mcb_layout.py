from device_fixtures import reading_device
from fixture_data import fixture_path
import asyncio
import binascii
import copy
import hashlib
from types import SimpleNamespace
from xml.etree import ElementTree as E

import pytest
from xknx.telegram import apci

from cross_cutting.test_parameter_memory import fixture, decode
from configuration.test_configuration_reader import Connection, Management
from knxplain.configuration import reader as reader
from knxplain.devices.table_data import RawTables
from knxplain.devices.masks.system7.layout import mcb_layout
from knxplain.configuration.decoding import SnapshotError


class MCBConnection(Connection):
    def __init__(self, *, corrupt_memory=False, changed_after=False):
        super().__init__()
        self.corrupt_memory = corrupt_memory
        self.changed_after = changed_after
        self.descriptions = 0
        raw = bytes.fromhex('01 ff fe 00 aa')
        self.mcb = b'\x00\x00\x00\x05\x00\xf3' + binascii.crc_hqx(raw, 0xffff).to_bytes(2, 'big')
        self.mcb += bytes.fromhex('00 00 00 03 00 f2 00 00')

    async def request(self, payload, **kwargs):
        if isinstance(payload, apci.PropertyDescriptionRead):
            self.sent.append(payload)
            assert payload.object_index == 3 and payload.property_id == 27
            self.descriptions += 1
            return SimpleNamespace(payload=SimpleNamespace(property_id=27, type_=24, max_count=2))
        if isinstance(payload, apci.PropertyValueRead) and payload.property_id == 27:
            self.sent.append(payload)
            if payload.start_index == 0:
                data = b'\x00\x02'
            else:
                raw = self.mcb
                if self.changed_after and self.descriptions > 1:
                    raw = raw[:-1] + b'\x01'
                start = (payload.start_index-1)*8
                data = raw[start:start+payload.count*8]
            return SimpleNamespace(payload=SimpleNamespace(data=data, count=payload.count))
        result = await super().request(payload, **kwargs)
        if self.corrupt_memory and isinstance(payload, apci.MemoryRead):
            result.payload.data = b'\x00' + result.payload.data[1:]
        return result


def app_fixture(tmp_path):
    _, app, sample = fixture(tmp_path)
    static = app.program.find('Static')
    E.SubElement(static.find('Code'), 'AbsoluteSegment', Id='TABLE', Address='8192', Size='511')
    E.SubElement(static, 'AssociationTable', CodeSegment='TABLE', Offset='0')
    procedure = E.SubElement(E.SubElement(static, 'LoadProcedures'), 'LoadProcedure')
    E.SubElement(procedure, 'LdCtrlAbsSegment', LsmIdx='3', SegType='0', Address='4096', Size='5', Access='243', MemType='3', SegFlags='128')
    E.SubElement(procedure, 'LdCtrlAbsSegment', LsmIdx='3', SegType='0', Address='5000', Size='3', Access='242', MemType='3', SegFlags='128')
    E.SubElement(procedure, 'LdCtrlLoadImageProp', ObjIdx='3', PropId='27', Count='2')
    E.SubElement(static.find('Code'), 'AbsoluteSegment', Id='UNBOUND', Address='4101', Size='1')
    p = E.SubElement(static.find('Parameters'), 'Parameter', Id='UNKNOWN', Name='Unverified value', ParameterType='BOOL', Value='0')
    E.SubElement(p, 'Memory', CodeSegment='UNBOUND', Offset='0', BitOffset='0')
    E.SubElement(static.find('ParameterRefs'), 'ParameterRef', Id='UNVERIFIED', RefId='UNKNOWN')
    return app, sample


async def moved_tables(*args):
    return RawTables('property', b'', b'', None, 8200)


def capture(tmp_path, monkeypatch):
    app, sample = app_fixture(tmp_path)
    monkeypatch.setattr(reader, 'read_raw_tables', moved_tables)
    conn = MCBConnection()
    snapshot = asyncio.run(reader.read_configuration(Management(conn), '1.1.1', app, sample['source_sha256']))
    return app, snapshot, conn


def test_moved_tables_accept_only_crc_verified_segments_and_keep_unbound_unknown(tmp_path, monkeypatch):
    app, snapshot, conn = capture(tmp_path, monkeypatch)
    assert snapshot['complete'] and not snapshot['coverage_complete'] and not snapshot['written']
    assert len(snapshot['segments']) == 1
    assert snapshot['read_plan']['excluded_segments'][0]['id'] == 'UNBOUND'
    assert all(type(p) in reader.READ_APCI for p in conn.sent)
    assert not any(isinstance(p, apci.MemoryRead) and p.address == 4101 for p in conn.sent)
    result = decode(app, snapshot)
    assert len(result['values']) == 3 and 'UNVERIFIED' not in result['values']
    assert result['unread_segments'] == ['UNBOUND'] and not result['visible_parameters_complete']
    saved = reader.save_reading(tmp_path/'readings', snapshot, app, device=reading_device(snapshot))
    assert saved['saved']


@pytest.mark.parametrize('changed_after,corrupt_memory,message', [
    (True, False, 'geändert'), (False, True, 'MCB-CRC'),
])
def test_failed_crc_or_unstable_mcb_is_never_promoted(tmp_path, monkeypatch, changed_after, corrupt_memory, message):
    app, snapshot, _ = capture(tmp_path, monkeypatch)
    directory = tmp_path/'readings'
    reader.save_reading(directory, snapshot, app, device=reading_device(snapshot))
    before = (directory/'acme_a4_2917dbd20f7b5633ba519ca8077600e1.json').read_bytes()
    conn = MCBConnection(changed_after=changed_after, corrupt_memory=corrupt_memory)
    with pytest.raises(reader.ConfigurationReadError, match=message) as error:
        asyncio.run(reader.read_configuration(Management(conn), '1.1.1', app, snapshot['source_sha256']))
    assert not error.value.snapshot['complete']
    reader.save_reading(directory, error.value.snapshot, app, activate=False, device=reading_device(error.value.snapshot))
    assert (directory/'acme_a4_2917dbd20f7b5633ba519ca8077600e1.json').read_bytes() == before


def test_offline_decoder_recomputes_crc_even_if_memory_sha_was_recomputed(tmp_path, monkeypatch):
    app, snapshot, _ = capture(tmp_path, monkeypatch)
    raw = bytes.fromhex('00 ff fe 00 aa')
    snapshot['segments'][0].update(data_hex=raw.hex(), sha256=hashlib.sha256(raw).hexdigest())
    with pytest.raises(SnapshotError, match='MCB-CRC'): decode(app, snapshot)


def test_candidate_mcb_updates_only_crc_for_changed_captured_segment(tmp_path, monkeypatch):
    from cross_cutting.test_configuration import LIMIT
    from knxplain.configuration.image import build_image, verify_image
    app, snapshot, _ = capture(tmp_path, monkeypatch)
    original = copy.deepcopy(snapshot)
    image = build_image(app, snapshot, {LIMIT:'-1'}, address='1.1.1', product_sha256=snapshot['source_sha256'])
    before = bytes.fromhex(snapshot['layout_validation']['mcb_before']['data_hex'])
    after = bytes.fromhex(image['candidate_mcb']['data_hex'])
    assert after[:6] == before[:6] and after[8:] == before[8:]
    expected = binascii.crc_hqx(bytes.fromhex('01ffff00aa'), 0xffff).to_bytes(2,'big')
    assert after[6:8] == expected and after[6:8] != before[6:8]
    assert snapshot == original
    verify_image(app, image, address='1.1.1', product_sha256=snapshot['source_sha256'])


def test_offline_decoder_rejects_unbound_added_memory(tmp_path, monkeypatch):
    app, snapshot, _ = capture(tmp_path, monkeypatch)
    snapshot['segments'].append({'id':'UNBOUND','address':4101,'size':1,'data_hex':'00','sha256':hashlib.sha256(b'\x00').hexdigest()})
    with pytest.raises(SnapshotError, match='nicht eindeutig'): decode(app, snapshot)


def rewrite_mcb(snapshot, name, rewrite):
    part = snapshot['layout_validation'][name]
    raw = rewrite(bytes.fromhex(part['data_hex']))
    part.update(data_hex=raw.hex(), sha256=hashlib.sha256(raw).hexdigest())


def memory_read_indexes(snapshot):
    return [i for i, r in enumerate(snapshot['audit']) if r['type'] == 'MemoryRead']


def change_mcb_size(snapshot):
    for name in ('mcb_before', 'mcb_after'):
        rewrite_mcb(snapshot, name, lambda raw: b'\x00\x00\x00\x06' + raw[4:])


def change_mcb_after_the_memory_reads(snapshot):
    rewrite_mcb(snapshot, 'mcb_after', lambda raw: raw[:-1] + b'\x01')


def drop_the_reads_before_the_mcb(snapshot):
    snapshot['audit'] = snapshot['audit'][min(memory_read_indexes(snapshot)):]


def drop_the_reads_after_the_mcb(snapshot):
    snapshot['audit'] = snapshot['audit'][:max(memory_read_indexes(snapshot)) + 1]


@pytest.mark.parametrize('mutate', [
    pytest.param(lambda snapshot: snapshot.pop('layout_validation'), id='missing_proof'),
    pytest.param(lambda snapshot: snapshot.update(application_object=4), id='wrong_object'),
    pytest.param(lambda snapshot: snapshot['layout_validation']['mcb_before'].update(data_type=18), id='wrong_type'),
    pytest.param(change_mcb_size, id='changed_size'),
    pytest.param(change_mcb_after_the_memory_reads, id='changed_after'),
    pytest.param(drop_the_reads_before_the_mcb, id='no_before_reads'),
    pytest.param(drop_the_reads_after_the_mcb, id='no_after_reads'),
])
def test_offline_decoder_requires_complete_stable_product_bound_mcb_evidence(tmp_path, monkeypatch, mutate):
    app, snapshot, _ = capture(tmp_path, monkeypatch)
    mutate(snapshot)
    with pytest.raises(SnapshotError): decode(app, snapshot)


def test_ambiguous_load_descriptions_do_not_authorize_a_fallback(tmp_path):
    app, _ = app_fixture(tmp_path)
    node = app.program.find('.//LoadProcedures')
    other = copy.deepcopy(node[0])
    other[0].set('Access', '242')
    node.append(other)
    with pytest.raises(ValueError, match='eindeutige'): mcb_layout(app, 3)


@pytest.mark.parametrize('bad_layout', ['duplicate', 'overlap'])
def test_ambiguous_or_overlapping_segment_addresses_are_rejected(tmp_path, bad_layout):
    app, _ = app_fixture(tmp_path)
    if bad_layout == 'duplicate':
        code = app.program.find('.//Code')
        extra = copy.deepcopy(code[0])
        extra.set('Id', 'DUPLICATE')
        code.append(extra)
    else:
        app.program.find('.//LoadProcedure')[1].set('Address', '4098')
    with pytest.raises(ValueError): mcb_layout(app, 3)


def test_real_gira_capture_revalidates_both_crcs_and_retains_internal_ets_gap():
    import json
    from pathlib import Path
    from knxplain.products.application import Application
    from knxplain.configuration.decoding import decode_snapshot
    product = fixture_path('projects/haus/products/Gira_ETS6_product_data.knxprod')
    path = fixture_path('projects/haus/device-readings/1.1.4.json')
    snapshot = json.loads(path.read_text())['snapshot']
    app = Application.load(product, snapshot['application'])
    result = decode_snapshot(app, snapshot, address='1.1.4', product_sha256=hashlib.sha256(product.read_bytes()).hexdigest())
    assert result['decoded_count'] == 313 and result['reference_count'] == 439  # 2 selectors proven by object sizes
    assert snapshot['layout_validation']['mode'] == 'mcb_crc16'
    assert len(snapshot['segments']) in {2, 3}
    # AS-4BAD holds only the ETS-internal download markers (Access None) and has no device CRC: it does not block coverage.
    assert result['coverage_complete'] and result['unread_segments'] == [] and result['internal_segments'] == [app.id+'_AS-4BAD']
    assert not result['visible_parameters_complete']
    names = {r['name']: r for r in result['parameters']}
    for marker in ('ETS_Download_I', 'ETS_Download_II'):
        assert names[marker]['value'] is None and names[marker]['ets_internal'] is True and len(names[marker]['raw_hex']) == 2
    assert sum(1 for r in result['parameters'] if r.get('ets_internal')) == 2


def gap_capture(tmp_path, monkeypatch, access):
    app, sample = app_fixture(tmp_path)
    if access:
        next(p for p in app.program.iter() if p.get('Id') == 'UNKNOWN').set('Access', access)
    static = app.program.find('Static')
    E.SubElement(static.find('Code'), 'AbsoluteSegment', Id='TASK', Address='4102', Size='3')
    static.find('.//LoadProcedure')[1].set('Address', '4102')
    E.SubElement(static.find('.//LoadProcedure'), 'LdCtrlAbsSegment', LsmIdx='3', SegType='0',
                 Address='4101', Size='1', Access='242', MemType='3', SegFlags='0')
    task = b'\x12\x34\x56'

    class GapConnection(MCBConnection):
        async def request(self, payload, **kwargs):
            if isinstance(payload, apci.MemoryRead) and payload.address in {4101, 4102}:
                self.sent.append(payload)
                raw = b'\x02' if payload.address == 4101 else task
                return SimpleNamespace(payload=SimpleNamespace(address=payload.address, data=raw))
            return await super().request(payload, **kwargs)

    conn = GapConnection()
    conn.mcb = conn.mcb[:-2] + binascii.crc_hqx(task, 0xffff).to_bytes(2, 'big')
    monkeypatch.setattr(reader, 'read_raw_tables', moved_tables)
    snapshot = asyncio.run(reader.read_configuration(Management(conn), '1.1.1', app, sample['source_sha256']))
    return app, sample, snapshot


GAP_ACCESS = pytest.mark.parametrize('access', [None, 'None'], ids=['access-default', 'access-none'])


@GAP_ACCESS
def test_reader_captures_unreferenced_crc_code_and_keeps_the_gap_unverified(tmp_path, monkeypatch, access):
    app, _, snapshot = gap_capture(tmp_path, monkeypatch, access)
    assert {s['id'] for s in snapshot['segments']} == {app.id+'_AS-1', 'TASK'}
    gap = snapshot['supplemental_segments'][0]
    assert gap['id'] == 'UNBOUND' and gap['data_hex'] == gap['repeat_hex'] == '02'
    assert gap['mapping_verified'] is False


@GAP_ACCESS
def test_the_unverified_gap_never_yields_a_parameter_value(tmp_path, monkeypatch, access):
    app, _, snapshot = gap_capture(tmp_path, monkeypatch, access)
    decoded = decode(app, snapshot)
    row = next(r for r in decoded['parameters'] if r['id'] == 'UNVERIFIED')
    assert row['value'] is None and 'UNVERIFIED' not in decoded['values']


def test_the_unverified_gap_of_a_visible_parameter_stays_unread_and_blocks_coverage(tmp_path, monkeypatch):
    app, _, snapshot = gap_capture(tmp_path, monkeypatch, None)
    decoded = decode(app, snapshot)
    row = next(r for r in decoded['parameters'] if r['id'] == 'UNVERIFIED')
    assert decoded['unread_segments'] == ['UNBOUND'] and decoded['internal_segments'] == [] and not decoded['coverage_complete']
    assert 'ets_internal' not in row


def test_the_unverified_gap_of_an_access_none_parameter_is_internal_and_does_not_block_coverage(tmp_path, monkeypatch):
    app, _, snapshot = gap_capture(tmp_path, monkeypatch, 'None')
    decoded = decode(app, snapshot)
    row = next(r for r in decoded['parameters'] if r['id'] == 'UNVERIFIED')
    assert decoded['unread_segments'] == [] and decoded['internal_segments'] == ['UNBOUND'] and decoded['coverage_complete']
    assert row['ets_internal'] is True and row['raw_hex'] == '02'


@GAP_ACCESS
def test_the_image_blocks_on_the_unverified_segment_mapping(tmp_path, monkeypatch, access):
    from knxplain.configuration.image import build_image
    app, sample, snapshot = gap_capture(tmp_path, monkeypatch, access)
    image = build_image(app, snapshot, {}, address='1.1.1', product_sha256=sample['source_sha256'])
    assert {'code':'unverified_segment_mapping', 'items':['UNBOUND']} in image['blockers']


@GAP_ACCESS
@pytest.mark.parametrize('mutate', [
    pytest.param(lambda s: s['supplemental_segments'][0].update(mapping_verified=True), id='mapping_claimed_verified'),
    pytest.param(lambda s: s['supplemental_segments'][0].update(repeat_hex='03'), id='repeat_differs'),
    pytest.param(lambda s: s['supplemental_segments'][0].update(right_anchor='wrong'), id='wrong_anchor'),
    pytest.param(lambda s: s['audit'].pop(next(i for i,r in enumerate(s['audit']) if r.get('address')==4101)), id='gap_read_dropped'),
])
def test_offline_decoder_rejects_a_tampered_gap_capture(tmp_path, monkeypatch, access, mutate):
    app, _, snapshot = gap_capture(tmp_path, monkeypatch, access)
    mutate(snapshot)
    with pytest.raises(SnapshotError): decode(app, snapshot)


def test_real_gira_read_plan_includes_task_code_not_only_parameter_segments():
    import json
    from pathlib import Path
    from knxplain.products.application import Application
    product = fixture_path('projects/haus/products/Gira_ETS6_product_data.knxprod')
    snapshot = json.loads(fixture_path('projects/haus/device-readings/1.1.4.json').read_text())['snapshot']
    app = Application.load(product, snapshot['application'])
    plan = reader.compile_read_plan(app)
    assert {s['address'] for s in plan['segments']} == {0x43ff, 0x476a, 0x4bad, 0x4baf}
