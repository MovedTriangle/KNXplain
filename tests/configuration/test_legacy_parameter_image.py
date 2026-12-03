import base64
import copy
import hashlib
from xml.etree import ElementTree as E

import pytest

from knxplain.downloads.plan import manufacturer_background
from knxplain.configuration.legacy_image import build_legacy_parameter_image
from knxplain.configuration.decoding import decode_snapshot
from cross_cutting.test_parameter_memory import fixture
from cross_cutting.test_configuration import LIMIT


def legacy_case(tmp_path):
    _,app,snapshot=fixture(tmp_path)
    app.program.set('PreEts4Style','true')
    app.program.find('.//Parameter[@Id="P2"]').set('DefaultUnionParameter','true')
    raw=bytes.fromhex('00fffe00aa')
    snapshot['segments'][0].update(data_hex=raw.hex(),sha256=hashlib.sha256(raw).hexdigest())
    code=app.program.find('.//Code/AbsoluteSegment')
    E.SubElement(code,'Data').text=base64.b64encode(bytes.fromhex('00123400aa')).decode()
    E.SubElement(code,'Mask').text=base64.b64encode(bytes.fromhex('ffffffffff')).decode()
    report=decode_snapshot(app,snapshot,address='1.1.1',product_sha256=snapshot['source_sha256'])
    assert not next(r for r in report['parameters'] if r['id']==LIMIT)['visible']
    image={'segments':copy.deepcopy(snapshot['segments']),'parameters':{},'manufacturer_background':manufacturer_background(app)}
    return app,image,report


def test_pre_ets4_inactive_background_changes_only_the_parameter_bits_in_separate_candidate(tmp_path):
    app,image,report=legacy_case(tmp_path);before=copy.deepcopy(image)
    result=build_legacy_parameter_image(app,image,report)
    assert result['complete'] and result['segments'][0]['data_hex']=='00123400aa'
    assert image==before and not result['device_values'] and not result['applied_to_download']
    assert next(r for r in result['rules'] if r['id']==LIMIT)['rule']=='ETS_formatter_inactive_policy'


@pytest.mark.parametrize('policy,expected,mask',[('DefaultValue','00000500aa','ffffffffff'),('None','00fffe00aa','ffffffffff'),('Background','00123400aa','ffffffffff')])
def test_explicit_inactive_policy_controls_values_and_write_masks(tmp_path,policy,expected,mask):
    app,image,report=legacy_case(tmp_path)
    app.program.set('MinEtsVersion','5.0')
    E.SubElement(app.program.find('Static'),'Options',DownloadInvisibleParameters=policy)
    result=build_legacy_parameter_image(app,image,report)
    assert result['complete'] and result['segments'][0]['data_hex']==expected
    assert result['segments'][0]['write_mask_hex']==mask


def test_patch_always_uses_known_value_even_when_inactive(tmp_path):
    app,image,report=legacy_case(tmp_path)
    app.program.find('.//Parameter[@Id="P2"]').set('LegacyPatchAlways','true')
    result=build_legacy_parameter_image(app,image,report)
    assert result['complete'] and result['segments'][0]['data_hex']=='00fffe00aa'
    assert next(r for r in result['rules'] if r['id']==LIMIT)['rule']=='LegacyPatchAlways'


def test_unknown_visibility_is_local_and_preserves_the_affected_capture(tmp_path):
    from cross_cutting.test_configuration import ENABLE
    app,image,report=legacy_case(tmp_path)
    report['visibility_reliable']=False
    report['values'].pop(ENABLE)
    result=build_legacy_parameter_image(app,image,report)
    assert result['complete'] and not result['parameter_semantics_complete']
    assert any(r['id']==LIMIT for r in result['preserved_unknowns'])
    assert result['segments'][0]['data_hex']==image['segments'][0]['data_hex']


def test_invisible_policy_absence_uses_proven_ets_default_value(tmp_path):
    app,image,report=legacy_case(tmp_path)
    app.program.set('MinEtsVersion','5.0')
    app.program.find('.//Parameter[@Id="P2"]').set('Access','None')
    result=build_legacy_parameter_image(app,image,report)
    assert result['complete'] and result['segments'][0]['data_hex']=='00000500aa'


def test_invisible_parameter_with_explicit_background_policy_uses_the_background_value(tmp_path):
    app,image,report=legacy_case(tmp_path)
    app.program.set('MinEtsVersion','5.0')
    app.program.find('.//Parameter[@Id="P2"]').set('Access','None')
    E.SubElement(app.program.find('Static'),'Options',DownloadInvisibleParameters='Background')
    result=build_legacy_parameter_image(app,image,report)
    assert result['complete'] and result['segments'][0]['data_hex']=='00123400aa'


def test_unknown_patch_always_value_is_not_replaced_with_default(tmp_path):
    app,image,report=legacy_case(tmp_path)
    app.program.find('.//Parameter[@Id="P2"]').set('LegacyPatchAlways','true')
    report['values'].pop(LIMIT)
    result=build_legacy_parameter_image(app,image,report)
    assert result['complete'] and not result['parameter_semantics_complete']
    assert any(r['id']==LIMIT for r in result['preserved_unknowns'])
    assert result['segments'][0]['data_hex']==image['segments'][0]['data_hex']


def test_background_mask_must_define_all_parameter_bits(tmp_path):
    app,image,report=legacy_case(tmp_path)
    image['manufacturer_background']['segments'][0]['mask_hex']='ffff00ffff'
    result=build_legacy_parameter_image(app,image,report)
    assert result['complete'] and not result['parameter_semantics_complete']
    assert any(r['id']==LIMIT for r in result['preserved_unknowns'])
    assert result['segments'][0]['data_hex']==image['segments'][0]['data_hex']


def test_background_bit_field_preserves_adjacent_bits(tmp_path):
    app,image,report=legacy_case(tmp_path)
    definition=app.program.find('.//ParameterType[@Id="NUMBER"]/TypeNumber')
    definition.attrib.update(SizeInBit='1',Type='unsignedInt',minInclusive='0',maxInclusive='1')
    app.program.find('.//Parameter[@Id="P2"]').set('BitOffset','7')
    result=build_legacy_parameter_image(app,image,report)
    assert result['complete'] and result['segments'][0]['data_hex']=='00fefe00aa'


def test_unknown_policy_stays_blocked(tmp_path):
    app,image,report=legacy_case(tmp_path)
    E.SubElement(app.program.find('Static'),'Options',DownloadInvisibleParameters='Guess')
    result=build_legacy_parameter_image(app,image,report)
    assert any(b['code']=='legacy_download_policy_unresolved' and b['id']==LIMIT for b in result['blockers'])


def test_new_legacy_candidate_is_reproduced_and_tampering_rejected(tmp_path):
    from knxplain.configuration.image import build_image, verify_image, digest
    _,app,snapshot=fixture(tmp_path)
    image=build_image(app,snapshot,{},address='1.1.1',product_sha256=snapshot['source_sha256'])
    image['legacy_parameter_image']['device_values']=True
    image['sha256']=digest({k:v for k,v in image.items() if k!='sha256'})
    with pytest.raises(ValueError):verify_image(app,image,address='1.1.1',product_sha256=snapshot['source_sha256'])


# --- ETS6 parameter policies (image format 11) ----------------------------------------------------------------------

def _hidden_enable(app):
    from cross_cutting.test_configuration import ENABLE
    app.program.find(f'.//ParameterRef[@Id="{ENABLE}"]').set('Access','None')
    return ENABLE


def test_an_active_hidden_parameter_keeps_its_value_like_ets6(tmp_path):
    app,image,report=legacy_case(tmp_path)
    enable=_hidden_enable(app)
    result=build_legacy_parameter_image(app,image,report)
    assert next(r for r in result['rules'] if r['id']==enable)['rule']=='active_parameter'


def test_ets6_has_one_policy_for_inactive_parameters(tmp_path):
    from knxplain.configuration.legacy_image import effective_parameter_policies
    app,_,_=legacy_case(tmp_path)
    app.program.set('MinEtsVersion','5.0')
    options={'DownloadInvisibleParameters':'None','DownloadInactiveParameters':'Background'}
    assert effective_parameter_policies(app,options)['inactive']=='None'
    assert effective_parameter_policies(app,{'DownloadInvisibleParameters':'None'})['inactive']=='None'


def _hidden_rules(tmp_path,change=lambda app,enable:None):
    """Rules for the hidden, active ENABLE whose read bits are not captured: only a hidden constant may still write it."""
    app,image,report=legacy_case(tmp_path)
    enable=_hidden_enable(app)
    image['segments']=[]
    report['values'].pop(enable,None)
    change(app,enable)
    return [r['rule'] for r in build_legacy_parameter_image(app,image,report)['rules'] if r['id']==enable]


def _assign(app,enable):
    E.SubElement(app.program.find('.//Dynamic'),'Assign',TargetParamRefRef=enable,Value='1')


def _script(app,enable):
    E.SubElement(app.program.find('Static'),'Script').text='function x(){}'


def _vbscript_calculation(app,enable):
    calcs=E.SubElement(app.program.find('Static'),'ParameterCalculations')
    calc=E.SubElement(calcs,'ParameterCalculation',Id='PC-VB',Language='VBScript')
    E.SubElement(E.SubElement(calc,'LParameters'),'ParameterRefRef',RefId=enable,AliasName='a')


def test_a_hidden_constant_is_a_reference_default_no_assign_or_calculation_changes(tmp_path):
    assert _hidden_rules(tmp_path)==['hidden_constant']
    assert _hidden_rules(tmp_path,_assign)==[]


@pytest.mark.parametrize('change',[_script,_vbscript_calculation],ids=['script','vbscript-calculation'])
def test_scripts_and_any_calculation_language_make_hidden_parameters_changeable(tmp_path,change):
    assert _hidden_rules(tmp_path,change)==[]


def test_the_gira_download_markers_get_the_bytes_ets_writes():
    from configuration.test_programming_table_scope import gira_image, unchanged_links
    _,image=gira_image(unchanged_links)
    marker=next(s for s in image['segments'] if s['id'].endswith('AS-4BAD'))
    assert marker['data_hex']=='0101'  # manufacturer background with ETS_Download_I/II = 1, as ETS6 writes them


def test_a_hidden_constant_never_replaces_bits_the_reading_holds(tmp_path):
    from cross_cutting.test_configuration import LIMIT
    app,image,report=legacy_case(tmp_path)
    app.program.find(f'.//ParameterRef[@Id="{LIMIT}"]').set('Access','None')
    report['values'][next(k for k in report['values'] if k.endswith('_P-1_R-1'))]='1'  # LIMIT active
    report['values'].pop(LIMIT,None)  # its read bits are not a valid value
    result=build_legacy_parameter_image(app,image,report)
    assert not any(r['id']==LIMIT and r['rule']=='hidden_constant' for r in result['rules'])
    assert LIMIT in {p['id'] for p in result['preserved_unknowns']}  # the read bits stay
