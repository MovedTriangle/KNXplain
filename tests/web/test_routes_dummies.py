"""Dummy device routes: make, change and remove a dummy device and its objects."""

import pytest

from knxplain.projects.storage import ProjectStore
from knxplain.storage import locks
from knxplain.web.routes import dummies as dummies_routes
from web.bus_data import ACTUATOR, DUMMY, UNKNOWN, FakeBus, refusal, rig

OBJECT = {'name': 'Lamp', 'value_type': 'percent', 'directions': ['receives', 'sends']}
ROUTES = [
    ('post', '/api/dummies', {'name': 'Bridge'}),
    ('patch', f'/api/dummies/{DUMMY}', {'name': 'Bridge'}),
    ('delete', f'/api/dummies/{DUMMY}', None),
    ('post', f'/api/dummies/{DUMMY}/objects', OBJECT),
    ('patch', f'/api/dummies/{DUMMY}/objects/O-1', {'name': 'Bridge'}),
    ('delete', f'/api/dummies/{DUMMY}/objects/O-1', None),
]
IDS = ['create', 'patch', 'delete', 'create object', 'patch object', 'delete object']


@pytest.fixture(autouse=True)
def bus_lock_file(tmp_path, monkeypatch):
    monkeypatch.setattr(locks, 'BUS_LOCK_PATH', str(tmp_path / 'bus.lock'))


def built(tmp_path, **options):
    return rig(tmp_path, dummies_routes.register, **options)


def call(b, method, path, body=None):
    return b.client.request(method.upper(), path, json=body)


def stored(b):
    return b.web.ctx.store.data


def history(b):
    return [entry['action'] for entry in ProjectStore.open(b.web.ctx.store.path).meta['history']]


def with_object(b):
    """The dummy with one object O-1."""
    answer = call(b, 'post', f'/api/dummies/{DUMMY}/objects', OBJECT)
    assert answer.status_code == 201, answer.text
    return b


class TestGuards:
    @pytest.mark.parametrize('method, path, body', ROUTES, ids=IDS)
    def test_a_read_only_project_refuses_every_change(self, tmp_path, method, path, body):
        b = built(tmp_path, editable=False)

        answer = call(b, method, path, body)

        refusal(answer, 409)
        assert b.files() == b.before

    @pytest.mark.parametrize('method, path, body', ROUTES[:4], ids=IDS[:4])
    def test_an_open_device_job_refuses_the_change(self, tmp_path, method, path, body):
        b = built(tmp_path)
        b.web.programming.pending = lambda: [{}]

        answer = call(b, method, path, body if method != 'patch' else {'name': 'Other'})

        refusal(answer, 409)
        assert b.files() == b.before and not b.web.edit_lock.locked()

    @pytest.mark.parametrize('method, path, body', ROUTES[1:], ids=IDS[1:])
    def test_a_real_device_cannot_be_changed_here(self, tmp_path, method, path, body):
        b = built(tmp_path)

        answer = call(b, method, path.replace(DUMMY, ACTUATOR), body)

        refusal(answer, 422)
        assert b.files() == b.before and not b.web.edit_lock.locked()

    @pytest.mark.parametrize('method, path, body', ROUTES[1:], ids=IDS[1:])
    def test_an_unknown_device_is_not_found(self, tmp_path, method, path, body):
        b = built(tmp_path)

        answer = call(b, method, path.replace(DUMMY, UNKNOWN), body)

        refusal(answer, 404)
        assert b.files() == b.before

    @pytest.mark.parametrize('method, path, body', ROUTES[4:], ids=IDS[4:])
    def test_an_unknown_object_is_not_found(self, tmp_path, method, path, body):
        b = built(tmp_path)

        answer = call(b, method, path, body)

        refusal(answer, 404)
        assert b.files() == b.before


class TestDummyDevice:
    @pytest.mark.parametrize('space', [None, 'room-2'], ids=['unassigned', 'in a room'])
    def test_a_new_dummy_is_saved_and_returned(self, tmp_path, space):
        bus = FakeBus()
        b = built(tmp_path, bus=bus)

        answer = call(b, 'post', '/api/dummies', {'name': 'Bridge', 'space_id': space})

        assert answer.status_code == 201, answer.text
        device = answer.json()['device']
        assert (device['name'], device['space_id'], device['objects']) == ('Bridge', space, [])
        assert answer.json()['messages'] and answer.json()['dropped_plans'] == []
        assert stored(b)['devices'][device['id']]['hardware_name'] == 'Dummy'
        assert history(b)[-1] == 'add_dummy'
        assert bus.management.connections == [] and bus.writes == []

    def test_an_unknown_room_creates_nothing(self, tmp_path):
        b = built(tmp_path)

        answer = call(b, 'post', '/api/dummies', {'name': 'Bridge', 'space_id': 'nowhere'})

        refusal(answer, 404)
        assert b.files() == b.before

    @pytest.mark.parametrize('body, name, space', [
        ({'name': 'Bridge'}, 'Bridge', 'room-2'), ({'space_id': None}, 'Home server', None),
        ({'name': 'Bridge', 'space_id': 'room-1'}, 'Bridge', 'room-1'),
        ({'name': None, 'space_id': 'room-1'}, 'Home server', 'room-1'),
    ], ids=['name only', 'room removed', 'both', 'empty name'])
    def test_a_change_touches_only_the_sent_fields(self, tmp_path, body, name, space):
        b = built(tmp_path)
        call(b, 'patch', f'/api/dummies/{DUMMY}', {'space_id': 'room-2'})

        answer = call(b, 'patch', f'/api/dummies/{DUMMY}', body)

        assert answer.status_code == 200, answer.text
        device = answer.json()['device']
        assert (device['id'], device['name'], device['space_id']) == (DUMMY, name, space)
        assert history(b)[-1] == 'edit_dummy'

    def test_an_empty_change_is_refused(self, tmp_path):
        b = built(tmp_path)

        answer = call(b, 'patch', f'/api/dummies/{DUMMY}', {})

        refusal(answer, 422)
        assert b.files() == b.before

    def test_a_removed_dummy_is_gone(self, tmp_path):
        b = built(tmp_path)

        answer = call(b, 'delete', f'/api/dummies/{DUMMY}')

        assert answer.status_code == 200 and answer.json()['messages']
        assert DUMMY not in stored(b)['devices']
        assert history(b)[-1] == 'remove_dummy'


class TestDummyObject:
    def test_a_new_object_is_returned_with_type_and_directions(self, tmp_path):
        b = built(tmp_path)

        answer = call(b, 'post', f'/api/dummies/{DUMMY}/objects', OBJECT)

        created = answer.json()['object']
        assert created['id'] == f'{DUMMY}/O-1'
        assert (created['value_type'], created['directions']) == ('percent', ['receives', 'sends'])
        assert history(b)[-1] == 'add_dummy_object'

    def test_the_answer_holds_the_new_object_and_not_the_first_one(self, tmp_path):
        b = with_object(built(tmp_path))

        answer = call(b, 'post', f'/api/dummies/{DUMMY}/objects', {**OBJECT, 'name': 'Second'})

        assert answer.json()['object']['id'] == f'{DUMMY}/O-2'

    @pytest.mark.parametrize('body, value_type, directions', [
        ({'name': 'Fan'}, 'percent', ['receives', 'sends']),
        ({'value_type': 'switch'}, 'switch', ['receives', 'sends']),
        ({'directions': ['answers']}, 'percent', ['answers']),
    ], ids=['name', 'value type', 'directions'])
    def test_one_field_is_enough_for_a_change(self, tmp_path, body, value_type, directions):
        b = with_object(built(tmp_path))
        call(b, 'post', f'/api/dummies/{DUMMY}/objects', {**OBJECT, 'name': 'Second'})

        answer = call(b, 'patch', f'/api/dummies/{DUMMY}/objects/O-2', body)

        assert answer.status_code == 200, answer.text
        changed = answer.json()['object']
        assert (changed['id'], changed['value_type'], changed['directions']) == (
            f'{DUMMY}/O-2', value_type, directions)
        assert history(b)[-1] == 'edit_dummy_object'

    def test_an_empty_change_of_an_object_is_refused(self, tmp_path):
        b = with_object(built(tmp_path))
        before = b.files()

        answer = call(b, 'patch', f'/api/dummies/{DUMMY}/objects/O-1', {})

        refusal(answer, 422)
        assert b.files() == before

    def test_an_empty_change_is_refused_before_the_object_is_looked_up(self, tmp_path):
        b = built(tmp_path)

        answer = call(b, 'patch', f'/api/dummies/{DUMMY}/objects/O-9', {})

        refusal(answer, 422)

    def test_a_removed_object_is_gone(self, tmp_path):
        b = with_object(built(tmp_path))

        answer = call(b, 'delete', f'/api/dummies/{DUMMY}/objects/O-1')

        assert answer.status_code == 200 and answer.json()['messages']
        assert stored(b)['communication_objects'].get(f'{DUMMY}/O-1') is None
        assert history(b)[-1] == 'remove_dummy_object'
