from device_fixtures import saved_record, reading_filename, reading_device
from fixture_data import fixture_path
import copy
import hashlib
import json
from pathlib import Path
from xml.etree import ElementTree as E

import pytest
from fastapi.testclient import TestClient

from cross_cutting.test_configuration import ENABLE, LIMIT, project_raw
from cross_cutting.test_parameter_memory import fixture
from knxplain.web.app import create_app
from resolution_evidence import resolve_by_object_type
from knxplain.configuration.reader import save_reading
from knxplain.configuration.image import build_image, inventory, verify_image, digest
from knxplain.projects.storage import ProjectStore


def build(app, snapshot, values=None):
    return build_image(app, snapshot, values or {}, address='1.1.1', product_sha256=snapshot['source_sha256'])


def test_noop_preserves_opaque_bytes_and_never_certifies_restore(tmp_path):
    _, app, snapshot = fixture(tmp_path)
    image = build(app, snapshot)
    assert image['segments'][0]['data_hex'] == snapshot['segments'][0]['data_hex']
    assert image['source_snapshot'] == snapshot
    assert not image['download_ready'] and not image['restore_ready'] and not image['written']
    assert 'missing_tables' in {b['code'] for b in image['blockers']}
    assert verify_image(app, image, address='1.1.1', product_sha256=snapshot['source_sha256']) == image['checks']


def test_signed_scalar_patch_preserves_all_other_bytes_and_source(tmp_path):
    _, app, snapshot = fixture(tmp_path)
    original = copy.deepcopy(snapshot)
    image = build(app, snapshot, {LIMIT: '-1'})
    assert image['segments'][0]['data_hex'] == '01ffff00aa'
    assert snapshot == original
    assert image['changes'][0]['before'] == '-2'
    assert image['checks']['unrequested_bits_preserved']
    assert not image['download_ready']


def test_bit_patch_preserves_neighbouring_fields(tmp_path):
    _, app, snapshot = fixture(tmp_path)
    definition = app.program.find('.//ParameterType[@Id="BOOL"]/TypeRestriction')
    definition.set('SizeInBit', '1')
    app.program.find('.//Parameter[@Id="P1"]/Memory').set('BitOffset', '7')
    raw = bytes.fromhex('abfffe00aa')
    snapshot['segments'][0].update(data_hex=raw.hex(), sha256=hashlib.sha256(raw).hexdigest())
    image = build(app, snapshot, {ENABLE: '0'})
    assert image['segments'][0]['data_hex'] == 'aafffe00aa'
    assert image['changes'][0]['mask_hex'] == '01'


def rehash(image):
    image['sha256'] = digest({k:v for k,v in image.items() if k!='sha256'})


@pytest.mark.parametrize('mutate', [
    pytest.param(lambda image: image['segments'][0].update(data_hex='01ffff00ab'), id='bytes'),
    pytest.param(lambda image: image.update(download_ready=True), id='flags'),
    pytest.param(lambda image: image.update(blockers=[]), id='blockers'),
    pytest.param(lambda image: image.update(snapshot_sha256='0'*64), id='source_hash'),
    pytest.param(lambda image: image['segments'][0].update(candidate_crc16_ccitt_false='0000'), id='crc'),
    pytest.param(lambda image: image['source_snapshot']['segments'][0].update(address=4097), id='basis'),
    pytest.param(lambda image: image['parameters'].update({LIMIT: '0'}), id='parameters'),
])
def test_verification_regenerates_and_rejects_tampering_even_with_rehashed_image(tmp_path, mutate):
    _, app, snapshot = fixture(tmp_path)
    image = build(app, snapshot, {LIMIT: '-1'})
    mutate(image)
    rehash(image)
    with pytest.raises(ValueError):
        verify_image(app, image, address='1.1.1', product_sha256=snapshot['source_sha256'])


def test_inventory_reports_unreferenced_application_segment(tmp_path):
    _, app, snapshot = fixture(tmp_path)
    E.SubElement(app.program.find('.//Code'), 'AbsoluteSegment', Id='CODE', Address='6000', Size='134')
    result = inventory(app, snapshot, address='1.1.1', product_sha256=snapshot['source_sha256'])
    assert next(r for r in result['regions'] if r['id'] == 'CODE')['status'] == 'missing'
    assert not result['declared_nonvolatile_coverage']


def test_overlapping_edits_with_conflicting_bits_are_rejected(tmp_path):
    _, app, snapshot = fixture(tmp_path)
    static = app.program.find('.//Static')
    alias = copy.deepcopy(static.find('.//Parameter[@Id="P1"]'))
    alias.set('Id', 'ALIAS')
    static.find('Parameters').append(alias)
    E.SubElement(static.find('ParameterRefs'), 'ParameterRef', Id='ALIAS_REF', RefId='ALIAS')
    E.SubElement(app.program.find('.//Dynamic/Channel'), 'ParameterRefRef', RefId='ALIAS_REF')
    with pytest.raises(ValueError, match='überlappender'):
        build(app, snapshot, {ENABLE: '0', 'ALIAS_REF': '1'})


def test_missing_mapping_or_unknown_visibility_does_not_produce_changed_image(tmp_path):
    _, app, snapshot = fixture(tmp_path)
    snapshot['segments'] = []
    with pytest.raises(ValueError): build(app, snapshot, {ENABLE: '0'})


def test_invalid_table_bytes_cannot_be_exported_as_verified_candidate(tmp_path):
    _, app, snapshot = fixture(tmp_path)
    snapshot['tables'] = {'layout':'memory', 'address_hex':'0201', 'association_hex':'00'}
    with pytest.raises(ValueError, match='Unvollständige'): build(app, snapshot)


@pytest.mark.integration
def test_offline_api_is_busless_download_and_enforces_current_fingerprint(tmp_path):
    _, app, snapshot = fixture(tmp_path)
    save_reading(tmp_path/'device-profiles', snapshot, app, device=reading_device(snapshot))
    store = ProjectStore.create(tmp_path/'project.json', project_raw(), 'Test')
    with TestClient(create_app(store=store, products=[tmp_path / 'product-data'])) as client:
        description = client.get('/api/devices/2917dbd20f7b5633ba519ca8077600e1/configuration').json()
        assert not description['reading']['restoration']['restore_ready']
        payload = {'fingerprint':description['fingerprint'], 'parameters':{LIMIT:'-1'}}
        response = client.post('/api/devices/2917dbd20f7b5633ba519ca8077600e1/configuration/offline-image', json=payload)
        assert response.status_code == 200, response.text
        assert 'offline-kandidat.json' in response.headers['content-disposition']
        assert response.json()['segments'][0]['data_hex'] == '01ffff00aa'
        archive = client.post('/api/devices/2917dbd20f7b5633ba519ca8077600e1/configuration/offline-archive', json=payload)
        assert archive.status_code == 200, archive.text
        from knxplain.configuration.archive import verify_archive
        assert verify_archive(archive.content)['restore_ready'] is False
        payload['fingerprint'] = 'stale'
        assert client.post('/api/devices/2917dbd20f7b5633ba519ca8077600e1/configuration/offline-image', json=payload).status_code == 422
    assert not (tmp_path/'configuration-draft.json').exists()


def test_real_gira_inventory_finds_missing_task_segment_and_ets_bytes():
    from knxplain.products.application import Application
    product = fixture_path('projects/haus/products/Gira_ETS6_product_data.knxprod')
    path = fixture_path('projects/haus/device-readings/1.1.4.json')
    snapshot = json.loads(path.read_text())['snapshot']
    app = Application.load(product, snapshot['application'])
    image = build_image(app, snapshot, {}, address='1.1.4', product_sha256=hashlib.sha256(product.read_bytes()).hexdigest())
    regions = {r['id'].rsplit('_',1)[-1]:r for r in image['evidence']['regions']}
    assert regions['AS-4BAF']['role'] == 'application'
    assert regions['AS-4BAD']['status'] in {'missing', 'raw_mapping_unverified'}
    assert not image['evidence']['restore_ready']
    assert all(r['role'] == 'stored' for r in image['evidence']['parameter_roles'] if r['name'].startswith('ETS_Download_'))
    # Current ETS parameter contributions can change known default fields.
    # Preserve the original descriptor evidence and verify the new CRCs against
    # actual candidate bytes, rather than requiring the historical CRC values.
    from knxplain.configuration.layout import validate_segment_crc
    from knxplain.devices.masks.system7.layout import validate_mcb_table
    original=snapshot['layout_validation']['mcb_before']
    assert image['source_snapshot']['layout_validation']['mcb_before']==original
    before,after=bytes.fromhex(original['data_hex']),bytes.fromhex(image['candidate_mcb']['data_hex'])
    assert len(before)==len(after)
    assert all(before[i:i+6]==after[i:i+6] for i in range(0,len(before),8))
    bindings=validate_mcb_table(app,snapshot['application_object'],image['candidate_mcb'])
    for segment in image['segments']:
        if segment['id'] in bindings:validate_segment_crc(bytes.fromhex(segment['data_hex']),bindings[segment['id']])


def test_overlapping_captured_ranges_must_agree_byte_for_byte(tmp_path):
    _, app, snapshot = fixture(tmp_path)
    E.SubElement(app.program.find('.//Code'), 'AbsoluteSegment', Id='OVERLAP', Address='4100', Size='1')
    snapshot['segments'].append({'id':'OVERLAP', 'address':4100, 'size':1, 'data_hex':'bb', 'sha256':hashlib.sha256(b'\xbb').hexdigest()})
    with pytest.raises(ValueError, match='widersprüchliche Bytes'): build(app, snapshot)


def test_property_patch_preserves_opaque_property_tail(tmp_path):
    _, app, snapshot = fixture(tmp_path)
    parameter = app.program.find('.//Parameter[@Id="P1"]')
    parameter.remove(parameter.find('Memory'))
    E.SubElement(parameter, 'Property', ObjectIndex='0', PropertyId='78', Offset='0', BitOffset='0')
    raw = b'\x01\xab\xcd'
    snapshot['properties'] = [{'object_index':0, 'object_reference':0, 'property_id':78, 'count':1, 'data_hex':raw.hex(), 'sha256':hashlib.sha256(raw).hexdigest()}]
    snapshot['audit'].append({'type':'PropertyValueRead','object_index':0,'property_id':78,'start_index':1,'count':1})
    resolve_by_object_type(snapshot, 0)
    image = build(app, snapshot, {ENABLE:'0'})
    assert image['properties'][0]['data_hex'] == '00abcd'
    assert image['segments'][0]['data_hex'] == snapshot['segments'][0]['data_hex']


def test_download_metadata_cannot_be_trusted_without_audited_bracket(tmp_path):
    _, app, snapshot = fixture(tmp_path)
    static = app.program.find('Static')
    lp = E.SubElement(E.SubElement(static,'LoadProcedures'),'LoadProcedure')
    E.SubElement(lp,'LdCtrlLoadImageProp',ObjIdx='3',PropId='27')
    result = build(app,snapshot)
    assert 'missing_load_properties' in {b['code'] for b in result['blockers']}
    p = {'object_index':3,'object_reference':3,'property_id':27,'count':1,'data_type':2,'data_hex':'00','sha256':hashlib.sha256(b'\x00').hexdigest()}
    snapshot['load_properties'] = [{'before':p,'after':p}]
    resolve_by_object_type(snapshot, 3)
    with pytest.raises(ValueError,match='vor und nach'): build(app,snapshot)
    request = {'type':'PropertyValueRead','object_index':3,'property_id':27,'start_index':1,'count':1}
    description = {'type':'PropertyDescriptionRead','object_index':3,'property_id':27}
    snapshot['audit'] = [description,request] + snapshot['audit'] + [description,request]
    assert build(app,snapshot)['evidence']['load_properties'][0]['status'] == 'captured'


def test_calculation_inventory_distinguishes_ui_from_device_and_object_effects(tmp_path):
    from cross_cutting.test_parameter_memory import calculation_fixture
    app, snapshot, calc = calculation_fixture(tmp_path)
    result = build(app,snapshot)
    assert result['evidence']['calculations'][0]['effect'] == 'ui_only_by_declarations'
    choose = E.SubElement(app.program.find('Dynamic/Channel'), 'choose', ParamRefId='VIRTUAL_REF')
    E.SubElement(E.SubElement(choose, 'when', test='1'), 'ComObjectRefRef', RefId=app.id+'_O-1')
    result = build(app,snapshot)
    assert result['evidence']['calculations'][0]['effect'] == 'device_bytes_or_object_tables'
    app.program.find('Dynamic/Channel').remove(choose)
    E.SubElement(calc,'LRTransformation').text = 'INPUT = OUTPUT - 3;'
    result = build(app,snapshot)
    assert all(c['effect'] == 'device_bytes_or_object_tables' for c in result['evidence']['calculations'])


def test_unsupported_edit_names_the_parameter(tmp_path):
    _, app, snapshot = fixture(tmp_path)
    snapshot['segments'] = []  # the reading holds no memory for the parameter
    with pytest.raises(ValueError, match=r'^Betriebsart: Parameter hat keine unterstützte, belegte Speicherzuordnung\.'):
        build(app, snapshot, {ENABLE: '0'})


def test_unsupported_edit_without_a_text_names_the_parameter_id(tmp_path):
    _, app, snapshot = fixture(tmp_path)
    snapshot['segments'] = []
    mode = next(p for p in app.program.iter('Parameter') if p.get('Text') == 'Betriebsart')
    del mode.attrib['Text'], mode.attrib['Name']
    with pytest.raises(ValueError, match=rf'^{ENABLE}: Parameter'):
        build(app, snapshot, {ENABLE: '0'})
