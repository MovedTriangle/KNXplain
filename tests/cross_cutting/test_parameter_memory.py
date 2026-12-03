from device_fixtures import saved_record, reading_filename, write_profile, touch_reading
from fixture_data import fixture_path
import copy
import hashlib
import json
import zipfile
from pathlib import Path
from xml.etree import ElementTree as E

import pytest
from fastapi.testclient import TestClient
from cross_cutting.test_configuration import A, ENABLE, LIMIT, READ, XML, project_raw

from knxplain.web.app import create_app
from knxplain.products.application import Application
from knxplain.configuration.service import ConfigurationDraft
from knxplain.configuration.decoding import SnapshotError, decode_snapshot
from knxplain.products.parameters import describe_parameters
from knxplain.projects.storage import ProjectStore


def fixture(tmp_path: Path):
    root = E.fromstring(XML.replace('Base="Value" SizeInBit="1"', 'Base="Value" SizeInBit="8"'))
    static = root.find('.//Static')
    code = E.SubElement(static, 'Code')
    E.SubElement(code, 'AbsoluteSegment', Id=A+'_AS-1', Address='4096', Size='5')
    parameters = static.find('Parameters')
    E.SubElement(parameters[0], 'Memory', CodeSegment=A+'_AS-1', Offset='0', BitOffset='0')
    limit = parameters[1]
    parameters.remove(limit)
    union = E.SubElement(parameters, 'Union', SizeInBit='16')
    E.SubElement(union, 'Memory', CodeSegment=A+'_AS-1', Offset='1', BitOffset='0')
    union.append(limit)
    limit.set('Offset','0')
    limit.set('BitOffset','0')
    static.find('ParameterTypes/ParameterType[@Id="NUMBER"]/TypeNumber').set('SizeInBit','16')
    E.SubElement(parameters.find('Parameter[@Id="P3"]'), 'Memory', CodeSegment=A+'_AS-1', Offset='3', BitOffset='0')
    (tmp_path / 'product-data').mkdir(exist_ok=True)
    path = tmp_path/'product-data'/'read.knxprod'
    with zipfile.ZipFile(path,'w') as archive:
        archive.writestr('M-0001/'+A+'.xml',E.tostring(root))
    raw = bytes.fromhex('01 ff fe 00 aa')
    snapshot = {'address':'1.1.1','application':A,'source_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),
                'complete':True,'written':False,'application_load_state_before':'01','application_load_state_after':'01',
                'mask':'0x0705','program':{'manufacturer':1,'number':1,'version':16},'finished':'2026-11-06T22:48:22+00:00',
                'audit':[{'type':'MemoryRead','address':4096,'count':5}],
                'segments':[{'id':A+'_AS-1','address':4096,'size':5,'data_hex':raw.hex(),'sha256':hashlib.sha256(raw).hexdigest()}]}
    return path, Application.load(path,A), snapshot


def decode(app, snapshot):
    return decode_snapshot(app,snapshot,address='1.1.1',product_sha256=snapshot['source_sha256'])


def test_signed_big_endian_union_and_actual_visibility_are_decoded(tmp_path: Path):
    _,app,snapshot=fixture(tmp_path)
    result=decode(app,snapshot)
    assert result['values']=={ENABLE:'1',LIMIT:'-2',READ:'0'}
    assert result['visible_parameters_complete'] and result['visibility_reliable']
    assert result['parameters'][1]['address']==4097
    rows={r['id']:r for r in describe_parameters(app,baseline=result['values'])}
    assert rows[LIMIT]['visible'] and rows[LIMIT]['device_value']=='-2' and rows[LIMIT]['default']=='5'
    assert rows[ENABLE]['value']=='1' and not rows[ENABLE]['proposed']


@pytest.mark.parametrize('field,value',[('address','1.1.2'),('application','different'),('complete',False),('written',True),
                                     ('application_load_state_after','00'),('program',{'manufacturer':1,'number':2,'version':16}),
                                     ('mask','0x07B0'),('finished','not a date'),('audit',[{'type':'MemoryWrite'}])])
def test_unverified_identity_or_read_evidence_is_rejected(tmp_path: Path,field,value):
    _,app,snapshot=fixture(tmp_path)
    snapshot[field]=value
    with pytest.raises(SnapshotError): decode(app,snapshot)


def test_changed_product_checksum_is_rejected(tmp_path: Path):
    _,app,snapshot=fixture(tmp_path)
    with pytest.raises(SnapshotError,match='Produktdatei'):
        decode_snapshot(app,snapshot,address='1.1.1',product_sha256='wrong')


@pytest.mark.parametrize('mutate',[pytest.param(lambda s:s['segments'][0].update(data_hex='00'),id='truncated_data'),
                                   pytest.param(lambda s:s['segments'][0].update(address=4097),id='moved_segment'),
                                   pytest.param(lambda s:s['audit'][0].update(count=4),id='short_read_audit'),
                                   pytest.param(lambda s:s['segments'].append(s['segments'][0]),id='duplicate_segment')])
def test_truncated_data_and_missing_read_coverage_are_rejected(tmp_path: Path,mutate):
    _,app,snapshot=fixture(tmp_path)
    mutate(snapshot)
    with pytest.raises(SnapshotError):decode(app,snapshot)


def test_invalid_stored_enum_is_unknown_and_never_becomes_its_default(tmp_path: Path):
    _,app,snapshot=fixture(tmp_path)
    raw=bytes.fromhex('02 ff fe 00 aa')
    snapshot['segments'][0].update(data_hex=raw.hex(),sha256=hashlib.sha256(raw).hexdigest())
    result=decode(app,snapshot)
    assert ENABLE not in result['values']
    assert result['parameters'][0]['value'] is None and result['parameters'][0]['raw_value']=='2'
    assert not result['visibility_reliable'] and not result['visible_parameters_complete']


def test_unsupported_shifted_bytes_and_out_of_bounds_unions_stay_unknown(tmp_path: Path):
    _,app,snapshot=fixture(tmp_path)
    app.program.find('.//Parameters/Parameter/Memory').set('BitOffset','1')
    result=decode(app,snapshot)
    assert ENABLE not in result['values'] and not result['visibility_reliable']
    app.program.find('.//Parameters/Union/Parameter').set('Offset','1')
    result=decode(app,snapshot)
    assert LIMIT not in result['values']


def test_missing_segment_does_not_turn_defaults_into_known_device_values(tmp_path: Path):
    _,app,snapshot=fixture(tmp_path)
    snapshot['segments']=[]
    result=decode(app,snapshot)
    assert result['values']=={} and not result['visible_parameters_complete'] and not result['visibility_reliable']
    assert all(r['value'] is None for r in result['parameters'])


def test_saved_reading_is_the_plan_baseline_and_change_invalidates_old_proposals(tmp_path: Path):
    product,_,snapshot=fixture(tmp_path)
    directory=tmp_path/'device-profiles'
    reading=write_profile(directory,snapshot)
    store=ProjectStore.create(tmp_path/'project.json',project_raw(),'Test')
    before=store.path.read_bytes()
    with TestClient(create_app(store=store,products=[tmp_path / 'product-data'],draft_path=tmp_path/'draft.json')) as client:
        data=client.get('/api/devices/2917dbd20f7b5633ba519ca8077600e1/configuration').json()
        assert data['device_values_known'] and data['basis']=='device_snapshot'
        assert next(r for r in data['parameters'] if r['id']==LIMIT)['device_value']=='-2'
        body={'fingerprint':data['fingerprint'],'parameters':{LIMIT:'3'}}
        response=client.post('/api/devices/2917dbd20f7b5633ba519ca8077600e1/configuration/preview',json=body)
        assert response.status_code==200
        assert response.json()['plan']['edits'][0]['device_value']=='-2'
        assert response.json()['plan']['download_ready'] is False
        assert client.put('/api/devices/2917dbd20f7b5633ba519ca8077600e1/configuration',json=body).status_code==200
        touch_reading(reading)
        assert client.put('/api/devices/2917dbd20f7b5633ba519ca8077600e1/configuration',json=body).status_code==422
        assert store.path.read_bytes()==before


def test_the_description_names_read_values_and_shown_manufacturer_defaults(tmp_path: Path):
    product,_,snapshot=fixture(tmp_path)
    raw=bytes.fromhex('02 ff fe 00 aa')
    snapshot['segments'][0].update(data_hex=raw.hex(),sha256=hashlib.sha256(raw).hexdigest())
    write_profile(tmp_path/'device-profiles',snapshot)
    store=ProjectStore.create(tmp_path/'project.json',project_raw(),'Test')
    device='/api/devices/2917dbd20f7b5633ba519ca8077600e1'
    with TestClient(create_app(store=store,products=[tmp_path / 'product-data'],draft_path=tmp_path/'draft.json')) as client:
        rows={r['id']:r for r in client.get(device+'/configuration').json()['parameters']}
        assert rows[ENABLE]['value_source']=='manufacturer_default' and rows[ENABLE]['value']==rows[ENABLE]['default']
        hits={h['id']:h for h in client.get(device+'/parameters/search',params={'relevant':'false'}).json()['hits']}
        assert (hits[LIMIT]['source'],hits[ENABLE]['source'])==('gerät','standard')


def test_wrong_device_reading_does_not_supply_values_to_a_different_device(tmp_path: Path):
    _,_,snapshot=fixture(tmp_path)
    snapshot['address']='1.1.2'
    store=ProjectStore.create(tmp_path/'project.json',project_raw(),'Test')
    foreign=write_profile(tmp_path/'device-profiles',snapshot)
    foreign.replace(foreign.with_name('acme_a4_2917dbd20f7b5633ba519ca8077600e1.json'))
    with TestClient(create_app(store=store,products=[tmp_path / 'product-data'])) as client:
        data=client.get('/api/devices/2917dbd20f7b5633ba519ca8077600e1/configuration').json()
        assert not data['device_values_known'] and not data['reading']['available']
        assert all(p['device_value'] is None for p in data['parameters'])
        assert data['reading']['error']  # Owner-ID mismatch rejects the capture before its wire values are decoded.


def test_real_gira_reading_produces_eight_visible_values_and_preserves_inactive_unknown():
    product=fixture_path('projects/haus/products/Gira_ETS6_product_data.knxprod')
    path=fixture_path('archives/device-snapshots/1.1.14-20261106T224822Z.json')
    snapshot=json.loads(path.read_text());app=Application.load(product,snapshot['application'])
    result=decode_snapshot(app,snapshot,address='1.1.14',product_sha256=hashlib.sha256(product.read_bytes()).hexdigest())
    visible={r['name']:r for r in result['parameters'] if r['visible']}
    assert len(visible)==8 and result['visible_parameters_complete']
    assert visible['SignalDuration']['value']=='10' and visible['SignalDuration']['display']=='10 s'
    assert visible['AlarmCycle']['value']=='3' and visible['CombinedAlarm']['value']=='1'
    deviation=next(r for r in result['parameters'] if r['name']=='TemperatureDeviation')
    assert deviation['status']=='inactive' and deviation['value'] is None and not deviation['visible']  # invalid, explained


@pytest.mark.parametrize('bits,offset,raw,expected', [
    (1, 0, 0x80, '1'), (1, 7, 0x01, '1'), (3, 0, 0xA0, '5'),
    (3, 2, 0x28, '5'), (4, 4, 0xAF, '15'), (3, 0, 0x80, '-4'),
])
def test_packed_fields_use_msb_offsets_and_signed_width(tmp_path, bits, offset, raw, expected):
    _, app, snapshot = fixture(tmp_path)
    definition = app.program.find('.//ParameterType[@Id="BOOL"]/TypeRestriction')
    definition.set('SizeInBit', str(bits))
    if expected.startswith('-'):
        definition.tag = 'TypeNumber'
        definition.clear()
        definition.attrib.update(Type='signedInt', SizeInBit=str(bits))
    else:
        for child in list(definition): definition.remove(child)
        E.SubElement(definition, 'Enumeration', Value=expected, Text='Expected')
    app.program.find('.//Parameter[@Id="P1"]/Memory').set('BitOffset', str(offset))
    data = bytes([raw]) + bytes.fromhex('ff fe 00 aa')
    snapshot['segments'][0].update(data_hex=data.hex(), sha256=hashlib.sha256(data).hexdigest())
    result = decode(app, snapshot)
    assert result['values'][ENABLE] == expected
    row = next(r for r in result['parameters'] if r['id'] == ENABLE)
    assert row['raw_hex'] == f'{raw:02x}' and row['size_in_bit'] == bits


def test_union_bit_bounds_include_child_offset(tmp_path):
    _, app, snapshot = fixture(tmp_path)
    union = app.program.find('.//Union')
    union.set('SizeInBit', '17')
    union.find('Parameter').set('BitOffset', '2')
    # Multi-byte shifted fields have no supported layout, never silently truncate.
    assert LIMIT not in decode(app, snapshot)['values']


def calculation_fixture(tmp_path, expression='OUTPUT = (INPUT + 3)'):
    _, app, snapshot = fixture(tmp_path)
    static = app.program.find('.//Static')
    E.SubElement(static.find('Parameters'), 'Parameter', Id='VIRTUAL', Name='Virtual', ParameterType='NUMBER', Value='9')
    E.SubElement(static.find('ParameterRefs'), 'ParameterRef', Id='VIRTUAL_REF', RefId='VIRTUAL')
    calculations = E.SubElement(static, 'ParameterCalculations')
    calc = E.SubElement(calculations, 'ParameterCalculation', Id='CALC', Language='JavaScript')
    E.SubElement(calc, 'RLTransformation').text = expression
    left = E.SubElement(calc, 'LParameters')
    E.SubElement(left, 'ParameterRefRef', RefId='VIRTUAL_REF', AliasName='OUTPUT')
    right = E.SubElement(calc, 'RParameters')
    E.SubElement(right, 'ParameterRefRef', RefId=LIMIT, AliasName='INPUT')
    return app, snapshot, calc


def test_calculation_uses_measured_values_and_keeps_evidence(tmp_path):
    app, snapshot, _ = calculation_fixture(tmp_path)
    result = decode(app, snapshot)
    assert result['values']['VIRTUAL_REF'] == '1'  # measured -2 + 3, not default 5 + 3
    row = next(r for r in result['parameters'] if r['id'] == 'VIRTUAL_REF')
    assert row['source'] == 'parameter_calculation' and row['calculations'] == ['CALC']
    snapshot['segments'] = []
    assert 'VIRTUAL_REF' not in decode(app, snapshot)['values']


@pytest.mark.parametrize('expression', [
    'OUTPUT = INPUT + 100', 'OUTPUT = MISSING + 1', 'OUTPUT = INPUT * 2',
    'OUTPUT = __import__("os").system("false")', 'OUTPUT = INPUT + 0.5', 'OUTPUT = require("fs")',
    'OUTPUT = INPUT ** 999999999', 'OUTPUT = True', 'while (true) {}', 'OUTPUT = INPUT / 0',
])
def test_unsupported_or_invalid_calculations_stay_unknown(tmp_path, expression):
    app, snapshot, _ = calculation_fixture(tmp_path, expression)
    assert 'VIRTUAL_REF' not in decode(app, snapshot)['values']


def test_conflicting_calculations_stay_unknown(tmp_path):
    app, snapshot, calc = calculation_fixture(tmp_path)
    conflict = copy.deepcopy(calc)
    conflict.set('Id', 'CONFLICT')
    conflict.find('RLTransformation').text = 'OUTPUT = INPUT + 4'
    app.program.find('.//ParameterCalculations').append(conflict)
    assert 'VIRTUAL_REF' not in decode(app, snapshot)['values']


def test_real_taster_capture_decodes_packed_functions_and_button_count():
    [product] = fixture_path('projects/haus/products').glob('MTN6185*')
    path = fixture_path('projects/haus/device-readings/1.1.7.json')
    snapshot = json.loads(path.read_text())['snapshot']
    app = Application.load(product, snapshot['application'])
    result = decode_snapshot(app, snapshot, address='1.1.7', product_sha256=hashlib.sha256(product.read_bytes()).hexdigest())
    rows = {r['name']: r for r in result['parameters']}
    assert rows['PAR_MAX_KEY_COUNT']['value'] == '4'
    assert rows['PAR_FUNCTION_FNC_0']['display'] == 'Toggle'
    assert rows['PAR_FUNCTION_FNC_2']['display'] == 'Blind'
    assert result['decoded_count'] == 1310
    assert not result['visible_parameters_complete'] and not result['visibility_reliable']
