from fixture_data import current_archive, current_project
from device_fixtures import key as device_key, reading_filename
from device_fixtures import reading_device
from device_fixtures import profile_reading_bytes
"""Generic programming jobs and the unchanged real boundary, entirely local."""
import io
import zipfile

import pytest
from fastapi.testclient import TestClient
from knxplain.web.app import create_app
from knxplain.configuration.reader import save_reading
from knxplain.programming.adapter.system7 import RealSystem7Adapter
from knxplain.programming.job import context_for
from knxplain.projects.format import read_project
from knxplain.projects.storage import ProjectStore
from programming.test_programming import finished

pytestmark = pytest.mark.e2e

CASES = [('1.1.1', 'M-0083_A-0015-32-D356_P-5000_R-2', '2'),
         ('1.1.4', 'M-0008_A-20CD-11-777D-O000A_P-4_R-4', '2')]


@pytest.mark.parametrize('address,key,value', CASES)
def test_additional_profiles_complete_durable_jobs_without_bus_or_publication(tmp_path, address, key, value):
    raw = current_archive(address)
    context = context_for(raw, {key: value}, None, simulated=True)
    app, image = context.source()
    (tmp_path / 'product-data').mkdir(exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        (tmp_path / 'product-data' / 'device.knxprod').write_bytes(archive.read('product.knxprod'))
    store = ProjectStore.create(tmp_path / 'project.json',
        current_project(), 'Offline programming test')
    save_reading(tmp_path / 'device-profiles', image['source_snapshot'], app, device=reading_device(image['source_snapshot']))
    reading = tmp_path / 'device-profiles' / reading_filename(address, historical=True)
    before = profile_reading_bytes(reading), store.path.read_bytes()
    server = create_app(store=store, products=[tmp_path], draft_path=tmp_path / 'draft.json',
                        configuration_path=tmp_path / 'configuration-draft.json')
    with TestClient(server) as client:
        data = client.get(f'/api/devices/{device_key(address)}/configuration').json()
        response = client.post(f'/api/devices/{device_key(address)}/programming/preview', json={
            'fingerprint': data['fingerprint'], 'parameters': {key: value}, 'mode': 'simulation'})
        assert response.status_code == 200, response.text
        review = response.json()
        result = client.post(f'/api/devices/{device_key(address)}/programming/execute', json={
            'review_token': review['review_token'], 'approval_digest': review['approval_digest'], 'confirmed': True})
        assert result.status_code == 202, result.text
        report = finished(client, result.json()['job_id'])
        assert report['status'] == 'simulation_completed', report
        assert report['actual_values'] == {key: value}
        assert not report['hardware_verified'] and not report['written'] and not report['local_published']
        assert before == (profile_reading_bytes(reading), store.path.read_bytes())
        assert server.state.programming.connected_bus() is None


@pytest.mark.parametrize('address,key,value', CASES)
def test_offline_parameters_cannot_create_a_real_execution(address, key, value):
    raw = current_archive(address)
    with pytest.raises(ValueError):
        context_for(raw, {key: value}, None)


@pytest.mark.parametrize('address,key,value', CASES)
def test_a_value_out_of_range_is_refused_even_in_simulation(address, key, value):
    raw = current_archive(address)
    with pytest.raises(ValueError):
        context_for(raw, {key: '999999'}, None, simulated=True)


def test_offline_context_rejects_a_real_adapter_before_any_connection():
    address, key, value = CASES[0]
    raw = current_archive(address)
    context = context_for(raw, {key: value}, None, simulated=True)
    # No construction of a real adapter, XKNX instance or transport binding.
    adapter = object.__new__(RealSystem7Adapter)
    with pytest.raises(ValueError, match='Only local'):
        context.validate(context.candidate(), adapter, context.contract())


@pytest.mark.parametrize('address,key,value', CASES)
def test_readback_rejects_an_unrequested_byte_change(address, key, value):
    import copy
    from knxplain.programming.job import check_snapshot
    raw = current_archive(address)
    context = context_for(raw, {key: value}, None, simulated=True)
    _, image = context.source()
    snapshot = copy.deepcopy(image['source_snapshot'])
    check_snapshot(context, snapshot, desired=False)
    segment = snapshot['segments'][0]
    data = bytearray.fromhex(segment['data_hex'])
    data[-1] ^= 1
    segment['data_hex'] = data.hex()
    with pytest.raises(ValueError, match='Speicherbereiche'):
        check_snapshot(context, snapshot, desired=False)
