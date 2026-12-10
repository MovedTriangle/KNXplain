from fixture_data import current_fixture_archive, current_project
from device_fixtures import key as device_key, reading_filename
from device_fixtures import reading_device
from device_fixtures import profile_reading_bytes
"""Programming HTTP lifecycle and interrupted-device reconciliation, no real sockets."""
from fixture_data import fixture_path
import asyncio
import copy
import io
import json
from pathlib import Path
import time
import zipfile

import pytest
from fastapi.testclient import TestClient
from knxplain.web.app import create_app
from knxplain.configuration.reader import save_reading
from knxplain.programming.adapter.system7 import RealSystem7Execution
from knxplain.programming.virtual import VirtualProgrammingBackend
from knxplain.projects.format import read_project
from knxplain.projects.storage import ProjectStore

pytestmark = pytest.mark.e2e

LED ='M-0083_A-006E-43-AEDC_P-63_R-1172'  # the LED parameter of the MDT actuator that the real tests use


def setup(tmp_path):
    raw = current_fixture_archive(fixture_path('archives/led-parameter-write/corrected-task-candidate.zip')).read_bytes()
    context = RealSystem7Execution(raw)
    application, image = context.source()
    (tmp_path / 'product-data').mkdir(exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        (tmp_path / 'product-data' / 'device.knxprod').write_bytes(archive.read('product.knxprod'))
    store = ProjectStore.create(tmp_path / 'project.json', current_project(), 'Programming test')
    save_reading(tmp_path / 'device-profiles', image['source_snapshot'], application, device=reading_device(image['source_snapshot']))
    app = create_app(store=store, products=[tmp_path], draft_path=tmp_path / 'draft.json',
                     configuration_path=tmp_path / 'configuration-draft.json')
    return app, store


class ContractBus:
    connected = True
    connection_epoch = 'programming-fixture-epoch'
    gateway_endpoint = {'host': '127.0.0.1', 'port': 3671, 'transport': 'TUNNELING'}
    individual_address = '1.1.255'

    def __init__(self, *, lose_result=False):
        self.backend = None
        self.lose_result = lose_result
        self.executions = 0

    def programming_backend(self, context):
        if self.backend is None:
            bus = self
            class Contract(VirtualProgrammingBackend):
                # Exercise real publication with a socket-free injected bus contract.
                simulated = False
                async def execute(self, context, journal):
                    bus.executions += 1
                    outcome = await super().execute(context, journal)
                    if bus.lose_result:
                        raise TimeoutError('result lost after device completion')
                    return outcome
            self.backend = Contract(context)
        return self.backend


def prepare(client, *, mode='simulation', value='192'):
    data = client.get('/api/devices/e853ca55d7c359e0963e1b093bc4ecef/configuration').json()
    response = client.post('/api/devices/e853ca55d7c359e0963e1b093bc4ecef/programming/preview', json={
        'fingerprint': data['fingerprint'], 'parameters': {LED: value}, 'mode': mode})
    assert response.status_code == 200, response.text
    return response.json()


def execute(client, review, **changes):
    return client.post('/api/devices/e853ca55d7c359e0963e1b093bc4ecef/programming/execute', json={
        'review_token': review['review_token'], 'approval_digest': review['approval_digest'],
        'confirmed': True, **changes})


def finished(client, job_id):
    for _ in range(1600):
        r = client.get('/api/programming/' + job_id).json()
        # device_verified is also an end state, but a real job passes it on its way to publish and completed
        if r['status'] not in {'queued', 'reading_before', 'programming', 'reading_after', 'resolving', 'device_verified'}:
            return r
        time.sleep(.01)
    raise AssertionError(r)


def test_web_simulation_uses_common_workflow_but_never_changes_native_files(tmp_path):
    app, store = setup(tmp_path)
    reading = tmp_path / 'device-profiles/mdt_technologies_scn_bwm55_02_e853ca55d7c359e0963e1b093bc4ecef.json'
    original = profile_reading_bytes(reading)
    with TestClient(app) as client:
        review = prepare(client)
        assert review['completion_restart'] and not review['address_change']
        response = execute(client, review)
        assert response.status_code == 202, response.text
        r = finished(client, response.json()['job_id'])
        assert r['status'] == 'simulation_completed' and r['success']
        assert r['simulated'] and not r['hardware_verified'] and not r['written']
        assert not r['local_published'] and profile_reading_bytes(reading) == original
        assert execute(client, review).status_code == 409


def test_programming_keeps_the_preview_language_when_reopening_the_archive(tmp_path, monkeypatch):
    from knxplain.i18n import language
    from knxplain.programming import service

    app, _ = setup(tmp_path)
    context_for = service.context_for

    def english_context(*args, **kwargs):
        assert language() == 'en'
        return context_for(*args, **kwargs)

    monkeypatch.setattr(service, 'context_for', english_context)
    with TestClient(app) as client:
        client.params = {'language': 'en'}
        review = prepare(client)
        client.params = {}
        response = execute(client, review)
        assert response.status_code == 202, response.text
        report = finished(client, response.json()['job_id'])
        assert report['status'] == 'simulation_completed', report


@pytest.mark.reading_age
def test_a_real_preview_from_a_reading_older_than_24_hours_is_refused(tmp_path):
    app, _ = setup(tmp_path)
    app.state.programming.connected_bus = lambda: ContractBus()
    device = 'e853ca55d7c359e0963e1b093bc4ecef'
    with TestClient(app) as client:
        data = client.get(f'/api/devices/{device}/configuration').json()
        response = client.post(f'/api/devices/{device}/programming/preview', json={
            'fingerprint': data['fingerprint'], 'parameters': {LED: '192'}, 'mode': 'real'})
        assert response.status_code == 422 and 'älter als 24 Stunden' in response.json()['detail']


def test_real_contract_publishes_full_reading_and_removes_only_fulfilled_draft(tmp_path):
    app, store = setup(tmp_path)
    service = app.state.programming
    bus = ContractBus()
    service.connected_bus = lambda: bus
    before = json.loads(store.path.read_text())
    with TestClient(app) as client:
        data = client.get('/api/devices/e853ca55d7c359e0963e1b093bc4ecef/configuration').json()
        assert client.put('/api/devices/e853ca55d7c359e0963e1b093bc4ecef/configuration', json={
            'fingerprint': data['fingerprint'], 'parameters': {LED: '192'}}).status_code == 200
        review = prepare(client, mode='real')
        r = finished(client, execute(client, review).json()['job_id'])
        assert r['status'] == 'completed' and r['hardware_verified'] and r['local_published'], r
        record = json.loads((tmp_path / 'device-profiles/mdt_technologies_scn_bwm55_02_e853ca55d7c359e0963e1b093bc4ecef.json').read_text())
        assert isinstance(record['reading']['snapshot'], dict) and 'decoded' not in record['reading']
        current = client.get('/api/devices/e853ca55d7c359e0963e1b093bc4ecef/configuration').json()
        assert current['device_profile'] and next(p for p in current['parameters'] if p['id'] == LED)['device_value'] == '192'
        assert client.get('/api/devices/e853ca55d7c359e0963e1b093bc4ecef/configuration').json()['proposals'] == {}
    # The reading is the device's new state: only the project history changes (flags live in the device profile).
    after = json.loads(store.path.read_text())
    assert after.pop('metadata') | {'history': None, 'modified': None} == before.pop('metadata') | {'history': None, 'modified': None}
    assert after == before  # everything else, links and group addresses included, stays as it was
    after = json.loads(store.path.read_text())
    assert after['metadata']['history'][-1]['action'] == 'reading_reconcile' and bus.executions == 1


def test_lost_result_is_resolved_by_reading_without_a_second_execution(tmp_path):
    app, store = setup(tmp_path)
    bus = ContractBus(lose_result=True)
    app.state.programming.connected_bus = lambda: bus
    with TestClient(app) as client:
        review = prepare(client, mode='real')
        job_id = execute(client, review).json()['job_id']
        r = finished(client, job_id)
        assert r['status'] == 'delivery_unknown' and r['write_attempted'] and r['state_uncertain'], r
        assert client.post('/api/devices/e853ca55d7c359e0963e1b093bc4ecef/configuration/read', json={'fingerprint':'x'}).status_code == 409
        assert client.post('/api/programming/' + job_id + '/recover').status_code == 202
        r = finished(client, job_id)
        assert r['status'] == 'completed' and r['actual_values'] == {LED: '192'}, r
        assert bus.executions == 1


def reconnect(bus, tmp_path):
    bus.connection_epoch = 'reconnected'


def replace_draft(bus, tmp_path):
    (tmp_path / 'draft.json').write_text('{}')


def keep_everything(bus, tmp_path):
    pass


@pytest.mark.parametrize('request_changes,stale', [
    pytest.param(dict(confirmed=False), keep_everything, id='confirmed'),
    pytest.param(dict(approval_digest='wrong'), keep_everything, id='digest'),
    pytest.param({}, replace_draft, id='file'),
    pytest.param({}, reconnect, id='epoch')])
def test_stale_or_unconfirmed_reviews_do_not_start_a_job(tmp_path, request_changes, stale):
    app, _ = setup(tmp_path)
    bus = ContractBus()
    app.state.programming.connected_bus = lambda: bus
    with TestClient(app) as client:
        review = prepare(client, mode='real')
        stale(bus, tmp_path)
        assert execute(client, review, **request_changes).status_code == 409
        assert app.state.programming.jobs() == [] and bus.executions == 0


def test_a_confirmation_from_a_foreign_origin_is_rejected(tmp_path):
    app, _ = setup(tmp_path)
    with TestClient(app) as client:
        review = prepare(client)
        r = client.post('/api/devices/e853ca55d7c359e0963e1b093bc4ecef/programming/execute', headers={'Origin':'http://foreign.invalid'},
            json={'review_token':review['review_token'],'approval_digest':review['approval_digest'],'confirmed':True})
        assert r.status_code == 403


def test_an_unknown_job_id_is_not_found(tmp_path):
    app, _ = setup(tmp_path)
    with TestClient(app) as client:
        assert client.get('/api/programming/not-a-job').status_code == 404


def test_interrupted_local_publication_rolls_forward_without_a_bus_or_new_write(tmp_path, monkeypatch):
    from knxplain.storage.atomic import ProjectTransaction, durable_write
    app, _ = setup(tmp_path)
    bus = ContractBus()
    app.state.programming.connected_bus = lambda: bus
    original = ProjectTransaction.commit
    failed = False
    def crash(self):
        nonlocal failed
        if not failed:
            failed = True
            manifest = json.loads(self.path.read_text())
            first = manifest['entries'][0]
            durable_write(Path(first['target']), (self.folder / first['stage']).read_bytes())
            raise OSError('crash between local replacements')
        return original(self)
    monkeypatch.setattr(ProjectTransaction, 'commit', crash)
    with TestClient(app) as client:
        review = prepare(client, mode='real')
        job_id = execute(client, review).json()['job_id']
        r = finished(client, job_id)
        assert r['status'] == 'local_pending' and r['hardware_verified'], r
        app.state.programming.connected_bus = lambda: None
        # Product changes must also block roll-forward after a partial commit.
        source = json.loads((app.state.programming.folder(job_id) / 'source.json').read_text())
        product = next(Path(path) for path in source['basis'] if path.endswith('.knxprod'))
        original_product = product.read_bytes()
        product.write_bytes(original_product + b'external-change')
        assert client.post('/api/programming/' + job_id + '/recover').status_code == 202
        assert finished(client, job_id)['status'] == 'local_pending'
        product.write_bytes(original_product)
        assert client.post('/api/programming/' + job_id + '/recover').status_code == 202
        r = finished(client, job_id)
        assert r['status'] == 'completed' and r['local_published'], r
        assert bus.executions == 1
        assert client.get('/api/devices/e853ca55d7c359e0963e1b093bc4ecef/configuration').json()['reading']['available']


def test_error_load_state_remains_blocked_after_read_only_resolution(tmp_path):
    app, _ = setup(tmp_path)
    bus = ContractBus()
    original_factory = bus.programming_backend
    def factory(ctx):
        backend = original_factory(ctx)
        if not hasattr(backend, 'injected_error'):
            backend.injected_error = True
            execute_once = backend.execute
            async def fail(context, journal):
                await execute_once(context, journal)
                backend.xknx.device.states[3] = 3
                raise TimeoutError('device reports error after delivery')
            backend.execute = fail
        return backend
    bus.programming_backend = factory
    app.state.programming.connected_bus = lambda: bus
    with TestClient(app) as client:
        job_id = execute(client, prepare(client, mode='real')).json()['job_id']
        assert finished(client, job_id)['status'] == 'delivery_unknown'
        assert client.post('/api/programming/' + job_id + '/recover').status_code == 202
        r = finished(client, job_id)
        assert r['status'] == 'delivery_unknown' and r['state_uncertain'] and not r['hardware_verified'], r
        assert client.get('/api/programming').json()['pending_jobs']
        assert bus.executions == 1


def test_durable_intent_wins_over_stale_report_after_restart(tmp_path):
    app, _ = setup(tmp_path)
    bus = ContractBus(lose_result=True)
    service = app.state.programming
    service.connected_bus = lambda: bus
    with TestClient(app) as client:
        job_id = execute(client, prepare(client, mode='real')).json()['job_id']
        assert finished(client, job_id)['status'] == 'delivery_unknown'
        path = service.folder(job_id) / 'report.json'
        stale = json.loads(path.read_text())
        stale.update(write_attempted=False, status='failed_before_write')
        path.write_text(json.dumps(stale))
        observed = client.get('/api/programming/' + job_id).json()
        assert observed['write_attempted'] and observed['status'] == 'delivery_unknown'
        assert client.post('/api/programming/' + job_id + '/recover').status_code == 202
        assert finished(client, job_id)['status'] == 'completed'
        assert bus.executions == 1


def test_virtual_peer_reproduces_the_observed_mdt_task_identity_completion_error():
    from xknx.telegram import IndividualAddress, apci
    from knxplain.programming.job import context_for
    from knxplain.programming.virtual import VirtualProgrammingTunnel
    raw = current_fixture_archive(fixture_path('archives/led-parameter-write/corrected-task-candidate.zip')).read_bytes()
    ctx = context_for(raw, {LED:'192'}, '00837b821459')
    tunnel = VirtualProgrammingTunnel(ctx)
    async def scenario():
        async with tunnel.connection(IndividualAddress('1.1.10')):
            async def control(data):
                reply = await tunnel.request(apci.PropertyValueWrite(object_index=3,property_id=5,
                    start_index=1,count=1,data=bytes.fromhex(data)))
                return reply.payload.data
            assert await control('04000000000000000000') == b'\0'
            assert await control('01000000000000000000') == b'\2'
            assert await control('030244000100020000ff') == b'\2'
            assert await control('02000000000000000000') == b'\3'
    asyncio.run(scenario())


def test_verified_bytes_without_restart_dispatch_remain_an_incomplete_job(tmp_path):
    app, _ = setup(tmp_path)
    bus = ContractBus()
    original_factory = bus.programming_backend
    def factory(ctx):
        backend = original_factory(ctx)
        if not hasattr(backend, 'injected_stop'):
            backend.injected_stop = True
            execute_once = backend.execute
            async def stop(context, journal):
                def before_restart(audit):
                    if audit['restart_attempted']:
                        raise TimeoutError('stop before restart dispatch')
                    journal(audit)
                return await execute_once(context, before_restart)
            backend.execute = stop
        return backend
    bus.programming_backend = factory
    app.state.programming.connected_bus = lambda: bus
    reading = tmp_path / 'device-profiles/mdt_technologies_scn_bwm55_02_e853ca55d7c359e0963e1b093bc4ecef.json'
    original_reading = profile_reading_bytes(reading)
    with TestClient(app) as client:
        job_id = execute(client, prepare(client, mode='real')).json()['job_id']
        assert finished(client, job_id)['status'] == 'delivery_unknown'
        assert client.post('/api/programming/' + job_id + '/recover').status_code == 202
        r = finished(client, job_id)
        assert r['status'] == 'completion_pending' and r['content_verified'] and not r['success'], r
        assert not r['hardware_verified'] and not r['local_published']
        assert bus.executions == 1 and profile_reading_bytes(reading) == original_reading
        assert client.get('/api/programming').json()['pending_jobs']
