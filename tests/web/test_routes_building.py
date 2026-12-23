"""Building routes: spaces, group addresses, objects, matrix, focus graph, group ranges and function groups."""
import pytest

from knxplain.projects.custom_addresses import digest
from knxplain.web.routes import building
from projects.storage_data import (
    ACTOR, ACTOR_SWITCH, BUTTON, BUTTON_SEND, FUNCTION, GROUND, KITCHEN, create, house, model)
from web.project_data import (FOREIGN, Rig, german, isolated, refusal, translated_text)  # noqa: F401

UNKNOWN = 'f' * 32
TOKEN = '0' * 64
GROUP = {'name': 'Blinds', 'main_group': 12, 'entries': [{'name': 'Up', 'dpt': '1.008'}]}


def rig_for(tmp_path, raw=None):
    return Rig(tmp_path, building, store=create(tmp_path, raw if raw is not None else house()))


def read_only(tmp_path):
    return Rig(tmp_path, building, model=model())


def rooms(rig):
    return rig.store.data['locations']['House']['spaces']['Ground']['spaces']


def draft_address(rig):
    """Give the draft model one more group address than the project file."""
    raw = house()
    raw['group_addresses']['1/1/99'] = {'name': 'Planned', 'dpt': None, 'communication_object_ids': []}
    rig.web.draft._model = model(raw)


def group(rig, **changes):
    answer = rig.client.post('/api/function-groups', json={**GROUP, **changes})
    assert answer.status_code == 201, answer.text
    return answer.json()['group']


class TestSpaces:
    def test_the_space_types_say_what_may_lie_where(self, tmp_path):
        body = rig_for(tmp_path).client.get('/api/space-types').json()

        assert 'Room' in body['children']['Floor'] and body['top_level'] and body['labels']

    def test_a_new_space_is_created_below_its_parent_and_its_id_returned(self, tmp_path):
        rig = rig_for(tmp_path)

        answer = rig.client.post('/api/spaces', json={'parent_id': GROUND, 'name': 'Office', 'type': 'Room'})

        assert answer.status_code == 201
        assert rooms(rig)['Office']['identifier'] == answer.json()['id']
        assert answer.json()['messages'] and rig.actions()[-1] == 'add_space'

    def test_a_space_that_cannot_lie_there_is_refused(self, tmp_path):
        rig = rig_for(tmp_path)

        detail = refusal(rig, 422, lambda: rig.client.post(
            '/api/spaces', json={'parent_id': KITCHEN, 'name': 'Floor 2', 'type': 'Floor'}))

        assert translated_text(detail)

    def test_renaming_keeps_the_place_and_is_logged_as_rename(self, tmp_path):
        rig = rig_for(tmp_path)

        answer = rig.client.patch(f'/api/spaces/{KITCHEN}', json={'name': 'Cook room'})

        assert answer.status_code == 200 and 'Cook room' in rooms(rig)
        assert rig.actions()[-1] == 'rename_space' and len(answer.json()['messages']) == 1

    def test_moving_is_logged_as_move(self, tmp_path):
        rig = rig_for(tmp_path)
        other = rig.client.post('/api/spaces', json={'parent_id': 'B-1', 'name': 'Upper', 'type': 'Floor'}).json()['id']

        new = rig.client.post('/api/spaces', json={'parent_id': GROUND, 'name': 'Office', 'type': 'Room'}).json()['id']

        answer = rig.client.patch(f'/api/spaces/{new}', json={'name': 'Study', 'parent_id': other})

        assert answer.status_code == 200 and rig.actions()[-1] == 'move_space'
        assert len(answer.json()['messages']) == 2
        upper = rig.store.data['locations']['House']['spaces']['Upper']['spaces']
        assert list(upper) == ['Study'] and 'Study' not in rooms(rig)

    def test_a_patch_without_name_and_target_is_refused(self, tmp_path):
        rig = rig_for(tmp_path)

        detail = refusal(rig, 422, lambda: rig.client.patch(f'/api/spaces/{KITCHEN}', json={}))

        assert detail == german('Please give a new name or a target to move to.')

    def test_an_empty_space_is_removed(self, tmp_path):
        rig = rig_for(tmp_path)
        new = rig.client.post('/api/spaces', json={'parent_id': GROUND, 'name': 'Office', 'type': 'Room'}).json()['id']

        answer = rig.client.delete(f'/api/spaces/{new}')

        assert answer.status_code == 200 and 'Office' not in rooms(rig) and rig.actions()[-1] == 'remove_space'

    def test_a_read_only_project_changes_no_space(self, tmp_path):
        rig = read_only(tmp_path)

        refusal(rig, 409, lambda: rig.client.delete(f'/api/spaces/{KITCHEN}'))


class TestGroupAddresses:
    @pytest.mark.parametrize(('query', 'count'), [('', 2), ('?effective=false', 2), ('?effective=true', 3)],
                             ids=['default', 'project', 'effective'])
    def test_the_effective_list_holds_the_open_plans(self, tmp_path, query, count):
        rig = rig_for(tmp_path)
        draft_address(rig)

        assert len(rig.client.get(f'/api/group-addresses{query}').json()) == count

    def test_an_address_with_slashes_is_renamed(self, tmp_path):
        rig = rig_for(tmp_path)

        answer = rig.client.patch('/api/group-addresses/1/1/10', json={'name': 'New name'})

        assert answer.status_code == 200 and rig.actions()[-1] == 'rename_group_address'
        assert rig.store.data['group_addresses']['1/1/10']['name'] == 'New name'

    def test_an_unknown_address_is_not_found(self, tmp_path):
        rig = rig_for(tmp_path)

        refusal(rig, 404, lambda: rig.client.patch('/api/group-addresses/9/9/9', json={'name': 'x'}))


class TestViews:
    def test_the_objects_come_from_the_model_with_the_open_plans(self, tmp_path):
        rig = rig_for(tmp_path)

        body = rig.client.get('/api/objects').json()

        assert {o['id'] for o in body} == {ACTOR_SWITCH, BUTTON_SEND, f'{ACTOR}/O-2_R-1'}

    def test_the_text_parameters_of_the_devices_fill_the_object_texts(self, tmp_path, monkeypatch):
        rig = rig_for(tmp_path)
        seen = []

        def values(configuration, wanted):
            seen.append((configuration, wanted))
            return {ACTOR_SWITCH: 'Lamp'}
        monkeypatch.setattr(building, 'object_text_values', values)
        raw = house()
        raw['communication_objects'][ACTOR_SWITCH]['text'] = 'Channel {{0}}'
        rig.web.draft._model = model(raw)

        body = rig.client.get('/api/objects').json()

        assert seen == [(rig.web.configuration, rig.web.draft.model)]
        assert next(o for o in body if o['id'] == ACTOR_SWITCH)['text'] == 'Channel Lamp'

    def test_the_matrix_passes_every_filter_on(self, tmp_path):
        rig = rig_for(tmp_path)

        body = rig.client.get('/api/matrix').json()
        next_rows = rig.client.get('/api/matrix?offset=1&limit=1').json()
        narrow = rig.client.get('/api/matrix?limit=1').json()
        second_column = rig.client.get('/api/matrix?col_offset=1').json()
        other_trade = rig.client.get('/api/matrix?trade=5').json()
        trade_one = rig.client.get('/api/matrix?trade=1').json()

        assert body['total_rows'] == 1 and body['total_cols'] == 2 and len(body['rows']) == 1
        assert next_rows['rows'] == [] and len(narrow['cols']) == 1
        assert [c['id'] for c in second_column['cols']] == [body['cols'][1]['id']]
        assert other_trade['total_rows'] == 0 and trade_one['total_rows'] == 1

    def test_the_matrix_can_be_limited_to_a_space_and_to_unlinked_senders(self, tmp_path):
        rig = rig_for(tmp_path)
        new = rig.client.post('/api/spaces', json={'parent_id': GROUND, 'name': 'Office', 'type': 'Room'}).json()['id']

        elsewhere = rig.client.get(f'/api/matrix?space={new}').json()
        unlinked = rig.client.get('/api/matrix?only_unlinked=true').json()

        assert elsewhere['total_rows'] == 0
        assert unlinked['total_rows'] == 0

    def test_the_matrix_shows_thirty_rows_by_default(self, tmp_path):
        raw = house()
        for number in range(4, 40):
            sender = f'{number:032x}/O-1_R-1'
            raw['devices'][f'{number:032x}'] = {**raw['devices'][BUTTON], 'device_id': f'{number:032x}',
                                               'individual_address': f'1.2.{number}',
                                               'profile_name': f'acme_a_{number:032x}',
                                               'communication_object_ids': [sender]}
            raw['communication_objects'][sender] = {**raw['communication_objects'][BUTTON_SEND],
                                                    'device_id': f'{number:032x}'}
            raw['group_addresses']['1/1/10']['communication_object_ids'].append(sender)
            raw['locations']['House']['spaces']['Ground']['spaces']['Kitchen']['devices'].append(f'{number:032x}')
        rig = rig_for(tmp_path, raw)

        body = rig.client.get('/api/matrix').json()

        assert body['total_rows'] > 30 and len(body['rows']) == 30

    def test_an_invalid_matrix_page_is_refused(self, tmp_path):
        rig = rig_for(tmp_path)

        detail = refusal(rig, 422, lambda: rig.client.get('/api/matrix?offset=-1'))

        assert translated_text(detail)

    def test_the_focus_graph_of_a_function_is_returned_at_the_wanted_depth(self, tmp_path):
        rig = rig_for(tmp_path)

        default = rig.client.get(f'/api/focus/{FUNCTION}').json()
        deep = rig.client.get(f'/api/focus/{FUNCTION}?depth=2').json()

        assert default['depth'] == 1 and deep['depth'] == 2 and default['senders']

    @pytest.mark.parametrize(('url', 'status'), [
        (f'/api/focus/{UNKNOWN}', 404), (f'/api/focus/{FUNCTION}?depth=3', 422),
        (f'/api/focus/{FUNCTION}?q=' + 'x' * 81, 422)], ids=['unknown', 'depth', 'filter'])
    def test_an_unknown_function_or_an_invalid_request_is_refused(self, tmp_path, url, status):
        rig = rig_for(tmp_path)

        detail = refusal(rig, status, lambda: rig.client.get(url))

        assert translated_text(detail)

    def test_without_a_filter_every_candidate_is_offered(self, tmp_path):
        raw = house()
        free = f'{BUTTON_SEND[:-6]}/O-2_R-1'
        raw['communication_objects'][free] = {**raw['communication_objects'][BUTTON_SEND], 'number': 2,
                                              'group_address_links': []}
        raw['devices'][BUTTON]['communication_object_ids'].append(free)
        rig = rig_for(tmp_path, raw)

        default = rig.client.get(f'/api/focus/{FUNCTION}').json()

        assert default == rig.client.get(f'/api/focus/{FUNCTION}?q=').json()
        assert default != rig.client.get(f'/api/focus/{FUNCTION}?q=zzzz').json()

    def test_the_middle_groups_are_offered_for_new_addresses(self, tmp_path):
        body = rig_for(tmp_path).client.get('/api/groups').json()

        assert [o['key'] for o in body] == ['1/1']

    def test_the_function_catalog_lists_rooms(self, tmp_path):
        body = rig_for(tmp_path).client.get('/api/functions/catalog').json()

        assert body['functions'][0]['id'] == FUNCTION


class TestFunctionGroups:
    def test_a_project_without_own_groups_lists_the_defaults_with_fingerprints(self, tmp_path):
        body = rig_for(tmp_path).client.get('/api/function-groups').json()

        assert len(body) > 5 and all(len(g['fingerprint']) == 64 for g in body)

    def test_a_new_group_comes_back_with_its_fingerprint(self, tmp_path):
        rig = rig_for(tmp_path)

        created = group(rig)

        stored = rig.store.data['function_groups'][created['id']]
        assert created['fingerprint'] == digest(stored) and rig.actions()[-1] == 'create_function_group'
        assert not rig.web.edit_lock.locked()

    def test_a_group_is_updated_and_returns_its_new_fingerprint(self, tmp_path):
        rig = rig_for(tmp_path)
        created = group(rig)

        answer = rig.client.patch(f'/api/function-groups/{created["id"]}', json={
            **GROUP, 'name': 'Shutters', 'expected': created['fingerprint']})

        body = answer.json()['group']
        assert answer.status_code == 200 and body['name'] == 'Shutters'
        assert body['fingerprint'] == digest(rig.store.data['function_groups'][created['id']])
        assert rig.actions()[-1] == 'update_function_group'

    def test_a_group_is_deleted(self, tmp_path):
        rig = rig_for(tmp_path)
        created = group(rig)

        answer = rig.client.request('DELETE', f'/api/function-groups/{created["id"]}',
                                    json={'expected': created['fingerprint']})

        assert answer.status_code == 200 and created['id'] not in rig.store.data['function_groups']
        assert rig.actions()[-1] == 'delete_function_group'

    def test_a_changed_group_cannot_be_updated_or_deleted(self, tmp_path):
        rig = rig_for(tmp_path)
        url = f'/api/function-groups/{group(rig)["id"]}'

        refusal(rig, 409, lambda: rig.client.patch(url, json={**GROUP, 'expected': TOKEN}))
        detail = refusal(rig, 409, lambda: rig.client.request('DELETE', url, json={'expected': TOKEN}))

        assert translated_text(detail)

    @pytest.mark.parametrize('call', [
        lambda c, url, options: c.post('/api/function-groups', json={**GROUP, 'main_group': 13}, **options),
        lambda c, url, options: c.patch(url, json={**GROUP, 'expected': TOKEN}, **options),
        lambda c, url, options: c.request('DELETE', url, json={'expected': TOKEN}, **options),
    ], ids=['create', 'update', 'delete'])
    @pytest.mark.parametrize('headers', FOREIGN, ids=['origin', 'fetch-site'])
    def test_another_website_cannot_change_groups(self, tmp_path, call, headers):
        rig = rig_for(tmp_path)
        url = f'/api/function-groups/{group(rig)["id"]}'

        refusal(rig, 403, lambda: call(rig.client, url, {'headers': headers}))

    def test_a_read_only_project_keeps_its_groups(self, tmp_path):
        rig = read_only(tmp_path)

        refusal(rig, 409, lambda: rig.client.post('/api/function-groups', json=GROUP))
