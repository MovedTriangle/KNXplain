"""Isolated API acceptance: exact preview execution, no real project or bus."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import threading

import pytest
from fastapi.testclient import TestClient

from knxplain.web.virtual import create_virtual_app
from knxplain.simulation.virtual_device import VirtualDevice, VirtualFault, virtual_operation
from knxplain.simulation.adapter.virtual_download import VirtualDownloadAdapter


def read(client):
    initial = client.get('/api/virtual/configuration').json()
    response = client.post('/api/virtual/read', json={'fingerprint': initial['configuration']['fingerprint']})
    assert response.status_code == 200, response.text
    return response.json()['configuration']['fingerprint']


def preview(client, fingerprint, *, links=None):
    response = client.post('/api/virtual/preview', json={'fingerprint': fingerprint,
        'parameters': {'delay': '7'}, 'table_additions': links})
    assert response.status_code == 200, response.text
    data = response.json()
    return {key: data[key] for key in ('fingerprint', 'candidate_id', 'image_sha256')}


def test_complete_user_flow_and_duplicate_request_refusal(tmp_path):
    real = tmp_path / 'real-project.json'
    real.write_text('{"real":"untouched"}\n')
    with TestClient(create_virtual_app(tmp_path / 'virtual')) as client:
        assert 'Virtual test device' in client.get('/').text  # English in the page, German through /i18n.js in the browser
        initial = client.get('/api/virtual/configuration').json()
        assert initial['simulation_only'] and not initial['configuration']['reading']['available']
        token = read(client)
        assert token != initial['configuration']['fingerprint']
        body = preview(client, token, links=[[1, '1/1/2']])
        response = client.post('/api/virtual/execute', json=body)
        assert response.status_code == 200, response.text
        result = response.json()
        assert result['success'] and result['fresh_connection'] and result['simulation_only']
        assert result['image_sha256'] == body['image_sha256']
        assert result['after_values']['delay'] == '7'
        assert result['after_links'] == [[1, '1/1/1'], [1, '1/1/2']]
        assert result['after_table_allocations']['1'] == '000209010902'
        assert not result['written'] and not result['restore_ready'] and not result['hardware_verified']
        assert client.post('/api/virtual/execute', json=body).status_code == 409
        current = client.get('/api/virtual/configuration').json()
        assert current['configuration']['fingerprint'] != token
        assert current['report']['success']
    assert real.read_text() == '{"real":"untouched"}\n'


@pytest.mark.parametrize('field,value', [('candidate_id', 'wrong'), ('image_sha256', 'wrong'), ('fingerprint', 'wrong')])
def test_unreviewed_execution_is_rejected_before_any_mutation(tmp_path, field, value):
    app = create_virtual_app(tmp_path)
    with TestClient(app) as client:
        body = preview(client, read(client))
        body[field] = value
        assert client.post('/api/virtual/execute', json=body).status_code == 409
    assert VirtualDevice(app.state.device_path).state['revision'] == 0


@pytest.fixture
def read_session(tmp_path):
    """A client of the virtual app after the first read: (client, fingerprint). The device must stay unchanged."""
    app = create_virtual_app(tmp_path)
    with TestClient(app) as client:
        yield client, read(client)
    assert VirtualDevice(app.state.device_path).state['revision'] == 0


@pytest.mark.parametrize('route,extra', [
    pytest.param('read', {}, id='read'),
    pytest.param('preview', {'parameters': {}}, id='preview'),
    pytest.param('execute', {'candidate_id': 'x', 'image_sha256': 'x'}, id='execute')])
def test_a_foreign_origin_is_rejected_on_every_route(read_session, route, extra):
    client, token = read_session
    response = client.post('/api/virtual/' + route, json={'fingerprint': token, **extra},
                           headers={'Origin': 'https://foreign.example'})
    assert response.status_code == 403


def test_a_cross_site_fetch_is_rejected(read_session):
    client, token = read_session
    assert client.post('/api/virtual/read', json={'fingerprint': token},
                       headers={'Sec-Fetch-Site': 'cross-site'}).status_code == 403


def test_a_preview_with_an_extra_gateway_field_is_rejected_by_the_schema(read_session):
    client, token = read_session
    assert client.post('/api/virtual/preview', json={'fingerprint': token, 'parameters': {},
                       'gateway_ip': '192.0.2.1'}).status_code == 422


def test_the_real_device_route_does_not_exist_in_the_virtual_app(read_session):
    client, token = read_session
    assert client.post('/api/devices/929a318b0985597bb2521292262c1dee/configuration/read', json={'fingerprint': token}).status_code == 404


def test_a_preview_with_a_number_instead_of_a_text_parameter_is_rejected_by_the_schema(read_session):
    client, token = read_session
    assert client.post('/api/virtual/preview', json={'fingerprint': token,
                       'parameters': {'delay': 7}}).status_code == 422


def test_executing_a_preview_after_a_newer_reading_is_refused(read_session):
    client, token = read_session
    body = preview(client, token)
    read(client)
    assert client.post('/api/virtual/execute', json=body).status_code == 409


def test_a_preview_on_a_stale_reading_is_refused(read_session):
    client, token = read_session
    read(client)
    assert client.post('/api/virtual/preview', json={'fingerprint': token,
                       'parameters': {'delay': '7'}}).status_code == 422


def test_failed_write_reports_real_model_uncertainty_and_consumes_candidate(tmp_path):
    app = create_virtual_app(tmp_path)
    app.state.faults = [VirtualFault('MemoryWrite', 'timeout_after_apply')]
    app.state.request_timeout = .01
    with TestClient(app) as client:
        body = preview(client, read(client))
        result = client.post('/api/virtual/execute', json=body).json()
        assert not result['success'] and result['simulated_state_uncertain']
        assert result['workflow']['error']['type'] == 'TimeoutError'
        assert client.post('/api/virtual/execute', json=body).status_code == 409
        assert client.post('/api/virtual/read', json={'fingerprint': body['fingerprint']}).status_code == 422
        current = client.get('/api/virtual/configuration').json()
        assert not current['configuration']['reading']['available']
        assert client.post('/api/virtual/reset', json={'fingerprint': body['fingerprint']}).status_code == 200
        app.state.faults = ()
        read(client)
    device = VirtualDevice(app.state.device_path)
    assert device.raw.hex() == 'a5fffedeadbeef0123456789'
    assert device.state['load_state'] == 1
    assert not device.lease.exists() and not (tmp_path / 'virtual-device.json.operation').exists()


def test_operation_lease_blocks_separate_api_instances_and_cli(tmp_path):
    app = create_virtual_app(tmp_path)
    with TestClient(app) as client:
        token = read(client)
        with virtual_operation(app.state.device_path):
            assert client.post('/api/virtual/read', json={'fingerprint': token}).status_code == 409
    assert not (tmp_path / 'virtual-device.json.operation').exists()


def test_parallel_read_and_duplicate_execute_stop_at_common_operation_lock(tmp_path, monkeypatch):
    started, release = threading.Event(), threading.Event()
    original = VirtualDownloadAdapter.exchange
    async def slow(self, request):
        if request['service'] == 'MemoryWrite':
            started.set()
            while not release.is_set(): await asyncio.sleep(.005)
        return await original(self, request)
    monkeypatch.setattr(VirtualDownloadAdapter, 'exchange', slow)
    app = create_virtual_app(tmp_path)
    app.state.request_timeout = 2
    with TestClient(app) as client:
        token = read(client)
        body = preview(client, token)
        with ThreadPoolExecutor(max_workers=1) as pool:
            running = pool.submit(client.post, '/api/virtual/execute', json=body)
            try:
                assert started.wait(2)
                assert client.post('/api/virtual/read', json={'fingerprint': token}).status_code == 409
                assert client.post('/api/virtual/execute', json=body).status_code == 409
                other = create_virtual_app(tmp_path)
                with TestClient(other) as second:
                    assert second.post('/api/virtual/read', json={'fingerprint': token}).status_code == 409
            finally: release.set()
            assert running.result(timeout=3).json()['success']
