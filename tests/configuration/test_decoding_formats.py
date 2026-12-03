"""Cross-device layouts: module bases, scalar encodings and layout contradictions."""
from fixture_data import fixture_path
import asyncio
import copy
import hashlib
import json
from pathlib import Path
import struct
from xml.etree import ElementTree as E

import pytest
from cross_cutting.test_parameter_memory import fixture, decode, ENABLE
from configuration.test_configuration_reader import Connection, Management

from knxplain.products.application import Application
from knxplain.configuration.reader import compile_read_plan, read_configuration, ConfigurationReadError
from knxplain.configuration import reader as reader
from knxplain.devices.table_data import RawTables
from knxplain.configuration.decoding import decode_snapshot, SnapshotError
from knxplain.products.parameters import describe_parameters, validate_parameters


def replace_type(app, tag, **attributes):
    node = app.program.find('.//ParameterType[@Id="BOOL"]')
    node.clear()
    node.set('Id', 'BOOL')
    return E.SubElement(node, tag, **attributes)


def replace_data(snapshot, raw):
    assert len(raw) == 5
    snapshot['segments'][0].update(data_hex=raw.hex(), sha256=hashlib.sha256(raw).hexdigest())


@pytest.mark.parametrize('encoding,data,expected', [
    ('DPT 9', bytes.fromhex('07d0'), '20.0'),
    ('DPT 9', bytes.fromhex('87ff'), '-0.01'),
    ('IEEE-754 Single', struct.pack('>f', -12.5), '-12.5'),
])
def test_float_encodings_use_product_bounds_and_validate_edits(tmp_path, encoding, data, expected):
    _, app, snapshot = fixture(tmp_path)
    replace_type(app, 'TypeFloat', Encoding=encoding, minInclusive='-100', maxInclusive='100')
    replace_data(snapshot, data + b'\x00' * (5-len(data)))
    report = decode(app, snapshot)
    assert report['values'][ENABLE] == expected
    row = next(r for r in describe_parameters(app, baseline=report['values']) if r['id'] == ENABLE)
    assert row['kind'] == 'float' and row['device_value'] == expected and row['editable']
    validate_parameters(app, {ENABLE: '10'})
    for invalid in ('NaN','Infinity','101'):
        with pytest.raises(ValueError): validate_parameters(app, {ENABLE: invalid})


@pytest.mark.parametrize('encoding,data', [
    ('DPT 9', bytes.fromhex('7fff')),  # KNX invalid-value marker
    ('IEEE-754 Single', struct.pack('>f', float('nan'))),
    ('IEEE-754 Single', struct.pack('>f', float('inf'))),
    ('IEEE-754 Single', struct.pack('>f', 101)),
])
def test_invalid_nonfinite_and_out_of_range_float_is_never_a_default(tmp_path, encoding, data):
    _, app, snapshot = fixture(tmp_path)
    replace_type(app, 'TypeFloat', Encoding=encoding, minInclusive='-100', maxInclusive='100')
    replace_data(snapshot, data + b'\x00' * (5-len(data)))
    assert ENABLE not in decode(app, snapshot)['values']


def test_seconds_are_decoded_with_unit_and_unsupported_time_encoding_is_unknown(tmp_path):
    _, app, snapshot = fixture(tmp_path)
    typ = replace_type(app, 'TypeTime', SizeInBit='16', Unit='Seconds', minInclusive='10', maxInclusive='300')
    replace_data(snapshot, bytes.fromhex('00 3c 00 00 00'))
    row = next(r for r in decode(app, snapshot)['parameters'] if r['id'] == ENABLE)
    assert row['value'] == '60' and row['display'] == '60 s'
    assert next(r for r in describe_parameters(app) if r['id'] == ENABLE)['editable']
    validate_parameters(app, {ENABLE:'120'})
    typ.set('Unit', 'PackedSecondsAndMilliseconds')
    assert ENABLE not in decode(app, snapshot)['values']


def module_fixture(tmp_path):
    _, app, snapshot = fixture(tmp_path)
    definition = E.SubElement(E.SubElement(app.program, 'ModuleDefs'), 'ModuleDef', Id='D', Name='Channel')
    args = E.SubElement(definition, 'Arguments')
    E.SubElement(args, 'Argument', Id='BASE', Name='ParameterBase')
    static = E.SubElement(definition, 'Static')
    types = E.SubElement(static, 'ParameterTypes')
    E.SubElement(E.SubElement(types, 'ParameterType', Id='BYTE'), 'TypeNumber', Type='unsignedInt', SizeInBit='8')
    params = E.SubElement(static, 'Parameters')
    p = E.SubElement(params, 'Parameter', Id='D_P-1', Name='Per channel', ParameterType='BYTE', Value='42')
    E.SubElement(p, 'Memory', CodeSegment=snapshot['segments'][0]['id'], Offset='0', BitOffset='0', BaseOffset='BASE')
    E.SubElement(E.SubElement(static, 'ParameterRefs'), 'ParameterRef', Id='D_P-1_R-1', RefId='D_P-1')
    E.SubElement(E.SubElement(definition, 'Dynamic'), 'ParameterRefRef', RefId='D_P-1_R-1')
    for i, base in [(1, 3), (2, 4)]:
        mod = E.SubElement(app.program.find('Dynamic'), 'Module', Id=f'M-{i}', RefId='D')
        E.SubElement(mod, 'NumericArg', RefId='BASE', Value=str(base))
    return Application(app.program), snapshot


def test_module_instances_use_explicit_bases_and_never_share_another_channels_value(tmp_path):
    app, snapshot = module_fixture(tmp_path)
    report = decode(app, snapshot)
    assert report['values']['M-1_MI-1_P-1_R-1'] == '0'
    assert report['values']['M-2_MI-1_P-1_R-1'] == '170'
    row = next(r for r in report['parameters'] if r['id'] == 'M-2_MI-1_P-1_R-1')
    assert row['address'] == 4100 and row['visible']
    assert report['visibility_reliable']


@pytest.mark.parametrize('base', [None, '-1', '5', 'allocator-expression'])
def test_unresolved_or_outside_module_base_does_not_fall_back_to_first_channel(tmp_path, base):
    app, snapshot = module_fixture(tmp_path)
    arg = app.program.find('.//Module[@Id="M-2"]/NumericArg')
    if base is None: app.program.find('.//Module[@Id="M-2"]').remove(arg)
    else: arg.set('Value', base)
    report = decode(app, snapshot)
    assert report['values']['M-1_MI-1_P-1_R-1'] == '0'
    assert 'M-2_MI-1_P-1_R-1' not in report['values']
    assert not report['visible_parameters_complete']


def test_table_capacity_is_not_read_as_a_parameter_segment(tmp_path):
    _, app, _ = fixture(tmp_path)
    static = app.program.find('Static')
    E.SubElement(static.find('Code'), 'AbsoluteSegment', Id='TABLE', Address='8192', Size='511')
    E.SubElement(static, 'AddressTable', CodeSegment='TABLE', Offset='0')
    assert [s['id'] for s in compile_read_plan(app)['segments']] == [app.id+'_AS-1']


def test_changed_table_layout_is_rejected_before_parameter_reads_and_offline(tmp_path, monkeypatch):
    _, app, snapshot = fixture(tmp_path)
    E.SubElement(app.program.find('Static'), 'AssociationTable', CodeSegment=app.id+'_AS-1', Offset='0')
    async def moved_tables(*args): return RawTables('property', b'', b'', None, 8192)
    monkeypatch.setattr(reader, 'read_raw_tables', moved_tables)
    connection = Connection()
    with pytest.raises(ConfigurationReadError, match='Speicheraufteilung'):
        asyncio.run(read_configuration(Management(connection), '1.1.1', app, snapshot['source_sha256']))
    assert not any(type(p).__name__.startswith('Memory') for p in connection.sent)
    snapshot['tables'] = {'association_location': 8192}
    with pytest.raises(SnapshotError, match='Speicheraufteilung'): decode(app, snapshot)


@pytest.mark.parametrize('address,minimum,total', [('1.1.1', 1407, 1818), ('1.1.11', 366, 1011), ('1.1.19', 1610, 2236)])
def test_cross_vendor_live_captures_remain_partial_and_have_read_only_evidence(address, minimum, total):
    reading = fixture_path('projects/haus/device-readings')/(address+'.json')
    response = fixture_path('archives/decoding-survey')/(address+'-response.json')
    snapshot = json.loads(reading.read_text())['snapshot']
    description = json.loads(response.read_text())['configuration']
    product = fixture_path('projects/haus/products')/description['file']
    app = Application.load(product, snapshot['application'])
    report = decode_snapshot(app, snapshot, address=address, product_sha256=hashlib.sha256(product.read_bytes()).hexdigest())
    assert report['decoded_count'] >= minimum and report['reference_count'] == total
    assert not report['visible_parameters_complete'] and not report['written']
