"""Function routes: room templates, duplicates, functions, their previews and edits and the adoption of links."""
import pytest

from configuration.conftest import translated  # noqa: F401
from knxplain.projects.changes import LinkObject
from knxplain.projects.draft import DraftConflict
from knxplain.web.routes import functions
from projects.parameter_data import Plant
from projects.storage_data import FUNCTION, ACTOR_STATUS, ACTOR_SWITCH, BUTTON_SEND, create, house
from projects.template_data import object_id, standard_house
from web.project_data import (FOREIGN, Rig, german, isolated, pending, refusal, translated_text)  # noqa: F401

LIGHT = {'template_id': 'switch', 'name': 'Light', 'room_id': 'room-kitchen',
         'bindings': {'switch': [object_id(1), object_id(2)], 'switch_status': [object_id(1, 'O-2')]}}
HALL = {'template_id': 'switch', 'name': 'Hall light', 'room_id': 'room-hall',
        'bindings': {'switch': [object_id(4)], 'switch_status': [object_id(4, 'O-2')]},
        'addresses': {'switch': '1/0/15'}}
UNKNOWN = 'f' * 32
TOKEN = '0' * 64
GUARDS = [(403, {'headers': FOREIGN[0]}), (403, {'headers': FOREIGN[1]})]


def rig_for(tmp_path, raw=None):
    return Rig(tmp_path, functions, store=create(tmp_path, raw if raw is not None else standard_house().raw()))


def read_only(tmp_path):
    return Rig(tmp_path, functions, model=standard_house().model())


def preview(rig, wanted=None):
    return rig.client.post('/api/functions/preview', json=wanted or LIGHT).json()


def add(rig, wanted=None, **changes):
    wanted = wanted or LIGHT
    body = {**wanted, 'preview_token': preview(rig, wanted)['preview_token'], **changes}
    return rig.client.post('/api/draft/functions', json=body)


def planned(tmp_path):
    """A rig with the function 'Light' in the draft. Returns the rig and the function id."""
    rig = rig_for(tmp_path)
    return rig, add(rig).json()['function']['id']


def saved_house(tmp_path):
    """A rig whose project file already holds the function FUNCTION."""
    raw = house()
    raw['info']['group_address_style'] = 'ThreeLevel'
    return rig_for(tmp_path, raw)


def template(rig, name='Standard'):
    answer = rig.client.post('/api/room-templates', json={'name': name, 'functions': [
        {'template_id': 'switch', 'name': 'Light'}]})
    assert answer.status_code == 201, answer.text
    return answer.json()['template']


def template_preview(rig, template_id, rooms=('room-hall',), **more):
    return rig.client.post(f'/api/room-templates/{template_id}/preview', json={'room_ids': list(rooms), **more})


def commit(rig, template_id, shown, rooms=('room-hall',), **options):
    """Commit what the preview `shown` suggested, as the interface does."""
    body = {'template_id': template_id, 'preview_token': shown['preview_token'], 'room_ids': list(rooms),
            'bindings': shown['bindings']}
    return rig.client.post('/api/draft/room-templates', json=body, **options)


class TestFunctionPreviewAndCommit:
    def test_a_preview_returns_the_plan_and_saves_nothing(self, tmp_path):
        rig = rig_for(tmp_path)
        before = rig.saved()

        body = preview(rig)

        assert body['ok'] is True and body['errors'] == [] and body['address'] == '1/0/10'
        assert [a['address'] for a in body['addresses']] == ['1/0/10', '1/0/11']
        assert rig.saved() == before

    def test_the_reviewed_plan_goes_into_the_draft(self, tmp_path):
        rig = rig_for(tmp_path)
        project_file = rig.store.path.read_bytes()

        answer = add(rig)

        assert answer.status_code == 201 and answer.json()['function']['name'] == 'Light'
        assert [p['id'] for p in rig.web.draft.plans()] == [answer.json()['id']]
        assert rig.store.path.read_bytes() == project_file and not rig.web.edit_lock.locked()

    def test_a_plan_with_errors_is_refused_with_the_plan(self, tmp_path):
        rig = rig_for(tmp_path)
        wanted = {**LIGHT, 'bindings': {}}

        detail = refusal(rig, 422, lambda: rig.client.post(
            '/api/draft/functions', json={**wanted, 'preview_token': TOKEN}))

        assert detail['ok'] is False and detail['errors']

    def test_a_token_of_another_preview_is_refused(self, tmp_path):
        rig = rig_for(tmp_path)

        detail = refusal(rig, 409, lambda: add(rig, preview_token=TOKEN))

        assert detail == german('The project state changed. Please create a new preview.')

    def test_an_address_in_a_reserved_block_needs_its_confirmation(self, tmp_path):
        rig, _ = planned(tmp_path)

        detail = refusal(rig, 422, lambda: add(rig, HALL))
        warning, = preview(rig, HALL)['reservation_warnings']
        confirmed = add(rig, HALL, confirmed_reservations=[warning['id']])

        assert detail == german('Please confirm explicitly the use of the addresses in reserved blocks.')
        assert confirmed.status_code == 201

    @pytest.mark.parametrize(('status', 'options'), GUARDS, ids=['origin', 'fetch-site'])
    def test_another_website_cannot_commit(self, tmp_path, status, options):
        rig = rig_for(tmp_path)
        token = preview(rig)['preview_token']

        refusal(rig, status, lambda: rig.client.post(
            '/api/draft/functions', json={**LIGHT, 'preview_token': token}, **options))

    def test_a_read_only_project_refuses_the_commit(self, tmp_path):
        rig = read_only(tmp_path)

        refusal(rig, 409, lambda: rig.client.post('/api/draft/functions', json={**LIGHT, 'preview_token': TOKEN}))


class TestFunctionList:
    def test_saved_and_planned_functions_are_marked(self, tmp_path):
        rig, function_id = planned(tmp_path)

        listed, = rig.client.get('/api/functions').json()

        assert (listed['id'], listed['planned']) == (function_id, True)

    def test_a_function_of_the_project_file_is_not_planned(self, tmp_path):
        rig = saved_house(tmp_path)

        listed, = rig.client.get('/api/functions').json()

        assert (listed['id'], listed['planned']) == (FUNCTION, False)


class TestAdoption:
    @staticmethod
    def plant_raw():
        plant = Plant()
        actuator = plant.actuator('Actuator 1', 'Switch Actuator')
        button = plant.button('Button', 'r-kitchen')
        plant.channel(actuator, button, '1/1/1', '1/1/2')
        return plant

    def rig(self, tmp_path):
        return rig_for(tmp_path, self.plant_raw().raw())

    def test_the_proposals_come_with_the_digest_of_the_file(self, tmp_path):
        rig = self.rig(tmp_path)

        body = rig.client.get('/api/functions/adoption').json()

        assert len(body['digest']) == 64 and body['proposals'] and body['existing_links'] == []

    def test_a_read_only_project_gets_proposals_from_the_model(self, tmp_path):
        rig = Rig(tmp_path, functions, model=self.plant_raw().model())

        body = rig.client.get('/api/functions/adoption').json()

        assert len(body['proposals']) == 1

    def test_accepted_proposals_become_functions(self, tmp_path):
        rig = self.rig(tmp_path)
        body = rig.client.get('/api/functions/adoption').json()

        answer = rig.client.post('/api/functions/adopt', json={
            'digest': body['digest'], 'accepted': [{'key': body['proposals'][0]['key'], 'name': 'Kitchen light'}]})

        assert answer.status_code == 200 and rig.actions()[-1] == 'adopt_functions'
        assert [u['name'] for u in rig.client.get('/api/functions').json()] == ['Kitchen light']

    def test_an_old_digest_is_refused(self, tmp_path):
        rig = self.rig(tmp_path)
        key = rig.client.get('/api/functions/adoption').json()['proposals'][0]['key']

        detail = refusal(rig, 409, lambda: rig.client.post(
            '/api/functions/adopt', json={'digest': TOKEN, 'accepted': [{'key': key, 'name': 'x'}]}))

        assert translated_text(detail)

    @pytest.mark.parametrize(('status', 'options'), GUARDS, ids=['origin', 'fetch-site'])
    def test_another_website_cannot_adopt(self, tmp_path, status, options):
        rig = self.rig(tmp_path)
        body = rig.client.get('/api/functions/adoption').json()
        accepted = {'digest': body['digest'], 'accepted': [{'key': body['proposals'][0]['key'], 'name': 'x'}]}

        refusal(rig, status, lambda: rig.client.post('/api/functions/adopt', json=accepted, **options))


class TestDeleting:
    def test_a_saved_function_is_removed(self, tmp_path):
        rig = saved_house(tmp_path)

        answer = rig.client.delete(f'/api/functions/{FUNCTION}')

        assert answer.status_code == 200 and rig.actions()[-1] == 'remove_function'
        assert rig.store.data['function_units'] == {}

    def test_a_planned_function_is_not_found(self, tmp_path):
        rig, function_id = planned(tmp_path)

        detail = refusal(rig, 404, lambda: rig.client.delete(f'/api/functions/{function_id}'))

        assert translated_text(detail)

    @pytest.mark.parametrize(('status', 'options'), GUARDS, ids=['origin', 'fetch-site'])
    def test_another_website_cannot_delete(self, tmp_path, status, options):
        rig = saved_house(tmp_path)

        refusal(rig, status, lambda: rig.client.delete(f'/api/functions/{FUNCTION}', **options))


class TestEditPreview:
    def test_a_preview_of_a_saved_function_keeps_its_objects(self, tmp_path):
        rig = saved_house(tmp_path)

        body = rig.client.post(f'/api/functions/{FUNCTION}/preview', json={'name': 'Big light'}).json()

        assert body['ok'] is True and body['function']['name'] == 'Big light'
        assert body['function']['roles']['switch']['objects'] == [ACTOR_SWITCH, BUTTON_SEND]

    def test_a_preview_of_a_planned_function_keeps_its_objects(self, tmp_path):
        rig, function_id = planned(tmp_path)

        body = rig.client.post(f'/api/functions/{function_id}/preview', json={'name': 'Big light'}).json()

        assert body['ok'] is True
        assert body['function']['roles']['switch']['objects'] == LIGHT['bindings']['switch']

    def test_a_link_of_an_open_plan_does_not_join_a_saved_function(self, tmp_path):
        raw = house()
        raw['info']['group_address_style'] = 'ThreeLevel'
        free = f'{BUTTON_SEND[:-6]}/O-2_R-1'
        raw['communication_objects'][free] = {**raw['communication_objects'][BUTTON_SEND], 'number': 2,
                                              'group_address_links': []}
        raw['devices'][raw['communication_objects'][free]['device_id']]['communication_object_ids'].append(free)
        rig = rig_for(tmp_path, raw)
        rig.web.draft._model = rig.web.ctx.model.with_changes([LinkObject(free, '1/1/11')])

        body = rig.client.post(f'/api/functions/{FUNCTION}/preview', json={'name': 'x'}).json()

        assert body['function']['roles']['switch_status']['objects'] == [ACTOR_STATUS]

    def test_a_link_of_an_open_plan_does_not_join_a_planned_function(self, tmp_path):
        rig, function_id = planned(tmp_path)
        rig.web.draft._model = rig.web.draft.model.with_changes([LinkObject(object_id(4), '1/0/11')])
        records = rig.web.draft.plans()
        others = [{'changes': []}, {'function': {'id': UNKNOWN, 'roles': {}}}]
        rig.web.draft.plans = lambda: [*others, *records]

        body = rig.client.post(f'/api/functions/{function_id}/preview', json={'name': 'x'}).json()

        assert body['function']['roles']['switch_status']['objects'] == [object_id(1, 'O-2')]

    def test_an_unknown_function_is_not_found(self, tmp_path):
        rig = rig_for(tmp_path)

        detail = refusal(rig, 404, lambda: rig.client.post(f'/api/functions/{UNKNOWN}/preview', json={'name': 'x'}))

        assert detail == german('This function no longer exists.')

    def test_a_project_without_functions_has_no_function_to_edit(self, tmp_path):
        rig = rig_for(tmp_path)
        assert 'function_units' not in rig.web.ctx.model.project_data()

        refusal(rig, 404, lambda: rig.client.post(f'/api/functions/{FUNCTION}/preview', json={'name': 'x'}))


def edit(rig, function_id, wanted, **changes):
    token = rig.client.post(f'/api/functions/{function_id}/preview', json=wanted).json()['preview_token']
    return rig.client.patch(f'/api/functions/{function_id}', json={**wanted, 'preview_token': token, **changes})


class TestEditing:
    def test_a_saved_function_is_changed_in_the_project_file(self, tmp_path):
        rig = saved_house(tmp_path)

        answer = edit(rig, FUNCTION, {'name': 'Big light'})

        body = answer.json()
        assert answer.status_code == 200 and body['function']['name'] == 'Big light'
        assert 'Big light' in body['messages'][0] and translated_text(body['messages'][0])
        assert body['dropped_plans'] == []
        assert rig.actions()[-1] == 'edit_function'
        assert rig.store.data['function_units'][FUNCTION]['name'] == 'Big light'
        assert not rig.web.edit_lock.locked()

    def test_a_planned_function_is_changed_in_the_draft(self, tmp_path):
        rig, function_id = planned(tmp_path)
        project_file = rig.store.path.read_bytes()

        body = edit(rig, function_id, {'name': 'Big light'}).json()

        assert body['function']['name'] == 'Big light' and body['dropped_plans'] == []
        assert 'Big light' in body['messages'][0] and translated_text(body['messages'][0])
        assert body['plan']['function']['name'] == 'Big light'
        assert [p['function']['name'] for p in rig.web.draft.plans()] == ['Big light']
        assert rig.store.path.read_bytes() == project_file

    def test_a_draft_that_later_changes_need_is_refused(self, tmp_path):
        rig, function_id = planned(tmp_path)

        def conflict(*args):
            raise DraftConflict(german('This function draft no longer exists.'))
        rig.web.draft.replace_function = conflict

        detail = refusal(rig, 409, lambda: edit(rig, function_id, {'name': 'x'}))

        assert detail == german('This function draft no longer exists.')

    def test_a_token_of_another_preview_is_refused(self, tmp_path):
        rig = saved_house(tmp_path)

        refusal(rig, 409, lambda: rig.client.patch(
            f'/api/functions/{FUNCTION}', json={'name': 'x', 'preview_token': TOKEN}))

    def test_moving_into_another_area_needs_its_confirmation(self, tmp_path):
        rig, function_id = planned(tmp_path)
        wanted = {'name': 'Light', 'room_id': 'room-bedroom'}

        detail = refusal(rig, 422, lambda: edit(rig, function_id, wanted))
        confirmed = edit(rig, function_id, wanted, confirmed_address_move=True)

        assert detail == german('Please confirm explicitly the change of every group address.')
        assert confirmed.status_code == 200
        assert confirmed.json()['function']['roles']['switch']['address'] == '1/1/10'

    def test_reserved_addresses_need_their_confirmation(self, tmp_path):
        rig, _ = planned(tmp_path)
        other = add(rig, {**HALL, 'addresses': {}}).json()['function']['id']
        wanted = {'name': 'Hall light', 'addresses': {'switch': '1/0/15'}}

        detail = refusal(rig, 422, lambda: edit(rig, other, wanted))

        assert detail == german('Please confirm explicitly the use of the addresses in reserved blocks.')
        warnings = rig.client.post(f'/api/functions/{other}/preview', json=wanted).json()['reservation_warnings']
        assert edit(rig, other, wanted, confirmed_reservations=[w['id'] for w in warnings]).status_code == 200

    @pytest.mark.parametrize(('status', 'options'), GUARDS, ids=['origin', 'fetch-site'])
    def test_another_website_cannot_edit(self, tmp_path, status, options):
        rig = saved_house(tmp_path)

        refusal(rig, status, lambda: rig.client.patch(
            f'/api/functions/{FUNCTION}', json={'name': 'x', 'preview_token': TOKEN}, **options))


class TestRoomTemplates:
    def test_a_template_is_created_and_listed(self, tmp_path):
        rig = rig_for(tmp_path)

        created = template(rig)
        listed, = rig.client.get('/api/room-templates').json()

        assert (created['name'], created['version']) == ('Standard', 1)
        assert listed['id'] == created['id'] and rig.actions()[-1] == 'create_room_template'

    def test_saving_a_template_keeps_the_functions_the_draft_made_from_it(self, tmp_path):
        rig = rig_for(tmp_path)
        created = template(rig)
        commit(rig, created['id'], template_preview(rig, created['id']).json())

        answer = rig.client.patch(f'/api/room-templates/{created["id"]}', json={
            'name': 'Other', 'version': 1, 'functions': [{**created['functions'][0]}]})

        body = answer.json()
        assert answer.status_code == 200 and body['rooms'] == ['room-hall']
        assert (body['template']['name'], body['template']['version']) == ('Other', 2)
        assert len(body['template']['applications']) == 1 and rig.actions()[-1] == 'update_room_template'

    def test_an_old_version_cannot_be_saved_or_deleted(self, tmp_path):
        rig = rig_for(tmp_path)
        url = f'/api/room-templates/{template(rig)["id"]}'

        refusal(rig, 409, lambda: rig.client.patch(url, json={'name': 'x', 'version': 7, 'functions': []}))
        detail = refusal(rig, 409, lambda: rig.client.request('DELETE', url, json={'version': 7}))

        assert translated_text(detail)

    def test_a_template_is_deleted(self, tmp_path):
        rig = rig_for(tmp_path)
        created = template(rig)

        answer = rig.client.request('DELETE', f'/api/room-templates/{created["id"]}', json={'version': 1})

        assert answer.status_code == 200 and rig.client.get('/api/room-templates').json() == []
        assert rig.actions()[-1] == 'delete_room_template'

    def test_creating_twice_keeps_the_functions_of_the_draft_alive(self, tmp_path):
        rig = rig_for(tmp_path)
        created = template(rig)
        commit(rig, created['id'], template_preview(rig, created['id']).json())

        template(rig, 'Second')

        stored = rig.store.data['room_templates'][created['id']]
        assert len(stored['applications']) == 1

    def test_deleting_keeps_the_index_of_other_templates_with_draft_functions(self, tmp_path):
        rig = rig_for(tmp_path)
        created, other = template(rig), template(rig, 'Second')
        commit(rig, created['id'], template_preview(rig, created['id']).json())

        rig.client.request('DELETE', f'/api/room-templates/{other["id"]}', json={'version': 1})

        assert len(rig.store.data['room_templates'][created['id']]['applications']) == 1

    @pytest.mark.parametrize('call', [
        lambda c, url, options: c.post('/api/room-templates', json={'name': 'n', 'functions': []}, **options),
        lambda c, url, options: c.patch(url, json={'name': 'n', 'version': 1, 'functions': []}, **options),
        lambda c, url, options: c.request('DELETE', url, json={'version': 1}, **options),
    ], ids=['create', 'update', 'delete'])
    @pytest.mark.parametrize('headers', FOREIGN, ids=['origin', 'fetch-site'])
    def test_another_website_cannot_change_templates(self, tmp_path, call, headers):
        rig = rig_for(tmp_path)
        url = f'/api/room-templates/{template(rig)["id"]}'

        refusal(rig, 403, lambda: call(rig.client, url, {'headers': headers}))


class TestApplyingTemplates:
    def test_a_preview_plans_the_rooms_and_saves_nothing(self, tmp_path):
        rig = rig_for(tmp_path)
        created = template(rig)
        before = rig.saved()

        body = template_preview(rig, created['id']).json()

        assert body['ok'] is True and body['functions'] == 1 and rig.saved() == before
        assert not rig.web.edit_lock.locked()

    def test_given_bindings_are_used(self, tmp_path):
        rig = rig_for(tmp_path)
        created = template(rig)
        function_id = created['functions'][0]['id']
        bindings = {'room-hall': {function_id: {'switch': [object_id(4)], 'switch_status': []}}}

        body = template_preview(rig, created['id'], bindings=bindings).json()

        assert body['bindings']['room-hall'][function_id]['switch_status'] == []

    def test_the_reviewed_plans_go_into_the_index_and_the_draft(self, tmp_path):
        rig = rig_for(tmp_path)
        created = template(rig)
        shown = template_preview(rig, created['id']).json()

        answer = commit(rig, created['id'], shown)

        body = answer.json()
        assert answer.status_code == 201 and len(body['plans']) == 1 and body['dropped_plans'] == []
        assert rig.actions()[-1] == 'apply_room_template' and len(rig.web.draft.plans()) == 1
        assert not rig.web.edit_lock.locked()

    def test_the_bindings_of_the_commit_are_planned(self, tmp_path):
        rig = rig_for(tmp_path)
        created = template(rig)
        function_id = created['functions'][0]['id']
        bindings = {'room-hall': {function_id: {'switch': [object_id(4)], 'switch_status': []}}}
        token = template_preview(rig, created['id'], bindings=bindings).json()['preview_token']

        answer = rig.client.post('/api/draft/room-templates', json={
            'template_id': created['id'], 'room_ids': ['room-hall'], 'preview_token': token, 'bindings': bindings})

        assert answer.status_code == 201, answer.text
        linked = [c['object_id'] for c in answer.json()['plans'][0]['changes'] if c['kind'] == 'link_object']
        assert linked == [object_id(4)]

    def test_an_unknown_template_is_not_found(self, tmp_path):
        rig = rig_for(tmp_path)

        detail = refusal(rig, 404, lambda: template_preview(rig, UNKNOWN))

        assert translated_text(detail)

    def test_an_old_preview_is_refused(self, tmp_path):
        rig = rig_for(tmp_path)
        created = template(rig)

        shown = {**template_preview(rig, created['id']).json(), 'preview_token': TOKEN}

        detail = refusal(rig, 409, lambda: commit(rig, created['id'], shown))

        assert translated_text(detail)

    def test_a_conflict_returns_the_preview(self, tmp_path):
        rig = rig_for(tmp_path)
        created = template(rig)
        bindings = {'room-hall': {created['functions'][0]['id']: {'switch': ['nothing']}}}
        token = template_preview(rig, created['id'], bindings=bindings).json()['preview_token']

        detail = refusal(rig, 422, lambda: rig.client.post('/api/draft/room-templates', json={
            'template_id': created['id'], 'room_ids': ['room-hall'], 'preview_token': token, 'bindings': bindings}))

        assert detail['ok'] is False and detail['conflicts']

    def test_too_many_functions_name_their_code(self, tmp_path):
        rig = rig_for(tmp_path)
        created = rig.client.post('/api/room-templates', json={'name': 'Many', 'functions': [
            {'template_id': 'switch', 'name': f'Light {number}'} for number in range(30)]}).json()['template']
        rooms = ['room-kitchen', 'room-hall', 'room-bedroom']

        detail = refusal(rig, 422, lambda: template_preview(rig, created['id'], rooms))

        assert detail['code'] == 'too_many_functions' and translated_text(detail['errors'][0])

    def test_an_invalid_request_is_refused_with_its_text(self, tmp_path):
        rig = rig_for(tmp_path)
        created = template(rig)

        detail = refusal(rig, 422, lambda: template_preview(rig, created['id'], []))

        assert translated_text(detail)

    @pytest.mark.parametrize('headers', FOREIGN, ids=['origin', 'fetch-site'])
    def test_another_website_cannot_apply(self, tmp_path, headers):
        rig = rig_for(tmp_path)
        created = template(rig)
        shown = template_preview(rig, created['id']).json()

        refusal(rig, 403, lambda: commit(rig, created['id'], shown, headers=headers))

    def test_a_read_only_project_refuses_to_apply(self, tmp_path):
        rig = read_only(tmp_path)

        refusal(rig, 409, lambda: commit(rig, UNKNOWN, {'preview_token': TOKEN, 'bindings': {}}))


def duplicate(rig, function_id, rooms=('room-hall',), **more):
    return rig.client.post(f'/api/functions/{function_id}/duplicate/preview', json={'room_ids': list(rooms), **more})


class TestDuplicates:
    def test_a_preview_suggests_objects_and_saves_nothing(self, tmp_path):
        rig, function_id = planned(tmp_path)
        before = rig.saved()

        body = duplicate(rig, function_id).json()

        assert body['ok'] is True and body['bindings']['room-hall']['switch'] == [object_id(4)]
        assert rig.saved() == before and not rig.web.edit_lock.locked()

    def test_given_bindings_are_planned_and_committed(self, tmp_path):
        rig, function_id = planned(tmp_path)
        bindings = {'room-hall': {'switch': [object_id(4)], 'switch_status': []}}
        body = duplicate(rig, function_id, bindings=bindings).json()

        answer = rig.client.post('/api/draft/function-duplicates', json={
            'function_id': function_id, 'room_ids': ['room-hall'], 'preview_token': body['preview_token'],
            'bindings': bindings})

        assert body['bindings']['room-hall']['switch_status'] == []
        assert answer.status_code == 201 and len(answer.json()['plans']) == 1
        assert len(rig.web.draft.plans()) == 2 and not rig.web.edit_lock.locked()

    def test_an_unknown_function_is_not_found(self, tmp_path):
        rig = rig_for(tmp_path)

        refusal(rig, 404, lambda: duplicate(rig, UNKNOWN))

    def test_an_old_preview_is_refused(self, tmp_path):
        rig, function_id = planned(tmp_path)

        bindings = duplicate(rig, function_id).json()['bindings']

        refusal(rig, 409, lambda: rig.client.post('/api/draft/function-duplicates', json={
            'function_id': function_id, 'room_ids': ['room-hall'], 'preview_token': TOKEN, 'bindings': bindings}))

    @pytest.mark.parametrize('headers', FOREIGN, ids=['origin', 'fetch-site'])
    def test_another_website_cannot_commit_duplicates(self, tmp_path, headers):
        rig, function_id = planned(tmp_path)
        shown = duplicate(rig, function_id).json()

        refusal(rig, 403, lambda: rig.client.post('/api/draft/function-duplicates', json={
            'function_id': function_id, 'room_ids': ['room-hall'], 'preview_token': shown['preview_token'],
            'bindings': shown['bindings']}, headers=headers))
