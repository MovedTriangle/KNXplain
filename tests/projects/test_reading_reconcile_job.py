"""The verified reading of a successful real job is the device's new actual state for every pending draft."""
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from programming.test_programming import LED, ContractBus, execute, finished, prepare, setup

from knxplain.projects.object_flags import pending_flag_changes
from knxplain.projects.storage import ProjectStore

pytestmark = pytest.mark.e2e

DEVICE = 'e853ca55d7c359e0963e1b093bc4ecef'
OBJECT = DEVICE + '/O-8_R-88'
FLAGS_URL = f'/api/devices/{DEVICE}/object-flags'


def patch_flags(client, store, object_id=OBJECT, **change):
    current = dict(store.data['communication_objects'][object_id]['flags'])
    response = client.patch(FLAGS_URL, json={'object_id': object_id, 'expected': current, 'flags': {**current, **change}})
    assert response.status_code == 200, response.text
    return current


def test_a_programmed_flag_draft_is_fulfilled_by_the_verified_reading_and_can_be_rolled_back(tmp_path):
    app, store = setup(tmp_path)
    bus = ContractBus()
    app.state.programming.connected_bus = lambda: bus
    with TestClient(app) as client:
        original = patch_flags(client, store, transmit=True)
        assert original['transmit'] is False
        assert OBJECT in pending_flag_changes(store.data, DEVICE)
        review = prepare(client, mode='real')
        job = finished(client, execute(client, review).json()['job_id'])
        assert job['status'] == 'completed' and job['local_published'], job
        assert 'Objekt 8: Die Flag-Änderung ist im Gerät angekommen.' in job['project_changes']
        saved = ProjectStore.open(store.path).data
        assert pending_flag_changes(saved, DEVICE) == {} and saved['communication_objects'][OBJECT]['flags']['transmit'] is True
        assert pending_flag_changes(store.data, DEVICE) == {}  # the running app follows
        patch_flags(client, store, transmit=False)  # the rollback of the programmed change
        assert pending_flag_changes(store.data, DEVICE)[OBJECT]['before']['transmit'] is True
        detail = client.get(f'/api/devices/{DEVICE}/configuration').json()
        assert detail['flag_changes'][OBJECT]['requested']['transmit'] is False
        review = prepare(client, mode='simulation', value='0')
        assert review['review_token']


def test_a_parameter_draft_is_fulfilled_by_the_verified_reading_and_the_old_value_can_be_drafted_again(tmp_path):
    app, store = setup(tmp_path)
    app.state.programming.connected_bus = lambda: ContractBus()
    url = f'/api/devices/{DEVICE}/configuration'
    with TestClient(app) as client:
        before = next(p for p in client.get(url).json()['parameters'] if p['id'] == LED)['device_value']
        data = client.get(url).json()
        assert client.put(url, json={'fingerprint': data['fingerprint'], 'parameters': {LED: '192'}}).status_code == 200
        job = finished(client, execute(client, prepare(client, mode='real')).json()['job_id'])
        assert job['status'] == 'completed', job
        current = client.get(url).json()
        assert next(p for p in current['parameters'] if p['id'] == LED)['device_value'] == '192' and current['proposals'] == {}
        back = {LED: before if before is not None else '0'}
        assert client.put(url, json={'fingerprint': current['fingerprint'], 'parameters': back}).status_code == 200
        assert json.loads((tmp_path / 'configuration-draft.json').read_text())['devices'][DEVICE]['parameters'] == back
        assert prepare(client, mode='simulation', value=back[LED])['review_token']


def real_job(app, store):
    with TestClient(app) as client:
        before = store.path.read_bytes()
        job = finished(client, execute(client, prepare(client, mode='real')).json()['job_id'])
    return job, before


def test_a_failing_project_reconcile_still_publishes_the_verified_reading(tmp_path, monkeypatch):
    def broken(*args):
        raise ValueError('kaputt')
    monkeypatch.setattr('knxplain.configuration.reading_reconcile.reconcile_project_with_reading', broken)
    app, store = setup(tmp_path)
    app.state.programming.connected_bus = lambda: ContractBus()
    job, before = real_job(app, store)
    assert job['status'] == 'completed' and job['local_published'], job
    assert any(note.startswith('Das Projekt konnte nicht an den Gerätestand angepasst werden') and 'kaputt' in note
               for note in job['project_changes'])
    assert store.path.read_bytes() == before


def test_a_reconciled_project_that_cannot_be_built_is_not_staged(tmp_path, monkeypatch):
    def invalid(raw, *args):
        return {key: value for key, value in raw.items() if key != 'communication_objects'}, ['Objekt 1: x']
    monkeypatch.setattr('knxplain.configuration.reading_reconcile.reconcile_project_with_reading', invalid)
    app, store = setup(tmp_path)
    app.state.programming.connected_bus = lambda: ContractBus()
    job, before = real_job(app, store)
    assert job['status'] == 'completed' and job['local_published'], job
    assert any('konnte nicht an den Gerätestand angepasst werden' in note for note in job['project_changes'])
    assert store.path.read_bytes() == before


def test_the_project_before_the_reconciliation_is_kept_in_the_backups(tmp_path):
    app, store = setup(tmp_path)
    app.state.programming.connected_bus = lambda: ContractBus()
    job, before = real_job(app, store)
    assert job['status'] == 'completed' and job['project_changes']
    assert (store.folder / 'backups' / f"project-reading-{job['job_id']}.json").read_bytes() == before
    assert not (store.folder / 'programming-jobs' / job['job_id'] / 'staging' / 'backups').exists()


def crash_first_commit(monkeypatch):
    from knxplain.storage.atomic import ProjectTransaction, durable_write
    original = ProjectTransaction.commit
    state = {'failed': False}

    def crash(self):
        if not state['failed']:
            state['failed'] = True
            first = json.loads(self.path.read_text())['entries'][0]
            durable_write(Path(first['target']), (self.folder / first['stage']).read_bytes())
            raise OSError('crash between local replacements')
        return original(self)
    monkeypatch.setattr(ProjectTransaction, 'commit', crash)


def test_a_recovered_publication_reports_the_project_changes(tmp_path, monkeypatch):
    app, store = setup(tmp_path)
    app.state.programming.connected_bus = lambda: ContractBus()
    crash_first_commit(monkeypatch)
    with TestClient(app) as client:
        job = finished(client, execute(client, prepare(client, mode='real')).json()['job_id'])
        assert job['status'] == 'local_pending'
        app.state.programming.connected_bus = lambda: None
        assert client.post('/api/programming/' + job['job_id'] + '/recover').status_code == 202
        job = finished(client, job['job_id'])
    assert job['status'] == 'completed' and any('Flags aus dem Gerät übernommen' in note for note in job['project_changes'])


def test_a_project_changed_outside_a_pending_publication_still_blocks_its_recovery(tmp_path, monkeypatch):
    monkeypatch.setattr('knxplain.configuration.reading_reconcile.reconcile_project_with_reading', lambda raw, *args: (raw, []))
    app, store = setup(tmp_path)
    app.state.programming.connected_bus = lambda: ContractBus()
    crash_first_commit(monkeypatch)
    with TestClient(app) as client:
        job = finished(client, execute(client, prepare(client, mode='real')).json()['job_id'])
        assert job['status'] == 'local_pending'
        app.state.programming.connected_bus = lambda: None
        original = store.path.read_bytes()
        store.path.write_bytes(original + b' ')
        assert client.post('/api/programming/' + job['job_id'] + '/recover').status_code == 202
        assert finished(client, job['job_id'])['status'] == 'local_pending'
        store.path.write_bytes(original)
        assert client.post('/api/programming/' + job['job_id'] + '/recover').status_code == 202
        assert finished(client, job['job_id'])['status'] == 'completed'


def test_a_group_address_programmed_by_a_job_keeps_the_name_and_type_of_the_user(tmp_path):
    from knxplain.projects.changes import CreateGroupAddress, LinkObject
    from knxplain.projects.linking import LinkPlan
    app, store = setup(tmp_path)
    app.state.programming.connected_bus = lambda: ContractBus()
    draft = app.state.programming.draft
    address = '31/7/7'
    draft.add(LinkPlan(OBJECT, OBJECT, address, changes=(CreateGroupAddress(address, 'Meine Lampe', {'main': 1, 'sub': 1}),
                                                          LinkObject(OBJECT, address)), descriptions=('Neu',)))
    with TestClient(app) as client:
        job = finished(client, execute(client, prepare(client, mode='real')).json()['job_id'])
        assert job['status'] == 'completed', job
        project = ProjectStore.open(store.path).data
        assert address in project['communication_objects'][OBJECT]['group_address_links']  # the device holds the link now
        assert project['group_addresses'][address]['name'] == f'Unbenannt {address}'
        (plan,) = draft.plans()
        assert [change['kind'] for change in plan['changes']] == ['create_group_address']
        assert draft.model.group_addresses[address].name == 'Meine Lampe'
        assert any('Verknüpfungsentwurf' in note for note in job['project_changes'])


def first_link_image(tmp_path, draft_communication):
    """Draft communication on an unlinked object, take any reading, then link the object and build the image.

    The reading goes through reconcile_project_with_reading and the project context. A reading reaches a project only by a real job or a
    bus read, and both would also program the drafted flag, which is the case this scenario leaves out."""
    from knxplain.configuration.decoding import decode_snapshot
    from knxplain.configuration.reading_reconcile import reconcile_project_with_reading
    from knxplain.configuration.tables import captured_object_flags
    from knxplain.projects.changes import LinkObject
    from knxplain.projects.linking import LinkPlan
    from knxplain.projects.object_flags import settings_update
    app, store = setup(tmp_path)
    programming = app.state.programming
    config, ctx = programming.configuration, programming.ctx
    unlinked = DEVICE + '/O-4_R-85'
    with TestClient(app) as client:
        patch_flags(client, store, unlinked, communication=draft_communication)
        snapshot = config.reading(DEVICE)['snapshot']
        application = config._catalog(DEVICE)[0]
        values = decode_snapshot(application, snapshot, address=snapshot['address'], product_sha256=snapshot['source_sha256'])['values']
        after, _ = reconcile_project_with_reading(store.data, DEVICE, application, snapshot, values)
        ctx.apply('reading', ['x'], after, settings_update(after, store.settings))
        address = next(iter(store.data['group_addresses']))
        programming.draft.add(LinkPlan(unlinked, unlinked, address, changes=(LinkObject(unlinked, address),), descriptions=('x',)))
        image = config.offline_image(DEVICE, {}, config.describe(DEVICE)['fingerprint'])
    number = store.data['communication_objects'][unlinked]['number']
    return captured_object_flags(application, image)[number]['communication'], image, application, store.data['communication_objects'][unlinked]['flags']


def test_an_explicit_communication_false_survives_a_reading_and_the_first_link(tmp_path):
    communication, image, application, project = first_link_image(tmp_path, False)
    assert project['communication'] is False and communication is False
    from knxplain.programming.scope import validate_job_scope
    validate_job_scope(application, image, {}, '00837b821459')  # the real scope rebuild reproduces the image


def test_an_unlinked_object_with_the_default_communication_gets_it_with_its_first_link(tmp_path):
    communication, _, _, project = first_link_image(tmp_path, True)
    assert project['communication'] is True and communication is True
