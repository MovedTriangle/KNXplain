"""The API contract of the web frontend against the real routes, request models and answers.

A required field that disappears or changes its type, a changed status code or a new mandatory request field turns a
test red before the interface breaks. The live tests use a synthetic project in `tmp_path` and no bus.
"""
import re
import time
from typing import get_args

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from devices.profile_data import SWITCH_DPT, RawProject, hex_id
from knxplain.projects.model import ProjectModel
from knxplain.web.app import create_app
from knxplain.web.launcher import Launcher
from programming.test_end_to_end import CHANGE, RUNNING, configuration, house  # noqa: F401  (fixture `house`)
from projects import storage_data
from projects.storage_data import ACTOR, ACTOR_SWITCH, BUTTON_SEND, FUNCTION, KITCHEN
from configuration.service_fixtures import DEVICE
from web.contract import CONTRACT, ENDPOINTS, STATIC, assert_as_contracted, problems

WRITING = {'POST', 'PUT', 'PATCH', 'DELETE'}
# Without a connected bus, a reading, a manual or a second project state there is no successful answer. The tests of
# the routes cover these endpoints. Here their path, status, request model and example are checked.
NO_LIVE_ANSWER = {
    'bus-test.send', 'refresh.start', 'discovery.start', 'discovery.adopt', 'devices.identity-read',
    'configuration.read', 'draft.dry-run', 'programming.recover', 'configuration-draft.remove',
    'parameters.intents', 'parameters.objects', 'parameters.intent', 'parameters.copy', 'parameters.help',
    'project.product-data.add', 'project.product-data.delete', 'project.setup.start-mode', 'functions.adopt',
    'project.manuals.add', 'project.manuals.assign', 'project.manuals.file', 'project.manuals.delete',
    'address.preview', 'address.execute', 'address.rollback-preview', 'address.recover',
    'new-devices.factory-query', 'new-devices.programming-mode', 'new-devices.preview', 'new-devices.execute',
}
NEEDS_READING = {
    'configuration.get', 'configuration.put', 'parameters.search', 'project.product-data.file',
    'programming.preview', 'programming.execute', 'programming.status', 'programming.batch.preview',
    'programming.batch.execute', 'programming.batch.status',
}
PLAIN_READS = sorted(
    name for name, entry in ENDPOINTS.items()
    if entry['app'] == 'project' and entry['method'] == 'GET' and name not in NO_LIVE_ANSWER | NEEDS_READING)


@pytest.fixture(autouse=True)
def fresh_caches():
    storage_data.facts._CACHE.clear()


def house_with_free_objects():
    """The house of `storage_data` plus a second actuator and a second button in the kitchen, both without links."""
    raw, spare = storage_data.house(), RawProject()
    actuator = spare.device(4, name='Spare actuator', hardware='Switch Actuator')
    button = spare.device(5, name='Spare button', hardware='Push Button')
    spare.object(actuator, 'O-1_R-1', 1, 'Channel A', 'Switch', write=True)
    spare.object(actuator, 'O-2_R-1', 2, 'Channel A', 'Status', SWITCH_DPT, transmit=True)
    spare.object(button, 'O-1_R-1', 1, 'Rocker 1', 'Send', transmit=True)
    for part in ('devices', 'communication_objects'):
        raw[part].update(spare.raw()[part])
    raw['info']['group_address_style'] = 'ThreeLevel'
    raw['locations']['House']['spaces']['Ground']['spaces']['Kitchen']['devices'] += [actuator, button]
    return raw


FREE_SWITCH, FREE_STATUS, FREE_BUTTON = (f'{hex_id(4)}/O-1_R-1', f'{hex_id(4)}/O-2_R-1', f'{hex_id(5)}/O-1_R-1')


@pytest.fixture
def client(tmp_path):
    store = storage_data.create(tmp_path, house_with_free_objects())
    with TestClient(create_app(store=store, draft_path=tmp_path / 'draft.json', bus=False)) as test_client:
        yield test_client


@pytest.fixture
def launcher(tmp_path):
    folder = tmp_path / 'projects' / 'home'
    folder.mkdir(parents=True)
    storage_data.create(folder)
    with TestClient(Launcher(tmp_path / 'projects')) as test_client:
        yield test_client


def call(client, name, body=None, /, **params):
    entry = ENDPOINTS[name]
    path = entry['path'].format(**{**entry.get('params', {}), **params})
    options = {} if body is None else {'json': body}
    if body is not None:
        assert problems(entry['request'], body) == [], name
    response = client.request(entry['method'], path, **options)
    assert_as_contracted(response, name)
    return response.json() if response.content and not entry.get('content_type') else None


def calls(script):
    """The endpoint names that a script of the frontend passes to `Api.request` or `kit.api`."""
    return set(re.findall(r'\b(?:Api\.request|[kK]it\.api)\(\s*"([^"]+)"', script.read_text(encoding='utf-8')))


class TestShapeCheck:
    @pytest.mark.parametrize('shape, value', [
        ({'object': {'id': 'string'}}, {'id': 'a', 'more': 1}),
        ({'object': {'note': 'string?'}}, {}),
        ({'object': {'note': 'string?'}}, {'note': None}),
        ({'array': 'number'}, []),
        ({'enum': ['a'], 'open': True}, 'b'),
        ({'const': True}, True),
        ('any', [1]),
    ], ids=['extra field', 'optional absent', 'optional null', 'empty array', 'open enum', 'const', 'any'])
    def test_a_fitting_value_has_no_problem(self, shape, value):
        assert problems(shape, value) == []

    @pytest.mark.parametrize('shape, value, place', [
        ({'object': {'id': 'string'}}, {}, '$.id'),
        ({'object': {'id': 'string'}}, {'id': None}, '$.id'),
        ({'object': {'id': 'number'}}, {'id': True}, '$.id'),
        ({'object': {'note': 'string?'}}, {'note': 3}, '$.note'),
        ({'array': {'object': {'id': 'string'}}}, [{'id': 'a'}, {}], '$[1].id'),
        ({'array': 'string'}, {}, '$'),
        ({'object': {}}, [], '$'),
        ({'enum': ['a']}, 'b', '$'),
        ({'enum': ['a'], 'open': True}, None, '$'),
        ({'const': True}, 1, '$'),
    ], ids=['missing', 'null', 'boolean is no number', 'optional of wrong type', 'item', 'no array', 'no object',
            'closed enum', 'enum null', 'const type'])
    def test_a_problem_names_its_place(self, shape, value, place):
        found = problems(shape, value)

        assert len(found) == 1 and found[0].startswith(f'{place}:')


class TestContractFile:
    @pytest.mark.parametrize('name', sorted(ENDPOINTS))
    def test_an_entry_is_complete_and_its_examples_fit(self, name):
        entry = ENDPOINTS[name]

        assert entry['app'] in {'project', 'launcher'} and entry['method'] in WRITING | {'GET'}
        assert set(re.findall(r'\{(\w+)\}', entry['path'])) == set(entry.get('params', {}))
        assert (entry['method'] in WRITING) == ('request' in entry)
        assert (entry['response'] is None) or problems(entry['response'], entry['example']) == []
        assert 'example_request' not in entry or problems(entry['request'], entry['example_request']) == []
        assert entry['status'] != 204 or entry['response'] is None
        assert {kind for kinds in entry.get('errors', {}).values() for kind in kinds} <= set(CONTRACT['errors'])

    def test_the_example_of_a_bus_event_fits(self):
        event = CONTRACT['events']['bus.event']

        assert problems(event['shape'], event['example']) == []

    def test_an_approval_needs_the_token_the_digest_and_the_confirmation(self):
        single = ENDPOINTS['programming.execute']['request']['object']
        batch = ENDPOINTS['programming.batch.execute']['request']['object']

        assert single == {'review_token': 'string', 'approval_digest': 'string', 'confirmed': {'const': True}}
        assert batch == {'batch_token': 'string', 'batch_digest': 'string', 'confirmed': {'const': True}}

    def test_the_scripts_call_only_known_endpoints(self):
        called = {name for script in STATIC.glob('*.js') for name in calls(script)}

        assert len(called) > 50 and called <= set(ENDPOINTS)

    @pytest.mark.parametrize('script', ['parameters-view.js', 'parameters-actions-view.js'])
    def test_the_parameter_views_never_call_a_programming_route(self, script):
        called = calls(STATIC / script)

        assert called and not [name for name in called if name.startswith(('programming.', 'address.', 'new-devices.'))]

    def test_every_endpoint_has_a_live_test_or_a_named_reason(self):
        live = set(PLAIN_READS) | NEEDS_READING | TestWrites.COVERED | {
            name for name, entry in ENDPOINTS.items() if entry['app'] == 'launcher'}

        assert live | NO_LIVE_ANSWER == set(ENDPOINTS)
        assert not live & NO_LIVE_ANSWER


class TestRoutes:
    @pytest.fixture(scope='class')
    @classmethod
    def apps(cls, tmp_path_factory):
        raw = storage_data.house()
        return {'project': create_app(ProjectModel(raw), bus=False),
                'launcher': Launcher(tmp_path_factory.mktemp('projects')).api}

    @pytest.mark.parametrize('name', sorted(ENDPOINTS))
    def test_the_route_has_the_status_and_accepts_the_request(self, apps, name):
        entry = ENDPOINTS[name]
        routes = [route for route in apps[entry['app']].routes if isinstance(route, APIRoute)
                  and route.path == entry['path'] and entry['method'] in route.methods]

        assert len(routes) == 1
        assert (routes[0].status_code or 200) == entry['status']
        if routes[0].body_field is None:
            assert entry.get('request') in (None, {'object': {}})
            return
        annotation, wanted = routes[0].body_field.field_info.annotation, set(entry['request']['object'])
        model = next((part for part in get_args(annotation) if part is not type(None)), annotation)  # optional body
        required = {field for field, info in model.model_fields.items() if info.is_required()}
        assert required <= wanted <= set(model.model_fields)
        model.model_validate(entry['example_request'])


class TestReads:
    @pytest.mark.parametrize('name', PLAIN_READS)
    def test_the_answer_fits_the_contract(self, client, name):
        call(client, name, function_id=FUNCTION, address=ACTOR, name='address-list')

    @pytest.mark.parametrize('name', ['devices.list', 'objects.list', 'group-addresses.list', 'functions.list',
                                      'function-groups.list', 'logic-sim.senders'])
    def test_the_lists_of_the_project_are_not_empty(self, client, name):
        answer = call(client, name)

        assert answer if isinstance(answer, list) else any(answer.values())


BINDINGS = {'switch': [FREE_BUTTON, FREE_SWITCH], 'switch_status': [FREE_STATUS]}
SWITCHING = {'template_id': 'switch', 'name': 'Table light', 'room_id': KITCHEN, 'bindings': BINDINGS}
TEMPLATE = {'name': 'Standard room', 'functions': [{'template_id': 'switch', 'name': 'Light'}]}


class TestWrites:
    COVERED = {
        'devices.update', 'spaces.create', 'spaces.rename', 'spaces.delete', 'dummies.create', 'dummies.update',
        'dummies.delete', 'dummies.objects.create', 'dummies.objects.update', 'dummies.objects.delete',
        'project.details.put', 'project.setup.put', 'function-groups.create', 'function-groups.update',
        'function-groups.delete', 'functions.preview', 'draft.functions.add', 'functions.edit.preview',
        'functions.edit', 'functions.delete', 'connections.preview', 'draft.connections.add', 'draft.remove',
        'logic-sim.run', 'logic-sim.cases.put', 'logic-sim.cases.delete', 'room-templates.create',
        'room-templates.update', 'room-templates.delete', 'room-templates.preview', 'draft.room-templates.add',
        'functions.duplicate.preview', 'draft.function-duplicates.add',
    }

    def test_building_and_details(self, client):
        call(client, 'devices.update', {'space_id': KITCHEN}, address=ACTOR)
        room = call(client, 'spaces.create', ENDPOINTS['spaces.create']['example_request'])
        call(client, 'spaces.rename', {'name': 'Study'}, space_id=room['id'])
        call(client, 'spaces.delete', space_id=room['id'])
        call(client, 'project.details.put', ENDPOINTS['project.details.put']['example_request'])
        call(client, 'project.setup.put', ENDPOINTS['project.setup.put']['example_request'])

    def test_dummy_devices(self, client):
        call(client, 'dummies.create', ENDPOINTS['dummies.create']['example_request'])
        dummy = next(row for row in client.get('/api/devices').json() if row['name'] == 'Home Assistant')['id']
        call(client, 'dummies.update', {'name': 'HA'}, device_id=dummy)
        call(client, 'dummies.objects.create', ENDPOINTS['dummies.objects.create']['example_request'],
             device_id=dummy)
        item = next(row for row in client.get('/api/objects').json() if row['id'].startswith(dummy))
        local = item['id'].split('/', 1)[1]
        call(client, 'dummies.objects.update', {'name': 'Level'}, device_id=dummy, object_id=local)
        call(client, 'dummies.objects.delete', device_id=dummy, object_id=local)
        call(client, 'dummies.delete', device_id=dummy)

    def test_function_groups(self, client):
        call(client, 'function-groups.create', ENDPOINTS['function-groups.create']['example_request'])
        group = next(row for row in call(client, 'function-groups.list') if row['main_group'] == 20)
        call(client, 'function-groups.update', {
            'name': 'Garden', 'main_group': 20, 'entries': group['entries'], 'expected': group['fingerprint']},
            group_id=group['id'])
        group = next(row for row in call(client, 'function-groups.list') if row['main_group'] == 20)
        call(client, 'function-groups.delete', {'expected': group['fingerprint']}, group_id=group['id'])

    def test_a_planned_function(self, client):
        preview = call(client, 'functions.preview', SWITCHING)
        call(client, 'draft.functions.add', {**SWITCHING, 'preview_token': preview['preview_token'],
                                             'confirmed_reservations': []})
        call(client, 'draft.remove', plan_id=call(client, 'draft.list')[0]['id'])

    def test_a_stored_function(self, client):
        preview = call(client, 'functions.edit.preview', {'name': 'Main light'}, function_id=FUNCTION)
        call(client, 'functions.edit', {'name': 'Main light', 'preview_token': preview['preview_token'],
                                       'confirmed_reservations': []}, function_id=FUNCTION)

    def test_a_deleted_function(self, client):
        call(client, 'functions.delete', function_id=FUNCTION)

    def test_a_connection(self, client):
        entries = [{'kind': 'connection', 'request': {'sender': BUTTON_SEND, 'receiver': FREE_SWITCH}}]
        preview = call(client, 'connections.preview', {'entries': entries})
        call(client, 'draft.connections.add', {'entries': entries, 'preview_token': preview['preview_token'],
                                               'confirmed_reservations': []})

    def test_the_logic_simulation(self, client):
        stimulus = {'sender_object_id': BUTTON_SEND, 'value': 'Ein'}
        call(client, 'logic-sim.run', stimulus)
        call(client, 'logic-sim.cases.put', {'name': 'On', 'stimulus': stimulus,
                                             'expect': [{'object_id': ACTOR_SWITCH, 'value': 'Ein'}]})
        call(client, 'logic-sim.cases.delete')

    def test_room_templates(self, client):
        template = call(client, 'room-templates.create', TEMPLATE)['template']
        call(client, 'room-templates.update', {**TEMPLATE, 'version': template['version']},
             template_id=template['id'])
        template = call(client, 'room-templates.list')[0]
        rooms = {'room_ids': [KITCHEN]}
        bindings = {KITCHEN: {template['functions'][0]['id']: BINDINGS}}
        preview = call(client, 'room-templates.preview', {**rooms, 'bindings': bindings}, template_id=template['id'])
        call(client, 'draft.room-templates.add', {
            **rooms, 'template_id': template['id'], 'bindings': preview['bindings'],
            'preview_token': preview['preview_token']})
        call(client, 'room-templates.delete', {'version': template['version']}, template_id=template['id'])

    def test_a_duplicated_function(self, client):
        rooms = {'room_ids': [KITCHEN]}
        preview = call(client, 'functions.duplicate.preview', {**rooms, 'bindings': {KITCHEN: BINDINGS}},
                       function_id=FUNCTION)
        call(client, 'draft.function-duplicates.add', {
            **rooms, 'function_id': FUNCTION, 'bindings': preview['bindings'],
            'preview_token': preview['preview_token']})


class TestLauncher:
    def test_the_project_list_and_the_change_of_the_project(self, launcher):
        call(launcher, 'projects.create', {'name': 'Second house'})
        listed = call(launcher, 'projects.list')
        opened = call(launcher, 'projects.open', slug='home')
        closed = call(launcher, 'projects.close')

        assert len(listed['projects']) == 2
        assert (opened['active'], closed['active']) == ('home', None)

    def test_a_project_that_cannot_be_read_stays_in_the_list_with_its_error(self, launcher, tmp_path):
        (tmp_path / 'projects/broken').mkdir()
        (tmp_path / 'projects/broken/project.json').write_text('{nope')

        assert any(row.get('error') for row in call(launcher, 'projects.list')['projects'])


def finished(client, name, key, **params):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        report = call(client, name, **params)
        if report[key] not in RUNNING | {'running'}:
            return report
        time.sleep(.01)
    raise AssertionError(f'the job did not end: {report}')


@pytest.mark.e2e
class TestProgramming:
    """The approval flows with a product, a reading and the local device model."""

    def test_the_configuration(self, house):  # noqa: F811
        opened = call(house.client, 'configuration.get', address=DEVICE)
        call(house.client, 'configuration.put', {'fingerprint': opened['fingerprint'], 'parameters': CHANGE},
             address=DEVICE)
        response = house.client.get(f'/api/devices/{DEVICE}/parameters/search', params={'q': 'byte'})
        assert_as_contracted(response, 'parameters.search')
        call(house.client, 'project.product-data.file', name='device.knxprod')

    def test_a_single_job(self, house):  # noqa: F811
        review = call(house.client, 'programming.preview', {
            'fingerprint': configuration(house)['fingerprint'], 'parameters': CHANGE, 'mode': 'simulation'},
            address=DEVICE)
        job = call(house.client, 'programming.execute', {
            'review_token': review['review_token'], 'approval_digest': review['approval_digest'],
            'confirmed': True}, address=DEVICE)

        assert finished(house.client, 'programming.status', 'status', job_id=job['job_id'])['success']

    def test_a_batch_job(self, house):  # noqa: F811
        review = call(house.client, 'programming.batch.preview', {'mode': 'simulation', 'devices': [
            {'device_id': DEVICE, 'fingerprint': configuration(house)['fingerprint'], 'parameters': CHANGE}]})
        batch = call(house.client, 'programming.batch.execute', {
            'batch_token': review['batch_token'], 'batch_digest': review['batch_digest'], 'confirmed': True})

        finished(house.client, 'programming.batch.status', 'status', batch_id=batch['batch_id'])
