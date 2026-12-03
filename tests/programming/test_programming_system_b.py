from fixture_data import current_archive, current_project
from device_fixtures import key as device_key, reading_filename
from device_fixtures import reading_device
from device_fixtures import profile_reading_bytes
"""Durable System-B jobs use actual local model reads and keep native files intact."""
import io
import json
import zipfile

import pytest
from fastapi.testclient import TestClient
from knxplain.web.app import create_app
from knxplain.configuration.reader import save_reading
from knxplain.devices.profile import DeviceProfile
from knxplain.programming.job import context_for
from knxplain.programming.offline import OfflineProgrammingBackend
from knxplain.projects.format import read_project
from knxplain.projects.storage import ProjectStore
from programming.test_programming import finished

pytestmark = pytest.mark.e2e

KEY ='M-0064_A-1841-10-47E1_P-3_R-3'
ENERTEX_KEY = 'M-00A6_A-0026-10-39D6_P-2_R-2'
CASES = [('1.1.7', 'full', {KEY: '1'}), ('1.1.7', 'par', {KEY: '1'}),
         ('1.1.7', 'grp', {}), ('1.1.7', 'par,grp', {KEY: '1'}),
         ('1.1.11', 'full', {}), ('1.1.11', 'grp', {}), ('1.1.19', 'full', {ENERTEX_KEY: '0'}),
         ('1.1.19', 'par', {ENERTEX_KEY: '0'}), ('1.1.19', 'grp', {}), ('1.1.19', 'par,grp', {ENERTEX_KEY: '0'})]


def setup(tmp_path, address):
    raw = current_archive(address)
    profile = DeviceProfile.from_archive(raw)
    (tmp_path / 'product-data').mkdir(exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        (tmp_path / 'product-data' / 'device.knxprod').write_bytes(archive.read('product.knxprod'))
    store = ProjectStore.create(tmp_path / 'project.json', current_project(), 'System-B test')
    save_reading(tmp_path / 'device-profiles', profile.snapshot, profile.application, device=reading_device(profile.snapshot))
    server = create_app(store=store, products=[tmp_path], draft_path=tmp_path / 'draft.json',
                        configuration_path=tmp_path / 'configuration-draft.json')
    return server, store


PAR_CASES = [('1.1.7', 'par', {KEY: '1'}), ('1.1.19', 'par', {ENERTEX_KEY: '0'})]


def simulate(client, address, mode, parameters):
    """Preview and execute one simulated job; return the finished report."""
    data = client.get(f'/api/devices/{device_key(address)}/configuration').json()
    response = client.post(f'/api/devices/{device_key(address)}/programming/preview', json={
        'fingerprint': data['fingerprint'], 'parameters': parameters, 'mode': 'simulation', 'download_mode': mode})
    assert response.status_code == 200, response.text
    preview = response.json()
    response = client.post(f'/api/devices/{device_key(address)}/programming/execute', json={
        'review_token': preview['review_token'], 'approval_digest': preview['approval_digest'], 'confirmed': True})
    assert response.status_code == 202, response.text
    return finished(client, response.json()['job_id'])


@pytest.mark.parametrize('address,mode,parameters', CASES)
def test_durable_system_b_jobs_roundtrip_from_product_and_capture(tmp_path, address, mode, parameters):
    server, store = setup(tmp_path, address)
    reading = tmp_path / 'device-profiles' / reading_filename(address, historical=True)
    original = profile_reading_bytes(reading), store.path.read_bytes()
    with TestClient(server) as client:
        data = client.get(f'/api/devices/{device_key(address)}/configuration').json()
        profile = data['device_profile']
        assert profile['address'] == address and profile['capture']['program']
        assert profile['product']['sha256'] and not profile['write_authorized']
        assert profile['provenance']['actual_values'] == 'verified_capture'
        assert mode in profile['usage']['simulation_download_modes']
        report = simulate(client, address, mode, parameters)
        assert report['status'] == 'simulation_completed', report
        assert report['download_mode'] == mode and report['actual_values'] == parameters
        assert not report['hardware_verified'] and not report['written'] and not report['local_published']
        assert original == (profile_reading_bytes(reading), store.path.read_bytes())
        folder = server.state.programming.folder(report['job_id'])
        before = json.loads((folder / 'before.json').read_text())
        after = json.loads((folder / 'after.json').read_text())
        assert before['complete'] and after['complete']


@pytest.mark.parametrize('address,mode,parameters', PAR_CASES)
def test_a_partial_job_keeps_the_tables_and_compares_both_retained_areas(tmp_path, address, mode, parameters):
    server, _ = setup(tmp_path, address)
    with TestClient(server) as client:
        report = simulate(client, address, mode, parameters)
        folder = server.state.programming.folder(report['job_id'])
        before = json.loads((folder / 'before.json').read_text())
        after = json.loads((folder / 'after.json').read_text())
        assert before['tables'] == after['tables']
        workflow = json.loads((folder / 'workflow.json').read_text())
        assert workflow['retention_checks'] and len(workflow['partial_comparisons']) == 2


@pytest.mark.parametrize('address,mode,parameters', CASES)
def test_a_stored_download_mode_cannot_be_exchanged_after_confirmation(tmp_path, address, mode, parameters):
    server, _ = setup(tmp_path, address)
    from knxplain.programming.job import ProgrammingJob
    with TestClient(server) as client:
        report = simulate(client, address, mode, parameters)
        folder = server.state.programming.folder(report['job_id'])
        source = json.loads((folder / 'source.json').read_text())
        source['download_mode'] = 'grp' if mode != 'grp' else 'par'
        (folder / 'source.json').write_text(json.dumps(source))
        with pytest.raises(ValueError):
            ProgrammingJob(folder, OfflineProgrammingBackend(context_for((folder / 'candidate.zip').read_bytes(), parameters,
                None, simulated=True, download_mode=mode)))


def test_reader_detects_model_corruption_instead_of_copying_the_candidate():
    import asyncio
    from knxplain.programming.job import check_snapshot
    raw = current_archive('1.1.7')
    context = context_for(raw, {KEY: '1'}, None, simulated=True)
    backend = OfflineProgrammingBackend(context)
    _, memory = backend.device.allocations[4]
    memory[0] ^= 1
    with pytest.raises(ValueError):
        check_snapshot(context, asyncio.run(backend.acquire(context)), desired=False)
