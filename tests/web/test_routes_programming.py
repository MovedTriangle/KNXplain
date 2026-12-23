"""Programming routes: preview, start, status and recovery of single and batch jobs."""
import pytest

from knxplain.storage import locks
from knxplain.web.routes import programming as programming_routes
from web.bus_data import (
    ACTUATOR, CROSS_SITE, DUMMY, FOREIGN, GATEWAY, SAME_ORIGIN, SENSOR, FakeBus, refusal, rig, with_fakes,
)

PREVIEW = f'/api/devices/{ACTUATOR}/programming/preview'
EXECUTE = f'/api/devices/{ACTUATOR}/programming/execute'
BATCH_PREVIEW = '/api/programming/batch/preview'
BATCH_EXECUTE = '/api/programming/batch/execute'
RECOVER = '/api/programming/job-1/recover'
BODIES = {
    PREVIEW: {'fingerprint': 'f', 'parameters': {}},
    EXECUTE: {'review_token': 'token', 'approval_digest': 'digest', 'confirmed': True},
    BATCH_PREVIEW: {'devices': [{'device_id': ACTUATOR, 'fingerprint': 'f'}]},
    BATCH_EXECUTE: {'batch_token': 'token', 'batch_digest': 'digest', 'confirmed': True},
    RECOVER: None,
}
IDS = ['preview', 'execute', 'batch preview', 'batch execute', 'recover']


@pytest.fixture(autouse=True)
def bus_lock_file(tmp_path, monkeypatch):
    monkeypatch.setattr(locks, 'BUS_LOCK_PATH', str(tmp_path / 'bus.lock'))


def built(tmp_path, **options):
    return with_fakes(rig(tmp_path, programming_routes.register, **options))


def post(b, path, body=None, **headers):
    return b.client.post(path, json=BODIES[path] if body is None else body, headers=headers)


def untouched(b):
    assert b.programming.names() == []
    assert b.files() == b.before
    assert not b.web.edit_lock.locked() and not b.web.bus_lock.locked()


class TestWriteGuards:
    @pytest.mark.parametrize('path', list(BODIES), ids=IDS)
    def test_a_read_only_project_refuses_every_write_route(self, tmp_path, path):
        b = built(tmp_path, editable=False, bus=FakeBus())

        answer = post(b, path)

        refusal(answer, 409)
        untouched(b)

    @pytest.mark.parametrize('path', list(BODIES), ids=IDS)
    def test_a_foreign_website_cannot_use_a_write_route(self, tmp_path, path):
        b = built(tmp_path, gateway=GATEWAY)

        answers = [post(b, path, **FOREIGN), post(b, path, **CROSS_SITE)]

        for answer in answers:
            refusal(answer, 403)
        assert b.started == []
        untouched(b)

    @pytest.mark.parametrize('path', list(BODIES)[:4], ids=IDS[:4])
    def test_an_unresolved_job_refuses_a_new_one(self, tmp_path, path):
        b = built(tmp_path, bus=FakeBus())
        b.programming.open_jobs.append({})

        answer = post(b, path)

        refusal(answer, 409)
        untouched(b)

    @pytest.mark.parametrize('path', list(BODIES), ids=IDS)
    def test_a_running_job_refuses_every_write_route(self, tmp_path, path):
        b = built(tmp_path, bus=FakeBus())
        b.programming.busy = True

        answer = post(b, path)

        refusal(answer, 409)
        untouched(b)


class TestStatus:
    def test_the_capabilities_of_the_service_are_passed_on(self, tmp_path):
        b = built(tmp_path)
        b.programming.result = {'busy': False}

        assert b.client.get('/api/programming').json() == {'busy': False}

    @pytest.mark.parametrize('path, call', [
        ('/api/programming/job-1', ('report', ('job-1',), {})),
        ('/api/programming/batch/b-1', ('batch_report', ('b-1',), {})),
    ], ids=['job', 'batch'])
    def test_a_report_is_read_by_its_id(self, tmp_path, path, call):
        b = built(tmp_path)

        answer = b.client.get(path)

        assert answer.json() == {'ok': True}
        assert b.programming.calls == [call]

    @pytest.mark.parametrize('error', [ValueError, OSError, KeyError], ids=['value', 'os', 'key'])
    def test_an_unreadable_job_or_batch_is_not_found_with_its_own_text(self, tmp_path, error):
        b = built(tmp_path)
        b.programming.error = error('failed')

        job = b.client.get('/api/programming/job-1')
        batch = b.client.get('/api/programming/batch/b-1')

        assert refusal(job, 404) != refusal(batch, 404)


class TestPreview:
    def test_the_defaults_give_a_simulated_full_download_without_a_bus(self, tmp_path):
        b = built(tmp_path, gateway=GATEWAY)

        answer = post(b, PREVIEW)

        assert answer.json() == {'ok': True}
        assert b.started == []
        assert b.programming.calls == [
            ('prepare', (ACTUATOR, 'f', {}, 'simulation', {}, 'full'), {'first_hardware_trial': False})]
        assert b.programming.edit_locked == [True] and not b.web.edit_lock.locked()

    def test_a_real_preview_connects_and_passes_every_choice_on(self, tmp_path):
        b = built(tmp_path, gateway=GATEWAY)
        b.next_bus = FakeBus()

        answer = post(b, PREVIEW, {
            'fingerprint': 'f2', 'parameters': {'p': '1'}, 'mode': 'real', 'download_options': {'o': '2'},
            'download_mode': 'par', 'first_hardware_trial': True})

        assert answer.status_code == 200
        assert b.started == [GATEWAY]
        assert b.programming.calls == [
            ('prepare', (ACTUATOR, 'f2', {'p': '1'}, 'real', {'o': '2'}, 'par'), {'first_hardware_trial': True})]

    def test_a_dummy_device_is_refused_before_the_gateway_is_asked(self, tmp_path):
        b = built(tmp_path, gateway=GATEWAY)

        answer = b.client.post(f'/api/devices/{DUMMY}/programming/preview',
                               json={'fingerprint': 'f', 'parameters': {}, 'mode': 'real'})

        refusal(answer, 422)
        assert b.started == []
        untouched(b)

    @pytest.mark.parametrize('error, status', [(ValueError, 422), (OSError, 422), (KeyError, 404)],
                             ids=['value', 'os', 'key'])
    def test_a_refused_preview_frees_the_edit_lock(self, tmp_path, error, status):
        b = built(tmp_path)
        b.programming.error = error('failed')

        answer = post(b, PREVIEW)

        assert answer.status_code == status
        assert not b.web.edit_lock.locked()


class TestExecute:
    def test_the_approval_starts_the_job_under_the_edit_lock(self, tmp_path):
        b = built(tmp_path, gateway=GATEWAY)

        answer = post(b, EXECUTE, **SAME_ORIGIN)

        assert (answer.status_code, answer.json()) == (202, {'ok': True})
        assert b.programming.calls == [('start', (ACTUATOR, 'token', 'digest', True), {})]
        assert b.programming.edit_locked == [True] and not b.web.edit_lock.locked()
        assert b.started == []

    @pytest.mark.parametrize('path', [EXECUTE, BATCH_EXECUTE], ids=['single', 'batch'])
    def test_a_busy_bus_starts_nothing(self, tmp_path, path):
        b = built(tmp_path)
        b.web.refresh['state'] = 'running'

        answer = post(b, path)

        refusal(answer, 409)
        untouched(b)

    @pytest.mark.parametrize('path', [EXECUTE, BATCH_EXECUTE], ids=['single', 'batch'])
    @pytest.mark.parametrize('error', [ValueError, OSError], ids=['value', 'os'])
    def test_a_refused_approval_is_a_conflict_with_the_reason(self, tmp_path, path, error):
        b = built(tmp_path)
        b.programming.error = error('the reason')

        answer = post(b, path)

        assert (answer.status_code, answer.json()) == (409, {'detail': 'the reason'})
        assert not b.web.edit_lock.locked()


class TestBatch:
    def test_every_device_is_passed_on_with_its_defaults(self, tmp_path):
        b = built(tmp_path, gateway=GATEWAY)

        answer = post(b, BATCH_PREVIEW)

        assert answer.json() == {'ok': True}
        assert b.started == []
        assert b.programming.calls == [('prepare_batch', ([{
            'device_id': ACTUATOR, 'fingerprint': 'f', 'parameters': {}, 'download_options': None,
            'download_mode': 'full'}], 'simulation'), {})]
        assert b.programming.edit_locked == [True] and not b.web.edit_lock.locked()

    def test_a_real_batch_preview_connects(self, tmp_path):
        b = built(tmp_path, gateway=GATEWAY)
        b.next_bus = FakeBus()

        post(b, BATCH_PREVIEW, {'mode': 'real', 'devices': [{'device_id': SENSOR, 'fingerprint': 'f'}]})

        assert b.started == [GATEWAY]
        assert b.programming.calls[0][1][1] == 'real'

    def test_one_dummy_device_refuses_the_whole_batch(self, tmp_path):
        b = built(tmp_path, gateway=GATEWAY)
        devices = [{'device_id': ACTUATOR, 'fingerprint': 'f'}, {'device_id': DUMMY, 'fingerprint': 'f'}]

        answer = post(b, BATCH_PREVIEW, {'mode': 'real', 'devices': devices})

        refusal(answer, 422)
        assert b.started == []
        untouched(b)

    def test_the_confirmation_starts_the_batch(self, tmp_path):
        b = built(tmp_path)

        answer = post(b, BATCH_EXECUTE, **SAME_ORIGIN)

        assert (answer.status_code, answer.json()) == (202, {'ok': True})
        assert b.programming.calls == [('start_batch', ('token', 'digest', True), {})]
        assert b.programming.edit_locked == [True] and not b.web.edit_lock.locked()


class TestRecover:
    def test_recovery_connects_and_asks_the_service_under_the_edit_lock(self, tmp_path):
        b = built(tmp_path, gateway=GATEWAY)
        b.next_bus = FakeBus()
        b.programming.open_jobs.append({})

        answer = post(b, RECOVER, **SAME_ORIGIN)

        assert (answer.status_code, answer.json()) == (202, {'ok': True})
        assert b.started == [GATEWAY]
        assert b.programming.calls == [('recover', ('job-1',), {})]
        assert b.programming.edit_locked == [True] and not b.web.edit_lock.locked()

    @pytest.mark.parametrize('busy', ['bus', 'address job'])
    def test_a_busy_bus_or_an_open_address_job_stops_the_recovery(self, tmp_path, busy):
        b = built(tmp_path, gateway=GATEWAY)
        if busy == 'bus':
            b.web.refresh['state'] = 'running'
        else:
            b.commissioning.open_jobs.append({})

        answer = post(b, RECOVER)

        refusal(answer, 409)
        assert b.started == []
        untouched(b)

    @pytest.mark.parametrize('error', [ValueError, OSError], ids=['value', 'os'])
    def test_a_refused_recovery_is_a_conflict_with_the_reason(self, tmp_path, error):
        b = built(tmp_path)
        b.programming.error = error('the reason')

        answer = post(b, RECOVER)

        assert (answer.status_code, answer.json()) == (409, {'detail': 'the reason'})
        assert not b.web.edit_lock.locked()
