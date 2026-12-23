"""Address commissioning routes: preview, execution, new devices, rollback preview and recovery."""
import pytest
from xknx.exceptions import XKNXException

from knxplain.i18n import t
from knxplain.storage import locks
from knxplain.web.routes import commissioning as commissioning_routes
from web.bus_data import (
    ACTUATOR, CROSS_SITE, DUMMY, FOREIGN, GATEWAY, SAME_ORIGIN, FakeBus, refusal, rig, with_fakes,
)

PREVIEW = f'/api/devices/{ACTUATOR}/individual-address/preview'
EXECUTE = f'/api/devices/{ACTUATOR}/individual-address/execute'
ROLLBACK = '/api/address-commissioning/job-1/rollback-preview'
RECOVER = '/api/address-commissioning/job-1/recover'
FACTORY = '/api/new-devices/factory-query'
MODE = '/api/new-devices/programming-mode'
NEW_PREVIEW = '/api/new-devices/preview'
NEW_EXECUTE = '/api/new-devices/execute'
APPROVAL = {'review_token': 'token', 'approval_digest': 'digest', 'confirmed': True, 'accept': ['risk']}
BODIES = {
    PREVIEW: {'target_address': '1.1.9'}, EXECUTE: APPROVAL, ROLLBACK: {}, RECOVER: None, FACTORY: None, MODE: None,
    NEW_PREVIEW: {'method': 'serial'}, NEW_EXECUTE: APPROVAL,
}
ERRORS = (ValueError, KeyError, OSError, TimeoutError, XKNXException)
ERROR_IDS = ['value', 'key', 'os', 'timeout', 'knx']


@pytest.fixture(autouse=True)
def bus_lock_file(tmp_path, monkeypatch):
    monkeypatch.setattr(locks, 'BUS_LOCK_PATH', str(tmp_path / 'bus.lock'))


def built(tmp_path, **options):
    return with_fakes(rig(tmp_path, commissioning_routes.register, **options))


def post(b, path, body=None, **headers):
    body = BODIES[path] if body is None else body
    return b.client.post(path, json=body, headers=headers)


def untouched(b):
    """Nothing was asked of the services, the files are as before and no lock stays taken."""
    assert b.commissioning.names() in ([], ['jobs'])
    assert b.files() == b.before
    assert not b.web.edit_lock.locked() and not b.web.bus_lock.locked()


class TestWriteGuards:
    @pytest.mark.parametrize('path', list(BODIES), ids=[path.rsplit('/', 1)[-1] + str(i)
                                                        for i, path in enumerate(BODIES)])
    def test_a_read_only_project_refuses_every_write_route(self, tmp_path, path):
        b = built(tmp_path, editable=False, bus=FakeBus())

        answer = post(b, path)

        refusal(answer, 409)
        untouched(b)

    @pytest.mark.parametrize('path', list(BODIES), ids=[path.rsplit('/', 1)[-1] + str(i)
                                                        for i, path in enumerate(BODIES)])
    def test_a_foreign_website_cannot_use_a_write_route(self, tmp_path, path):
        b = built(tmp_path, gateway=GATEWAY)

        answers = [post(b, path, **FOREIGN), post(b, path, **CROSS_SITE)]

        for answer in answers:
            refusal(answer, 403)
        assert b.started == []
        untouched(b)

    @pytest.mark.parametrize('path', list(BODIES), ids=[path.rsplit('/', 1)[-1] + str(i)
                                                        for i, path in enumerate(BODIES)])
    def test_a_running_address_job_refuses_every_write_route(self, tmp_path, path):
        b = built(tmp_path, bus=FakeBus())
        b.commissioning.busy = True

        answer = post(b, path)

        refusal(answer, 409)
        untouched(b)

    @pytest.mark.parametrize('path', [PREVIEW, EXECUTE, FACTORY, MODE, NEW_PREVIEW, NEW_EXECUTE],
                             ids=['preview', 'execute', 'factory', 'mode', 'new preview', 'new execute'])
    def test_an_unresolved_job_refuses_everything_but_recovery(self, tmp_path, path):
        b = built(tmp_path, bus=FakeBus())
        b.commissioning.open_jobs.append({})

        answer = post(b, path)

        refusal(answer, 409)
        untouched(b)

    @pytest.mark.parametrize('path', [ROLLBACK, RECOVER], ids=['rollback', 'recover'])
    def test_an_unresolved_job_can_still_be_recovered(self, tmp_path, path):
        b = built(tmp_path, bus=FakeBus())
        b.commissioning.open_jobs.append({})

        assert post(b, path, **SAME_ORIGIN).status_code == 200


class TestCapabilities:
    def test_the_answer_of_the_service_is_passed_on(self, tmp_path):
        b = built(tmp_path)
        b.commissioning.result = {'busy': False}

        assert b.client.get('/api/address-commissioning').json() == {'busy': False}


class TestAddressPreview:
    @pytest.mark.parametrize('body, mode, connects', [
        ({'target_address': '1.1.9'}, 'simulation', []),
        ({'target_address': '1.1.9', 'mode': 'real'}, 'real', [GATEWAY]),
    ], ids=['simulation', 'real'])
    def test_only_a_real_preview_connects_and_the_review_is_prepared_under_the_edit_lock(
            self, tmp_path, body, mode, connects):
        b = built(tmp_path, gateway=GATEWAY)
        b.next_bus = FakeBus()

        answer = post(b, PREVIEW, body)

        assert answer.json() == {'ok': True}
        assert b.started == connects
        assert b.commissioning.calls == [('prepare', (ACTUATOR, '1.1.9', mode), {})]
        assert b.commissioning.edit_locked == [True] and not b.web.edit_lock.locked()

    def test_a_dummy_device_is_refused_before_the_gateway_is_asked(self, tmp_path):
        b = built(tmp_path, gateway=GATEWAY)

        answer = b.client.post(f'/api/devices/{DUMMY}/individual-address/preview',
                               json={'target_address': '1.1.9', 'mode': 'real'})

        refusal(answer, 422)
        assert b.started == [] and b.commissioning.calls == []

    @pytest.mark.parametrize('options, strategy, path', [
        ({}, 'keep', 'auto'), ({'tunnel_strategy': 'move', 'path': 'serial'}, 'move', 'serial'),
    ], ids=['defaults', 'chosen'])
    def test_a_coupler_is_planned_from_its_readings(self, tmp_path, options, strategy, path):
        b = built(tmp_path)
        b.commissioning.couplers.add(ACTUATOR)
        b.commissioning.result = {'inputs': 1}

        answer = post(b, PREVIEW, {'target_address': '1.1.0', **options})

        assert answer.status_code == 200
        assert b.commissioning.calls == [
            ('read_coupler_inputs', (ACTUATOR, 'simulation'), {}),
            ('prepare_coupler', (ACTUATOR, '1.1.0', 'simulation', {'inputs': 1}),
             {'tunnel_strategy': strategy, 'path': path})]
        assert b.commissioning.lock_held == [False]
        assert b.commissioning.edit_locked == [False, True]

    def test_a_real_coupler_reading_holds_both_bus_locks(self, tmp_path):
        b = built(tmp_path, bus=FakeBus())
        b.commissioning.couplers.add(ACTUATOR)
        held = []

        async def read(*args):
            held.append(b.web.bus_lock.locked())
            return await b.commissioning.record_async('read_coupler_inputs', *args)

        b.commissioning.read_coupler_inputs = read

        answer = post(b, PREVIEW, {'target_address': '1.1.0', 'mode': 'real'})

        assert answer.status_code == 200
        assert held == [True] and b.commissioning.lock_held == [True]
        assert b.commissioning.calls[0] == ('read_coupler_inputs', (ACTUATOR, 'real'), {})
        assert not b.web.bus_lock.locked()

    def test_a_busy_bus_refuses_a_real_coupler_reading(self, tmp_path):
        b = built(tmp_path, bus=FakeBus())
        b.commissioning.couplers.add(ACTUATOR)
        b.web.refresh['state'] = 'running'

        answer = post(b, PREVIEW, {'target_address': '1.1.0', 'mode': 'real'})

        refusal(answer, 409)
        assert b.commissioning.calls == []

    @pytest.mark.parametrize('error, status', [
        (KeyError, 404), (ValueError, 422), (OSError, 422), (TimeoutError, 422), (XKNXException, 422),
    ], ids=ERROR_IDS[1:2] + ERROR_IDS[:1] + ERROR_IDS[2:])
    def test_a_failed_coupler_reading_prepares_nothing(self, tmp_path, error, status):
        b = built(tmp_path, bus=FakeBus())
        b.commissioning.couplers.add(ACTUATOR)
        b.commissioning.error = error('failed')

        answer = post(b, PREVIEW, {'target_address': '1.1.0', 'mode': 'real'})

        assert answer.status_code == status
        if error is KeyError:
            assert refusal(answer, 404) == t('Device not found.')
        else:
            assert 'failed' in answer.json()['detail']
        assert b.commissioning.names() == ['read_coupler_inputs']
        assert not b.web.bus_lock.locked() and not b.web.edit_lock.locked()


class TestRollbackPreview:
    @pytest.mark.parametrize('body, mode, connects', [
        ({}, 'simulation', []), ({'mode': 'real'}, 'real', [GATEWAY]),
    ], ids=['simulation', 'real'])
    def test_it_prepares_the_rollback_of_the_job(self, tmp_path, body, mode, connects):
        b = built(tmp_path, gateway=GATEWAY)
        b.next_bus = FakeBus()

        answer = b.client.post(ROLLBACK, json=body)

        assert answer.json() == {'ok': True}
        assert b.started == connects
        assert b.commissioning.calls == [('prepare_rollback', ('job-1', mode), {})]
        assert b.commissioning.edit_locked == [True] and not b.web.edit_lock.locked()


class TestExecute:
    @pytest.mark.parametrize('path, address', [(EXECUTE, ACTUATOR), (NEW_EXECUTE, None)], ids=['device', 'new'])
    def test_the_approval_is_consumed_and_the_reviewed_job_runs(self, tmp_path, path, address):
        b = built(tmp_path)

        answer = post(b, path, **SAME_ORIGIN)

        assert answer.json() == {'ok': True}
        assert b.commissioning.calls == [
            ('consume', (address, 'token', 'digest', True, ['risk']), {}), ('run', ({'mode': 'simulation'},), {})]
        assert b.commissioning.edit_locked == [True, False]
        assert b.commissioning.lock_held == [False]
        assert not b.web.bus_lock.locked() and not b.web.edit_lock.locked()

    def test_without_accepted_risks_the_list_is_empty(self, tmp_path):
        b = built(tmp_path)

        post(b, EXECUTE, {'review_token': 't', 'approval_digest': 'd', 'confirmed': False})

        assert b.commissioning.calls[0] == ('consume', (ACTUATOR, 't', 'd', False, []), {})

    def test_a_real_job_holds_the_bus_of_the_process(self, tmp_path):
        b = built(tmp_path)
        b.commissioning.review = {'mode': 'real'}

        post(b, EXECUTE)

        assert b.commissioning.lock_held == [True]

    def test_a_busy_bus_keeps_the_approval(self, tmp_path):
        b = built(tmp_path)
        b.web.refresh['state'] = 'running'

        answer = post(b, EXECUTE)

        refusal(answer, 409)
        untouched(b)

    @pytest.mark.parametrize('error', ERRORS, ids=ERROR_IDS)
    def test_a_refused_approval_runs_nothing(self, tmp_path, error):
        b = built(tmp_path)
        b.commissioning.error = error('failed')

        answer = post(b, EXECUTE)

        assert 'failed' in refusal(answer, 409)  # the reason is part of the text
        assert b.commissioning.names() == ['consume']
        assert not b.web.bus_lock.locked() and not b.web.edit_lock.locked()


class TestNewDeviceQueries:
    @pytest.mark.parametrize('path, call', [(FACTORY, 'query_factory'), (MODE, 'detect_programming')],
                             ids=['factory', 'programming mode'])
    def test_the_query_runs_with_both_bus_locks(self, tmp_path, path, call):
        b = built(tmp_path, gateway=GATEWAY)
        b.next_bus = FakeBus()

        answer = post(b, path, **SAME_ORIGIN)

        assert answer.json() == {'ok': True}
        assert b.started == [GATEWAY]
        assert b.commissioning.names() == [call] and b.commissioning.lock_held == [True]
        assert not b.web.bus_lock.locked()

    def test_a_busy_bus_and_a_missing_connection_are_told_apart(self, tmp_path):
        b = built(tmp_path)

        unconnected = post(b, FACTORY)
        b.web.refresh['state'] = 'running'
        busy = post(b, FACTORY)

        assert refusal(unconnected, 409) != refusal(busy, 409)
        assert b.commissioning.calls == []

    @pytest.mark.parametrize('error', [ValueError, OSError, TimeoutError, XKNXException], ids=ERROR_IDS[:1]
                             + ERROR_IDS[2:])
    def test_a_failed_query_is_a_conflict(self, tmp_path, error):
        b = built(tmp_path, bus=FakeBus())
        b.commissioning.error = error('failed')

        answer = post(b, FACTORY)

        assert (answer.status_code, answer.json()) == (409, {'detail': str(error('failed'))})
        assert not b.web.bus_lock.locked()


class TestNewDevicePreview:
    def test_a_simulation_needs_no_bus_and_leaves_the_address_to_the_server(self, tmp_path):
        b = built(tmp_path, gateway=GATEWAY)

        answer = post(b, NEW_PREVIEW, {'method': 'button'})

        assert answer.json() == {'ok': True}
        assert b.started == []
        assert b.commissioning.calls == [('prepare_new_device', ('button', None, 'simulation'),
                                          {'serial_number': None, 'detected_address': None})]
        assert b.commissioning.edit_locked == [True] and not b.web.edit_lock.locked()

    def test_a_real_preview_passes_every_choice_on(self, tmp_path):
        b = built(tmp_path, bus=FakeBus())

        post(b, NEW_PREVIEW, {'method': 'serial', 'mode': 'real', 'target_address': '1.1.9',
                              'serial_number': 'S', 'detected_address': '15.15.255'})

        assert b.commissioning.calls == [('prepare_new_device', ('serial', '1.1.9', 'real'),
                                          {'serial_number': 'S', 'detected_address': '15.15.255'})]

    def test_a_real_preview_without_a_connection_is_refused(self, tmp_path):
        b = built(tmp_path)

        answer = post(b, NEW_PREVIEW, {'method': 'serial', 'mode': 'real'})

        refusal(answer, 409)
        untouched(b)


class TestRecover:
    def test_recovery_reads_the_device_with_both_bus_locks(self, tmp_path):
        b = built(tmp_path, gateway=GATEWAY)
        b.next_bus = FakeBus()

        answer = post(b, RECOVER, **SAME_ORIGIN)

        assert answer.json() == {'ok': True}
        assert b.started == [GATEWAY]
        assert b.commissioning.calls == [('recover', ('job-1',), {})]
        assert b.commissioning.lock_held == [True] and not b.web.bus_lock.locked()

    @pytest.mark.parametrize('busy', ['bus', 'programming'])
    def test_a_busy_bus_or_an_open_programming_job_stops_the_recovery(self, tmp_path, busy):
        b = built(tmp_path, gateway=GATEWAY)
        if busy == 'bus':
            b.web.refresh['state'] = 'running'
        else:
            b.programming.open_jobs.append({})

        answer = post(b, RECOVER)

        refusal(answer, 409)
        assert b.started == []
        untouched(b)

    @pytest.mark.parametrize('error', ERRORS, ids=ERROR_IDS)
    def test_a_failed_recovery_is_a_conflict_with_a_text(self, tmp_path, error):
        b = built(tmp_path, bus=FakeBus())
        b.commissioning.error = error('failed')

        answer = post(b, RECOVER)

        assert 'failed' in refusal(answer, 409)
        assert not b.web.bus_lock.locked()
