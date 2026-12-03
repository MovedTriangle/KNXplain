"""Editable project flags are persisted, conflict checked and never silently downloaded."""
import copy

import pytest
from fastapi.testclient import TestClient

from conftest import RAW
from knxplain.configuration.service import ConfigurationDraft, ConfigurationError
from knxplain.projects.model import ProjectModel
from knxplain.projects.object_flags import pending_flag_changes, set_object_flags
from knxplain.projects.storage import ProjectStore
from knxplain.web.app import create_app
from cross_cutting.test_configuration import database, project_raw

DEVICE = '2917dbd20f7b5633ba519ca8077600e1'
OBJECT = DEVICE + '/O-1'
URL = f'/api/devices/{DEVICE}/object-flags'


@pytest.fixture
def editable(tmp_path):
    store = ProjectStore.create(tmp_path / 'house' / 'project.json', copy.deepcopy(RAW), 'Flags')
    with TestClient(create_app(store=store, gateway_ip=None, products=[], draft_path=tmp_path / 'draft.json')) as client:
        yield client, store


def body(store):
    current = copy.deepcopy(store.data['communication_objects'][OBJECT]['flags'])
    return {'object_id': OBJECT, 'expected': current, 'flags': {key: not value for key, value in current.items()}}


def test_save_all_six_flags_persist_with_history_and_backup(editable):
    client, store = editable
    request = body(store)
    response = client.patch(URL, json=request)
    assert response.status_code == 200, response.text
    detail = response.json()['device']
    assert detail['flag_changes'][OBJECT] == {'before': request['expected'], 'requested': request['flags']}
    assert ProjectStore.open(store.path).data['communication_objects'][OBJECT]['flags'] == request['flags']
    assert store.meta['history'][-1]['action'] == 'edit_object_flags'
    assert list((store.folder / 'backups').glob('project-*.json'))


def test_saving_flags_keeps_the_other_objects(editable):
    client, store = editable
    before = copy.deepcopy(store.data)
    assert client.patch(URL, json=body(store)).status_code == 200
    assert all(value == store.data['communication_objects'][key]
               for key, value in before['communication_objects'].items() if key != OBJECT)


def test_saving_flags_neither_connects_the_gateway_nor_starts_a_programming_job(editable):
    client, store = editable
    assert client.patch(URL, json=body(store)).status_code == 200
    assert client.get('/api/status').json() == {'gateway': None, 'available': False, 'connected': False}
    assert client.get('/api/programming').json()['busy'] is False


def test_reverting_the_flags_clears_the_flag_changes(editable):
    client, store = editable
    before = copy.deepcopy(store.data)
    request = body(store)
    assert client.patch(URL, json=request).status_code == 200
    reverted = client.patch(URL, json={**request, 'expected': request['flags'], 'flags': request['expected']})
    assert reverted.status_code == 200
    assert reverted.json()['device']['flag_changes'] == {}
    assert store.data['communication_objects'] == before['communication_objects']


def test_a_flag_the_mask_does_not_store_is_reported_and_cannot_be_changed(tmp_path):
    """MV-0705 keeps bit 5 (KNX segment selector) from the device, so read on init is no project setting."""
    store = ProjectStore.create(tmp_path / 'project.json', project_raw(), 'Flags')
    products = [database(tmp_path)]
    with TestClient(create_app(store=store, gateway_ip=None, products=products,
                               draft_path=tmp_path / 'draft.json')) as client:
        assert client.get(f'/api/devices/{DEVICE}').json()['fixed_flags'] == ['read_on_init']
        current = copy.deepcopy(store.data['communication_objects'][OBJECT]['flags'])
        saved = store.path.read_bytes()
        refused = client.patch(URL, json={'object_id': OBJECT, 'expected': current,
                                          'flags': {**current, 'read_on_init': not current['read_on_init']}})
        assert refused.status_code == 422 and 'Lesen bei Initialisierung' in refused.json()['detail']
        assert store.path.read_bytes() == saved
        allowed = client.patch(URL, json={'object_id': OBJECT, 'expected': current,
                                          'flags': {**current, 'read': not current['read']}})
        assert allowed.status_code == 200 and allowed.json()['device']['fixed_flags'] == ['read_on_init']


def test_stale_edit_cannot_overwrite_a_newer_change(editable):
    client, store = editable
    request = body(store)
    assert client.patch(URL, json=request).status_code == 200
    saved = store.path.read_bytes()
    assert client.patch(URL, json=request).status_code == 409
    assert store.path.read_bytes() == saved


@pytest.mark.parametrize('bad', ['true', 1, None])
def test_values_must_be_actual_booleans(editable, bad):
    client, store = editable
    request = body(store)
    request['flags']['read'] = bad
    saved = store.path.read_bytes()
    assert client.patch(URL, json=request).status_code == 422
    assert store.path.read_bytes() == saved


def without_read_flag(request):
    request['flags'].pop('read')


def with_unknown_flag(request):
    request['flags']['bogus'] = True


def for_another_device(request):
    request['object_id'] = 'd956304dff2b56398d1da7d0929d43d1/O-1'


def unchanged(request):
    pass


@pytest.mark.parametrize('change, url, headers, status', [
    pytest.param(without_read_flag, URL, {}, 422, id='missing'),
    pytest.param(with_unknown_flag, URL, {}, 422, id='extra'),
    pytest.param(for_another_device, URL, {}, 404, id='other-device'),
    pytest.param(unchanged, '/api/devices/1.1.1/object-flags', {}, 404, id='legacy-address'),
    pytest.param(unchanged, URL, {'Origin': 'https://foreign.example'}, 403, id='foreign-origin')])
def test_invalid_or_foreign_edits_leave_project_unchanged(editable, change, url, headers, status):
    client, store = editable
    request = body(store)
    change(request)
    saved = store.path.read_bytes()
    assert client.patch(url, json=request, headers=headers).status_code == status
    assert store.path.read_bytes() == saved


def test_read_only_project_cannot_change_flags(model, tmp_path):
    with TestClient(create_app(model, gateway_ip=None, draft_path=tmp_path / 'draft.json')) as client:
        flags = RAW['communication_objects'][OBJECT]['flags']
        assert client.patch(URL, json={'object_id': OBJECT, 'flags': flags, 'expected': flags}).status_code == 409


def test_unresolved_programming_job_blocks_flag_changes(editable, monkeypatch):
    from knxplain.programming.service import Programming
    client, store = editable
    monkeypatch.setattr(Programming, 'pending', lambda self: [{'state': 'uncertain'}])
    saved = store.path.read_bytes()
    assert client.patch(URL, json=body(store)).status_code == 409
    assert store.path.read_bytes() == saved


def flag_draft(tmp_path, tables=None):
    """Synthetic MDT-like device with a stored reading and one changed flag."""
    from device_fixtures import key, reading_device
    from knxplain.configuration.reader import save_reading
    from cross_cutting.test_parameter_memory import fixture
    _, app, snapshot = fixture(tmp_path)
    if tables is not None:
        snapshot['tables'] = tables
    store = ProjectStore.create(tmp_path / 'project.json', project_raw(), 'Flags')
    directory = tmp_path / 'device-profiles'
    save_reading(directory, snapshot, app, device=reading_device(snapshot))
    device = key('1.1.1')
    object_id = store.data['devices'][device]['communication_object_ids'][0]
    current = store.data['communication_objects'][object_id]['flags']
    changed, _ = set_object_flags(store.data, device, object_id, {**current, 'read': not current['read']}, current)
    model = ProjectModel(changed)
    draft = ConfigurationDraft(lambda: model, store.product_directories(), profiles_directory=directory)
    return draft, device, draft.describe(device)['fingerprint']


def test_a_flag_change_without_captured_tables_is_a_configuration_error(tmp_path):
    draft, device, fingerprint = flag_draft(tmp_path)
    with pytest.raises(ConfigurationError, match='keine Kommunikationstabellen'):
        draft.offline_image(device, {}, fingerprint)


def test_a_table_the_formatter_cannot_build_surfaces_as_configuration_error(tmp_path, monkeypatch):
    from knxplain.configuration.tables import TableConfigurationError
    draft, device, fingerprint = flag_draft(tmp_path, {'links': []})
    seen = []

    def unsupported(*args, table_configuration, **kwargs):
        seen.append(table_configuration)
        raise TableConfigurationError('Für die Maske gibt es keinen Tabellenformatierer (keiner).')
    monkeypatch.setattr('knxplain.configuration.service.build_image', unsupported)
    with pytest.raises(ConfigurationError, match='keinen Tabellenformatierer'):
        draft.offline_image(device, {}, fingerprint)
    assert seen and seen[0]['flags']


def test_unrelated_image_errors_are_not_turned_into_configuration_errors(tmp_path, monkeypatch):
    draft, device, fingerprint = flag_draft(tmp_path, {'links': []})

    def broken(*args, **kwargs):
        raise ValueError('unrelated defect')
    monkeypatch.setattr('knxplain.configuration.service.build_image', broken)
    with pytest.raises(ValueError, match='unrelated defect') as error:
        draft.offline_image(device, {}, fingerprint)
    assert not isinstance(error.value, ConfigurationError)


def test_flags_invalidate_configuration_but_no_longer_lock_image_generation(tmp_path):
    database(tmp_path)
    original = project_raw()
    current = original['communication_objects'][OBJECT]['flags']
    changed, _ = set_object_flags(original, DEVICE, OBJECT, {**current, 'communication': False}, current)
    assert pending_flag_changes(changed, DEVICE)
    before = ProjectModel(original)
    after = ProjectModel(changed)
    assert before.device_configuration_identity(DEVICE) != after.device_configuration_identity(DEVICE)
    draft = ConfigurationDraft(lambda: after, [tmp_path / 'product-data'], tmp_path / 'draft.json')
    plan = draft.describe(DEVICE)
    assert plan['flag_changes'][OBJECT]['requested']['communication'] is False
    assert not any('Kommunikationsflags' in text for text in plan['plan']['blockers'])
    # The flag change passes the service; this synthetic device only lacks a stored reading.
    with pytest.raises(ConfigurationError, match='Keine gesicherte Auslesung'):
        draft.offline_image(DEVICE, {}, plan['fingerprint'])
    with pytest.raises(ConfigurationError, match='Keine gesicherte Auslesung'):
        draft.offline_archive(DEVICE, {}, plan['fingerprint'])
