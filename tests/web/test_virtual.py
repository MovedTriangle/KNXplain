"""The separate server of the virtual device: read, preview, execute and reset against a local model only."""
import asyncio
import functools
import io
import json
import shutil
import tempfile
import zipfile
from pathlib import Path

import httpx2 as httpx
import pytest
from fastapi.testclient import TestClient

from knxplain import i18n
from knxplain.i18n import set_language
from knxplain.simulation.virtual_device import PROFILE, VirtualDevice, VirtualFault
from knxplain.web import virtual as virtual_module
from knxplain.web.virtual import create_virtual_app
from web.app_data import isolation  # noqa: F401

LINK = [[1, '0/0/2']]
FOREIGN = [(('origin', 'http://evil.invalid'),), (('origin', 'https://testserver'),), (('origin', 'null'),),
           (('sec-fetch-site', 'cross-site'),), (('origin', 'http://testserver'), ('sec-fetch-site', 'cross-site'))]
FOREIGN_IDS = ['host', 'scheme', 'null', 'cross site', 'own origin cross site']


class Server:
    def __init__(self, workspace):
        self.workspace = workspace
        self.app = create_virtual_app(workspace)
        self.client = TestClient(self.app)

    def status(self):
        answer = self.client.get('/api/virtual/configuration')
        assert answer.status_code == 200, answer.text
        return answer.json()

    def fingerprint(self):
        return self.status()['configuration']['fingerprint']

    def post(self, action, headers=(), **body):
        return self.client.post(f'/api/virtual/{action}', json=body, headers=dict(headers))

    def read(self):
        answer = self.post('read', fingerprint=self.fingerprint())
        assert answer.status_code == 200, answer.text
        return answer.json()

    def preview(self, parameters=(('mode', '2'),), **body):
        answer = self.post('preview', fingerprint=self.fingerprint(), parameters=dict(parameters), **body)
        assert answer.status_code == 200, answer.text
        return answer.json()

    def approve(self, review, headers=(), **changes):
        body = {'fingerprint': review['fingerprint'], 'candidate_id': review['candidate_id'],
                'image_sha256': review['image_sha256'], **changes}
        return self.post('execute', headers, **body)

    def device(self):
        return (self.workspace / 'virtual-device.json').read_bytes()

    def attempts(self):
        return sorted(path.name for path in (self.workspace / 'attempts').glob('*'))


@pytest.fixture
def server(tmp_path):
    return Server(tmp_path / 'workspace')


@functools.cache
def read_workspace():
    """The files of a workspace after one reading, built once. Each test gets its own copy and its own app."""
    folder = Path(tempfile.mkdtemp(prefix='knxplain-virtual-'))
    Server(folder).read()
    files = tuple((str(path.relative_to(folder)), path.read_bytes()) for path in folder.rglob('*') if path.is_file())
    shutil.rmtree(folder)
    return files


@pytest.fixture
def ready(tmp_path):
    workspace = tmp_path / 'workspace'
    for name, content in read_workspace():
        (workspace / name).parent.mkdir(parents=True, exist_ok=True)
        (workspace / name).write_bytes(content)
    return Server(workspace)


def detail(answer, status):
    assert answer.status_code == status, answer.text
    return answer.json()['detail']


def in_german(text):
    return text in i18n.catalog('de').values()


class TestCreate:
    def test_the_workspace_is_made_with_its_parents_and_reused(self, tmp_path):
        first = Server(tmp_path / 'a' / 'b')
        first.read()

        second = create_virtual_app(str(tmp_path / 'a' / 'b'))

        assert second.state.device_path == tmp_path / 'a' / 'b' / 'virtual-device.json'
        assert first.device() == second.state.device_path.read_bytes()

    def test_the_app_starts_without_a_candidate_or_report(self, server):
        state = server.app.state

        assert server.app.title == 'KNXplain virtual configuration'
        assert (state.pending, state.last_report) == (None, None)
        assert (state.faults, state.transport_faults, state.request_timeout) == ((), (), .25)
        assert state.device_path.is_file()

    @pytest.mark.parametrize('host, status', [
        ('127.0.0.1', 200), ('localhost', 200), ('[::1]', 200), ('testserver', 200), ('evil.invalid', 400),
    ], ids=['ipv4', 'name', 'ipv6', 'test client', 'foreign'])
    def test_only_local_host_names_are_answered(self, server, host, status):
        assert server.client.get('/virtual.js', headers={'host': host}).status_code == status


class TestPages:
    @pytest.mark.parametrize('path, name, kind', [
        ('/', 'virtual.html', 'text/html'), ('/virtual.js', 'virtual.js', 'text/javascript'),
        ('/translate.js', 'translate.js', 'text/javascript'),
    ], ids=['page', 'script', 'translate'])
    def test_the_files_of_the_package_are_served(self, server, path, name, kind):
        answer = server.client.get(path)

        assert answer.status_code == 200 and answer.headers['content-type'].startswith(kind)
        assert answer.content == (virtual_module.Path(virtual_module.__file__).parent / 'static' / name).read_bytes()

    def test_the_language_script_is_served(self, server):
        assert b'KNXPLAIN_I18N' in server.client.get('/i18n.js').content


class TestStatus:
    def test_it_is_a_simulation_with_nothing_written(self, server):
        status = server.status()

        assert {key: value for key, value in status.items() if key != 'configuration'} == {
            'simulation_only': True, 'profile_sha256': PROFILE, 'download_modes': ['full', 'par', 'grp', 'par,grp'],
            'hardware_verified': False, 'written': False, 'download_ready': False, 'restore_ready': False,
            'report': None}
        assert status['configuration']['reading']['available'] is False

    def test_a_reading_of_the_current_device_state_is_available(self, server):
        configuration = server.read()['configuration']

        assert configuration['reading']['available'] is True and configuration['reading']['complete'] is True
        assert configuration['device_values_known'] is True

    @pytest.mark.parametrize('key, value', [('revision', 7), ('epoch', 'f' * 32)], ids=['revision', 'epoch'])
    def test_a_device_that_changed_makes_the_reading_stale(self, ready, key, value):
        path = ready.workspace / 'virtual-device.json'
        state = json.loads(path.read_text())
        state[key] = value
        path.write_text(json.dumps(state))

        configuration = ready.status()['configuration']

        assert configuration['reading']['available'] is False and configuration['reading']['stale'] is True
        assert configuration['device_values_known'] is False


class TestRead:
    def test_a_reading_without_the_model_context_is_stale(self, server, monkeypatch):
        capture = virtual_module.capture

        async def bare(device):
            snapshot = await capture(device)
            del snapshot['virtual_context']
            return snapshot

        monkeypatch.setattr(virtual_module, 'capture', bare)

        configuration = server.read()['configuration']

        assert configuration['reading']['stale'] is True and configuration['device_values_known'] is False

    def test_it_drops_the_candidate(self, ready):
        ready.preview()

        ready.read()

        assert ready.app.state.pending is None

    def test_an_old_fingerprint_reads_nothing(self, ready):
        pending = ready.preview()

        answer = ready.post('read', fingerprint='0' * 64)

        assert detail(answer, 422)
        assert ready.app.state.pending['id'] == pending['candidate_id']

    @pytest.mark.parametrize('body', [{}, {'fingerprint': 1}, {'fingerprint': 'x', 'extra': 1}],
                             ids=['missing', 'number', 'extra'])
    def test_only_a_fingerprint_is_accepted(self, server, body):
        assert server.client.post('/api/virtual/read', json=body).status_code == 422


class TestGuards:
    @pytest.mark.parametrize('headers', FOREIGN, ids=FOREIGN_IDS)
    def test_another_website_is_refused(self, ready, headers):
        device = ready.device()
        set_language('de')

        answer = ready.post('reset', headers, fingerprint=ready.fingerprint())

        assert detail(answer, 403) and ready.device() == device

    @pytest.mark.parametrize('action', ['read', 'preview', 'execute'])
    def test_every_action_checks_the_website(self, ready, action):
        review = ready.preview()
        device, pending = ready.device(), ready.app.state.pending
        set_language('de')
        body = {'fingerprint': review['fingerprint']}
        if action == 'preview':
            body['parameters'] = {}
        if action == 'execute':
            body.update(candidate_id=review['candidate_id'], image_sha256=review['image_sha256'])

        answer = ready.post(action, FOREIGN[0], **body)

        assert detail(answer, 403)
        assert ready.device() == device and ready.app.state.pending is pending and ready.attempts() == []

    def test_the_own_page_may_send(self, server):
        answer = server.post('read', (('origin', 'http://testserver'), ('sec-fetch-site', 'same-origin')),
                             fingerprint=server.fingerprint())

        assert answer.status_code == 200

    def test_the_two_origin_refusals_have_their_own_translated_texts(self, server):
        set_language('de')
        cross = detail(server.post('read', (('sec-fetch-site', 'cross-site'),), fingerprint='x'), 403)
        foreign = detail(server.post('read', (('origin', 'http://evil.invalid'),), fingerprint='x'), 403)

        assert cross != foreign and in_german(cross) and in_german(foreign)

    def test_a_lease_of_another_process_is_a_409(self, ready):
        fingerprint = ready.fingerprint()
        lease = ready.workspace / 'virtual-device.json.operation'
        lease.write_text('x')
        device = ready.device()

        set_language('de')
        answer = ready.post('reset', fingerprint=fingerprint)

        assert in_german(detail(answer, 409)) and ready.device() == device and lease.exists()

    @pytest.mark.parametrize('error', [KeyError, OSError, ValueError], ids=['key', 'os', 'value'])
    def test_a_failing_operation_is_a_422_and_frees_the_lease(self, server, monkeypatch, error):
        async def fail(device):
            raise error('broken read')

        monkeypatch.setattr(virtual_module, 'capture', fail)

        answer = server.post('read', fingerprint=server.fingerprint())

        assert 'broken read' in detail(answer, 422)
        assert not (server.workspace / 'virtual-device.json.operation').exists()

    def test_a_second_operation_while_one_runs_is_a_409(self, server, monkeypatch):
        fingerprint = server.fingerprint()
        capture = virtual_module.capture

        async def scenario():
            entered, release = asyncio.Event(), asyncio.Event()

            async def slow(device):
                entered.set()
                await release.wait()
                return await capture(device)

            monkeypatch.setattr(virtual_module, 'capture', slow)
            transport = httpx.ASGITransport(app=server.app)
            async with httpx.AsyncClient(transport=transport, base_url='http://testserver') as client:
                body = {'fingerprint': fingerprint}
                first = asyncio.create_task(client.post('/api/virtual/read', json=body))
                await asyncio.wait_for(entered.wait(), 5)
                second = await client.post('/api/virtual/reset', json=body)
                release.set()
                return (await first).status_code, second

        set_language('de')
        first, second = asyncio.run(scenario())

        assert first == 200 and in_german(detail(second, 409))


class TestPreview:
    def test_the_review_names_the_candidate_and_is_stored_with_its_archive(self, ready):
        review = ready.preview(table_additions=LINK)

        assert review['simulation_only'] is True
        assert (review['written'], review['download_ready'], review['restore_ready']) == (False, False, False)
        assert review['download_mode'] == 'full' and review['selected_objects'] == [1, 2, 3, 4]
        assert review['parameters'] == {'mode': '2'} and review['table_additions'] == LINK
        assert [change.get('after') for change in review['changes']] == ['2', None]
        folder = ready.workspace / 'previews' / review['candidate_id']
        assert json.loads((folder / 'review.json').read_text()) == review
        with zipfile.ZipFile(io.BytesIO((folder / 'candidate.zip').read_bytes())) as archive:
            image = json.loads(archive.read('offline-image.json'))
        assert image['sha256'] == review['image_sha256']
        assert ready.app.state.pending['id'] == review['candidate_id']
        assert ready.app.state.pending['fingerprint'] == review['fingerprint']
        assert ready.app.state.pending['image'] == image
        assert ready.app.state.pending['download_mode'] == 'full'

    def test_each_region_shows_the_bytes_before_and_after(self, ready):
        review = ready.preview()

        regions = {row['object_index']: row for row in review['regions']}
        assert set(regions) == {1, 2, 3, 4}
        assert regions[4]['before_hex'] == 'a5fffedeadbeef0123456789'
        assert regions[4]['candidate_hex'] != regions[4]['before_hex']
        assert regions[1]['candidate_hex'] == regions[1]['before_hex']

    @pytest.mark.parametrize('mode, parameters, additions, objects', [
        ('par', (('delay', '7'),), None, [4]),
        ('grp', (), LINK, [1, 2, 3]),
        ('par,grp', (('switch', '0'),), LINK, [1, 2, 3, 4]),
    ], ids=['par', 'grp', 'both'])
    def test_each_download_mode_selects_its_objects(self, ready, mode, parameters, additions, objects):
        review = ready.preview(parameters, table_additions=additions, download_mode=mode)

        assert review['selected_objects'] == objects and review['download_mode'] == mode
        assert review['table_additions'] == additions
        assert ready.app.state.pending['download_mode'] == mode

    @pytest.mark.parametrize('mode, parameters, additions', [
        ('par', (('delay', '7'),), LINK),
        ('grp', (('delay', '7'),), LINK),
    ], ids=['links in par', 'parameters in grp'])
    def test_changes_outside_the_mode_are_refused(self, ready, mode, parameters, additions):
        set_language('de')

        answer = ready.post('preview', fingerprint=ready.fingerprint(), parameters=dict(parameters),
                            table_additions=additions, download_mode=mode)

        assert in_german(detail(answer, 422))
        assert ready.app.state.pending is None and not (ready.workspace / 'previews').exists()

    def test_an_old_fingerprint_gets_no_candidate(self, ready):
        answer = ready.post('preview', fingerprint='0' * 64, parameters={'mode': '2'})

        assert answer.status_code == 422
        assert ready.app.state.pending is None and not (ready.workspace / 'previews').exists()

    @pytest.mark.parametrize('body', [
        {'parameters': {'mode': 2}},
        {'parameters': {}, 'download_mode': 'auto'},
        {'parameters': {}, 'table_additions': [['1', '0/0/2']]},
        {'parameters': {}, 'extra': 1},
    ], ids=['number value', 'mode', 'text number', 'extra'])
    def test_the_body_is_strict(self, ready, body):
        answer = ready.post('preview', fingerprint=ready.fingerprint(), **body)

        assert answer.status_code == 422 and ready.app.state.pending is None


class TestExecute:
    def test_an_approved_candidate_runs_once_against_the_model(self, ready):
        review = ready.preview(table_additions=LINK)
        fingerprint = review['fingerprint']

        answer = ready.approve(review)
        report = answer.json()

        assert answer.status_code == 200 and report['success'] is True, answer.text
        assert report['download_mode'] == 'full' and report['after_values']['mode'] == '2'
        assert ready.status()['report'] == report
        assert ready.app.state.pending is None
        name, = ready.attempts()
        assert name == review['candidate_id'] + '.json'
        assert json.loads((ready.workspace / 'attempts' / name).read_text()) == {
            'simulation_only': True, 'candidate_id': review['candidate_id'],
            'image_sha256': review['image_sha256'], 'state': 'execution_attempted'}
        assert ready.approve(review, fingerprint=fingerprint).status_code == 409

    def test_the_mode_of_the_preview_is_executed(self, ready):
        review = ready.preview((('delay', '7'),), download_mode='par')

        report = ready.approve(review).json()

        assert report['download_mode'] == 'par' and report['after_values']['delay'] == '7'

    def test_a_second_execution_keeps_the_first_attempt_folder(self, ready):
        ready.approve(ready.preview())
        ready.read()

        answer = ready.approve(ready.preview((('mode', '0'),)))

        assert answer.status_code == 200 and len(ready.attempts()) == 2

    def test_without_a_preview_nothing_runs(self, ready):
        set_language('de')
        device = ready.device()

        answer = ready.post('execute', fingerprint=ready.fingerprint(), candidate_id='x', image_sha256='y')

        assert in_german(detail(answer, 409)) and ready.device() == device and ready.attempts() == []

    @pytest.mark.parametrize('field', ['candidate_id', 'fingerprint', 'image_sha256'])
    def test_any_difference_to_the_preview_runs_nothing(self, ready, field):
        review = ready.preview()
        device = ready.device()

        answer = ready.approve(review, **{field: '0' * 32})

        assert answer.status_code == 409 and ready.device() == device and ready.attempts() == []
        assert ready.app.state.pending['id'] == review['candidate_id']

    def test_a_preview_whose_reading_changed_is_not_executed(self, ready):
        review = ready.preview()
        VirtualDevice(ready.app.state.device_path).reset()
        ready.post('read', fingerprint=ready.fingerprint())
        ready.app.state.pending = {'id': review['candidate_id'], 'fingerprint': review['fingerprint'],
                                   'image': {'sha256': review['image_sha256'], 'parameters': {}}}

        answer = ready.approve(review)

        assert answer.status_code == 422 and ready.attempts() == []

    def test_the_fault_seams_reach_the_journey(self, ready, monkeypatch):
        calls = []

        async def journey(*args, **kwargs):
            calls.append((args, kwargs))
            return {'success': True}

        monkeypatch.setattr(virtual_module, 'execute_journey', journey)
        review = ready.preview((('delay', '7'),), download_mode='par')
        pending = ready.app.state.pending
        ready.app.state.faults = (VirtualFault('Restart', 'reject'),)
        ready.app.state.transport_faults = ('transport',)
        ready.app.state.request_timeout = 1.5

        answer = ready.approve(review)

        assert answer.json() == {'success': True} and ready.app.state.last_report == {'success': True}
        (args, kwargs), = calls
        assert args == (ready.app.state.device_path, pending['image'], pending['archive'], review['fingerprint'])
        assert kwargs == {'faults': ready.app.state.faults, 'transport_faults': ('transport',), 'cemi': True,
                          'timeout': 1.5, 'mode': 'par'}


class TestReset:
    def test_it_restores_the_device_and_forgets_candidate_and_report(self, ready):
        ready.approve(ready.preview())
        ready.read()
        ready.preview((('mode', '0'),))

        answer = ready.post('reset', fingerprint=ready.fingerprint())

        assert answer.status_code == 200 and answer.json()['report'] is None
        assert answer.json()['configuration']['reading']['available'] is False
        assert ready.app.state.pending is None and ready.app.state.last_report is None
        assert json.loads(ready.device())['raw_hex'] == 'a5fffedeadbeef0123456789'

    def test_an_old_fingerprint_resets_nothing(self, ready):
        ready.approve(ready.preview())
        device, report = ready.device(), ready.app.state.last_report

        answer = ready.post('reset', fingerprint='0' * 64)

        assert answer.status_code == 422 and ready.device() == device and ready.app.state.last_report is report
