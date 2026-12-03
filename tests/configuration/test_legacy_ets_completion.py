"""New ETS-derived behavior; original captures and protected tests stay intact."""
from fixture_data import current_compiler_directory
from fixture_data import ets_rules
import asyncio
import copy
import hashlib
import json
from pathlib import Path
from xml.etree import ElementTree as E
from types import SimpleNamespace

import pytest

from knxplain.products.application import _child, _local_name
from knxplain.configuration.image import build_image, verify_image
from knxplain.downloads.plan import manufacturer_background
from knxplain.configuration.legacy_image import build_legacy_parameter_image
from knxplain.products.compatibility import manufacturers_compatible
from knxplain.simulation.system7 import System7Execution, System7Device
from knxplain.simulation.adapter.system7 import simulate_system7_archive
from knxplain.simulation.system_b import SystemBExecution
from knxplain.configuration.parameter_context import contexts, activation
from knxplain.configuration.decoding import decode_snapshot
from cross_cutting.test_parameter_memory import fixture
from cross_cutting.test_configuration import ENABLE,LIMIT,A
from cross_cutting.test_compiler_unification import legacy_mask_file, modified_archive

ROOT=current_compiler_directory()


def manufacturer_case(case):
    groups={8:case['own_group'],**({10:case['other_group']} if case['other_present'] else {})}
    return pytest.param(groups,8 if case['same'] else 10,case['compatible'])


MANUFACTURER_CASES=ets_rules('manufacturer-compatibility')['cases']
POLICY_TABLE=ets_rules('parameter-policies')


def test_the_pinned_ets_manufacturer_matrix_has_all_its_cases():
    assert len(MANUFACTURER_CASES)==64


@pytest.mark.parametrize('groups,other,compatible',[manufacturer_case(case) for case in MANUFACTURER_CASES])
def test_manufacturer_matrix_and_parameter_rules_match_pinned_ets_cil(groups,other,compatible):
    app=SimpleNamespace(manufacturer_compatibility=groups)
    assert manufacturers_compatible(app,8,other)==compatible


def test_the_pinned_ets_parameter_policy_table_has_all_its_cases():
    assert len(POLICY_TABLE['cases'])==15


@pytest.mark.parametrize('case',POLICY_TABLE['cases'])
def test_parameter_policy_version_switch_matches_the_full_ets_caller_prefix(case):
    from knxplain.configuration.legacy_image import effective_parameter_policies
    labels=POLICY_TABLE['labels']
    app=SimpleNamespace(program=E.Element('ApplicationProgram',MinEtsVersion=case['min_ets_version']))
    actual=effective_parameter_policies(app,{'DownloadInvisibleParameters':labels[case['declared']]})
    assert actual['invisible']==labels[case['invisible']]
    # ETS6 replaced the table's separate ETS5
    # inactive column: one policy for invisible and inactive parameters
    assert actual['inactive']==actual['invisible']


@pytest.mark.parametrize('address',['1.1.1','1.1.4','1.1.7','1.1.11','1.1.14','1.1.19'])
def test_current_image_context_is_explicit_and_complete(address):
    context=(System7Execution if address in ['1.1.1','1.1.4','1.1.14'] else SystemBExecution)((ROOT/(address+'.zip')).read_bytes())
    app,old=context.source()
    current=context.candidate()
    assert current['version']==11 and current['legacy_parameter_image']['complete']
    assert not current['bound_load_plan']['blockers']
    assert verify_image(app,current,address=address,product_sha256=old['product_sha256'])==current['checks']
    assert current['source_snapshot']==old['source_snapshot']
    assert 'legacy_parameter_image_unresolved' not in {b['code'] for b in current['blockers']}


def test_module_and_union_coordinates_match_independently_decoded_native_fields():
    app,old=System7Execution((ROOT/'1.1.1.zip').read_bytes()).source()
    report=decode_snapshot(app,old['source_snapshot'],address=old['address'],product_sha256=old['product_sha256'])
    fields={f['id']:f for c in contexts(app) for f in c['fields']}
    segments={s['id']:s for s in old['source_snapshot']['segments']}
    checked=[]
    for row in report['parameters']:
        if row['status']!='decoded' or 'code_segment' not in row:continue
        field=fields[row['id']]
        assert field['target']==('segment',row['code_segment'])
        assert segments[row['code_segment']]['address']+field['offset']==row['address']
        assert field['bits']==row['size_in_bit'] and field['bit_offset']==row['bit_offset']
        checked.append(field)
    assert len(checked)>1000
    assert any(f['module_marker'] for f in checked) and any(f['union'] for f in checked)


def test_unknown_selector_is_local_and_still_blocks_its_own_dependent_edit(tmp_path):
    _,app,snapshot=fixture(tmp_path)
    static=_child(app.program,'Static');parameters=_child(static,'Parameters');refs=_child(static,'ParameterRefs')
    E.SubElement(parameters,'Parameter',Id='UNKNOWN_P',Name='Unknown project selector',ParameterType=app.program.find('.//Parameter[@Id="P1"]').get('ParameterType'),Value='0')
    E.SubElement(refs,'ParameterRef',Id='UNKNOWN_R',RefId='UNKNOWN_P')
    app.defaults['UNKNOWN_R']='0'  # Refresh the hypothetical UI defaults after changing the fixture XML.
    dynamic=_child(app.program,'Dynamic')
    # Keep a known active field outside the uncertain branch.
    dynamic.clear();E.SubElement(dynamic,'ParameterRefRef',RefId=ENABLE)
    choose=E.SubElement(dynamic,'choose',ParamRefId='UNKNOWN_R')
    branch=E.SubElement(choose,'when',test='0');E.SubElement(branch,'ParameterRefRef',RefId=LIMIT)
    states=activation(app,contexts(app),{ENABLE:'1'})
    assert states[ENABLE]['active'] is True and states[LIMIT]['active'] is None
    assert states[LIMIT]['dependencies']==['UNKNOWN_R']
    good=build_image(app,snapshot,{ENABLE:'0'},address='1.1.1',product_sha256=snapshot['source_sha256'])
    assert good['parameters']=={ENABLE:'0'}
    with pytest.raises(ValueError,match='Aktivierungsprüfung'):
        build_image(app,snapshot,{LIMIT:'3'},address='1.1.1',product_sha256=snapshot['source_sha256'])


def test_reference_default_does_not_replace_base_parameter_default(tmp_path):
    _,app,snapshot=fixture(tmp_path);app.program.set('PreEts4Style','true')
    app.program.set('MinEtsVersion','5.0')
    p=app.program.find('.//Parameter[@Id="P2"]');p.set('Access','None');p.set('DefaultUnionParameter','true')
    app.program.find('.//ParameterRef[@RefId="P2"]').set('Value','9')
    report=decode_snapshot(app,snapshot,address='1.1.1',product_sha256=snapshot['source_sha256'])
    # ETS6: P2 is active (its selector reads 1), so its read value is kept although it is hidden
    result=build_legacy_parameter_image(app,{'segments':snapshot['segments'],'parameters':{}},report)
    assert result['complete'] and result['segments'][0]['data_hex'][2:6]=='fffe'


def test_text_policy_requires_explicit_encoding_and_preserves_unknown_capture(tmp_path):
    _,app,snapshot=fixture(tmp_path);app.program.set('PreEts4Style','true')
    app.program.set('MinEtsVersion','5.0')
    static=_child(app.program,'Static')
    E.SubElement(static,'Options',DownloadInvisibleParameters='DefaultValue',TextParameterZeroTerminate='true')
    p=app.program.find('.//Parameter[@Id="P2"]');p.set('DefaultUnionParameter','true');p.set('Value','ä')
    typ=app.program.find('.//ParameterType[@Id="NUMBER"]');typ.clear();typ.set('Id','NUMBER');E.SubElement(typ,'TypeText',SizeInBit='16')
    report=decode_snapshot(app,snapshot,address='1.1.1',product_sha256=snapshot['source_sha256'])
    # Make the union inactive; this parameter is its declared default member.
    report['values'][ENABLE]='0'
    image={'segments':snapshot['segments'],'parameters':{},'manufacturer_background':manufacturer_background(app)}
    unknown=build_legacy_parameter_image(app,image,report)
    assert unknown['complete'] and not unknown['parameter_semantics_complete']
    assert any('Textkodierung' in f['reason'] for f in unknown['preserved_unknowns'])
    encoded=build_legacy_parameter_image(app,{**image,'load_context':{'text_encoding':'cp1252'}},report)
    assert encoded['complete'] and encoded['segments'][0]['data_hex'][2:6]=='e400'
    too_long=build_legacy_parameter_image(app,{**image,'load_context':{'text_encoding':'utf-8'}},report)
    assert not too_long['complete']


def test_new_diagnostics_resolve_download_causes_without_promoting_capture_or_hardware():
    current=System7Execution((ROOT/'1.1.4.zip').read_bytes()).candidate()
    codes={r['code'] for r in current['resolved_download_diagnostics']}
    assert {'dynamic_table_layout_requires_download_adapter','unverified_segment_mapping','legacy_download_semantics_unverified'}<=codes
    assert 'unverified_segment_mapping' in {r['code'] for r in current['evidence']['blockers']}
    assert current['parameter_reconstruction']['preserved_unknowns']
    assert not current['parameter_reconstruction']['complete']
    assert not current['parameter_reconstruction']['original_project_values_inferred']
    remaining={r['code'] for r in current['blockers']}
    assert {'hardware_identity_not_verified','capture_atomicity_not_proven','restore_readback_not_verified'}<=remaining
    assert not current['download_ready'] and not current['restore_ready']
    before=copy.deepcopy(current)
    from knxplain.configuration.image_diagnostics import resolve_current_diagnostics
    resolve_current_diagnostics(current)
    # Reapplying the diagnostic resolver must not create new evidence or remove gates.
    assert current['source_snapshot']==before['source_snapshot']
    assert current['blockers']==before['blockers']


@pytest.mark.parametrize('a,b,expected',[(8,8,True),(8,10,False),(7,2,True),(7,999,False),(999,998,False),(999,999,False)])
def test_compatibility_requires_an_explicit_group_or_exact_identity(a,b,expected):
    app=SimpleNamespace(manufacturer_compatibility={8:None,10:10,7:2,2:2})
    assert manufacturers_compatible(app,a,b) is expected


def refused_identity_binding_with_online_engine(monkeypatch,compatible):
    """Checks that the unchanged identity binding stays exact, then returns the context and an online engine for the ETS online-task rule."""
    def groups(master):
        for m in master.iter():
            if _local_name(m.tag)=='Manufacturer' and m.get('KnxManufacturerId')=='8':m.set('CompatibilityGroup','10' if compatible else '11')
    legacy_mask_file(monkeypatch)
    raw=modified_archive(legacy_context=True,master_mutation=groups)
    original=System7Device.execute
    def observed(self,request):
        if request['service']=='ReadProperty' and request['property_id']==13:return bytes.fromhex('000a20cd10')
        return original(self,request)
    monkeypatch.setattr(System7Device,'execute',observed)
    report=asyncio.run(simulate_system7_archive(raw,cemi=True))
    # Point2 is explicitly excluded: the independent initial identity binding
    # remains exact and rejects a different loaded application before writes.
    assert not report['success'] and not report['mutation_attempted']
    assert report['channel_closed'] and not report['written'] and not report['hardware_verified']
    # Independently exercise the ETS online-task rule, without weakening that
    # earlier gate or fabricating an identity change during a connected run.
    context=System7Execution(raw)
    async def read(obj,pid):
        assert pid==13
        return bytes.fromhex('000a20cd10')
    engine=SimpleNamespace(image=context.candidate(),objects={0:0,1:1,2:2,3:3},prop=read,
        identity=bytes.fromhex('0705000820cd11'),report={},runtime_task_events={})
    return context,engine


def test_fresh_compatible_context_does_not_relax_the_unchanged_identity_binding_and_gets_the_online_task_context(monkeypatch):
    context,engine=refused_identity_binding_with_online_engine(monkeypatch,True)
    asyncio.run(context.prepare_online(engine))
    assert engine.report['online_task_context'][0]['data_hex']=='000a20cd10'
    assert not engine.report['online_task_context'][0]['product_equivalence_proven']
    assert any(event['data_hex'].endswith('000a0000ff') for event in engine.runtime_task_events.values())


def test_fresh_incompatible_context_does_not_relax_the_unchanged_identity_binding_and_is_refused_online(monkeypatch):
    from knxplain.simulation.download import SimulationError
    context,engine=refused_identity_binding_with_online_engine(monkeypatch,False)
    with pytest.raises(SimulationError,match='incompatible'):
        asyncio.run(context.prepare_online(engine))
