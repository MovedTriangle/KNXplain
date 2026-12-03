from device_fixtures import reading_device
from device_fixtures import profile_reading_bytes
import hashlib
import json
import zipfile
from types import SimpleNamespace
from xml.etree import ElementTree as E

import pytest
from fastapi.testclient import TestClient

from knxplain.web.app import create_app
from knxplain.products.application import Application
from knxplain.configuration.reader import save_reading
from knxplain.configuration.archive import verify_archive
from knxplain.configuration.service import ConfigurationDraft
from knxplain.projects.model import ProjectModel
from knxplain.projects.storage import ProjectStore
from cross_cutting.test_configuration import A, LIMIT, project_raw
from cross_cutting.test_parameter_memory import fixture

CHOICE = A + '_P-DOWNLOAD_R-1'


def setup(tmp_path):
    product, app, snapshot = fixture(tmp_path)
    static = app.program.find('Static')
    E.SubElement(static.find('Parameters'), 'Parameter', Id='DOWNLOAD', Name='Schedule policy',
                 Text='Vorhandene Schaltzeiten', ParameterType='BOOL', Value='0')
    E.SubElement(static.find('ParameterRefs'), 'ParameterRef', Id=CHOICE, RefId='DOWNLOAD')
    dynamic = app.program.find('Dynamic')
    E.SubElement(dynamic, 'ParameterRefRef', RefId=CHOICE)
    old = next(p for p in dynamic.iter() if p.tag == 'when' and any(n.get('RefId') == LIMIT for n in p))
    limit = next(n for n in old if n.get('RefId') == LIMIT)
    old.remove(limit)
    E.SubElement(E.SubElement(old, 'choose', ParamRefId=CHOICE), 'when', test='1').append(limit)
    procedure = E.SubElement(E.SubElement(static, 'LoadProcedures'), 'LoadProcedure')
    E.SubElement(E.SubElement(E.SubElement(procedure, 'choose', ParamRefId=CHOICE), 'when', test='1'), 'LdCtrlDisconnect')
    with zipfile.ZipFile(product, 'w') as archive:
        archive.writestr(f'M-0001/{A}.xml', E.tostring(app.program))
    snapshot['source_sha256'] = hashlib.sha256(product.read_bytes()).hexdigest()
    app = Application.load(product, A)
    save_reading(tmp_path/'device-profiles', snapshot, app, device=reading_device(snapshot))
    store = ProjectStore.create(tmp_path/'project.json', project_raw(), 'Download option fixture')
    path = tmp_path/'configuration-draft.json'
    return store, path, create_app(store=store, products=[tmp_path / 'product-data'], configuration_path=path), snapshot


CONFIGURATION_URL = '/api/devices/2917dbd20f7b5633ba519ca8077600e1/configuration'


@pytest.fixture
def option_api(tmp_path):
    store, path, app, snapshot = setup(tmp_path)
    with TestClient(app) as client:
        initial = client.get(CONFIGURATION_URL).json()
        payload = {'fingerprint': initial['fingerprint'], 'parameters': {LIMIT: '-1'}, 'download_options': {CHOICE: '1'}}
        yield SimpleNamespace(client=client, store=store, path=path, snapshot=snapshot, initial=initial, payload=payload)


def test_a_device_without_a_saved_draft_shows_the_download_option_unset(option_api):
    initial = option_api.initial
    assert initial['download_options'] == {}
    assert initial['download_option_fields'][0]['value'] is None
    assert not any(p['id'] == CHOICE for p in initial['parameters'])


def test_preview_returns_the_explicit_download_option(option_api):
    response = option_api.client.post(CONFIGURATION_URL+'/preview', json=option_api.payload)
    assert response.status_code == 200, response.text
    assert response.json()['download_options'] == {CHOICE: '1'}


def test_offline_image_is_built_from_the_unchanged_source_with_the_chosen_option(option_api):
    image = option_api.client.post(CONFIGURATION_URL+'/offline-image', json=option_api.payload)
    assert image.status_code == 200, image.text
    result = image.json()
    assert result['source_snapshot'] == option_api.snapshot
    assert result['segments'][0]['data_hex'] == '01ffff00aa'
    assert result['load_plan']['load_selector_policy'][0]['value'] == '1'


def test_offline_archive_is_not_download_ready(option_api):
    archive = option_api.client.post(CONFIGURATION_URL+'/offline-archive', json=option_api.payload)
    assert archive.status_code == 200, archive.text
    assert verify_archive(archive.content)['download_ready'] is False


def test_preview_save_and_offline_export_leave_the_stored_reading_unchanged(tmp_path, option_api):
    reading = tmp_path/'device-profiles/acme_a4_2917dbd20f7b5633ba519ca8077600e1.json'
    before = profile_reading_bytes(reading)
    client, payload = option_api.client, option_api.payload
    client.post(CONFIGURATION_URL+'/preview', json=payload)
    assert client.put(CONFIGURATION_URL, json=payload).status_code == 200
    client.post(CONFIGURATION_URL+'/offline-image', json=payload)
    client.post(CONFIGURATION_URL+'/offline-archive', json=payload)
    assert profile_reading_bytes(reading) == before


def test_offline_export_does_not_connect_to_the_bus(option_api):
    option_api.client.post(CONFIGURATION_URL+'/offline-image', json=option_api.payload)
    assert option_api.client.get('/api/status').json()['connected'] is False


def test_saved_download_option_survives_a_reload_of_the_draft_file(tmp_path, option_api):
    assert option_api.client.put(CONFIGURATION_URL, json=option_api.payload).status_code == 200
    fresh = ConfigurationDraft(lambda: ProjectModel(option_api.store.data), [tmp_path / 'product-data'], option_api.path, profiles_directory=tmp_path/'device-profiles')
    assert fresh.describe('2917dbd20f7b5633ba519ca8077600e1')['download_options'] == {CHOICE: '1'}
    assert fresh.rebase() == []
    assert json.loads(option_api.path.read_text())['devices']['2917dbd20f7b5633ba519ca8077600e1']['download_options'] == {CHOICE: '1'}


@pytest.mark.parametrize('options', [{CHOICE: '2'}, {LIMIT: '1'}, {'unknown': '1'}, {CHOICE: 1}])
def test_invalid_options_never_save_or_export(tmp_path, options):
    _, path, app, _ = setup(tmp_path)
    with TestClient(app) as client:
        data = client.get('/api/devices/2917dbd20f7b5633ba519ca8077600e1/configuration').json()
        payload = {'fingerprint': data['fingerprint'], 'parameters': {}, 'download_options': options}
        for endpoint in ['preview', 'offline-image', 'offline-archive']:
            assert client.post('/api/devices/2917dbd20f7b5633ba519ca8077600e1/configuration/'+endpoint, json=payload).status_code == 422
        assert client.put('/api/devices/2917dbd20f7b5633ba519ca8077600e1/configuration', json=payload).status_code == 422
        assert not path.exists()


def test_no_policy_does_not_activate_a_dependent_edit_or_infer_default(tmp_path):
    _, _, app, _ = setup(tmp_path)
    with TestClient(app) as client:
        data = client.get('/api/devices/2917dbd20f7b5633ba519ca8077600e1/configuration').json()
        payload = {'fingerprint': data['fingerprint'], 'parameters': {LIMIT: '-1'}}
        assert client.post('/api/devices/2917dbd20f7b5633ba519ca8077600e1/configuration/offline-image', json=payload).status_code == 422


def test_policy_only_draft_can_be_saved_reloaded_and_cleared(tmp_path):
    _, _, app, _ = setup(tmp_path)
    with TestClient(app) as client:
        data = client.get('/api/devices/2917dbd20f7b5633ba519ca8077600e1/configuration').json()
        payload = {'fingerprint': data['fingerprint'], 'parameters': {}, 'download_options': {CHOICE: '1'}}
        assert client.put('/api/devices/2917dbd20f7b5633ba519ca8077600e1/configuration', json=payload).status_code == 200
        assert client.get('/api/devices/2917dbd20f7b5633ba519ca8077600e1/configuration').json()['download_options'] == {CHOICE: '1'}
        payload['download_options'] = {}
        assert client.put('/api/devices/2917dbd20f7b5633ba519ca8077600e1/configuration', json=payload).status_code == 200
        assert client.get('/api/configuration-draft').json() == []
