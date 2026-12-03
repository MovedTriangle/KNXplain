from fixture_data import fixture_path
import copy
import json
from pathlib import Path
from xml.etree import ElementTree as E

import pytest

from knxplain.configuration.image import build_image, digest, verify_image
from knxplain.downloads.plan import compile_load_plan
from knxplain.downloads.resources import build_resources, bind_load_plan, resolve_relative_transfer
from configuration.test_download_plan import application
from cross_cutting.test_parameter_memory import fixture


def setup_resources():
    resources = ''.join(f'<Resource Name="{name}" Access="remote"><Location AddressSpace="RelativeMemory" InterfaceObjectRef="{idx}" PropertyID="7" StartAddress="0"/><ResourceType Length="2" Flavour="{flavour}"/></Resource>' for idx,name,flavour in [
        (1,'GroupAddressTable','AddressTable_SystemB'),(2,'GroupAssociationTable','AssociationTable_SystemB'),(3,'GroupObjectTable','GroupObjectTable_SystemB')])
    controls = ''.join(f'<LdCtrlLoad LsmIdx="{idx}"/><LdCtrlRelSegment LsmIdx="{idx}" Size="2" Mode="0" Fill="0"/><LdCtrlWriteRelMem ObjIdx="{idx}" Size="1048576"/><LdCtrlLoadCompleted LsmIdx="{idx}"/>' for idx in (1,2,3))
    app = application('',style='DefaultProcedure')
    app.program.set('MaskVersion','MV-07B0')
    from knxplain.products.application import Application
    app = Application(app.program)
    app.mask_definition = E.fromstring(f'<MaskVersion Id="MV-07B0" ManagementModel="SystemB"><HawkConfigurationData><Resources>{resources}</Resources><Procedures><Procedure ProcedureType="Load" ProcedureSubType="all" Access="remote">{controls}<LdCtrlWriteProp ObjIdx="4" PropId="13" InlineData="0000000000"/></Procedure></Procedures></HawkConfigurationData></MaskVersion>')
    image = {'segments':[], 'properties':[], 'tables':{'layout':'property','address_hex':'09000901','association_hex':'00010001'},
             'group_object_table':{'object_index':3,'property_id':23,'count':2,'data_hex':'d7001308'},
             'source_snapshot':{'application_object':4,'program':{'manufacturer':7,'number':0x3120,'version':0x32}}}
    image['load_plan'] = compile_load_plan(app,image)
    return app,image


def test_system_b_resource_binding_expands_table_headers_and_limits_transfer_windows():
    app,image = setup_resources()
    original = copy.deepcopy(image)
    resources = build_resources(app,image)
    plan = bind_load_plan(app,image,resources)
    assert [s['data_hex'] for s in resources['relative_segments']]==['000209000901','000100010001','0002d7001308']
    assert [r['count'] for r in resources['tables']]==[2,1,2]
    allocations = [op for op in plan['operations'] if op['operation']=='LdCtrlRelSegment']
    assert all(op['attributes']['Size']=='2' and op['prepared_attributes']['Size']=='6' for op in allocations)
    assert all(op['load_event']['data_hex']=='030b0000000600000000' for op in allocations)
    transfers = [op for op in plan['operations'] if op['operation']=='LdCtrlWriteRelMem']
    assert all(op['attributes']['Size']=='1048576' and op['prepared_attributes']['Size']=='6' for op in transfers)
    assert plan['operations'][-1]['inline_data_hex']=='0000000000'
    assert plan['operations'][-1]['prepared_data_hex']=='0007312032'
    assert plan['resource_binding_complete'] and not plan['blockers'] and not plan['executable']
    assert image==original


def test_compact_association_count_is_elements_not_bytes():
    app,image = setup_resources()
    image['tables'].update(layout='property_compact',association_hex='01010202')
    resources = build_resources(app,image)
    assert resources['tables'][1]['count']==2
    assert resources['relative_segments'][1]['data_hex']=='000201010202'


def test_captured_table_padding_is_preserved_and_stale_absolute_bases_are_removed():
    app,image = setup_resources()
    image['segments']=[{'id':'GO','kind':'relative','object_index':3,'offset':0,'size':8,'data_hex':'0002d7001308ffff',
                        'address':512,'base_address':512,'reference_hex':'00000200'}]
    resources = build_resources(app,image)
    assert resources['relative_segments'][0]['data_hex']=='0002d7001308ffff'
    assert all(k not in resources['relative_segments'][0] for k in ('address','base_address','reference_hex'))
    assert resources['tables'][2]['source']=='captured_memory_and_property'
    assert resources['tables'][2]['size']==8


def test_disagreeing_memory_and_property_source_blocks_binding():
    app,image = setup_resources()
    image['segments']=[{'id':'GO','kind':'relative','object_index':3,'offset':0,'size':6,'data_hex':'0002d7011308'}]
    resources = build_resources(app,image)
    plan = bind_load_plan(app,image,resources)
    assert {'code':'table_memory_property_conflict','object_index':3} in plan['blockers']
    assert not plan['resource_binding_complete']
    transfer = next(op for op in plan['operations'] if op['operation']=='LdCtrlWriteRelMem' and op['attributes']['ObjIdx']=='3')
    assert 'prepared_attributes' not in transfer


def test_wrong_profile_resource_mapping_is_not_guessed():
    app,image = setup_resources()
    app.mask_definition.find('.//Resource/Location').set('PropertyID','8')
    resources = build_resources(app,image)
    assert {'code':'table_resource_mapping_unverified','object_index':1} in resources['blockers']
    assert all(r['object_index']!=1 for r in resources['tables'])


def test_product_literal_allocations_and_identity_are_never_rewritten():
    app,image = setup_resources()
    for op in image['load_plan']['operations']: op['source']='product'
    resources = build_resources(app,image)
    plan = bind_load_plan(app,image,resources)
    assert all('prepared_attributes' not in op for op in plan['operations'])
    assert all('prepared_data_hex' not in op for op in plan['operations'])
    assert not plan['resource_binding_complete']


def test_a_missing_group_object_table_cannot_become_a_valid_empty_resource():
    app,image = setup_resources()
    image.pop('group_object_table')
    assert {'code':'table_property_source_missing','object_index':3} in build_resources(app,image)['blockers']


@pytest.mark.parametrize('field,value', [('data_hex','01'),('count',-1)], ids=['wrong_width','negative_count'])
def test_an_invalid_group_object_table_cannot_become_a_valid_empty_resource(field,value):
    app,image = setup_resources()
    image['group_object_table'][field]=value
    with pytest.raises(ValueError): build_resources(app,image)


def test_conflicting_identity_property_is_not_replaced_by_program_header():
    app,image = setup_resources()
    image['properties']=[{'object_index':4,'property_id':13,'count':1,'data_hex':'0007312030'}]
    resources = build_resources(app,image)
    plan = bind_load_plan(app,image,resources)
    assert {'code':'identity_property_source_conflict','object_index':4} in plan['blockers']
    assert 'prepared_data_hex' not in plan['operations'][-1]


def transfer_operation():
    return {'operation':'LdCtrlWriteRelMem','attributes':{'Offset':'0','Size':'20'},
            'target':{'kind':'runtime_table_reference','object_index':4},
            'image_bindings':[{'offset':0,'size':20,'data_hex':bytes(range(20)).hex()}]}


def test_runtime_reference_preview_splits_at_64k_boundary_and_preserves_all_bytes():
    op = transfer_operation()
    requests = resolve_relative_transfer(op,bytes.fromhex('0000fffc'),allocated_size=20)
    assert [r['service'] for r in requests]==['MemoryWrite','UserMemoryWrite','UserMemoryWrite']
    assert [r['address'] for r in requests]==[65532,65536,65548]
    assert [r['count'] for r in requests]==[4,12,4]
    assert ''.join(r['data_hex'] for r in requests)==bytes(range(20)).hex()
    assert all(r['readback_required'] and r['expected_readback_hex']==r['data_hex'] for r in requests)


@pytest.mark.parametrize('reference,size,chunk', [('00000000',20,12),('00100000',20,12),('000ffff8',20,12),('00000100',19,12),('00000100',20,13),('000001',20,12)])
def test_invalid_runtime_reference_allocation_or_packet_limit_is_rejected(reference,size,chunk):
    with pytest.raises(ValueError):
        resolve_relative_transfer(transfer_operation(),bytes.fromhex(reference),allocated_size=size,chunk_size=chunk)


@pytest.mark.parametrize('offset,size', [(1,19),(0,19),(0,21)])
def test_transfer_preview_rejects_gaps_overlap_and_wrong_binding_lengths(offset,size):
    op = transfer_operation()
    op['image_bindings'][0].update(offset=offset,size=size)
    with pytest.raises(ValueError): resolve_relative_transfer(op,bytes.fromhex('00000100'),allocated_size=20)


def test_older_image_formats_are_refused(tmp_path):
    _,app,snapshot = fixture(tmp_path)
    image = build_image(app,snapshot,{},address='1.1.1',product_sha256=snapshot['source_sha256'])
    older = {**image, 'version': image['version'] - 1}
    with pytest.raises(ValueError, match='liest nur Format'):
        verify_image(app,older,address='1.1.1',product_sha256=snapshot['source_sha256'])


def test_a_forged_resource_binding_is_refused_even_with_a_recomputed_digest(tmp_path):
    _,app,snapshot = fixture(tmp_path)
    image = build_image(app,snapshot,{},address='1.1.1',product_sha256=snapshot['source_sha256'])
    image['bound_load_plan']['resource_binding_complete']=True
    image['sha256']=digest({k:v for k,v in image.items() if k!='sha256'})
    with pytest.raises(ValueError): verify_image(app,image,address='1.1.1',product_sha256=snapshot['source_sha256'])


def test_real_bje_property_serialization_matches_captured_object_table_and_preserves_recipe_mismatch():
    from knxplain.products.application import Application
    product=fixture_path('projects/haus/products/BJE_6131_20_V32.knxprod')
    reading=fixture_path('projects/haus/device-readings/1.1.11.json')
    snapshot=json.loads(reading.read_text())['snapshot']
    app=Application.load(product,snapshot['application'])
    image=build_image(app,snapshot,{},address='1.1.11',product_sha256=snapshot['source_sha256'])
    resources=image['download_resources'];plan=image['bound_load_plan']
    assert [r['size'] for r in resources['tables']]==[8,18,82]
    assert resources['tables'][2]['source']=='captured_memory_and_property'
    assert not any(b['code']=='load_program_identity_mismatch' for b in plan['blockers'])
    assert next(o for o in plan['operations'] if o.get('inline_data_hex')=='0007312030')['prepared_data_hex']=='0007312032'
    assert not any(b['code']=='incomplete_transfer_image' for b in plan['blockers'])
    for op in plan['operations']:
        if op['operation']=='LdCtrlWriteRelMem':
            size=int(op.get('prepared_attributes',op['attributes'])['Size'])
            assert sum(r['count'] for r in resolve_relative_transfer(op,bytes.fromhex('00008000'),allocated_size=size))==size
