from conftest import own_text
from device_fixtures import reading_device
from device_fixtures import profile_reading_bytes, touch_reading
import asyncio
import copy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from knxplain.storage.atomic import ProjectTransaction, durable_write
from knxplain.commissioning.project_update import pending_configuration, readdress_project
from knxplain.web.app import create_app
from knxplain.configuration.service import ConfigurationDraft
from knxplain.configuration.reader import save_reading
from knxplain.projects.draft import DraftStore
from knxplain.projects.model import ProjectModel
from knxplain.projects.functions import plan_function
from knxplain.projects.format import decode_project, encode_project
from knxplain.commissioning.serial import AddressJob, AddressPlan
from knxplain.commissioning.adapter.virtual import VirtualAddressAdapter
from knxplain.projects.storage import ProjectStore
from cross_cutting.test_configuration import ENABLE, LIMIT, project_raw
from cross_cutting.test_parameter_memory import fixture


def setup(tmp_path, *, with_link=True):
    product, application, snapshot = fixture(tmp_path)
    raw = project_raw()
    p = AddressPlan('1.1.1', '1.1.50', '000112345678', 0x705, 1, 1, 16, '127.0.0.1', '0.0.240')
    identity = asyncio.run(VirtualAddressAdapter(p).identity('1.1.1'))
    raw['devices']['2917dbd20f7b5633ba519ca8077600e1'].update(knx_serial_number=p.serial_number, knx_identity=identity, individual_address='1.1.1')
    raw['topology'] = {'1': {'lines': {'1': {'devices': ['2917dbd20f7b5633ba519ca8077600e1', 'd956304dff2b56398d1da7d0929d43d1']}}}}
    store = ProjectStore.create(tmp_path / 'project.json', raw, 'Address fixture')
    save_reading(tmp_path / 'device-profiles', snapshot, application, device=reading_device(snapshot))
    config_path = tmp_path / 'configuration-draft.json'
    cfg = ConfigurationDraft(lambda: ProjectModel(store.data), [tmp_path / 'product-data'], config_path,
                             profiles_directory=tmp_path / 'device-profiles')
    described = cfg.describe('2917dbd20f7b5633ba519ca8077600e1')
    cfg.save('2917dbd20f7b5633ba519ca8077600e1', {ENABLE: '1', LIMIT: '-1'}, described['fingerprint'])
    draft_path = tmp_path / 'draft.json'
    links = DraftStore(ProjectModel(store.data), draft_path)
    if with_link:
        links.add(plan_function(links.model, template_id='switch', name='New switch', room_id='R-1',
                                bindings={'switch': ['d956304dff2b56398d1da7d0929d43d1/O-2', '2917dbd20f7b5633ba519ca8077600e1/O-2']}))
    app = create_app(store=store, products=[tmp_path / 'product-data'], draft_path=draft_path, configuration_path=config_path)
    return store, app, application, snapshot


class ModelBus:
    individual_address = '0.0.240'
    gateway_endpoint = {'host': '127.0.0.1', 'port': 3671, 'transport': 'TUNNELING'}

    def __init__(self, *, lose_ack=False):
        self.adapter = None
        self.lose_ack = lose_ack
        self.connection_epoch = 'fixture-session-1'

    def address_adapter(self, plan):
        if self.adapter is None:
            class Device(VirtualAddressAdapter):
                simulated = False  # Tests only: an injected bus contract, never a real socket.
            self.adapter = Device(plan)
            if self.lose_ack:
                original = self.adapter.write
                async def lost():
                    await original()
                    raise TimeoutError('confirmation lost')
                self.adapter.write = lost
        return self.adapter


def preview(client, *, mode='simulation', target='1.1.50'):
    response = client.post('/api/devices/2917dbd20f7b5633ba519ca8077600e1/individual-address/preview',
                           json={'target_address': target, 'mode': mode})
    assert response.status_code == 200, response.text
    return response.json()


def execute(client, review, **changes):
    return client.post('/api/devices/2917dbd20f7b5633ba519ca8077600e1/individual-address/execute', json={
        'review_token': review['review_token'], 'approval_digest': review['approval_digest'], 'confirmed': True, **changes})


def test_a_preview_without_a_known_serial_number_asks_to_read_it(tmp_path):
    """R3, 1.1.10: a device without a stored serial identity got 404 "Device not found." from a KeyError."""
    _, app, _, _ = setup(tmp_path)
    with TestClient(app) as client:
        response = client.post('/api/devices/d956304dff2b56398d1da7d0929d43d1/individual-address/preview',
                               json={'target_address': '1.1.51', 'mode': 'simulation'})
    assert response.status_code == 422, response.text
    assert 'Seriennummer' in response.json()['detail']


def test_the_device_list_says_whether_the_serial_number_is_known(tmp_path):
    _, app, _, _ = setup(tmp_path)
    with TestClient(app) as client:
        rows = {row['id']: row for row in client.get('/api/devices').json()}
    assert rows['2917dbd20f7b5633ba519ca8077600e1']['serial_known'] is True
    assert rows['d956304dff2b56398d1da7d0929d43d1']['serial_known'] is False


def test_web_simulation_prepares_complete_project_but_never_changes_live_project_or_drafts(tmp_path):
    store, app, _, _ = setup(tmp_path)
    before = {p: p.read_bytes() for p in tmp_path.rglob('*.json')}
    with TestClient(app) as client:
        review = preview(client)
        result = execute(client, review)
        assert result.status_code == 200, result.text
        report = result.json()
        assert report['simulated'] and report['verified'] and not report['project_address_updated']
        assert report['project_preview']['objects_remapped'] == 0
        assert execute(client, review).status_code == 409
        assert client.get('/api/devices/2917dbd20f7b5633ba519ca8077600e1').status_code == 200
        assert client.get('/api/devices/1.1.50').status_code == 404
        assert client.get('/api/address-commissioning').json()['pending_jobs'] == []
    assert all(p.read_bytes() == data for p, data in before.items())
    candidate = decode_project(json.loads(next((tmp_path / 'address-jobs').glob('*/project-candidate.json')).read_text()), tmp_path / 'device-profiles')
    assert candidate['devices']['2917dbd20f7b5633ba519ca8077600e1']['individual_address'] == '1.1.50'
    assert '2917dbd20f7b5633ba519ca8077600e1/O-1' in candidate['group_addresses']['1/1/1']['communication_object_ids']
    assert candidate['locations']['Haus']['spaces']['EG']['spaces']['Küche']['devices'] == ['2917dbd20f7b5633ba519ca8077600e1', 'd956304dff2b56398d1da7d0929d43d1']
    assert candidate['topology']['1']['lines']['1']['devices'] == ['2917dbd20f7b5633ba519ca8077600e1', 'd956304dff2b56398d1da7d0929d43d1']
    assert candidate['devices']['d956304dff2b56398d1da7d0929d43d1'] == store.data['devices']['d956304dff2b56398d1da7d0929d43d1']


DEVICE = '2917dbd20f7b5633ba519ca8077600e1'


@pytest.fixture
def committed(tmp_path):
    """A real-mode address change 1.1.1 -> 1.1.50 that went through, with the app still running."""
    store, app, application, snapshot = setup(tmp_path)
    bus = ModelBus()
    app.state.address_commissioning.connected_bus = lambda: bus
    reading = tmp_path / f'device-profiles/acme_a4_{DEVICE}.json'
    original_reading = profile_reading_bytes(reading)
    with TestClient(app) as client:
        response = execute(client, preview(client, mode='real'))
        assert response.status_code == 200, response.text
        yield SimpleNamespace(tmp_path=tmp_path, store=store, client=client, bus=bus, report=response.json(),
                              application=application, snapshot=snapshot, reading=reading, original_reading=original_reading)


def reopened_configuration(committed):
    """The configuration draft of the reopened project, as the next application start sees it."""
    reopened = ProjectStore.open(committed.store.path)
    tmp_path = committed.tmp_path
    cfg = ConfigurationDraft(lambda: ProjectModel(reopened.data), [tmp_path / 'product-data'], tmp_path / 'configuration-draft.json',
                             profiles_directory=tmp_path / 'device-profiles')
    return reopened, cfg


def read_fresh_at_the_new_address(committed, device):
    # This is a newly generated test acquisition, not a rewrite of the old source.
    fresh = copy.deepcopy(committed.snapshot)
    fresh.update(address='1.1.50', finished='2026-11-10T10:00:00+00:00')
    save_reading(committed.tmp_path / 'device-profiles', fresh, committed.application, device=device)


def test_a_real_address_change_writes_once_and_closes_the_job(committed):
    assert committed.report['project_address_updated'] and not committed.report['simulated']
    assert len(committed.bus.adapter.writes) == 1
    assert committed.client.get('/api/address-commissioning').json()['pending_jobs'] == []


def test_a_real_address_change_stores_the_new_address_and_a_backup_of_the_old_project(committed):
    assert (committed.tmp_path / 'backups' / f"project-address-{committed.report['job_id']}.json").exists()
    reopened = ProjectStore.open(committed.store.path)
    assert DEVICE in reopened.data['devices'] and reopened.data['devices'][DEVICE]['individual_address'] == '1.1.50'


def test_a_device_stays_reachable_by_its_permanent_id_after_its_address_changed(committed):
    assert committed.client.get('/api/devices/1.1.50').status_code == 404
    detail = committed.client.get(f'/api/devices/{DEVICE}').json()
    assert all(o['id'].startswith(f'{DEVICE}/') for o in detail['objects'])
    assert detail['knx_identity']['address'] == '1.1.50'


def test_the_next_address_preview_after_a_change_has_the_device_support_verified(committed):
    next_preview = committed.client.post(f'/api/devices/{DEVICE}/individual-address/preview',
                                         json={'target_address': '1.1.51', 'mode': 'real'})
    assert next_preview.status_code == 200
    assert next_preview.json()['device_support_verified'] is True


def test_the_configuration_proposal_is_parked_until_the_new_address_is_read(committed):
    cfg = committed.client.get(f'/api/devices/{DEVICE}/configuration').json()
    assert cfg['pending_address_proposal']['parameters'] == {ENABLE: '1', LIMIT: '-1'}
    assert cfg['proposals'] == {} and not cfg['reading']['available']


@pytest.mark.parametrize('method, path', [
    pytest.param('put', '', id='save'),
    pytest.param('post', '/offline-image', id='offline-image'),
])
def test_a_parked_configuration_proposal_cannot_be_saved_or_built_into_an_offline_image(committed, method, path):
    cfg = committed.client.get(f'/api/devices/{DEVICE}/configuration').json()
    payload = {'fingerprint': cfg['fingerprint'], 'parameters': {ENABLE: '1', LIMIT: '-1'}}
    response = getattr(committed.client, method)(f'/api/devices/{DEVICE}/configuration{path}', json=payload)
    assert response.status_code == 422


def test_the_function_draft_follows_the_device_to_its_new_address(committed):
    plans = committed.client.get('/api/draft').json()
    assert plans[0]['function']['roles']['switch']['objects'] == [
        'd956304dff2b56398d1da7d0929d43d1/O-2', f'{DEVICE}/O-2']
    assert any(c.get('object_id') == f'{DEVICE}/O-2' for c in plans[0]['changes'])


def test_the_old_reading_is_neither_rewritten_nor_rebound_to_the_new_address(committed):
    assert profile_reading_bytes(committed.reading) == committed.original_reading
    assert not (committed.tmp_path / 'device-profiles/1.1.50.json').exists()


def test_the_parked_proposal_survives_reopening_the_project(committed):
    _, cfg = reopened_configuration(committed)
    assert cfg.rebase() == [] and cfg.describe(DEVICE)['pending_address_proposal']


def test_a_fresh_reading_at_the_new_address_revalidates_the_parked_proposal(committed):
    reopened, cfg = reopened_configuration(committed)
    read_fresh_at_the_new_address(committed, reopened.data['devices'][DEVICE])
    assert cfg.rebase() == []
    validated = cfg.describe(DEVICE)
    assert validated['proposals'] == {ENABLE: '1', LIMIT: '-1'}
    assert validated['pending_address_proposal'] is None and validated['reading']['complete']


def test_a_fresh_reading_at_the_new_address_archives_the_old_reading_in_the_history(committed):
    reopened, _ = reopened_configuration(committed)
    read_fresh_at_the_new_address(committed, reopened.data['devices'][DEVICE])
    assert any(p.read_bytes() == committed.original_reading
               for p in (committed.tmp_path / 'device-readings' / 'history').glob('*.json'))


def rename_the_device(client, app, tmp_path, review):
    assert client.patch('/api/devices/2917dbd20f7b5633ba519ca8077600e1', json={'name': 'Renamed'}).status_code == 200


def delete_the_configuration_draft(client, app, tmp_path, review):
    assert client.delete('/api/configuration-draft/2917dbd20f7b5633ba519ca8077600e1').status_code == 204


def touch_the_reading(client, app, tmp_path, review):
    touch_reading(tmp_path / 'device-profiles/acme_a4_2917dbd20f7b5633ba519ca8077600e1.json')


def expire_the_review(client, app, tmp_path, review):
    app.state.address_commissioning.reviews[review['review_token']]['expires'] = 0


@pytest.mark.parametrize('change', [
    pytest.param(rename_the_device, id='project'),
    pytest.param(delete_the_configuration_draft, id='configuration'),
    pytest.param(touch_the_reading, id='reading'),
    pytest.param(expire_the_review, id='expired'),
])
def test_review_cannot_execute_after_its_basis_changed(tmp_path, change):
    store, app, _, _ = setup(tmp_path)
    with TestClient(app) as client:
        review = preview(client)
        change(client, app, tmp_path, review)
        assert execute(client, review).status_code == 409
        assert not (tmp_path / 'address-jobs').exists()


@pytest.mark.parametrize('request_changes, status', [
    pytest.param({'json': {'target_address': '1.1.50', 'mode': 'real'}}, 422, id='real-mode-without-a-bus'),
    pytest.param({'json': {'target_address': '1.1.50'}, 'headers': {'origin': 'https://foreign.example'}}, 403, id='foreign-origin'),
    pytest.param({'json': {'target_address': '1.1.14'}}, 422, id='target-in-the-house-exclusion-list'),
])
def test_a_refused_preview_opens_no_job(tmp_path, request_changes, status):
    _, app, _, _ = setup(tmp_path)
    with TestClient(app) as client:
        response = client.post('/api/devices/2917dbd20f7b5633ba519ca8077600e1/individual-address/preview', **request_changes)
        assert response.status_code == status
        assert not (tmp_path / 'address-jobs').exists()


def test_an_execution_without_explicit_confirmation_is_refused(tmp_path):
    _, app, _, _ = setup(tmp_path)
    with TestClient(app) as client:
        assert execute(client, preview(client), confirmed=False).status_code == 409
        assert not (tmp_path / 'address-jobs').exists()


def test_a_review_is_consumed_by_a_refused_confirmation(tmp_path):
    _, app, _, _ = setup(tmp_path)
    with TestClient(app) as client:
        review = preview(client)
        assert execute(client, review, confirmed=False).status_code == 409
        assert execute(client, review).status_code == 409
        assert not (tmp_path / 'address-jobs').exists()


def test_same_address_web_operation_does_not_change_project_or_claim_a_write(tmp_path):
    store, app, _, _ = setup(tmp_path)
    original = store.path.read_bytes()
    with TestClient(app) as client:
        report = execute(client, preview(client, target='1.1.1')).json()
        assert report['status'] == 'already_at_target' and not report['write_attempted']
    assert store.path.read_bytes() == original


def test_lost_confirmation_is_resolved_by_reading_without_replaying_write(tmp_path):
    _, app, _, _ = setup(tmp_path)
    bus = ModelBus(lose_ack=True)
    app.state.address_commissioning.connected_bus = lambda: bus
    with TestClient(app) as client:
        review = preview(client, mode='real')
        assert execute(client, review).status_code == 409
        jobs = client.get('/api/address-commissioning').json()['pending_jobs']
        assert len(jobs) == 1 and jobs[0]['status'] == 'delivery_unknown'
        assert client.patch('/api/devices/2917dbd20f7b5633ba519ca8077600e1', json={'name': 'Blocked'}).status_code == 409
        assert client.delete('/api/configuration-draft/2917dbd20f7b5633ba519ca8077600e1').status_code == 409
        assert client.post('/api/devices/2917dbd20f7b5633ba519ca8077600e1/individual-address/preview',
            json={'target_address': '1.1.51'}).status_code == 409
        recovered = client.post('/api/address-commissioning/' + jobs[0]['job_id'] + '/recover', json={})
        assert recovered.status_code == 200, recovered.text
        assert recovered.json()['project_address_updated']
        assert client.get('/api/devices/2917dbd20f7b5633ba519ca8077600e1').status_code == 200
        assert len(bus.adapter.writes) == 1


def test_project_transfer_failure_can_be_recovered_after_application_restart(tmp_path, monkeypatch):
    import knxplain.storage.atomic as module
    store, app, _, _ = setup(tmp_path)
    bus = ModelBus()
    app.state.address_commissioning.connected_bus = lambda: bus
    original_write = module.durable_write
    def fail_on_config(path, raw):
        if path == tmp_path / 'configuration-draft.json':
            raise OSError('disk failure')
        return original_write(path, raw)
    with TestClient(app) as client:
        review = preview(client, mode='real')
        with monkeypatch.context() as context:
            context.setattr(module, 'durable_write', fail_on_config)
            assert execute(client, review).status_code == 409
        jobs = client.get('/api/address-commissioning').json()['pending_jobs']
        assert len(jobs) == 1
    # Startup must not discard an old-key draft while a roll-forward is pending.
    reopened = create_app(store=ProjectStore.open(store.path), products=[tmp_path / 'product-data'], draft_path=tmp_path / 'draft.json',
                          configuration_path=tmp_path / 'configuration-draft.json')
    with TestClient(reopened) as client:
        result = client.post('/api/address-commissioning/' + jobs[0]['job_id'] + '/recover', json={})
        assert result.status_code == 200, result.text
        assert result.json()['project_address_updated']
        assert client.get('/api/devices/2917dbd20f7b5633ba519ca8077600e1/configuration').json()['pending_address_proposal']
    assert len(bus.adapter.writes) == 1


def test_simulated_report_cannot_be_promoted_to_a_real_project_write(tmp_path):
    store, app, _, _ = setup(tmp_path)
    with TestClient(app) as client:
        report = execute(client, preview(client)).json()
        with pytest.raises(ValueError):
            readdress_project(store.data, report)
        assert client.post('/api/address-commissioning/' + report['job_id'] + '/recover', json={}).status_code == 409


@pytest.fixture
def prepared_transaction(tmp_path):
    """A prepared two-file transaction: `a` exists with 'old', `b` is new."""
    a, b = tmp_path / 'a.json', tmp_path / 'b.json'
    a.write_text('old')
    transaction = ProjectTransaction(tmp_path / 'job', [a, b])
    transaction.prepare({a: b'new', b: b'another'})
    return transaction, a, b


def test_transaction_recovery_rejects_an_external_change_of_a_project_file(tmp_path, prepared_transaction):
    transaction, a, b = prepared_transaction
    a.write_text('outside edit')
    with pytest.raises(ValueError) as error:
        transaction.commit()
    assert own_text(error.value.args[0]) == 'A project file was changed outside the address job.'
    assert a.read_text() == 'outside edit' and not b.exists()


def test_transaction_recovery_rejects_tampered_staging(tmp_path, prepared_transaction):
    transaction, a, b = prepared_transaction
    (tmp_path / 'job/after-0.json').write_text('tampered')
    with pytest.raises(ValueError) as error:
        transaction.commit()
    assert own_text(error.value.args[0]) == 'The prepared project file was changed.'
    assert a.read_text() == 'old' and not b.exists()


def test_an_uncertain_result_cannot_be_taken_into_the_project(tmp_path):
    store, app, _, _ = setup(tmp_path)
    with TestClient(app) as client:
        report = execute(client, preview(client)).json()
    with pytest.raises(ValueError) as error:
        readdress_project(store.data, dict(report, status='delivery_unknown'), simulated=True)
    assert own_text(error.value.args[0]) == 'Only a confirmed address change may be taken into the project.'


def test_an_address_based_draft_key_is_rejected():
    with pytest.raises(ValueError) as error:
        pending_configuration({'1.1.1': {}}, '1.1.1', '1.1.50')
    assert own_text(error.value.args[0]) == 'A permanent device identifier is expected; individual addresses are not identifiers.'


def test_real_cli_uses_shared_project_publication_instead_of_leaving_old_project_address(tmp_path, monkeypatch):
    import xknx
    from commissioning.test_serial_address import cli_module
    store, _, _, _ = setup(tmp_path)
    module = cli_module()
    plan = module.project_plan(store.data, '2917dbd20f7b5633ba519ca8077600e1', '1.1.50', '127.0.0.1', '0.0.240')
    bus = ModelBus()
    class Tunnel:
        async def __aenter__(self):
            from xknx.telegram import IndividualAddress
            self.current_address = IndividualAddress('0.0.240')
            return self
        async def __aexit__(self, *args):
            return False
    monkeypatch.setattr(xknx, 'XKNX', lambda **kwargs: Tunnel())
    monkeypatch.setattr(module, 'XknxAddressAdapter', lambda x, p: bus.address_adapter(p))
    args = SimpleNamespace(project=store.path, simulate=False, approve_plan=plan.digest)
    journal = module.Journal(tmp_path / 'cli-output')
    report = asyncio.run(module.execute(args, plan, journal))
    assert report['project_address_updated'] and len(bus.adapter.writes) == 1
    assert ProjectStore.open(store.path).data['devices']['2917dbd20f7b5633ba519ca8077600e1']['individual_address'] == '1.1.50'
    canonical = tmp_path / 'address-jobs' / report['job_id'] / 'report.json'
    assert canonical.exists() and json.loads(canonical.read_text())['project_address_updated']


def serial_binding_app(tmp_path, monkeypatch, *, reported_serial):
    import knxplain.web.app as module
    from knxplain.web.routes import devices as devices_routes
    store, _, _, snapshot = setup(tmp_path)
    bus = ModelBus()
    bus.connected = True
    bus.management = object()
    bus.set_group_address_dpts = lambda mapping: None
    async def start(stack, gateway, ctx, hub, state, controls):
        state['bus'] = bus
    monkeypatch.setattr(module, '_start_bus', start)
    calls = []
    async def serial(management, address, *, expected_mask, expected_program):
        calls.append('serial')
        assert address == '1.1.50' and expected_mask == 0x705
        assert expected_program == {'manufacturer': 1, 'number': 1, 'version': 16}
        result = await bus.adapter.identity(address)
        result['serial_number'] = reported_serial
        return result
    async def capture(management, address, application, checksum):
        calls.append('capture')
        fresh = copy.deepcopy(snapshot)
        fresh.update(address=address, finished='2026-11-10T10:00:00+00:00')
        return fresh
    monkeypatch.setattr(devices_routes, 'read_serial_identity', serial)
    monkeypatch.setattr(devices_routes, 'read_configuration', capture)
    app = create_app(store=store, gateway_ip='127.0.0.1', products=[tmp_path / 'product-data'],
        draft_path=tmp_path / 'draft.json', configuration_path=tmp_path / 'configuration-draft.json')
    return app, calls


def read_after_address_change(client):
    assert execute(client, preview(client, mode='real')).status_code == 200
    cfg = client.get('/api/devices/2917dbd20f7b5633ba519ca8077600e1/configuration').json()
    return client.post('/api/devices/2917dbd20f7b5633ba519ca8077600e1/configuration/read', json={'fingerprint': cfg['fingerprint']})


def test_new_capture_with_the_right_serial_reactivates_old_intentions(tmp_path, monkeypatch):
    app, calls = serial_binding_app(tmp_path, monkeypatch, reported_serial='000112345678')
    with TestClient(app) as client:
        response = read_after_address_change(client)
        assert response.status_code == 200, response.text
        assert calls == ['serial', 'capture', 'serial']
        result = response.json()['configuration']
        assert result['pending_address_proposal'] is None
        assert result['proposals'] == {ENABLE: '1', LIMIT: '-1'}


def test_new_capture_with_a_wrong_serial_is_refused_before_any_capture(tmp_path, monkeypatch):
    app, calls = serial_binding_app(tmp_path, monkeypatch, reported_serial='000100000001')
    with TestClient(app) as client:
        response = read_after_address_change(client)
        assert response.status_code == 422
        assert calls == ['serial']
        assert not (tmp_path / 'device-profiles/1.1.50.json').exists()
        assert client.get('/api/devices/2917dbd20f7b5633ba519ca8077600e1/configuration').json()['pending_address_proposal']


def test_reconnect_invalidates_real_review_even_if_tunnel_address_stays_the_same(tmp_path):
    _, app, _, _ = setup(tmp_path)
    bus = ModelBus()
    app.state.address_commissioning.connected_bus = lambda: bus
    with TestClient(app) as client:
        review = preview(client, mode='real')
        bus.connection_epoch = 'fixture-session-2'
        assert execute(client, review).status_code == 409
        assert bus.adapter is None
        assert not (tmp_path / 'address-jobs').exists()


def test_unknown_delivery_that_remained_at_original_address_is_resolved_without_any_replay(tmp_path):
    store, app, _, _ = setup(tmp_path)
    bus = ModelBus()
    service = app.state.address_commissioning
    service.connected_bus = lambda: bus
    with TestClient(app) as client:
        review = preview(client, mode='real')
        plan = AddressPlan(**review['plan'])
        adapter = bus.address_adapter(plan)
        calls = []
        async def not_delivered():
            calls.append('write')
            raise TimeoutError('send failed before delivery was known')
        adapter.write = not_delivered
        original_project = store.path.read_bytes()
        assert execute(client, review).status_code == 409
        job = client.get('/api/address-commissioning').json()['pending_jobs'][0]
        result = client.post('/api/address-commissioning/' + job['job_id'] + '/recover', json={})
        assert result.status_code == 200, result.text
        assert result.json()['status'] == 'confirmed_at_original_address'
        assert not result.json()['project_address_updated']
        assert store.path.read_bytes() == original_project
        assert calls == ['write']
        assert client.get('/api/address-commissioning').json()['pending_jobs'] == []
