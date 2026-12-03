"""Inactive memory parameters proven by invalid read values (plan ADR-005-inactive-parameters-memory-evidence, T1)."""
import base64
from xml.etree import ElementTree as E

from knxplain.configuration.inactive_evidence import inactive_behavior, inactive_references
from knxplain.products.application import Application

BACKGROUND = bytes([0xFF, 0x00])
PROGRAM = '''<ApplicationProgram Id="M-0001_A-0003-10-CCCC" MaskVersion="MV-07B0" MinEtsVersion="{ets}" LoadProcedureStyle="ProductProcedure">
  <Static>
    <Code><AbsoluteSegment Id="S" Address="4096" Size="2"><Data>{data}</Data></AbsoluteSegment></Code>
    <ParameterTypes>
      <ParameterType Id="BOOL"><TypeRestriction Base="Value" SizeInBit="8"><Enumeration Id="E0" Value="0" Text="aus"/><Enumeration Id="E1" Value="1" Text="ein"/></TypeRestriction></ParameterType>
      <ParameterType Id="NUM"><TypeNumber Type="unsignedInt" SizeInBit="8" minInclusive="0" maxInclusive="10"/></ParameterType>
    </ParameterTypes>
    <Parameters>
      <Parameter Id="BG" Name="Bg" ParameterType="NUM" Value="0"{patch}><Memory CodeSegment="S" Offset="0" BitOffset="0"/></Parameter>
      <Union SizeInBit="8"><Memory CodeSegment="S" Offset="1" BitOffset="0"/>
        <Parameter Id="UA" Name="Ua" ParameterType="BOOL" Value="0" Offset="0" BitOffset="0"/>
        <Parameter Id="UB" Name="Ub" ParameterType="NUM" Value="0" Offset="0" BitOffset="0"/>
      </Union>
    </Parameters>
    <ParameterRefs>
      <ParameterRef Id="R_BG" RefId="BG"/><ParameterRef Id="R_BG2" RefId="BG"/>
      <ParameterRef Id="R_UA" RefId="UA"/><ParameterRef Id="R_UB" RefId="UB"/>
    </ParameterRefs>
    {options}
  </Static>
  <Dynamic><ChannelIndependentBlock><ParameterBlock Id="PB" Name="pb">
    <ParameterRefRef RefId="R_BG"/><ParameterRefRef RefId="R_BG2"/><ParameterRefRef RefId="R_UA"/><ParameterRefRef RefId="R_UB"/>
  </ParameterBlock></ChannelIndependentBlock></Dynamic>
</ApplicationProgram>'''


def app(ets='4.0', options='', patch=''):
    text = PROGRAM.format(ets=ets, options=options, patch=patch, data=base64.b64encode(BACKGROUND).decode())
    return Application(E.fromstring(text))


def rows(**status):
    return [{'id': key, 'status': value, 'memory_backed': True, 'value': None} for key, value in status.items()]


def snapshot(raw: bytes):
    return {'segments': [{'id': 'S', 'address': 4096, 'data_hex': raw.hex()}]}


INVALID_BG = dict(R_BG='invalid', R_BG2='invalid', R_UA='decoded', R_UB='decoded')


def test_an_invalid_value_equal_to_the_background_proves_every_reference_inactive():
    assert inactive_behavior(app()) == 'Background'
    assert inactive_references(app(), rows(**INVALID_BG), snapshot(bytes([0xFF, 0x00]))) == {'R_BG', 'R_BG2'}


def test_default_value_or_an_unknown_ets5_option_proves_nothing():
    default = app('5.0', '<Options DownloadInvisibleParameters="DefaultValue"/>')
    assert inactive_references(default, rows(**INVALID_BG), snapshot(bytes([0xFF, 0x00]))) == frozenset()
    unknown = app('5.0', '<Options/>')
    assert inactive_behavior(unknown) is None
    assert inactive_references(unknown, rows(**INVALID_BG), snapshot(bytes([0xFF, 0x00]))) == frozenset()
    assert inactive_behavior(app('5.0')) == 'Background'  # no Options element at all


def test_an_unexplained_bit_proves_nothing():
    assert inactive_references(app(), rows(**INVALID_BG), snapshot(bytes([0xFE, 0x00]))) == frozenset()


def test_bits_a_validly_read_union_sibling_holds_are_explained_also_with_policy_none():
    state = dict(R_BG='decoded', R_BG2='decoded', R_UA='invalid', R_UB='decoded')
    assert inactive_references(app(), rows(**state), snapshot(bytes([0x05, 0x05]))) == {'R_UA'}
    none = app('5.0', '<Options DownloadInvisibleParameters="None"/>')
    assert inactive_references(none, rows(**state), snapshot(bytes([0x05, 0x05]))) == {'R_UA'}
    assert inactive_references(none, rows(**INVALID_BG), snapshot(bytes([0xFF, 0x00]))) == frozenset()


def test_valid_values_patch_always_and_partly_valid_references_prove_nothing():
    valid = dict(INVALID_BG, R_BG='decoded', R_BG2='decoded')
    assert inactive_references(app(), rows(**valid), snapshot(bytes([0x00, 0x00]))) == frozenset()
    patched = app(patch=' LegacyPatchAlways="true"')
    assert inactive_references(patched, rows(**INVALID_BG), snapshot(bytes([0xFF, 0x00]))) == frozenset()
    partly = dict(INVALID_BG, R_BG2='decoded')
    assert inactive_references(app(), rows(**partly), snapshot(bytes([0xFF, 0x00]))) == frozenset()


def _decoded(monkeypatch, application, snap, sha):
    """Rows as inactive_references sees them inside the reading: before any row is marked inactive."""
    from knxplain.configuration import decoding
    decoding._CACHE.clear()
    with monkeypatch.context() as patch:
        patch.setattr(decoding, '_mark_inactive', lambda *args: None)
        rows = decoding.decode_snapshot(application, snap, address=snap['address'], product_sha256=sha)['parameters']
    decoding._CACHE.clear()
    return rows


def test_the_time_switch_flag_of_1_1_22_proves_nothing(monkeypatch):
    from configuration.test_table_capture_and_selectors import clock
    application, snap = clock()
    found = inactive_references(application, _decoded(monkeypatch, application, snap, snap['source_sha256']), snap)
    assert not any(key.endswith(('P-2936_R-977', 'P-2936_R-978')) for key in found)


def test_the_busch_jaeger_reading_proves_only_invalid_rows_inactive(monkeypatch):
    from configuration.test_selector_evidence import _busch_jaeger_reading
    application, snap, sha = _busch_jaeger_reading()
    report_rows = _decoded(monkeypatch, application, snap, sha)
    found = inactive_references(application, report_rows, snap)
    status = {row['id']: row['status'] for row in report_rows}
    assert found and all(status[key] == 'invalid' for key in found)


# --- T3: the reading with inactive evidence ---------------------------------------------------------------------------

def test_a_proof_that_the_read_values_contradict_is_dropped_for_the_whole_parameter():
    from knxplain.configuration.inactive_evidence import confirmed_inactive
    kept, contradicted = confirmed_inactive(app(), rows(**INVALID_BG), snapshot(bytes([0xFF, 0x00])), {})
    assert kept == frozenset() and contradicted == {'R_BG', 'R_BG2'}  # placed without any choose


def test_a_selector_proven_only_by_an_inactive_parameter_names_that_evidence():
    from configuration.test_selector_evidence import PLACED
    from knxplain.configuration.selector_evidence import enter_evidence, selectors_from_objects
    placed = Application(E.fromstring(PLACED))
    assert selectors_from_objects(placed, {'tables': {}}, {}, inactive={'R_P'}) == {'R_S': ('1', 'inactive_parameters')}
    assert selectors_from_objects(placed, {'tables': {}}, {}) == {}
    table = [{'id': 'R_S', 'value': None, 'status': 'unknown', 'reason': None, 'memory_backed': False}]
    enter_evidence(table, lambda read: {'R_S': ('1', 'inactive_parameters')}, lambda: None, 3)
    assert (table[0]['value'], table[0]['derivation'], table[0]['evidence']) == ('1', 'activation', 'inactive_parameters')


def test_the_busch_jaeger_reading_marks_inactive_rows_and_narrows_further():
    from configuration.test_selector_evidence import _busch_jaeger_reading
    from knxplain.configuration.decoding import decode_snapshot, settled
    application, snap, sha = _busch_jaeger_reading()
    report = decode_snapshot(application, snap, address=snap['address'], product_sha256=sha)
    inactive = [row for row in report['parameters'] if row['status'] == 'inactive']
    assert inactive and all(row['value_source'] == 'inactive' and row['value'] is None for row in inactive)
    assert not settled(inactive[0]) and len(report['unverified_selectors']) <= 84


def test_the_time_switch_flag_stays_invalid_in_the_reading():
    from configuration.test_table_capture_and_selectors import clock
    application, snap = clock()
    from knxplain.configuration.decoding import decode_snapshot
    report = decode_snapshot(application, snap, address=snap['address'], product_sha256=snap['source_sha256'])
    row = next(r for r in report['parameters'] if r['id'].endswith('P-2936_R-977'))
    assert row['status'] == 'invalid'


# --- review findings of 26 November 2026 (approach C) ---------------------------------------------------------------

MODULES = '''<ApplicationProgram Id="M-0001_A-0003-10-CCCC" MaskVersion="MV-07B0" MinEtsVersion="4.0">
<Static><Code><AbsoluteSegment Id="S" Address="4096" Size="2"><Data>{data}</Data></AbsoluteSegment></Code>
<ParameterTypes/><Parameters/><ParameterRefs/></Static>
<ModuleDefs><ModuleDef Id="M-0001_A-0003-10-CCCC_MD-1" Name="C"><Arguments><Argument Id="M-0001_A-0003-10-CCCC_MD-1_A-1" Name="B"/></Arguments>
<Static><ParameterTypes><ParameterType Id="M-0001_A-0003-10-CCCC_MD-1_PT-N"><TypeNumber Type="unsignedInt" SizeInBit="8" minInclusive="0" maxInclusive="10"/></ParameterType></ParameterTypes>
<Parameters><Parameter Id="M-0001_A-0003-10-CCCC_MD-1_P-1" Name="p" ParameterType="M-0001_A-0003-10-CCCC_MD-1_PT-N" Value="0"><Memory CodeSegment="S" Offset="0" BitOffset="0" BaseOffset="M-0001_A-0003-10-CCCC_MD-1_A-1"/></Parameter></Parameters>
<ParameterRefs><ParameterRef Id="M-0001_A-0003-10-CCCC_MD-1_P-1_R-1" RefId="M-0001_A-0003-10-CCCC_MD-1_P-1"/></ParameterRefs></Static>
<Dynamic><ParameterRefRef RefId="M-0001_A-0003-10-CCCC_MD-1_P-1_R-1"/></Dynamic></ModuleDef></ModuleDefs>
<Dynamic><ChannelIndependentBlock>
<Module Id="M-0001_A-0003-10-CCCC_MD-1_M-1" RefId="M-0001_A-0003-10-CCCC_MD-1"><NumericArg RefId="M-0001_A-0003-10-CCCC_MD-1_A-1" Value="0"/></Module>
<Module Id="M-0001_A-0003-10-CCCC_MD-1_M-2" RefId="M-0001_A-0003-10-CCCC_MD-1"><NumericArg RefId="M-0001_A-0003-10-CCCC_MD-1_A-1" Value="1"/></Module>
</ChannelIndependentBlock></Dynamic></ApplicationProgram>'''


def test_module_instances_of_one_parameter_are_proven_separately():
    application = Application(E.fromstring(MODULES.format(data=base64.b64encode(bytes([0xFF, 0xFF])).decode())))
    from knxplain.configuration.object_activation import program_contexts
    first, second = [f['id'] for scope in program_contexts(application) for f in scope['fields']]
    invalid = [{'id': first, 'status': 'invalid'}, {'id': second, 'status': 'invalid'}]
    assert inactive_references(application, invalid, {'segments': [{'id': 'S', 'data_hex': 'ff81'}]}) == {first}
    mixed = [{'id': first, 'status': 'decoded', 'memory_backed': True}, {'id': second, 'status': 'invalid'}]
    assert inactive_references(application, mixed, {'segments': [{'id': 'S', 'data_hex': '05ff'}]}) == {second}


def test_a_wrong_inactive_proof_never_removes_object_evidence():
    from configuration.test_activation_resolution import _parameter, _object, _choose, build_app, key, A
    from knxplain.configuration.selector_evidence import selectors_from_objects
    body = f'<ComObjectRefRef RefId="{A}_O-1_R-1"/><ParameterRefRef RefId="{key('P')}"/>'
    placed = build_app([_parameter('S', 0, None), _parameter('P', 0, 0)], [_object(1, 1)], _choose('S', {'0': body, '1': []}), 'SP')
    snap = {'tables': {'links': [[1, 0]]}}
    assert selectors_from_objects(placed, snap, {}, inactive={key('P')}) == {key('S'): ('0', 'objects')}


def test_a_contradicted_proof_keeps_the_reason_why_the_value_is_invalid():
    from knxplain.configuration.decoding import _mark_inactive, active_anyway_reason
    table = rows(**INVALID_BG)
    for row in table:
        row['reason'] = 'Gelesener Wert ist für diesen Parametertyp nicht definiert.'
    _mark_inactive(app(), snapshot(bytes([0xFF, 0x00])), table, {row['id']: row for row in table})
    assert table[0]['reason'] == 'Gelesener Wert ist für diesen Parametertyp nicht definiert. ' + active_anyway_reason()
