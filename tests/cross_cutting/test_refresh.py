"""Reading all devices into their profiles with one request. Only reads from the devices."""
import json
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from cross_cutting.test_configuration import project_raw
from configuration.test_configuration_reader import Connection, Management, tables
from cross_cutting.test_controls import FakeBus
from cross_cutting.test_parameter_memory import fixture

from knxplain.configuration import reader
from knxplain.projects.storage import ProjectStore
from knxplain.web import app as app_module

DEVICE = '2917dbd20f7b5633ba519ca8077600e1'
ORIGIN = {'Origin': 'http://testserver'}


def links_of_file(path):
    document = json.loads(path.read_text())
    return {key: device['links'] for key, device in document['devices'].items()}, document['group_addresses']


def finished(client):
    for _ in range(200):
        state = client.get('/api/refresh').json()
        if state['state'] == 'finished':
            return state
        time.sleep(0.05)
    raise AssertionError('The refresh did not finish.')


def setup(tmp_path, monkeypatch, connected=True):
    fixture(tmp_path)
    monkeypatch.setattr(reader, 'read_raw_tables', tables)
    bus = FakeBus()
    bus.management = Management(Connection())
    monkeypatch.setattr(app_module, 'BusMonitor', lambda *a, **kw: bus)
    store = ProjectStore.create(tmp_path / 'project.json', project_raw(), 'Test')
    return store, bus, app_module.create_app(store=store, products=[tmp_path / 'product-data'], gateway_ip='test' if connected else None)


def test_a_refresh_is_idle_until_it_is_started(tmp_path, monkeypatch):
    _, _, app = setup(tmp_path, monkeypatch)
    with TestClient(app) as client:
        assert client.get('/api/refresh').json()['state'] == 'idle'


def test_a_refresh_from_a_foreign_origin_is_refused(tmp_path, monkeypatch):
    _, _, app = setup(tmp_path, monkeypatch)
    with TestClient(app) as client:
        assert client.post('/api/refresh', json={}, headers={'Origin': 'https://foreign.example'}).status_code == 403


@pytest.fixture
def refreshed(tmp_path, monkeypatch):
    """A refresh of all devices that has finished; the app is still running."""
    store, bus, app = setup(tmp_path, monkeypatch)
    before = links_of_file(store.path)
    with TestClient(app) as client:
        started = client.post('/api/refresh', json={}, headers=ORIGIN)
        yield SimpleNamespace(client=client, store=store, bus=bus, before=before, started=started, state=finished(client), tmp_path=tmp_path)


def test_a_refresh_of_all_devices_starts_with_the_total_of_devices(refreshed):
    assert refreshed.started.status_code == 202 and refreshed.started.json()['total'] == 2


def test_each_device_of_a_refresh_is_reported_with_a_status_and_a_detail(refreshed):
    rows = {row['device_id']: row for row in refreshed.state['results']}
    assert refreshed.state['done'] == 2 and rows[DEVICE]['status'] == 'read', rows
    assert all(row['status'] in {'read', 'skipped', 'failed'} and row['detail'] for row in rows.values())


def test_a_refresh_makes_the_configuration_reading_available(refreshed):
    assert refreshed.client.get(f'/api/devices/{DEVICE}/configuration').json()['reading']['available']


def test_a_refresh_stores_the_complete_reading_in_the_profile_of_the_device(refreshed):
    profile = json.loads((refreshed.tmp_path / 'device-profiles' / (refreshed.store.data['devices'][DEVICE]['profile_name'] + '.json')).read_text())
    assert profile['reading']['snapshot']['complete'] and profile['device']['manufacturer_name']


def test_a_refresh_lets_the_device_win_over_the_links_of_the_project(refreshed):
    links, _ = links_of_file(refreshed.store.path)
    # The device wins: it reports no links, so the project loses the link of that device. The other device is not read.
    assert links[DEVICE] == {} and links['d956304dff2b56398d1da7d0929d43d1'] == refreshed.before[0]['d956304dff2b56398d1da7d0929d43d1']


def test_a_refresh_writes_nothing_to_the_bus(refreshed):
    assert refreshed.bus.writes == []


def test_chosen_devices_only_and_unknown_devices_are_refused(tmp_path, monkeypatch):
    _, _, app = setup(tmp_path, monkeypatch)
    with TestClient(app) as client:
        assert client.post('/api/refresh', json={'device_ids': ['1.1.1']}, headers=ORIGIN).status_code == 422
        assert client.post('/api/refresh', json={'device_ids': []}, headers=ORIGIN).status_code == 422
        assert client.post('/api/refresh', json={'device_ids': [DEVICE]}, headers=ORIGIN).json()['total'] == 1
        assert [row['device_id'] for row in finished(client)['results']] == [DEVICE]


def test_a_refresh_needs_a_connected_bus(tmp_path, monkeypatch):
    _, _, app = setup(tmp_path, monkeypatch, connected=False)
    with TestClient(app) as client:
        assert client.post('/api/refresh', json={}, headers=ORIGIN).status_code == 409
