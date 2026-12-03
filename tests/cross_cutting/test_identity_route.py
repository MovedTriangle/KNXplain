"""The identity route reads the serial number and stores it; nothing is ever written to a device."""
from contextlib import asynccontextmanager

import pytest
from fastapi.testclient import TestClient
from xknx.telegram import apci

from knxplain.projects.storage import ProjectStore
from knxplain.web import app as app_module
from cross_cutting.test_configuration import project_raw
from cross_cutting.test_controls import FakeBus
from projects.test_device_identity import IdentityConnection, Manager
from cross_cutting.test_parameter_memory import fixture

DEVICE = '2917dbd20f7b5633ba519ca8077600e1'
URL = f'/api/devices/{DEVICE}/identity/read'
READ_ONLY = {apci.DeviceDescriptorRead, apci.PropertyValueRead, apci.PropertyDescriptionRead}


class DeviceManager(Manager):
    @asynccontextmanager
    async def connection(self, address):
        assert str(address) == '1.1.1'
        yield self.conn


def start(tmp_path, monkeypatch, addresses=('1.1.1',), version=16):
    fixture(tmp_path)
    manager = DeviceManager(list(addresses))
    manager.conn.version = version
    bus = FakeBus()
    bus.management = manager
    monkeypatch.setattr(app_module, 'BusMonitor', lambda *a, **kw: bus)
    store = ProjectStore.create(tmp_path / 'project.json', project_raw(), 'Test')
    client = TestClient(app_module.create_app(store=store, products=[tmp_path / 'product-data'], gateway_ip='test'))
    return client, store, manager


def body(client):
    return {'fingerprint': client.get(f'/api/devices/{DEVICE}/configuration').json()['fingerprint']}


def test_serial_is_read_and_stored_in_the_project_without_a_device_write(tmp_path, monkeypatch):
    client, store, manager = start(tmp_path, monkeypatch)
    with client:
        response = client.post(URL, json=body(client))
        assert response.status_code == 200, response.text
        result = response.json()
    assert result['serial_number'] == '008312345678' and result['address_status'] == 'confirmed_at_expected_address'
    assert result['written'] is False
    device = store.data['devices'][DEVICE]
    assert device['knx_serial_number'] == '008312345678'
    assert device['knx_identity']['read_only'] is True and device['knx_identity']['written'] is False
    assert manager.conn.sent and all(type(p) in READ_ONLY for p in manager.conn.sent)
    assert all(type(p) is apci.IndividualAddressSerialRead for p in manager.requests)


def test_repeating_the_read_with_the_same_serial_is_accepted(tmp_path, monkeypatch):
    client, store, _ = start(tmp_path, monkeypatch)
    with client:
        assert client.post(URL, json=body(client)).status_code == 200
        assert client.post(URL, json=body(client)).status_code == 200
    assert store.data['devices'][DEVICE]['knx_serial_number'] == '008312345678'


def test_foreign_origin_and_missing_bus_are_refused_before_any_read(tmp_path, monkeypatch):
    client, store, manager = start(tmp_path, monkeypatch)
    before = store.path.read_bytes()
    with client:
        wanted = body(client)
        assert client.post(URL, json=wanted, headers={'Origin': 'https://foreign.example'}).status_code == 403
    assert manager.conn.sent == [] and store.path.read_bytes() == before
    fixture(tmp_path)
    offline = ProjectStore.create(tmp_path / 'offline.json', project_raw(), 'Offline')
    with TestClient(app_module.create_app(store=offline, products=[tmp_path / 'product-data'])) as plain:
        assert plain.post(URL, json=body(plain)).status_code == 409


def test_failed_read_leaves_the_project_unchanged(tmp_path, monkeypatch):
    client, store, _ = start(tmp_path, monkeypatch, version=17)
    before = store.path.read_bytes()
    with client:
        response = client.post(URL, json=body(client))
    assert response.status_code == 422 and 'Projekt bleibt unverändert' in response.json()['detail']
    assert store.path.read_bytes() == before


def test_conflicting_broadcast_answers_are_not_stored(tmp_path, monkeypatch):
    client, store, _ = start(tmp_path, monkeypatch, addresses=('1.1.1', '1.1.2'))
    before = store.path.read_bytes()
    with client:
        response = client.post(URL, json=body(client))
    assert response.status_code == 409 and 'nicht übernommen' in response.json()['detail']
    assert store.path.read_bytes() == before


def test_a_different_serial_cannot_replace_the_stored_identity(tmp_path, monkeypatch):
    client, store, manager = start(tmp_path, monkeypatch)
    with client:
        assert client.post(URL, json=body(client)).status_code == 200
        stored = store.path.read_bytes()
        monkeypatch.setattr(IdentityConnection, 'serial', bytes.fromhex('008300000001'))
        response = client.post(URL, json=body(client))
    assert response.status_code == 409 and 'andere gespeicherte' in response.json()['detail']
    assert store.path.read_bytes() == stored


def test_wrong_fingerprint_is_refused_without_a_bus_read(tmp_path, monkeypatch):
    client, store, manager = start(tmp_path, monkeypatch)
    with client:
        response = client.post(URL, json={'fingerprint': 'stale'})
    assert response.status_code == 422 and manager.conn.sent == []


READ_URL = f'/api/devices/{DEVICE}/configuration/read'


def read_configuration(client, monkeypatch):
    from knxplain.configuration import reader
    from configuration.test_configuration_reader import tables
    monkeypatch.setattr(reader, 'read_raw_tables', tables)
    response = client.post(READ_URL, json=body(client))
    assert response.status_code == 200, response.text
    return response.json()


def test_configuration_reading_stores_a_missing_serial(tmp_path, monkeypatch):
    client, store, manager = start(tmp_path, monkeypatch)
    with client:
        result = read_configuration(client, monkeypatch)
    assert result['saved'] and not result['written']
    assert any('Seriennummer 008312345678' in note for note in result['object_changes'])
    assert result['configuration']['device_profile']['serial_number'] == '008312345678'
    assert store.data['devices'][DEVICE]['knx_serial_number'] == '008312345678'
    assert all(type(p) in READ_ONLY | {apci.MemoryRead, apci.AuthorizeRequest} for p in manager.conn.sent)


def test_configuration_reading_does_not_read_a_stored_serial_again(tmp_path, monkeypatch):
    client, store, manager = start(tmp_path, monkeypatch)
    with client:
        assert client.post(URL, json=body(client)).status_code == 200
        manager.conn.sent.clear()
        read_configuration(client, monkeypatch)
    assert not any(isinstance(p, apci.PropertyDescriptionRead) for p in manager.conn.sent)


def test_failed_serial_read_keeps_the_configuration_reading(tmp_path, monkeypatch):
    client, store, _ = start(tmp_path, monkeypatch, addresses=('1.1.1', '1.1.2'))
    with client:
        result = read_configuration(client, monkeypatch)
    assert result['saved'] and result['configuration']['reading']['available']
    assert any('nicht übernommen' in note for note in result['object_changes'])
    assert 'knx_serial_number' not in store.data['devices'][DEVICE]
