from fixture_data import fixture_path
import base64
import copy
import hashlib
import json
import zipfile
from pathlib import Path
from xml.etree import ElementTree as E

import pytest

from knxplain.products.application import Application
from knxplain.configuration.archive import package_image, verify_archive
from knxplain.configuration.image import build_image, digest, verify_image
from knxplain.downloads.plan import compile_load_plan, encode_load_event, manufacturer_background
from cross_cutting.test_parameter_memory import fixture


def application(controls, *, style="ProductProcedure", profile=None):
    app = Application(E.fromstring(f'<ApplicationProgram Id="TEST" LoadProcedureStyle="{style}"><Static><LoadProcedures>{controls}</LoadProcedures></Static></ApplicationProgram>'))
    if profile:
        app.mask_definition = E.fromstring(profile)
    return app


PROFILE = '''<MaskVersion><HawkConfigurationData><Procedures>
<Procedure ProcedureType="Load" ProcedureSubType="all" Access="remote">
<LdCtrlConnect/><LdCtrlLoad LsmIdx="4"/><LdCtrlMerge MergeId="2"/>
<LdCtrlMerge MergeId="4"/><LdCtrlLoadCompleted LsmIdx="4"/>
<LdCtrlMerge MergeId="7"/><LdCtrlRestart/>
</Procedure></Procedures></HawkConfigurationData>
<HawkConfigurationData LegacyVersion="1"><Procedures><Procedure ProcedureType="Load" ProcedureSubType="all" Access="remote"><LdCtrlUnknown/></Procedure></Procedures></HawkConfigurationData>
</MaskVersion>'''


def codes(plan):
    return {b['code'] for b in plan['blockers']}


def test_merges_keep_order_and_bind_only_runtime_relative_offsets():
    app = application('''<LoadProcedure MergeId="2"><LdCtrlRelSegment LsmIdx="4" Size="3" Mode="1" Fill="0" AppliesTo="full"/><LdCtrlRelSegment LsmIdx="4" Size="3" Mode="0" Fill="0" AppliesTo="par"/></LoadProcedure>
    <LoadProcedure MergeId="4"><LdCtrlWriteRelMem ObjIdx="4" Offset="0" Size="3" Verify="true"/></LoadProcedure>
    <LoadProcedure MergeId="7"><LdCtrlLoadImageProp ObjIdx="4" PropId="27"/></LoadProcedure>''', style="MergedProcedure", profile=PROFILE)
    image = {'segments':[{'id':'S','kind':'relative','object_index':4,'offset':0,'address':512,'size':3,'data_hex':'012345'}]}
    original = copy.deepcopy(image)
    plan = compile_load_plan(app, image)
    assert [o['operation'] for o in plan['operations']] == ['LdCtrlConnect','LdCtrlLoad','LdCtrlRelSegment','LdCtrlWriteRelMem','LdCtrlLoadCompleted','LdCtrlLoadImageProp','LdCtrlRestart']
    transfer = plan['operations'][3]
    assert transfer['target'] == {'kind':'runtime_table_reference','object_index':4}
    assert transfer['image_bindings'] == [{'source_segment':'S','offset':0,'size':3,'data_hex':'012345'}]
    assert '512' not in json.dumps(transfer)
    read = plan['operations'][5]
    assert read['effect'] == 'read' and read['result'] == 'update_image_from_device'
    assert read['property_request']['count'] == read['property_request']['start_index'] == 1
    assert plan['instruction_graph_complete'] and not plan['blockers']
    assert not plan['executable'] and not plan['written'] and image == original


def test_incomplete_and_overlapping_sources_never_claim_full_coverage():
    app = application('<LoadProcedure><LdCtrlWriteRelMem ObjIdx="4" Size="4"/></LoadProcedure>')
    segment = {'id':'S','kind':'relative','object_index':4,'offset':0,'size':2,'data_hex':'0102'}
    plan = compile_load_plan(app, {'segments':[segment, dict(segment,id='DUP')]})
    assert {'incomplete_transfer_image','overlapping_transfer_sources'} <= codes(plan)
    assert next(b for b in plan['blockers'] if b['code']=='incomplete_transfer_image')['bound_bytes'] == 2


@pytest.mark.parametrize('control', ['<LdCtrlUnknown/>','<LdCtrlLoad LsmIdx="3"><OnError/></LdCtrlLoad>'])
def test_unknown_instructions_and_handlers_are_preserved_and_blocked(control):
    plan = compile_load_plan(application(f'<LoadProcedure>{control}</LoadProcedure>'), {})
    assert plan['operations'] and plan['blockers'] and not plan['instruction_graph_complete']


def test_missing_profile_does_not_use_manufacturer_fragments_as_complete_program():
    plan = compile_load_plan(application('<LoadProcedure MergeId="2"><LdCtrlRestart/></LoadProcedure>',style='MergedProcedure'), {})
    assert not plan['operations'] and not plan['instruction_graph_complete']
    assert 'profile_load_procedure_missing_or_ambiguous' in codes(plan)


def test_cycle_and_unreferenced_merge_cannot_disappear():
    app = application('<LoadProcedure MergeId="2"><LdCtrlMerge MergeId="2"/></LoadProcedure>',style='MergedProcedure',profile=PROFILE)
    with pytest.raises(ValueError, match='Zyklische'): compile_load_plan(app, {})
    app = application('<LoadProcedure MergeId="99"><LdCtrlRestart/></LoadProcedure>',style='MergedProcedure',profile=PROFILE)
    plan = compile_load_plan(app, {})
    assert 'unreferenced_product_merge' in codes(plan) and not plan['instruction_graph_complete']


def test_selector_never_uses_parameter_defaults_for_unknown_device_value():
    app = application('<LoadProcedure><choose ParamRefId="R"><when test="1"><LdCtrlRestart/></when><when default="true"><LdCtrlDisconnect/></when></choose></LoadProcedure>')
    app.defaults['R'] = '1'
    plan = compile_load_plan(app, {})
    assert 'unknown_load_selector' in codes(plan) and plan['operations'][0]['effect']=='unresolved'
    assert compile_load_plan(app, {}, values={'R':'1'})['operations'][0]['operation']=='LdCtrlRestart'
    assert compile_load_plan(app, {}, values={'R':'2'})['operations'][0]['operation']=='LdCtrlDisconnect'


@pytest.mark.parametrize('attribute', ['ObjIdx="256" PropId="13"','ObjIdx="3" PropId="-1"','ObjIdx="3" PropId="13" InlineData="xyz"'])
def test_invalid_controls_are_rejected(attribute):
    with pytest.raises(ValueError):
        compile_load_plan(application(f'<LoadProcedure><LdCtrlWriteProp {attribute}/></LoadProcedure>'), {})


def test_partial_product_procedure_is_not_silently_certified():
    plan = compile_load_plan(application('<LoadProcedure><LdCtrlRestart/></LoadProcedure>'), {}, mode='par')
    assert not plan['instruction_graph_complete']
    assert 'product_partial_procedure_not_defined' in codes(plan)


@pytest.mark.parametrize('operation,expected', [('Unload','04000000000000000000'),('Load','01000000000000000000'),('LoadCompleted','02000000000000000000')])
def test_load_events_match_standard_reserved_bytes_and_symbolic_target(operation,expected):
    event = encode_load_event('LdCtrl'+operation,{'LsmIdx':'3'})
    assert event['data_hex']==expected and event['property_id']==5
    assert event['target']=={'kind':'runtime_lsm_object','lsm_index':3}
    assert not event['object_resolved'] and event['response_validation_required']


ABSOLUTE_SEGMENT = {'LsmIdx':'3','Address':'19373','Size':'2','SegType':'0','Access':'242','MemType':'3','SegFlags':'0'}
RELATIVE_SEGMENT = {'LsmIdx':'4','Size':'265','Mode':'1','Fill':'0'}


def test_absolute_and_relative_allocation_encoding():
    assert encode_load_event('LdCtrlAbsSegment',ABSOLUTE_SEGMENT)['data_hex']=='03004bad0002f2030000'
    assert encode_load_event('LdCtrlRelSegment',RELATIVE_SEGMENT)['data_hex']=='030b0000010901000000'


@pytest.mark.parametrize('operation,attributes', [
    pytest.param('LdCtrlAbsSegment',dict(ABSOLUTE_SEGMENT,Address='65535'),id='absolute_address_out_of_range'),
    pytest.param('LdCtrlAbsSegment',dict(ABSOLUTE_SEGMENT,SegFlags='1'),id='absolute_segment_flags_set'),
    pytest.param('LdCtrlAbsSegment',dict(ABSOLUTE_SEGMENT,MemType='0'),id='absolute_memory_type_zero'),
    pytest.param('LdCtrlAbsSegment',dict(ABSOLUTE_SEGMENT,Size='65536'),id='absolute_size_out_of_range'),
    pytest.param('LdCtrlRelSegment',dict(RELATIVE_SEGMENT,Mode='2'),id='relative_mode_unknown'),
])
def test_an_invalid_allocation_attribute_is_rejected(operation,attributes):
    with pytest.raises(ValueError): encode_load_event(operation,attributes)


def test_a_task_segment_has_no_load_event():
    assert encode_load_event('LdCtrlTaskSegment',{'LsmIdx':'3','Address':'100'}) is None


def test_background_is_separate_and_masks_have_exact_segment_length():
    app = application('<LoadProcedure/>')
    app.program.set('PreEts4Style','true')
    code = E.SubElement(app.program.find('Static'),'Code')
    segment = E.SubElement(code,'AbsoluteSegment',Id='S',Address='100',Size='2')
    E.SubElement(segment,'Data').text = base64.b64encode(b'\x01\x01').decode()
    mask = E.SubElement(segment,'Mask'); mask.text = base64.b64encode(b'\xff\xff').decode()
    report = manufacturer_background(app)
    assert report['segments'][0]['data_hex']=='0101'
    assert report['segments'][0]['mask_hex']=='ffff'
    assert report['inactive_parameter_rule']=='background' and not report['applied_to_snapshot']
    mask.text = 'AA=='
    with pytest.raises(ValueError,match='Segmentgröße'): manufacturer_background(app)


def _master_profile_product(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from knxplain.devices.masks.inventory import DEFINITIONS
    product, app, snapshot = fixture(tmp_path)
    with zipfile.ZipFile(product) as archive:
        members = {n:archive.read(n) for n in archive.namelist()}
    root = E.fromstring(next(iter(members.values())))
    root.find('.//ApplicationProgram').set('MaskVersion','MV-0705')
    root.find('.//ApplicationProgram').set('LoadProcedureStyle','DefaultProcedure')
    with zipfile.ZipFile(product,'w') as archive:
        archive.writestr(next(iter(members)), E.tostring(root))
    # The default load procedure comes from the mask file, never from product master data.
    mask_file = DEFINITIONS['MV-0705']
    monkeypatch.setitem(DEFINITIONS, 'MV-0705', SimpleNamespace(**{**{k: getattr(mask_file, k) for k in dir(mask_file) if k.isupper()},
        'DEFINITION_XML': PROFILE.replace('<MaskVersion>','<MaskVersion Id="MV-0705" ManagementModel="BimM112" MediumTypeRefId="MT-0">')
        # The real 0705 feature: the state evidence form of the snapshot follows it.
        .replace('<HawkConfigurationData>', '<HawkConfigurationData><Features><Feature Name="PropertyMappedLsms" Value="1"/></Features>')}))
    return product, Application.load(product,app.id), snapshot


def _master_profile_image(product, app, snapshot):
    snapshot['source_sha256'] = hashlib.sha256(product.read_bytes()).hexdigest()
    return build_image(app,snapshot,{},address='1.1.1',product_sha256=snapshot['source_sha256'])


def test_default_load_procedure_of_the_master_profile_comes_from_the_mask_file(tmp_path, monkeypatch):
    _, app, snapshot = _master_profile_product(tmp_path, monkeypatch)
    image = build_image(app,snapshot,{},address='1.1.1',product_sha256=snapshot['source_sha256'])
    assert [o['operation'] for o in image['load_plan']['operations']][:2] == ['LdCtrlConnect','LdCtrlLoad']


def test_master_profile_image_has_version_11_and_the_master_data_hash(tmp_path, monkeypatch):
    product, app, snapshot = _master_profile_product(tmp_path, monkeypatch)
    image = _master_profile_image(product, app, snapshot)
    assert image['version']==11 and image['load_plan']['master_data_sha256']==app.master_data_sha256


def test_archive_of_the_master_profile_image_is_not_download_ready(tmp_path, monkeypatch):
    product, app, snapshot = _master_profile_product(tmp_path, monkeypatch)
    image = _master_profile_image(product, app, snapshot)
    raw = package_image(image,product.read_bytes(),json.dumps({'snapshot':snapshot}).encode())
    assert not verify_archive(raw)['download_ready']


def test_reordered_load_plan_with_a_rehashed_image_is_rejected_against_the_raw_reading(tmp_path, monkeypatch):
    product, app, snapshot = _master_profile_product(tmp_path, monkeypatch)
    image = _master_profile_image(product, app, snapshot)
    image['load_plan']['operations'].reverse()
    image['sha256']=digest({k:v for k,v in image.items() if k!='sha256'})
    with pytest.raises(ValueError,match='Rohaufnahme'): verify_image(app,image,address='1.1.1',product_sha256=snapshot['source_sha256'])


def test_real_bje_identity_mismatch_and_relative_transfer():
    path = fixture_path('projects/haus/device-readings/1.1.11.json')
    product = fixture_path('projects/haus/products/BJE_6131_20_V32.knxprod')
    snapshot = json.loads(path.read_text())['snapshot']
    app = Application.load(product,snapshot['application'])
    plan = compile_load_plan(app,{'source_snapshot':snapshot,'segments':snapshot['segments']})
    assert plan['style']=='MergedProcedure' and plan['instruction_graph_complete']
    assert not any(b['code']=='load_program_identity_mismatch' for b in plan['blockers'])
    assert next(o for o in plan['operations'] if o.get('inline_data_hex')=='0007312030')['prepared_data_hex']=='0007312032'
    transfer = next(o for o in plan['operations'] if o['operation']=='LdCtrlWriteRelMem' and o['attributes'].get('ObjIdx')=='4')
    assert transfer['image_bindings'][0]['size']==265
    assert transfer['target']['kind']=='runtime_table_reference'


def test_real_gira_no_crc_allocation_keeps_background_distinct_from_captured_bytes():
    path = fixture_path('projects/haus/device-readings/1.1.4.json')
    product = fixture_path('projects/haus/products/Gira_ETS6_product_data.knxprod')
    snapshot = json.loads(path.read_text())['snapshot']
    app = Application.load(product,snapshot['application'])
    original = copy.deepcopy(snapshot)
    image = build_image(app,snapshot,{},address='1.1.4',product_sha256=snapshot['source_sha256'])
    plan = image['load_plan']
    allocation = next(o for o in plan['operations'] if o['operation']=='LdCtrlAbsSegment' and o['attributes']['Address']=='19373')
    assert allocation['load_event']['data_hex']=='03004bad0002f2030000'
    background = next(s for s in image['manufacturer_background']['segments'] if s['id'].endswith('AS-4BAD'))
    captured = next(s for s in image['supplemental_segments'] if s['id'].endswith('AS-4BAD'))
    assert background['data_hex']=='0101' and background['mask_hex']=='ffff'
    assert captured['data_hex']=='0001' and snapshot==original
    assert not plan['executable'] and not image['download_ready']


@pytest.mark.parametrize('duplicate', ['application','master'])
def test_duplicate_product_entries_rejected_instead_of_selecting_one(tmp_path, duplicate):
    product,app,_ = fixture(tmp_path)
    with zipfile.ZipFile(product) as archive:
        name = archive.namelist()[0]
        raw = archive.read(name)
    with zipfile.ZipFile(product,'a') as archive:
        with pytest.warns(UserWarning,match='Duplicate'):
            if duplicate=='application': archive.writestr(name,raw)
            else:
                archive.writestr('knx_master.xml','<Master/>')
                archive.writestr('knx_master.xml','<Master/>')
    with pytest.raises(ValueError,match='Doppelte'):
        Application.load(product,app.id)


def test_known_nonmatching_optional_choose_is_empty_but_unknown_value_stays_blocked():
    app = application('<LoadProcedure><choose ParamRefId="R"><when test="&gt;=3"><LdCtrlRestart/></when></choose><LdCtrlDisconnect/></LoadProcedure>')
    plan = compile_load_plan(app, {}, values={'R': '0'})
    assert 'load_selector_without_matching_branch' not in codes(plan)
    assert [op['operation'] for op in plan['operations']] == ['LdCtrlDisconnect']
    assert plan['conditional_selection'][0]['value'] == '0'
    assert 'unknown_load_selector' in codes(compile_load_plan(app, {}, values={}))
