"""Native vectors and refusal boundaries for the statically traced ETS rules."""
from fixture_data import current_compiler_directory
import asyncio
import copy
from pathlib import Path
from xml.etree import ElementTree as E

import pytest

from knxplain.products.application import _child, _children
from knxplain.downloads.plan import compile_load_plan
from knxplain.configuration.image import build_image
from knxplain.simulation.system7 import System7Execution
from knxplain.simulation.system_b import SystemBExecution, SystemBDevice
from knxplain.simulation.adapter.system_b import simulate_system_b

ROOT=current_compiler_directory()


def gira():
    return System7Execution((ROOT/'1.1.4.zip').read_bytes()).source()


@pytest.mark.parametrize('cemi',[False,True])
def test_bje_complete_native_recipe_uses_prepared_ap1_and_separate_ap2(cemi):
    report=asyncio.run(simulate_system_b((ROOT/'1.1.11.zip').read_bytes(),cemi=cemi))
    assert report['success'],report['error']
    assert report['bytes_verified']==373
    writes=[r for r in report['trace'] if r['service']=='WriteProperty' and r.get('property_id')==13]
    assert len(writes)==3
    assert all(r['data']=='0007312032' for r in writes if r['object_index']==4)
    assert [r['data'] for r in writes if r['object_index']==5]==['0007312042']
    assert not report['written'] and not report['hardware_verified']


def test_identity_comes_from_product_not_a_different_captured_version():
    app,image=SystemBExecution((ROOT/'1.1.11.zip').read_bytes()).source()
    image['source_snapshot']['program']['version']=0x33
    plan=compile_load_plan(app,image)
    assert next(o for o in plan['operations'] if o.get('inline_data_hex')=='0007312030')['prepared_data_hex']=='0007312032'


@pytest.mark.parametrize('field,value',[('count',2),('start_index',2),('object_index',2),('property_id',12)])
def test_unmatched_identity_resource_is_not_rewritten(field,value):
    app,image=SystemBExecution((ROOT/'1.1.11.zip').read_bytes()).source()
    op=next(o for o in app.program.iter() if o.get('InlineData')=='0007312030')
    op.set({'count':'Count','start_index':'StartElement','object_index':'ObjIdx','property_id':'PropId'}[field],str(value))
    plan=compile_load_plan(app,image)
    assert not next(o for o in plan['operations'] if o.get('inline_data_hex')=='0007312030').get('prepared_data_hex')


def test_wrong_native_standard_property_description_fails_before_mutation(monkeypatch):
    original=SystemBDevice._dispatch
    def wrong(self,r):
        result=original(self,r)
        if r['service']=='Description' and (r['object_index'],r['property_id'])==(0,86):
            result=result[:3]+b'\x91'+result[4:]  # Generic01 instead of normative uint16.
        return result
    monkeypatch.setattr(SystemBDevice,'_dispatch',wrong)
    report=asyncio.run(simulate_system_b((ROOT/'1.1.11.zip').read_bytes()))
    assert not report['success'] and not report['mutation_attempted']


def test_selected_product_identity_is_checked_before_unload_even_if_fixture_identity_agrees_with_itself(monkeypatch):
    original=SystemBDevice.__init__
    def changed(self,context):
        original(self,context)
        self.properties[4,13,1]=bytes.fromhex('0007312033')
        self.identity=bytes.fromhex('07b00007312033')
    monkeypatch.setattr(SystemBDevice,'__init__',changed)
    report=asyncio.run(simulate_system_b((ROOT/'1.1.11.zip').read_bytes()))
    assert not report['success'] and not report['mutation_attempted']
    assert not any(r['service']=='LoadEvent' for r in report['trace'])


def test_gira_rules_replace_old_geometry_and_manufacturer_refusals_without_hiding_background():
    app,image=gira();before=copy.deepcopy(image)
    plan=build_image(app,image['source_snapshot'],{},address=image['address'],product_sha256=image['product_sha256'])['bound_load_plan']
    assert image==before
    allocations={o['attributes']['LsmIdx']:o for o in plan['operations'] if o['operation']=='LdCtrlAbsSegment' and o['attributes']['LsmIdx'] in {'1','2'}}
    assert [(allocations[r]['attributes']['Address'],allocations[r]['attributes']['Size']) for r in ('1','2')]==[('16384','27'),('16411','995')]
    assert not any(o['attributes'].get('LsmIdx')=='5' for o in plan['operations'])
    task=next(o for o in plan['operations'] if o['operation']=='LdCtrlTaskSegment' and o['attributes']['LsmIdx']=='3')
    assert task['prepared_load_event']['data_hex']=='03024baf00000820cd11'
    association=next(o for o in plan['operations'] if o['operation']=='LdCtrlTaskSegment' and o['attributes']['LsmIdx']=='2')
    assert association['prepared_load_event']['data_hex'].startswith('0302401b')
    assert not plan['blockers']
    assert next(t for t in plan['absolute_transfers'] if t['address']==19373)['data_hex']=='0101'
    assert [o['index'] for o in plan['operations']]==list(range(26))
    assert plan['resource_binding_complete']


def test_optional_lsm5_is_kept_when_resource_is_present_and_not_invented_as_object5():
    app,image=gira()
    cfg=next(c for c in _children(app.mask_definition,'HawkConfigurationData') if c.get('LegacyVersion') is None)
    E.SubElement(_child(cfg,'Resources'),'Resource',Name='GroupObjectTableLoadControl',Access='remote')
    plan=build_image(app,image['source_snapshot'],{},address=image['address'],product_sha256=image['product_sha256'])['bound_load_plan']
    assert sum(o['attributes'].get('LsmIdx')=='5' for o in plan['operations'])==2
    assert any(b['code']=='task_resource_context_unresolved' for b in plan['blockers'])


def test_captured_geometry_disagreement_is_not_repaired_by_guessing():
    app,image=gira()
    image['table_segments'][1]['address']+=1
    with pytest.raises(ValueError,match='stimmen nicht mit der erwarteten Speicheraufteilung überein'):
        compile_load_plan(app, image)


def test_no_data_transfer_only_when_no_image_or_product_segment_exists():
    app,image=gira()
    op=next(o for o in app.program.iter() if o.tag.endswith('LdCtrlAbsSegment') and o.get('Address')=='19373')
    op.set('Address','22000')
    from knxplain.downloads.absolute import bind_absolute_transfers
    from knxplain.downloads.resources import bind_load_plan
    image['load_plan']=compile_load_plan(app,image)
    plan=bind_absolute_transfers(app,image,bind_load_plan(app,image,image['download_resources']))
    assert not plan['blockers']
    assert not any(t['address']==22000 for t in plan['absolute_transfers'])
    assert any(r['rule']=='ets_abs_segment_without_image_no_transfer' for r in plan['bindings'])


def test_enable_segment_write_is_consumed_in_order_without_a_wire_command():
    app,image=gira()
    procedure=next(n for n in app.program.iter() if n.tag.endswith('LoadProcedure'))
    procedure.insert(1,E.Element('LdCtrlSetControlVariable',Name='EnableSegmentWrite',Value='false'))
    plan=build_image(app,image['source_snapshot'],{},address=image['address'],product_sha256=image['product_sha256'])['bound_load_plan']
    assert not plan['absolute_transfers'] and not plan['blockers']
    assert not any(o['operation']=='LdCtrlSetControlVariable' for o in plan['operations'])
    assert [o['index'] for o in plan['operations']]==list(range(26))
