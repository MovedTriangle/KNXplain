"""The job list: one job per device with open changes or a real programming report."""
from datetime import datetime, timedelta, timezone

import pytest

from knxplain.projects.linking import plan_link
from knxplain.storage import locks
from knxplain.web.routes import jobs as jobs_routes
from web.bus_data import ACTUATOR, DUMMY, SENSOR, FakeBus, rig


@pytest.fixture(autouse=True)
def bus_lock_file(tmp_path, monkeypatch):
    monkeypatch.setattr(locks, 'BUS_LOCK_PATH', str(tmp_path / 'bus.lock'))


def built(tmp_path, configs=(), reports=(), **options):
    b = rig(tmp_path, jobs_routes.register, **options)
    b.web.configuration.plans = lambda: [dict(config) for config in configs]
    b.web.programming.jobs = lambda: [dict(report) for report in reports]
    return b


def linked(b):
    """One planned link: the status address of the actuator is also linked to its switch object."""
    return b.web.draft.add(plan_link(b.web.draft.model, f'{ACTUATOR}/O-2', f'{ACTUATOR}/O-1'))


def config(device, **changes):
    return {'device': device, 'name': f'Draft {device[0]}', 'saved_at': '2026-01-02T00:00:00+00:00',
            'plan': {'edits': [{'id': 'p', 'label': 'Delay', 'device_value': '1', 'requested': '2'}]}, **changes}


def report(device, status='completed'):
    return {'job_id': 'job-1', 'device_id': device, 'status': status, 'simulated': False,
            'updated_at': '2026-01-03T00:00:00+00:00', 'error': None}


def jobs(b):
    answer = b.client.get('/api/jobs')
    assert answer.status_code == 200, answer.text
    return {job['device']: job for job in answer.json()}


def links(job):
    return [(c['label'], c['before'], c['after'], c['plan_id']) for c in job['changes'] if c['kind'] == 'link']


class TestJobList:
    def test_a_project_without_changes_has_no_jobs(self, tmp_path):
        b = built(tmp_path, bus=FakeBus())

        assert jobs(b) == {}
        assert b.bus.management.connections == [] and b.files() == b.before

    def test_a_draft_is_a_job_with_room_address_and_missing_reading(self, tmp_path):
        found = jobs(built(tmp_path, configs=[config(ACTUATOR)]))

        job = found[ACTUATOR]
        assert (job['name'], job['space_id'], job['address'], job['status']) == (
            'Draft a', 'room-1', '1.1.4', 'created')
        assert job['reading']['state'] == 'missing' and job['job'] is None
        assert [c['label'] for c in job['changes']] == ['Delay']

    def test_a_dummy_device_never_has_a_job_from_a_draft(self, tmp_path):
        assert list(jobs(built(tmp_path, configs=[config(DUMMY), config(SENSOR)]))) == [SENSOR]

    def test_a_planned_link_shows_old_and_new_addresses_with_their_names(self, tmp_path):
        b = built(tmp_path, configs=[config(ACTUATOR, plan={'edits': []}), config(SENSOR, plan={'edits': []})])
        plan = linked(b)

        found = jobs(b)

        assert list(found) == [ACTUATOR]
        assert links(found[ACTUATOR]) == [(
            'Channel A – Switch (Objekt 1)', '1/1/1 Light', '1/1/1 Light, 1/1/2 Light status', plan['id'])]

    def test_an_address_without_a_name_is_shown_alone(self, tmp_path):
        b = built(tmp_path, configs=[config(ACTUATOR, plan={'edits': []})])
        linked(b)
        b.web.draft.model.group_addresses['1/1/2'] = type(b.web.draft.model.group_addresses['1/1/2'])(
            **{**_fields(b.web.draft.model.group_addresses['1/1/2']), 'name': ''})

        assert links(jobs(b)[ACTUATOR])[0][2] == '1/1/1 Light, 1/1/2'

    def test_an_object_that_is_new_in_the_draft_is_a_link_change(self, tmp_path):
        b = built(tmp_path, configs=[config(ACTUATOR, plan={'edits': []})])
        plan = linked(b)
        del b.web.ctx.model.objects[f'{ACTUATOR}/O-1']

        assert links(jobs(b)[ACTUATOR]) == [
            ('Channel A – Switch (Objekt 1)', '–', '1/1/1 Light, 1/1/2 Light status', plan['id'])]

    @pytest.mark.parametrize('age, state', [(timedelta(hours=1), 'fresh'), (timedelta(hours=30), 'stale')],
                             ids=['fresh', 'stale'])
    def test_the_age_of_the_stored_reading_is_told_per_device(self, tmp_path, age, state):
        captured = (datetime.now(timezone.utc) - age).isoformat()

        found = jobs(built(tmp_path, configs=[config(ACTUATOR, reading={'captured_at': captured}),
                                              config(SENSOR, reading=None)]))

        assert found[ACTUATOR]['reading']['state'] == state
        assert found[ACTUATOR]['reading']['captured_at'] == captured
        assert found[SENSOR]['reading']['state'] == 'missing'

    def test_a_report_without_a_draft_takes_the_name_of_the_project(self, tmp_path):
        job = jobs(built(tmp_path, reports=[report(ACTUATOR)]))[ACTUATOR]

        assert (job['name'], job['status'], job['reading'], job['address']) == ('Actuator', 'done', None, '1.1.4')
        assert job['job']['id'] == 'job-1'

    def test_a_report_for_a_nameless_or_removed_device_uses_its_id(self, tmp_path):
        b = built(tmp_path, reports=[report(SENSOR), report('f' * 32)])
        b.web.ctx.model._raw['devices'][SENSOR]['name'] = ''

        found = jobs(b)

        assert found[SENSOR]['name'] == SENSOR
        assert (found['f' * 32]['name'], found['f' * 32]['address']) == ('f' * 32, None)


def _fields(info):
    return {name: getattr(info, name) for name in info.__dataclass_fields__}
