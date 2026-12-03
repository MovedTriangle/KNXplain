"""One confirmation for a list of devices. Each device is checked and programmed like a single job, one after the other."""
from fixture_data import current_archive, current_project
import io
import time
import zipfile

import pytest
from device_fixtures import key as device_key, reading_device
from fastapi.testclient import TestClient
from programming.test_programming import ContractBus, LED, finished, setup as led_setup

from knxplain.configuration.reader import save_reading
from knxplain.programming.job import context_for
from knxplain.projects.format import read_project
from knxplain.projects.storage import ProjectStore
from knxplain.web.app import create_app

pytestmark = pytest.mark.e2e

CASES =[('1.1.1', 'M-0083_A-0015-32-D356_P-5000_R-2', '2'), ('1.1.4', 'M-0008_A-20CD-11-777D-O000A_P-4_R-4', '2')]
ORIGIN = {'Origin': 'http://testserver'}


def two_device_app(tmp_path):
    (tmp_path / 'product-data').mkdir(exist_ok=True)
    store = ProjectStore.create(tmp_path / 'project.json', current_project(), 'Batch test')
    for address, key, value in CASES:
        raw = current_archive(address)
        application, image = context_for(raw, {key: value}, None, simulated=True).source()
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            (tmp_path / 'product-data' / (address + '.knxprod')).write_bytes(archive.read('product.knxprod'))
        save_reading(tmp_path / 'device-profiles', image['source_snapshot'], application, device=reading_device(image['source_snapshot']))
    return create_app(store=store, products=[tmp_path], draft_path=tmp_path / 'draft.json', configuration_path=tmp_path / 'configuration-draft.json')


def request_for(client, cases=CASES, mode='simulation'):
    devices = []
    for address, key, value in cases:
        data = client.get(f'/api/devices/{device_key(address)}/configuration').json()
        devices.append({'device_id': device_key(address), 'fingerprint': data['fingerprint'], 'parameters': {key: value}})
    return {'mode': mode, 'devices': devices}


def finished_batch(client, batch_id):
    for _ in range(1600):
        report = client.get('/api/programming/batch/' + batch_id).json()
        if report['status'] != 'running':
            return report
        time.sleep(.01)
    raise AssertionError(report)


def confirm(client, review, **changes):
    return client.post('/api/programming/batch/execute', headers=ORIGIN,
                       json={'batch_token': review['batch_token'], 'batch_digest': review['batch_digest'], 'confirmed': True, **changes})


def test_all_listed_devices_are_programmed_one_after_the_other_with_one_confirmation(tmp_path):
    app = two_device_app(tmp_path)
    with TestClient(app) as client:
        preview = client.post('/api/programming/batch/preview', headers=ORIGIN, json=request_for(client))
        assert preview.status_code == 200, preview.text
        review = preview.json()
        assert [d['device_id'] for d in review['devices']] == [device_key(a) for a, _, _ in CASES] and review['rejected'] == []
        started = confirm(client, review)
        assert started.status_code == 202, started.text
        report = finished_batch(client, started.json()['batch_id'])
        assert report['status'] == 'completed', report
        jobs = [client.get('/api/programming/' + d['job_id']).json() for d in report['devices']]
        assert all(job['status'] == 'simulation_completed' and job['approval_digest'] for job in jobs)
        assert jobs[0]['updated_at'] <= jobs[1]['updated_at']
        assert client.get('/api/programming').json()['batch']['batch_id'] == report['batch_id']
    assert (tmp_path / 'programming-jobs' / 'batches' / (report['batch_id'] + '.json')).is_file()


@pytest.fixture
def batch_client(tmp_path):
    with TestClient(two_device_app(tmp_path)) as client:
        yield client


def batch_review(client):
    return client.post('/api/programming/batch/preview', headers=ORIGIN, json=request_for(client)).json()


def test_a_batch_without_explicit_confirmation_is_refused(batch_client):
    assert confirm(batch_client, batch_review(batch_client), confirmed=False).status_code == 409


def test_a_batch_with_a_wrong_digest_is_refused(batch_client):
    assert confirm(batch_client, batch_review(batch_client), batch_digest='0' * 64).status_code == 409


def test_a_wrong_digest_uses_up_the_batch_token(batch_client):
    review = batch_review(batch_client)
    assert confirm(batch_client, review, batch_digest='0' * 64).status_code == 409
    assert confirm(batch_client, review).status_code == 409


def test_a_batch_from_a_foreign_origin_is_refused(batch_client):
    review = batch_review(batch_client)
    assert batch_client.post('/api/programming/batch/execute', json={'batch_token': review['batch_token'], 'batch_digest': review['batch_digest'], 'confirmed': True},
                             headers={'Origin': 'https://foreign.example'}).status_code == 403


def test_a_confirmed_batch_cannot_be_started_a_second_time(batch_client):
    review = batch_review(batch_client)
    started = confirm(batch_client, review)
    assert started.status_code == 202
    assert confirm(batch_client, review).status_code == 409
    finished_batch(batch_client, started.json()['batch_id'])


def test_the_first_device_that_no_longer_matches_stops_the_batch_before_it_is_touched(tmp_path):
    app = two_device_app(tmp_path)
    with TestClient(app) as client:
        review = client.post('/api/programming/batch/preview', headers=ORIGIN, json=request_for(client)).json()
        second = device_key(CASES[1][0])
        data = client.get(f'/api/devices/{second}/configuration').json()
        # A different saved draft for the second device after the approval.
        assert client.put(f'/api/devices/{second}/configuration', json={'fingerprint': data['fingerprint'], 'parameters': {CASES[1][1]: '3'}}).status_code == 200
        report = finished_batch(client, confirm(client, review).json()['batch_id'])
        assert report['status'] == 'stopped'
        assert report['devices'][0]['status'] == 'simulation_completed'
        assert report['devices'][1]['status'] == 'stopped' and report['devices'][1]['job_id'] is None and report['devices'][1]['detail']


def test_devices_that_cannot_be_checked_are_reported_and_left_out(tmp_path):
    app = two_device_app(tmp_path)
    with TestClient(app) as client:
        request = request_for(client)
        request['devices'][1]['fingerprint'] = 'stale'
        review = client.post('/api/programming/batch/preview', headers=ORIGIN, json=request).json()
        assert [d['device_id'] for d in review['devices']] == [device_key(CASES[0][0])]
        assert [r['device_id'] for r in review['rejected']] == [device_key(CASES[1][0])] and review['rejected'][0]['detail']
        request['devices'][0]['fingerprint'] = 'stale'
        assert client.post('/api/programming/batch/preview', headers=ORIGIN, json=request).status_code == 422
        assert client.post('/api/programming/batch/preview', headers=ORIGIN, json={'mode': 'simulation', 'devices': []}).status_code == 422


def test_a_real_batch_runs_the_full_real_flow_for_its_device(tmp_path):
    app, store = led_setup(tmp_path)
    bus = ContractBus()
    app.state.programming.connected_bus = lambda: bus
    with TestClient(app) as client:
        device = 'e853ca55d7c359e0963e1b093bc4ecef'
        data = client.get(f'/api/devices/{device}/configuration').json()
        assert client.put(f'/api/devices/{device}/configuration', json={'fingerprint': data['fingerprint'], 'parameters': {LED: '192'}}).status_code == 200
        data = client.get(f'/api/devices/{device}/configuration').json()
        review = client.post('/api/programming/batch/preview', headers=ORIGIN, json={
            'mode': 'real', 'devices': [{'device_id': device, 'fingerprint': data['fingerprint'], 'parameters': {LED: '192'}}]}).json()
        assert review['mode'] == 'real'
        report = finished_batch(client, confirm(client, review).json()['batch_id'])
        job = client.get('/api/programming/' + report['devices'][0]['job_id']).json()
        assert report['status'] == 'completed' and job['status'] == 'completed' and job['hardware_verified'] and job['local_published'], (report, job)
        assert bus.executions == 1
