"""Storage-free selectors: which have no device effect, and which the device proves (plan 2026-11-26, T1 to T3)."""
from fixture_data import current_archive
import io
import json
import zipfile
from xml.etree import ElementTree as E

import pytest

from fixture_data import fixture_path
from knxplain.configuration.selector_evidence import selectors_without_device_effect
from knxplain.products.application import Application

PROGRAM = '''<ApplicationProgram Id="M-0001_A-0001-10-AAAA" MaskVersion="MV-07B0" LoadProcedureStyle="ProductProcedure">
  <Static>
    <Code><AbsoluteSegment Id="S" Address="4096" Size="2"/></Code>
    <ParameterTypes>
      <ParameterType Id="BOOL"><TypeRestriction Base="Value" SizeInBit="8"><Enumeration Id="E0" Value="0" Text="aus"/><Enumeration Id="E1" Value="1" Text="ein"/></TypeRestriction></ParameterType>
      <ParameterType Id="NUM"><TypeNumber Type="unsignedInt" SizeInBit="8" minInclusive="0" maxInclusive="10"/></ParameterType>
    </ParameterTypes>
    <Parameters>
      <Parameter Id="HELP" Name="Help" ParameterType="BOOL" Value="0"/>
      <Parameter Id="INFO" Name="Info" ParameterType="BOOL" Value="0"/>
      <Parameter Id="MODE" Name="Mode" ParameterType="BOOL" Value="0"/>
      <Parameter Id="MEM" Name="Mem" ParameterType="NUM" Value="0"><Memory CodeSegment="S" Offset="0" BitOffset="0"/></Parameter>
      <Parameter Id="OBJSEL" Name="ObjSel" ParameterType="BOOL" Value="0"/>
      <Parameter Id="CND" Name="Cnd" ParameterType="BOOL" Value="0"/>
      <Parameter Id="LOOPSEL" Name="LoopSel" ParameterType="BOOL" Value="0"/>
      <Parameter Id="CND2" Name="Cnd2" ParameterType="BOOL" Value="0"/>
      <Parameter Id="UISEL" Name="UiSel" ParameterType="BOOL" Value="0"/>
      <Parameter Id="CND3" Name="Cnd3" ParameterType="BOOL" Value="0"/>
    </Parameters>
    <ParameterRefs>
      <ParameterRef Id="R_HELP" RefId="HELP"/><ParameterRef Id="R_INFO" RefId="INFO"/><ParameterRef Id="R_MODE" RefId="MODE"/>
      <ParameterRef Id="R_MEM" RefId="MEM"/><ParameterRef Id="R_OBJSEL" RefId="OBJSEL"/><ParameterRef Id="R_CND" RefId="CND"/>
      <ParameterRef Id="R_LOOPSEL" RefId="LOOPSEL"/><ParameterRef Id="R_CND2" RefId="CND2"/>
      <ParameterRef Id="R_UISEL" RefId="UISEL"/><ParameterRef Id="R_CND3" RefId="CND3"/>
    </ParameterRefs>
    <ComObjectTable><ComObject Id="O1" Name="o" Number="1" ObjectSize="1 Bit" CommunicationFlag="Enabled" ReadFlag="Disabled" WriteFlag="Enabled" TransmitFlag="Disabled" UpdateFlag="Disabled"/></ComObjectTable>
    <ComObjectRefs><ComObjectRef Id="O1_R" RefId="O1"/></ComObjectRefs>
    <ParameterCalculations>
      <ParameterCalculation Id="PC1" Language="JavaScript">
        <LParameters><ParameterRefRef RefId="R_OBJSEL" AliasName="S_1"/></LParameters>
        <RParameters><ParameterRefRef RefId="R_CND" AliasName="V_Cnd_1"/></RParameters>
        <LRTransformation>V_Cnd_1 = 0; if (S_1 == 1) { V_Cnd_1 = 1; }</LRTransformation>
      </ParameterCalculation>
      <ParameterCalculation Id="PC2" Language="JavaScript">
        <LParameters><ParameterRefRef RefId="R_LOOPSEL" AliasName="S_2"/></LParameters>
        <RParameters><ParameterRefRef RefId="R_CND2" AliasName="V_Cnd_2"/></RParameters>
        <LRTransformation>for (var i = 0; i &lt; 1; i++) { V_Cnd_2 = S_2; }</LRTransformation>
      </ParameterCalculation>
      <ParameterCalculation Id="PC3" Language="JavaScript">
        <LParameters><ParameterRefRef RefId="R_UISEL" AliasName="S_3"/></LParameters>
        <RParameters><ParameterRefRef RefId="R_CND3" AliasName="V_Cnd_3"/></RParameters>
        <LRTransformation>V_Cnd_3 = 0; if (S_3 == 1) { V_Cnd_3 = 1; }</LRTransformation>
      </ParameterCalculation>
    </ParameterCalculations>
  </Static>
  <Dynamic><ChannelIndependentBlock><ParameterBlock Id="PB" Name="pb">
    <ParameterRefRef RefId="R_HELP"/><ParameterRefRef RefId="R_MODE"/><ParameterRefRef RefId="R_OBJSEL"/>
    <ParameterRefRef RefId="R_LOOPSEL"/><ParameterRefRef RefId="R_UISEL"/>
    <choose ParamRefId="R_HELP"><when test="1"><ParameterRefRef RefId="R_INFO"/></when></choose>
    <choose ParamRefId="R_MODE"><when test="1"><ParameterRefRef RefId="R_MEM"/></when></choose>
    <choose ParamRefId="R_CND"><when test="1"><ComObjectRefRef RefId="O1_R"/></when></choose>
    <choose ParamRefId="R_CND2"><when test="1"><ParameterRefRef RefId="R_INFO"/></when></choose>
    <choose ParamRefId="R_CND3"><when test="1"><ParameterRefRef RefId="R_INFO"/></when></choose>
  </ParameterBlock></ChannelIndependentBlock></Dynamic>
</ApplicationProgram>'''


def synthetic():
    return Application(E.fromstring(PROGRAM))


def busch_jaeger():
    with zipfile.ZipFile(io.BytesIO(current_archive('1.1.11'))) as outer:
        image = json.loads(outer.read('offline-image.json'))
        with zipfile.ZipFile(io.BytesIO(outer.read('product.knxprod'))) as product:
            return Application.from_archive(product, image['application'])


def test_a_selector_whose_branches_hold_only_storage_free_parameters_has_no_device_effect():
    free = selectors_without_device_effect(synthetic())
    assert 'R_HELP' in free
    assert {'R_UISEL', 'R_CND3'} <= free  # through a readable condition formula
    assert 'R_CND2' in free  # its own branches hold only storage-free parameters; its unreadable input stays effective


def test_a_selector_reaching_memory_or_an_object_or_hidden_behind_an_unreadable_formula_has_an_effect():
    free = selectors_without_device_effect(synthetic())
    assert not {'R_MODE', 'R_OBJSEL', 'R_CND', 'R_LOOPSEL', 'R_MEM', 'R_INFO'} & free


def test_the_busch_jaeger_help_and_expert_switches_have_no_device_effect():
    free = {key.split('F64D_')[1] for key in selectors_without_device_effect(busch_jaeger())}
    assert {'P-3_R-3', 'P-40_R-58', 'P-145_R-209', 'P-178_R-245'} <= free
    assert not {'P-146_R-210', 'P-172_R-237'} & free


SIZED = '''<ApplicationProgram Id="M-0001_A-0002-10-BBBB" MaskVersion="MV-07B0" LoadProcedureStyle="ProductProcedure">
  <Static>
    <ParameterTypes><ParameterType Id="BOOL"><TypeRestriction Base="Value" SizeInBit="8"><Enumeration Id="E0" Value="0" Text="Schalten"/><Enumeration Id="E1" Value="1" Text="Wert"/></TypeRestriction></ParameterType></ParameterTypes>
    <Parameters><Parameter Id="KIND" Name="Kind" ParameterType="BOOL" Value="0"/></Parameters>
    <ParameterRefs><ParameterRef Id="R_KIND" RefId="KIND"/></ParameterRefs>
    <ComObjectTable><ComObject Id="O2" Name="o" Number="2" ObjectSize="1 Bit" CommunicationFlag="Enabled" ReadFlag="Disabled" WriteFlag="Enabled" TransmitFlag="Disabled" UpdateFlag="Disabled"/></ComObjectTable>
    <ComObjectRefs><ComObjectRef Id="O2_BIT" RefId="O2"/><ComObjectRef Id="O2_BYTE" RefId="O2" ObjectSize="1 Byte"/></ComObjectRefs>
  </Static>
  <Dynamic><ChannelIndependentBlock><ParameterBlock Id="PB" Name="pb">
    <ParameterRefRef RefId="R_KIND"/>
    <choose ParamRefId="R_KIND"><when test="0"><ComObjectRefRef RefId="O2_BIT"/></when><when test="1"><ComObjectRefRef RefId="O2_BYTE"/></when></choose>
  </ParameterBlock></ChannelIndependentBlock></Dynamic>
</ApplicationProgram>'''


def test_the_size_of_a_linked_object_proves_the_selector_that_chooses_its_reference():
    from knxplain.configuration.activation_resolution import resolve_activation
    app = Application(E.fromstring(SIZED))
    linked_only = resolve_activation(app, {}, {2})
    assert 'R_KIND' not in linked_only.assigned or 'R_KIND' in linked_only.defaulted  # active under both options
    sized = resolve_activation(app, {}, {2}, sizes={2: 7})  # the device holds size code 7: one byte
    assert sized.assigned['R_KIND'] == '1' and 'R_KIND' not in sized.defaulted
    assert resolve_activation(app, {}, {2}, sizes={2: 0}).assigned['R_KIND'] == '0'


def test_a_size_no_option_explains_proves_nothing():
    from knxplain.configuration.activation_resolution import resolve_activation
    app = Application(E.fromstring(SIZED))
    result = resolve_activation(app, {}, {2}, sizes={2: 8})
    assert 'R_KIND' not in result.assigned or 'R_KIND' in result.defaulted
    assert result.conflicts


def test_an_unlinked_object_size_proves_nothing():
    from knxplain.configuration.activation_resolution import resolve_activation
    app = Application(E.fromstring(SIZED))
    result = resolve_activation(app, {}, set(), sizes={2: 7})
    assert 'R_KIND' not in result.assigned or 'R_KIND' in result.defaulted


def test_the_busch_jaeger_reading_proves_only_option_values():
    from knxplain.configuration.selector_evidence import selectors_from_objects
    from knxplain.configuration.decoding import decode_snapshot
    import hashlib
    app = busch_jaeger()
    snapshot = json.loads(fixture_path('projects/haus/device-readings/1.1.11.json').read_text())['snapshot']
    with zipfile.ZipFile(io.BytesIO(current_archive('1.1.11'))) as outer:
        product = outer.read('product.knxprod')
    report = decode_snapshot(app, snapshot, address='1.1.11', product_sha256=hashlib.sha256(product).hexdigest())
    proven = selectors_from_objects(app, snapshot, report['values'])
    from knxplain.products.parameters import describe_parameters
    options = {row['id']: {o['value'] for o in row.get('options', [])} for row in describe_parameters(app)}
    assert all(value in options[key] for key, value in proven.items())
    assert not set(proven) & set(report['values'])


def _row(key, value=None, status=None, **extra):
    return {'id': key, 'value': value, 'status': status or ('decoded' if value is not None else 'unknown'),
            'reason': None, 'memory_backed': False, **extra}


def test_a_proven_selector_enters_its_row_and_clears_earlier_derivations():
    from knxplain.configuration.selector_evidence import merge_proven
    rows = {'S': _row('S'), 'C': _row('C', '1', derivation='lr', variation='complete', source='parameter_calculation',
                                      calculations=['PC']), 'M': _row('M', '5', memory_backed=True)}
    assert merge_proven(rows, {'S': '1'}) == set()
    assert (rows['S']['value'], rows['S']['derivation'], rows['S']['variation']) == ('1', 'activation', 'complete')
    assert rows['C']['status'] == 'unknown' and 'derivation' not in rows['C']  # derived again in the next round
    assert rows['M']['value'] == '5'


def test_a_proven_selector_that_a_formula_contradicts_leaves_both_unknown():
    from knxplain.configuration.selector_evidence import merge_proven
    rows = {'S': _row('S', '0', derivation='rl', variation='complete', source='parameter_calculation', calculations=['PC'])}
    assert merge_proven(rows, {'S': '1'}) == {'S'}
    assert rows['S']['status'] == 'unknown' and rows['S']['reason'] == 'Widersprüchliche Parameterberechnungen.'


def test_a_read_memory_value_is_never_replaced_by_a_proven_selector():
    from knxplain.configuration.selector_evidence import merge_proven
    rows = {'S': _row('S', '0', memory_backed=True)}
    assert merge_proven(rows, {'S': '1'}) == {'S'}
    assert rows['S']['value'] == '0' and rows['S']['status'] == 'decoded'


def _busch_jaeger_reading():
    import hashlib
    snapshot = json.loads(fixture_path('projects/haus/device-readings/1.1.11.json').read_text())['snapshot']
    with zipfile.ZipFile(io.BytesIO(current_archive('1.1.11'))) as outer:
        product = outer.read('product.knxprod')
    return busch_jaeger(), snapshot, hashlib.sha256(product).hexdigest()


def test_the_reading_enters_proven_selectors_and_marks_those_without_device_effect():
    from knxplain.configuration.decoding import decode_snapshot
    app, snapshot, sha = _busch_jaeger_reading()
    report = decode_snapshot(app, snapshot, address='1.1.11', product_sha256=sha)
    rows = {row['id'].split('F64D_')[1]: row for row in report['parameters']}
    assert (rows['P-146_R-210']['value'], rows['P-146_R-210']['derivation']) == ('0', 'activation')
    assert rows['P-145_R-209']['status'] == 'no_device_effect' and rows['P-145_R-209']['value'] is None
    assert not any(key.endswith('P-145_R-209') for key in report['unverified_selectors'])


VALUE_SOURCES = {'device', 'derived', 'manufacturer_default', 'no_device_effect', 'inactive'}


def test_every_row_of_the_reading_names_the_source_of_its_value():
    from knxplain.configuration.decoding import decode_snapshot
    app, snapshot, sha = _busch_jaeger_reading()
    report = decode_snapshot(app, snapshot, address='1.1.11', product_sha256=sha)
    assert all(row['value_source'] in VALUE_SOURCES for row in report['parameters'])
    rows = {row['id'].split('F64D_')[1]: row for row in report['parameters']}
    assert rows['P-145_R-209']['value_source'] == 'no_device_effect' and rows['P-145_R-209']['value'] is None
    assert rows['P-146_R-210']['value_source'] == 'derived' and rows['P-146_R-210']['value'] == '0'
    assert rows['UP-2_R-2']['value_source'] == 'device' and rows['UP-2_R-2']['value'] == '66'
    assert rows['UP-11_R-14']['value_source'] == 'inactive' and rows['UP-11_R-14']['value'] is None
    assert rows['P-4_R-7']['value_source'] == 'manufacturer_default' and rows['P-4_R-7']['value'] is None


def test_value_sources_map_the_rows_of_a_report():
    from knxplain.configuration.decoding import value_sources
    report = {'parameters': [{'id': 'A', 'value_source': 'device'}, {'id': 'B', 'value_source': 'derived'}, {'id': 'C'}]}
    assert value_sources(report) == {'A': 'device', 'B': 'derived'}
    assert value_sources({}) == {}


# --- review findings of 26 November 2026 ---------------------------------------------------------------------------

SMALL = {'kind': 'integer', 'min': '0', 'max': '10'}


def _formula_rows():
    from knxplain.configuration.calculation_rules import CalculationRule
    from knxplain.configuration.derivation import derive
    rules = [CalculationRule('PC-1', (('S', 'S'),), (('M', 'M'),), None, 'S = M;'),
             CalculationRule('PC-2', (('D', 'D'),), (('S', 'S'),), None, 'D = S;')]
    rows = [_row('S'), _row('D'), _row('M', '0', memory_backed=True)]
    infos = {key: SMALL for key in 'SDM'}
    derive(rules, rows, infos)
    return rows, lambda: derive(rules, rows, infos)


def test_a_formula_value_the_objects_contradict_stays_unknown_with_its_dependants():
    from knxplain.configuration.selector_evidence import conflict_reason, enter_evidence
    rows, derive_again = _formula_rows()
    assert [row['value'] for row in rows] == ['0', '0', '0']
    enter_evidence(rows, lambda read: {'S': '1'}, derive_again, 3)
    by_id = {row['id']: row for row in rows}
    assert (by_id['S']['status'], by_id['S']['value'], by_id['S']['reason']) == ('unknown', None, conflict_reason())
    assert by_id['D']['status'] == 'unknown' and by_id['M']['value'] == '0'


def test_the_objects_are_checked_against_read_and_proven_values_only():
    from knxplain.configuration.selector_evidence import enter_evidence
    rows, derive_again = _formula_rows()
    seen = []
    enter_evidence(rows, lambda read: seen.append(dict(read)) or {'S': '0'}, derive_again, 3)
    assert seen[0] == {'M': '0'}
    by_id = {row['id']: row for row in rows}
    assert (by_id['S']['value'], by_id['S']['derivation']) == ('0', 'activation') and by_id['D']['value'] == '0'


def test_a_memory_selector_that_was_not_read_validly_is_never_proven():
    from knxplain.configuration.selector_evidence import enter_evidence, merge_proven
    rows = [_row('K', status='invalid', memory_backed=True), _row('U', memory_backed=True)]
    enter_evidence(rows, lambda read: {'K': '1', 'U': '1'}, lambda: None, 3)
    assert [(row['status'], row['value']) for row in rows] == [('invalid', None), ('unknown', None)]
    by_id = {row['id']: row for row in rows}
    merge_proven(by_id, {'K': '1'})
    assert by_id['K']['status'] == 'invalid'


HELP_BRANCH = '<choose ParamRefId="R_HELP"><when test="1"><ParameterRefRef RefId="R_INFO"/></when></choose>'


@pytest.mark.parametrize('variant', [
    pytest.param(HELP_BRANCH.replace('<ParameterRefRef RefId="R_INFO"/>', '<Assign TargetParamRefRef="R_MODE" Value="1"/>'),
                 id='assigns_a_constant_in_its_branch'),
    pytest.param(HELP_BRANCH + '<Assign TargetParamRefRef="R_MODE" SourceParamRefRef="R_HELP"/>',
                 id='is_the_source_of_an_assignment'),
])
def test_a_switch_that_assigns_a_value_has_a_device_effect(variant):
    app = Application(E.fromstring(PROGRAM.replace(HELP_BRANCH, variant)))
    assert 'R_HELP' not in selectors_without_device_effect(app)


def test_a_visible_switch_without_device_effect_does_not_block_completeness():
    from knxplain.configuration.decoding import settled
    assert settled({'status': 'no_device_effect'}) and settled({'status': 'decoded'})
    assert not settled({'status': 'unknown'}) and not settled({'status': 'invalid'})


# --- inactive parameters as evidence (plan ADR-005-inactive-parameters-memory-evidence, T2) ----------------------------------------

PLACED = '''<ApplicationProgram Id="M-0001_A-0004-10-DDDD" MaskVersion="MV-07B0" LoadProcedureStyle="ProductProcedure">
  <Static>
    <Code><AbsoluteSegment Id="S" Address="4096" Size="1"/></Code>
    <ParameterTypes><ParameterType Id="BOOL"><TypeRestriction Base="Value" SizeInBit="8"><Enumeration Id="E0" Value="0" Text="a"/><Enumeration Id="E1" Value="1" Text="b"/></TypeRestriction></ParameterType></ParameterTypes>
    <Parameters>
      <Parameter Id="SEL" Name="Sel" ParameterType="BOOL" Value="0"/>
      <Parameter Id="P" Name="P" ParameterType="BOOL" Value="0"><Memory CodeSegment="S" Offset="0" BitOffset="0"/></Parameter>
    </Parameters>
    <ParameterRefs><ParameterRef Id="R_S" RefId="SEL"/><ParameterRef Id="R_P" RefId="P"/></ParameterRefs>
  </Static>
  <Dynamic><ChannelIndependentBlock><ParameterBlock Id="PB" Name="pb">
    <ParameterRefRef RefId="R_S"/>
    <choose ParamRefId="R_S"><when test="0"><ParameterRefRef RefId="R_P"/></when><when test="1"/></choose>
  </ParameterBlock></ChannelIndependentBlock></Dynamic>
</ApplicationProgram>'''


def test_an_inactive_parameter_proves_the_selector_that_hides_it():
    from knxplain.configuration.activation_resolution import resolve_activation
    app = Application(E.fromstring(PLACED))
    result = resolve_activation(app, {}, set(), inactive={'R_P'})
    assert result.assigned['R_S'] == '1' and 'R_S' not in result.defaulted


def test_an_inactive_parameter_the_read_values_activate_narrows_nothing():
    from knxplain.configuration.activation_resolution import resolve_activation
    app = Application(E.fromstring(PLACED))
    result = resolve_activation(app, {'R_S': '0'}, set(), inactive={'R_P'})
    assert 'R_S' not in result.assigned
    plain = resolve_activation(app, {}, set())
    assert 'R_S' not in plain.assigned or 'R_S' in plain.defaulted


def test_parameter_placements_are_certain_or_possible():
    from knxplain.configuration.object_activation import parameter_activation
    app = Application(E.fromstring(PLACED))
    assert parameter_activation(app, {})['R_P'] is None
    assert parameter_activation(app, {'R_S': '0'})['R_P'] is True
    assert 'R_P' not in parameter_activation(app, {'R_S': '1'})
