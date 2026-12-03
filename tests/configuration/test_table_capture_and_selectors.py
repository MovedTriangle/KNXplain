from fixture_data import fixture_path
import asyncio
import copy
from types import SimpleNamespace
from xml.etree import ElementTree as E

import pytest
from xknx.telegram import apci

from knxplain.configuration import reader as reader
from knxplain.configuration.image import inventory
from knxplain.devices.table_data import RawTables
from knxplain.devices.masks.system7.table_capture import product_table_extents
from configuration.test_configuration_reader import Connection, Management
from cross_cutting.test_parameter_memory import fixture
from configuration.test_download_plan import application, codes
from knxplain.downloads.plan import compile_load_plan

pytestmark = pytest.mark.e2e

def table_fixture(tmp_path):
    _, app, snapshot = fixture(tmp_path)
    static = app.program.find('Static')
    code = static.find('Code')
    procedure = E.SubElement(E.SubElement(static, 'LoadProcedures'), 'LoadProcedure')
    for index, name, address, size in [(1, 'AddressTable', 100, 9), (2, 'AssociationTable', 200, 7)]:
        key = app.id + '_TABLE' + str(index)
        E.SubElement(code, 'AbsoluteSegment', Id=key, Address=str(address), Size=str(size))
        E.SubElement(static, name, CodeSegment=key, Offset='0', MaxEntries='3')
        E.SubElement(procedure, 'LdCtrlAbsSegment', LsmIdx=str(index), Address=str(address), Size=str(size), MemType='3')
    return app, snapshot


def test_product_extents_need_live_matching_bases_and_nonoverlapping_eeprom(tmp_path):
    app, _ = table_fixture(tmp_path)
    tables = {'layout': 'memory', 'address_location': 100, 'association_location': 200}
    assert [e['size'] for e in product_table_extents(app, tables, [])] == [9, 7]
    assert product_table_extents(app, {**tables, 'address_location': 101}, []) == []
    assert product_table_extents(app, tables, [{'id': 'other', 'address': 108, 'size': 5}]) == []
    app.program.find('.//LdCtrlAbsSegment').set('MemType', '2')
    assert product_table_extents(app, tables, []) == []


ADDRESS, ASSOCIATION = bytes.fromhex('011101'), b'\0'
RANGES = {100: ADDRESS + b'\xaa' * 6, 200: ASSOCIATION + b'\xbb' * 6}


class TableConnection(Connection):
    """Serves the two table ranges; `change` drifts the reference of the second table or the prefix of the first."""

    def __init__(self, change=None):
        super().__init__()
        self.change = change
        self.references = 0

    async def request(self, payload, **kwargs):
        if isinstance(payload, apci.PropertyValueRead) and payload.property_id == 7:
            self.sent.append(payload)
            self.references += 1
            start = 100 if payload.object_index == 1 else 200
            if self.change == 'reference' and self.references == 2:
                start += 1
            return SimpleNamespace(payload=SimpleNamespace(data=start.to_bytes(2, 'big'), count=1))
        if isinstance(payload, apci.MemoryRead):
            for start, data in RANGES.items():
                if start <= payload.address < start + len(data):
                    self.sent.append(payload)
                    part = data[payload.address-start:payload.address-start+payload.count]
                    if self.change == 'prefix' and payload.address == 100 and payload.count == 3:
                        part = b'\0' * 3
                    return SimpleNamespace(payload=SimpleNamespace(address=payload.address, data=part))
        return await super().request(payload, **kwargs)


def read_tables(tmp_path, monkeypatch, change=None):
    app, source = table_fixture(tmp_path)

    async def logical(*args):
        return RawTables('memory', ADDRESS, ASSOCIATION, 100, 200)

    monkeypatch.setattr(reader, 'read_raw_tables', logical)
    snapshot = asyncio.run(reader.read_configuration(Management(TableConnection(change)), '1.1.1', app, source['source_sha256']))
    return app, source, snapshot


def test_read_and_independent_inventory_preserve_the_tail_of_the_tables(tmp_path, monkeypatch):
    app, source, snapshot = read_tables(tmp_path, monkeypatch)
    assert [bytes.fromhex(s['data_hex']) for s in snapshot['table_segments']] == list(RANGES.values())
    result = inventory(app, snapshot, address='1.1.1', product_sha256=source['source_sha256'])
    assert not result['restore_ready']


@pytest.mark.parametrize('change', ['reference', 'prefix'])
def test_the_read_rejects_a_table_that_drifts_while_it_is_read(tmp_path, monkeypatch, change):
    with pytest.raises(reader.ConfigurationReadError, match='Tabelle hat sich während der Bereichsaufnahme geändert'):
        read_tables(tmp_path, monkeypatch, change)


@pytest.mark.parametrize('field,value,message', [
    ('size', 8, 'Produktbereich des Tabellenblocks ist nicht eindeutig belegt'),
    ('reference_after_hex', '0065', 'wiederholte Referenz ist nicht durch Lesedaten belegt'),
    ('active_after_hex', '00', 'wiederholte Referenz ist nicht durch Lesedaten belegt'),
])
def test_the_independent_inventory_rejects_a_changed_table_record(tmp_path, monkeypatch, field, value, message):
    app, source, snapshot = read_tables(tmp_path, monkeypatch)
    snapshot['table_segments'][0][field] = value
    with pytest.raises(ValueError, match=message):
        inventory(app, snapshot, address='1.1.1', product_sha256=source['source_sha256'])


def clock():
    import json
    from pathlib import Path
    from knxplain.products.application import Application
    snapshot = json.loads(fixture_path('projects/haus/device-readings/1.1.22.json').read_text())['snapshot']
    product = fixture_path('projects/haus/products/MDT_KP_SCN_02_Time_Switch_V21.knxprod')
    return Application.load(product, snapshot['application']), snapshot


def test_explicit_preserve_schedule_policy_does_not_invent_device_values_or_change_capture():
    from knxplain.configuration.image import build_image, verify_image
    app, snapshot = clock()
    before = copy.deepcopy(snapshot)
    key = app.id + '_P-203_R-976'
    image = build_image(app, snapshot, {}, address='1.1.22', product_sha256=snapshot['source_sha256'],
                        load_context={'load_selector_values': {key: '1'}})
    verify_image(app, image, address='1.1.22', product_sha256=snapshot['source_sha256'])
    assert snapshot == before == image['source_snapshot']
    plan = image['bound_load_plan']
    assert not {'unknown_load_selector', 'load_selector_without_matching_branch'} & codes(plan)
    assert plan['load_selector_policy'] == [{'id': key, 'value': '1',
        'source': 'explicit_download_policy', 'device_value_reconstructed': False}]
    allocations = [op['attributes'] for op in plan['operations'] if op['operation'] == 'LdCtrlAbsSegment']
    assert any(a['Address'] == '18288' and a['Size'] == '2941' for a in allocations)
    assert not any(a['Address'] == '18288' and a['Size'] == '3112' for a in allocations)
    plain = build_image(app, snapshot, {}, address='1.1.22', product_sha256=snapshot['source_sha256'])
    assert image['segments'] == plain['segments']
    assert 'unknown_load_selector' in codes(plain['bound_load_plan'])


@pytest.mark.parametrize('suffix,value', [('P-203_R-976', '2'), ('P-2936_R-977', '1'), ('unknown', '1')])
def test_explicit_policy_cannot_override_memory_or_undeclared_or_invalid_values(suffix, value):
    from knxplain.configuration.image import build_image
    app, snapshot = clock()
    with pytest.raises(ValueError):
        build_image(app, snapshot, {}, address='1.1.22', product_sha256=snapshot['source_sha256'],
                    load_context={'load_selector_values': {app.id + '_' + suffix: value}})


def test_download_policy_and_combined_edits_share_activation_and_roundtrip():
    from knxplain.configuration.image import build_image, verify_image
    app, snapshot = clock()
    policy = {'load_selector_values': {app.id + '_P-203_R-976': '1'}}
    image = build_image(app, snapshot, {app.id + '_P-9_R-4': '1'}, address='1.1.22',
                        product_sha256=snapshot['source_sha256'], load_context=policy)
    verify_image(app, image, address='1.1.22', product_sha256=snapshot['source_sha256'])
    assert image['source_snapshot'] == snapshot
    assert image['load_plan']['load_selector_policy'][0]['value'] == '1'
    with pytest.raises(ValueError):
        build_image(app, snapshot, {app.id + '_P-2936_R-977': '1'}, address='1.1.22',
                    product_sha256=snapshot['source_sha256'], load_context=policy)


def test_local_system7_property_readback_uses_only_captured_typed_extents():
    from knxplain.devices.masks.inventory import DEFINITIONS
    from knxplain.simulation.system7 import System7Device
    original = {'source_snapshot': {'mask': '0x0705', 'program': {'manufacturer': 1, 'number': 2, 'version': 3},
        'segments': [], 'properties': [
        {'object_index': 6, 'property_id': 31, 'data_type': 18, 'count': 2, 'data_hex': 'aabbccdd'}]}}
    app = SimpleNamespace(mask_definition=E.fromstring(DEFINITIONS['MV-0705'].DEFINITION_XML))
    context = SimpleNamespace(archive=b'local fixture', source=lambda: (app, original),
        candidate=lambda: {'bound_load_plan': {'operations': []}})
    device = System7Device(context)
    device.execute({'service': 'Connect'})
    request = {'service': 'ReadProperty', 'object_index': 6, 'property_id': 31, 'start_index': 0, 'count': 1}
    assert device.execute(request) == b'\0\2'
    assert device.execute({**request, 'start_index': 1, 'count': 2}) == bytes.fromhex('aabbccdd')
    with pytest.raises(ValueError):
        device.execute({**request, 'start_index': 2, 'count': 2})
    with pytest.raises(ValueError):
        device.execute({**request, 'property_id': 32})
