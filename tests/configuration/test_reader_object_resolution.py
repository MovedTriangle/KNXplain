"""The configuration reader reads every property at the runtime index that the mask family's procedure resolves."""
from fixture_data import current_archive
import asyncio
import io
import json
import zipfile
from xml.etree import ElementTree as E

import pytest

from family_products import SYSTEM_B_IO_LIST, product, system_b
from mask_peers import Management, WirePeer
from knxplain.configuration.errors import ConfigurationReadError
from knxplain.configuration.reader import compile_read_plan, read_configuration
from knxplain.downloads.evidence import write_read_targets
from knxplain.products.application import Application
from knxplain.simulation.system_b import SystemBDevice, SystemBExecution
from knxplain.simulation.system_b_reading import SystemBReading

GROUPS = ('properties', 'load_properties', 'resource_properties', 'reference_properties', 'write_properties')
# Objects 1 and 2 of the System B profile swap places: reference 2 (type 2) lives at runtime index 1
SWAPPED_IO_LIST = (2, bytes.fromhex('000000020001000900030004'))


def read(app, peer):
    return asyncio.run(read_configuration(Management(WirePeer(app.mask_version, peer)), '1.1.1', app, 'a' * 64))


def records(snapshot):
    for group in GROUPS:
        for row in snapshot.get(group, []):
            yield from ([row['before'], row['after']] if 'before' in row else [row])


def test_every_property_record_carries_reference_and_runtime_index():
    raw = current_archive('1.1.7')
    with zipfile.ZipFile(io.BytesIO(raw)) as outer:
        image = json.loads(outer.read('offline-image.json'))
        with zipfile.ZipFile(io.BytesIO(outer.read('product.knxprod'))) as product_file:
            app = Application.from_archive(product_file, image['application'])
    connection = SystemBReading(SystemBDevice(SystemBExecution(raw)), app, image)
    snapshot = asyncio.run(read_configuration(connection, image['address'], app, image['product_sha256']))
    rows = list(records(snapshot))
    assert rows and all(type(r['object_reference']) is int and type(r['object_index']) is int for r in rows)
    assert snapshot['io_list'] == [0, 1, 2, 9, 3, 4]


def swapped_write_target(monkeypatch, reference=2):
    app, peer = system_b()
    peer.props[0, 71] = SWAPPED_IO_LIST
    peer.props[1, 52], peer.descriptions[1, 52] = (1, b'\x33'), 0x11
    monkeypatch.setattr('knxplain.downloads.evidence.write_read_targets', lambda _app: [(reference, 52)])
    return app, peer


def test_a_moved_object_is_read_at_its_runtime_index(monkeypatch):
    app, peer = swapped_write_target(monkeypatch)
    snapshot = read(app, peer)
    before = snapshot['write_properties'][0]['before']
    assert (before['object_reference'], before['object_index'], before['data_hex']) == (2, 1, '33')
    assert snapshot['io_list'] == [0, 2, 1, 9, 3, 4]
    assert any(r['type'] == 'PropertyValueRead' and (r['object_index'], r['property_id']) == (1, 52)
               for r in snapshot['audit'])
    assert not any(r.get('object_index') == 2 and r.get('property_id') == 52 for r in snapshot['audit'])


class WithoutIoList(SystemBReading):
    """A5 Step 3, Busch-Jaeger 1.1.11: PID_IO_LIST is absent, PID 1 answers per object, beyond the last refuses."""

    def __init__(self, device, app, image):
        super().__init__(device, app, image)
        self.original = image

    async def request(self, payload, **kwargs):
        from xknx.exceptions import ManagementConnectionError
        from xknx.telegram import apci
        if isinstance(payload, apci.PropertyValueRead) and (payload.object_index, payload.property_id) == (0, 71):
            raise ManagementConnectionError('Property read failed: object 0 PID 71 index 0 returned nr_of_elem=0')
        if isinstance(payload, apci.PropertyValueRead) and payload.property_id == 1:
            from types import SimpleNamespace
            types = self.original['source_snapshot']['io_list']
            if payload.object_index >= len(types):
                raise ManagementConnectionError(
                    f'Property read failed: object {payload.object_index} PID 1 index 1 returned nr_of_elem=0')
            return SimpleNamespace(payload=SimpleNamespace(
                data=types[payload.object_index].to_bytes(2, 'big'), count=1, object_index=payload.object_index,
                property_id=1, start_index=1))
        return await super().request(payload, **kwargs)


def busch_jaeger():
    raw = current_archive('1.1.11')  # Busch-Jaeger, mask 07B0
    with zipfile.ZipFile(io.BytesIO(raw)) as outer:
        image = json.loads(outer.read('offline-image.json'))
        with zipfile.ZipFile(io.BytesIO(outer.read('product.knxprod'))) as product_file:
            app = Application.from_archive(product_file, image['application'])
    return raw, image, app


def test_a_device_without_io_list_is_read_through_the_object_type_scan():
    raw, image, app = busch_jaeger()
    connection = WithoutIoList(SystemBDevice(SystemBExecution(raw)), app, image)
    snapshot = asyncio.run(read_configuration(connection, image['address'], app, image['product_sha256']))
    assert snapshot['complete'] and snapshot['object_resolution'] == 'io_list'
    assert snapshot['io_list_source'] == 'object_type_scan' and snapshot['io_list'][:6] == [0, 1, 2, 9, 3, 4]


class RefusesCountQuery(WithoutIoList):
    """A5 Step 3, 1.1.11: PID 7 answers element 1 but refuses the element count (index 0), authorized or not."""

    async def request(self, payload, **kwargs):
        from xknx.exceptions import ManagementConnectionError
        from xknx.telegram import apci
        if (isinstance(payload, apci.PropertyValueRead) and payload.property_id == 7 and payload.start_index == 0):
            raise ManagementConnectionError(
                f'Property read failed: object {payload.object_index} PID 7 index 0 returned nr_of_elem=0')
        return await super().request(payload, **kwargs)


def test_a_table_reference_whose_count_is_refused_is_read_from_element_one():
    raw, image, app = busch_jaeger()
    connection = RefusesCountQuery(SystemBDevice(SystemBExecution(raw)), app, image)
    snapshot = asyncio.run(read_configuration(connection, image['address'], app, image['product_sha256']))
    assert snapshot['reference_read_errors'] == []
    references = [r['before'] for r in snapshot['reference_properties']]
    assert references and all(r['count_source'] == 'element_1' and r['property_id'] == 7 for r in references)


def test_a_device_with_io_list_names_no_scan_source():
    raw, image, app = busch_jaeger()
    connection = SystemBReading(SystemBDevice(SystemBExecution(raw)), app, image)
    snapshot = asyncio.run(read_configuration(connection, image['address'], app, image['product_sha256']))
    assert 'io_list_source' not in snapshot


def test_an_unresolvable_write_target_becomes_a_read_error(monkeypatch):
    app, peer = swapped_write_target(monkeypatch, reference=7)
    snapshot = read(app, peer)
    assert snapshot['complete'] and snapshot['write_properties'] == []
    error, = snapshot['write_read_errors']
    assert (error['object_reference'], error['property_id'], error['reason']) == (7, 52, 'read_refused')
    assert 'Profil' in error['error']


def test_an_unresolvable_parameter_target_aborts_the_reading():
    _, peer = system_b()
    app = product('MV-17B0', {}, tables=False, property_parameter=True, property_object=7)
    with pytest.raises(ConfigurationReadError, match='Objektreferenz 7'):
        read(app, peer)


def test_an_io_list_that_changes_during_the_reading_rejects_it(monkeypatch):
    app, peer = swapped_write_target(monkeypatch)
    original = peer.property

    async def property(index, pid, count=1, start=1, max_apdu=15):
        if pid == 23:
            peer.props[0, 71] = SYSTEM_B_IO_LIST  # while the tables are read the device reorders its objects
        return await original(index, pid, count, start, max_apdu)
    peer.property = property
    with pytest.raises(ConfigurationReadError, match='Objektliste des Geräts hat sich während des Lesens geändert'):
        read(app, peer)


def test_a_load_plan_write_by_object_type_is_read_at_its_profile_reference():
    app, _ = system_b()
    procedure = E.fromstring('<LoadProcedures><LoadProcedure><LdCtrlWriteProp ObjType="4" Occurrence="0" PropId="13" '
                             'StartElement="1" Count="1"/></LoadProcedure></LoadProcedures>')
    next(e for e in app.program.iter() if e.tag.rsplit('}', 1)[-1] == 'Static').append(procedure)
    # 17B0 declares object type 4 as profile reference 5
    assert (5, 13) in write_read_targets(app)
    assert compile_read_plan(app)['resource_properties'] == [(4, 13), (5, 13)]
