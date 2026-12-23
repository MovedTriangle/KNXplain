"""Tests of `projects.functions`: complete logical function units and their group addresses."""
import copy
import re
import uuid

import pytest

from configuration.conftest import refused
from devices.profile_data import STATUS_DPT, SWITCH_DPT
from downloads.ids import safe_id
from knxplain.projects import functions
from knxplain.projects.changes import (
    AddFunctionUnit, CreateGroupAddress, LinkObject, RemoveFunctionUnit, RestoreObjectLinkOrder, change_to_dict)
from knxplain.projects.custom_addresses import digest
from knxplain.projects.editing import NotFound
from knxplain.projects.function_templates import templates
from knxplain.projects.functions import (
    FunctionPlan, _area_move, _is_unbound, _refuse_outside_links, _sender_dpt, function_catalog, function_plan_to_dict,
    plan_function, plan_function_edit, remove_function)
from knxplain.projects.addressing import space_index
from knxplain.projects.model import ProjectModel
from projects.linking_data import (  # noqa: F401
    LEVEL_DPT, fresh_caches, TEMPERATURE_DPT, House, german, home, info, mentions, planned, refusal_of, says)


def role_label(template, role):
    """The label of a role in the current language."""
    return next(r.label for r in templates()[template].roles if r.id == role)


def build(model, n, **request):
    """Plan a function (default: `switch` named Licht in the kitchen on the first channel) and apply it."""
    request.setdefault('bindings', {'switch': [n.channels[0]]})
    return planned(model, room=request.pop('room', n.kitchen), **request)


def plan(model, n, **request):
    request.setdefault('template_id', 'switch')
    request.setdefault('name', 'Licht')
    request.setdefault('room_id', n.kitchen)
    request.setdefault('bindings', {'switch': [n.channels[0]]})
    return plan_function(model, **request)


class TestFunctionPlan:
    def test_a_plan_is_ok_with_changes_and_without_errors(self):
        assert FunctionPlan(changes=(LinkObject('a', '1/1/1'),)).ok

    def test_a_plan_without_changes_is_not_ok(self):
        assert not FunctionPlan().ok

    def test_a_plan_with_an_error_is_not_ok_even_with_changes(self):
        assert not FunctionPlan(errors=('x',), changes=(LinkObject('a', '1/1/1'),)).ok

    def test_an_empty_plan_has_the_documented_defaults(self):
        empty = FunctionPlan()

        assert (empty.function, empty.addresses, empty.reservation, empty.preview_token, empty.address) == (
            None, (), None, '', None)
        assert (empty.sender, empty.receiver, empty.errors, empty.warnings, empty.changes) == ('', '', (), (), ())
        assert (empty.descriptions, empty.reservation_warnings, empty.address_move) == ((), (), None)

    def test_the_dictionary_of_a_plan_names_every_part(self):
        change = LinkObject('o', '1/1/1')
        built = FunctionPlan(function={'id': 'f'}, addresses=({'role': 'r'},), reservation={'start': '1/0/10'},
                             preview_token='token', address='1/0/10', sender='s', receiver='r', errors=(),
                             warnings=('w',), changes=(change,), descriptions=('d',),
                             reservation_warnings=({'id': 'x'},))

        assert function_plan_to_dict(built) == {
            'kind': 'function', 'ok': True, 'function': {'id': 'f'}, 'addresses': [{'role': 'r'}],
            'reservation': {'start': '1/0/10'}, 'preview_token': 'token', 'address': '1/0/10', 'sender': 's',
            'receiver': 'r', 'errors': [], 'warnings': ['w'], 'descriptions': ['d'],
            'changes': [change_to_dict(change)], 'reservation_warnings': [{'id': 'x'}]}

    def test_the_dictionary_of_an_empty_plan_has_no_move_and_no_function(self):
        result = function_plan_to_dict(FunctionPlan())

        assert result['ok'] is False and result['function'] is None and result['reservation'] is None
        assert 'address_move' not in result

    def test_a_move_is_part_of_the_dictionary_only_when_there_is_one(self):
        assert function_plan_to_dict(FunctionPlan(address_move={'from_area': 'EG'}))['address_move'] == {
            'from_area': 'EG'}
        assert 'address_move' not in function_plan_to_dict(FunctionPlan(address_move={}))

    def test_the_dictionary_does_not_share_function_reservation_or_move_with_the_plan(self):
        built = FunctionPlan(function={'name': 'a', 'roles': {'switch': {'address': '1/0/10'}}},
                             reservation={'start': 'x'},
                             address_move={'to_area': 'y', 'roles': [{'role': 'switch', 'new': '1/1/10'}]})

        result = function_plan_to_dict(built)
        result['function']['name'] = 'changed'
        result['function']['roles']['switch']['address'] = 'changed'
        result['reservation']['start'] = 'changed'
        result['address_move']['to_area'] = 'changed'
        result['address_move']['roles'][0]['new'] = 'changed'

        assert built.function == {'name': 'a', 'roles': {'switch': {'address': '1/0/10'}}}
        assert built.reservation == {'start': 'x'}
        assert built.address_move == {'to_area': 'y', 'roles': [{'role': 'switch', 'new': '1/1/10'}]}

    def test_the_lists_of_the_dictionary_are_lists(self):
        result = function_plan_to_dict(FunctionPlan(addresses=({'a': 1},), errors=('e',), warnings=('w',),
                                                    descriptions=('d',), reservation_warnings=({'r': 1},)))

        assert all(type(result[key]) is list for key in (
            'addresses', 'errors', 'warnings', 'descriptions', 'changes', 'reservation_warnings'))


class TestFunctionCatalog:
    def test_the_scheme_is_named_with_its_version_and_a_translated_label(self, german):
        house, n = home()

        scheme = function_catalog(house.model())['scheme']

        assert (scheme['id'], scheme['version']) == ('trade-area-function', 1)
        assert says(scheme['label'], 'Trade / floor or area / function block')

    def test_the_trades_are_the_function_groups_of_the_project_sorted_by_number(self):
        house, n = home()
        house.extra['function_groups'] = {
            'a' * 32: {'id': 'a' * 32, 'name': 'Zweite', 'main_group': 5, 'entries': []},
            'b' * 32: {'id': 'b' * 32, 'name': 'Erste', 'main_group': 2, 'entries': []}}

        catalog = function_catalog(house.model())

        assert catalog['trades'] == [{'id': 2, 'name': 'Erste'}, {'id': 5, 'name': 'Zweite'}]

    def test_a_project_without_its_own_groups_offers_the_twelve_built_in_trades(self):
        house, n = home()

        trades = function_catalog(house.model())['trades']

        assert [t['id'] for t in trades] == list(range(12))
        assert trades[1]['name'] == 'Lighting'

    def test_every_template_is_offered_with_the_trades_of_the_project(self):
        house, n = home()
        house.extra['function_groups'] = {
            'a' * 32: {'id': 'a' * 32, 'name': 'Zweite', 'main_group': 5, 'entries': []},
            'b' * 32: {'id': 'b' * 32, 'name': 'Erste', 'main_group': 2, 'entries': []}}

        offered = function_catalog(house.model())['templates']

        assert [t['id'] for t in offered] == list(templates())
        assert all(t['allowed_trades'] == [2, 5] for t in offered)
        assert offered[0]['roles'][0]['id'] == 'switch' and offered[0]['block_size'] == 10

    def test_every_space_is_listed_without_its_ancestors_and_with_the_area_of_its_room(self):
        house, n = home()

        spaces = {s['id']: s for s in function_catalog(house.model())['spaces']}

        assert list(spaces) == [n.building, n.ground, n.kitchen, n.living, n.upper, n.bath]
        assert spaces[n.kitchen] == {'id': n.kitchen, 'name': 'Kueche', 'type': 'Room',
                                     'path': ['Haus', 'EG', 'Kueche'], 'area_id': n.ground}
        assert spaces[n.bath]['area_id'] == n.upper
        assert spaces[n.ground]['area_id'] is None and spaces[n.building]['area_id'] is None
        assert all('ancestors' not in s for s in spaces.values())

    @pytest.mark.parametrize('kind', ['Room', 'Corridor', 'Stairway'])
    def test_a_room_a_corridor_and_a_stairway_have_an_area(self, kind):
        house = House()
        building = house.space('Haus', 'Building')
        floor = house.space('EG', 'Floor', building)
        place = house.space('Ort', kind, floor)

        spaces = {s['id']: s for s in function_catalog(house.model())['spaces']}

        assert spaces[place]['area_id'] == floor

    def test_other_kinds_have_no_area(self):
        house = House()
        building = house.space('Haus', 'Building')
        part = house.space('Anbau', 'BuildingPart', building)
        floor = house.space('EG', 'Floor', part)
        house.space('Schrank', 'DistributionBoard', floor)

        spaces = function_catalog(house.model())['spaces']

        assert [s['area_id'] for s in spaces] == [None, None, None, None]

    def test_a_room_without_a_floor_or_building_part_has_no_area_and_does_not_stop_the_catalog(self):
        house = House()
        building = house.space('Haus', 'Building')
        room = house.space('Keller', 'Room', building)
        floor = house.space('EG', 'Floor', building)
        other = house.space('Raum', 'Room', floor)

        spaces = {s['id']: s for s in function_catalog(house.model())['spaces']}

        assert spaces[room]['area_id'] is None and spaces[other]['area_id'] == floor

    def test_the_areas_of_the_project_carry_the_name_of_their_space(self):
        house, n = home()
        model, _ = build(house.model(), n)
        model, _ = build(model, n, name='Oben', room=n.bath)

        areas = function_catalog(model)['areas']

        assert areas == [{'space_id': n.ground, 'middle': 0, 'name': 'EG'},
                         {'space_id': n.upper, 'middle': 1, 'name': 'OG'}]

    def test_a_project_without_areas_and_functions_lists_none(self):
        house, n = home()

        catalog = function_catalog(house.model())

        assert catalog['areas'] == [] and catalog['functions'] == []

    def test_the_functions_of_the_project_are_listed(self):
        house, n = home()
        model, first = build(house.model(), n)
        model, second = build(model, n, name='Zwei', bindings={'switch': [n.channels[1]]})

        functions_listed = function_catalog(model)['functions']

        assert [f['id'] for f in functions_listed] == [first.function['id'], second.function['id']]
        assert functions_listed[0] == model.project_data()['function_units'][first.function['id']]

    def test_the_catalog_has_exactly_the_documented_parts(self):
        house, n = home()

        assert set(function_catalog(house.model())) == {'scheme', 'trades', 'templates', 'spaces', 'areas', 'functions'}


class TestRemoveFunction:
    def test_a_planned_function_goes_with_its_addresses_and_its_links(self):
        house, n = home()
        model, made = planned(house.model(), room=n.kitchen, dpts={'switch_status': '1.011'},
                              bindings={'switch': [n.channels[0], n.key], 'switch_status': [n.status]})
        raw = model.project_data()

        result, messages = remove_function(raw, made.function['id'])

        assert 'function_units' in result and result['function_units'] == {}
        assert '1/0/10' not in result['group_addresses'] and '1/0/11' not in result['group_addresses']
        assert result['communication_objects'][n.channels[0]]['group_address_links'] == []
        assert len(messages) == 1

    def test_the_project_that_is_passed_in_stays_as_it_was(self):
        house, n = home()
        model, made = build(house.model(), n)
        raw = model.project_data()
        before = copy.deepcopy(raw)

        remove_function(raw, made.function['id'])

        assert raw == before

    def test_the_result_is_a_valid_project(self):
        house, n = home()
        model, made = build(house.model(), n)

        result, _ = remove_function(model.project_data(), made.function['id'])

        ProjectModel(result)

    def test_the_message_names_the_function_the_number_of_addresses_and_the_freed_block(self, german):
        house, n = home()
        model, made = planned(house.model(), room=n.kitchen, dpts={'switch_status': '1.011'},
                              bindings={'switch': [n.channels[0]], 'switch_status': [n.status]})

        _, messages = remove_function(model.project_data(), made.function['id'])

        assert says(messages[0], 'Function “{name}” with {count} group addresses and its local links removed; '
                                 '{size} addresses free again.')
        assert messages[0].values == {'name': 'Licht', 'count': 2, 'size': 10}

    def test_one_address_is_named_in_the_singular(self):
        house, n = home()
        model, made = build(house.model(), n)

        _, messages = remove_function(model.project_data(), made.function['id'])

        assert messages[0].source.startswith('Function “{name}” with {count} group address and')
        assert messages[0].values['count'] == 1

    def test_an_adopted_function_is_dissolved_and_its_addresses_stay(self):
        house, n = home()
        house.group('5/5/5', 'Licht Kueche')
        house.receives(n.actuator, 'A-1', 11, links=['5/5/5'])
        key = 'c' * 32
        house.extra['function_units'] = {key: {
            'id': key, 'name': 'Altes Licht', 'template_id': 'switch', 'trade': 1, 'room_id': None, 'area_id': None,
            'scope': 'area', 'origin': 'adopted', 'base': None, 'size': None,
            'roles': {'switch': {'address': '5/5/5', 'objects': [f'{n.actuator}/A-1'], 'custom_address': True}}}}

        result, messages = remove_function(house.raw(), key)

        assert result['function_units'] == {}
        assert '5/5/5' in result['group_addresses']
        assert result['communication_objects'][f'{n.actuator}/A-1']['group_address_links'] == ['5/5/5']
        assert messages[0].source.startswith('Function “{name}” dissolved; its {count} group address and links stay.')
        assert messages[0].values == {'name': 'Altes Licht', 'count': 1}

    def test_several_addresses_of_an_adopted_function_are_named_in_the_plural(self):
        house, n = home()
        house.group('5/5/5', 'A')
        house.group('5/5/6', 'B', STATUS_DPT)
        house.receives(n.actuator, 'A-1', 11, links=['5/5/5'])
        house.sends(n.actuator, 'A-2', 12, dpt=STATUS_DPT, links=['5/5/6'])
        key = 'c' * 32
        house.extra['function_units'] = {key: {
            'id': key, 'name': 'Altes Licht', 'template_id': 'switch', 'trade': 1, 'room_id': None, 'area_id': None,
            'scope': 'area', 'origin': 'adopted', 'base': None, 'size': None,
            'roles': {'switch': {'address': '5/5/5', 'objects': [f'{n.actuator}/A-1'], 'custom_address': True},
                      'switch_status': {'address': '5/5/6', 'objects': [f'{n.actuator}/A-2'], 'custom_address': True,
                                        'dpt': '1.011'}}}}

        _, messages = remove_function(house.raw(), key)

        assert messages[0].source.startswith('Function “{name}” dissolved; its {count} group addresses and links stay.')
        assert messages[0].values['count'] == 2

    def test_a_function_that_does_not_exist_is_refused(self):
        house, n = home()

        with refused(NotFound):
            remove_function(house.raw(), 'f' * 32)

    def test_a_project_without_function_units_refuses_too(self):
        with refused(NotFound):
            remove_function({'function_units': {}}, 'f' * 32)
        with refused(NotFound):
            remove_function({}, 'f' * 32)

    def test_the_removed_function_does_not_stay_in_the_range_names_check(self):
        house, n = home()
        model, made = build(house.model(), n)
        model, other = build(model, n, name='Zwei', bindings={'switch': [n.channels[1]]})

        result, _ = remove_function(model.project_data(), made.function['id'])

        assert list(result['function_units']) == [other.function['id']]
        assert '1/0/20' in result['group_addresses'] and '1/0/10' not in result['group_addresses']


class TestPlannedFunction:
    def test_a_switch_gets_the_first_block_of_its_trade_and_area_and_one_address_per_role(self):
        house, n = home()
        model = house.model()

        made = plan(model, n, dpts={'switch_status': '1.011'},
                    bindings={'switch': [n.channels[0], n.key], 'switch_status': [n.status]})

        assert made.ok and made.errors == ()
        assert made.address == '1/0/10'
        assert [(a['role'], a['label'], a['address'], a['dpt']) for a in made.addresses] == [
            ('switch', 'Switching', '1/0/10', '1.001'), ('switch_status', 'Switch status', '1/0/11', '1.011')]
        assert made.addresses[0]['objects'] == [n.channels[0], n.key]
        assert made.reservation == {'start': '1/0/10', 'end': '1/0/19', 'size': 10, 'remaining_blocks': 23}
        assert made.reservation_warnings == () and made.address_move is None

    def test_the_function_unit_is_stored_with_its_roles_and_its_block(self):
        house, n = home()

        made = plan(house.model(), n, dpts={'switch_status': '1.011'},
                    bindings={'switch': [n.channels[0]], 'switch_status': [n.status]})

        unit = made.function
        assert re.fullmatch(r'[0-9a-f]{32}', unit['id'])
        assert (unit['name'], unit['template_id'], unit['template_version'], unit['trade']) == ('Licht', 'switch', 1, 1)
        assert (unit['room_id'], unit['area_id'], unit['scope'], unit['base'], unit['size']) == (
            n.kitchen, n.ground, 'area', 10, 10)
        assert unit['roles'] == {
            'switch': {'address': '1/0/10', 'objects': [n.channels[0]], 'dpt': '1.001', 'custom_address': False},
            'switch_status': {'address': '1/0/11', 'objects': [n.status], 'dpt': '1.011', 'custom_address': False}}
        assert 'origin' not in unit

    def test_the_changes_create_each_address_then_link_its_objects_then_add_the_unit(self):
        house, n = home()

        made = plan(house.model(), n, dpts={'switch_status': '1.011'},
                    bindings={'switch': [n.channels[0], n.key], 'switch_status': [n.status]})

        assert made.changes[:6] == (
            CreateGroupAddress('1/0/10', 'Haus › EG › Kueche · Licht · Switching', {'main': 1, 'sub': 1}, None),
            LinkObject(n.channels[0], '1/0/10'), LinkObject(n.key, '1/0/10'),
            CreateGroupAddress('1/0/11', 'Haus › EG › Kueche · Licht · Switch status', {'main': 1, 'sub': 11}, None),
            LinkObject(n.status, '1/0/11'), AddFunctionUnit(made.function, {'space_id': n.ground, 'middle': 0}))
        assert len(made.changes) == 6

    def test_the_sender_and_the_receiver_are_the_first_objects_that_send_and_receive(self):
        house, n = home()

        made = plan(house.model(), n, dpts={'switch_status': '1.011'},
                    bindings={'switch': [n.key, n.channels[0]], 'switch_status': [n.status]})

        assert made.sender == n.key and made.receiver == n.channels[0]

    def test_the_first_role_with_a_sender_decides_the_sender(self):
        house, n = home()
        house.sends(n.button_living, 'O-2', 2)
        model = house.model()

        made = plan(model, n, dpts={'switch_status': '1.001'},
                    bindings={'switch': [n.channels[0], n.key], 'switch_status': [f'{n.button_living}/O-2']})

        assert made.sender == n.key

    def test_without_a_sender_the_sender_is_empty(self):
        house, n = home()

        made = plan(house.model(), n)

        assert made.sender == '' and made.receiver == n.channels[0]

    def test_the_plan_does_not_change_the_project(self):
        house, n = home()
        model = house.model()
        before = model.project_data()

        plan(model, n)

        assert model.project_data() == before

    def test_the_descriptions_name_the_function_the_block_the_addresses_and_the_free_blocks(self, german):
        house, n = home()

        made = plan(house.model(), n, dpts={'switch_status': '1.011'},
                    bindings={'switch': [n.channels[0]], 'switch_status': [n.status]})

        first, second, third, fourth, last = made.descriptions
        assert says(first, '{template} “{name}” in {location}')
        assert first.values == {'template': templates()['switch'].name, 'name': 'Licht',
                                'location': 'Haus › EG › Kueche'}
        assert says(second, 'Reserve {size} addresses: {start} to {end}')
        assert second.values == {'size': 10, 'start': '1/0/10', 'end': '1/0/19'}
        assert (third, fourth) == ('1/0/10 · ' + made.addresses[0]['label'] + ' (1.001)',
                                   '1/0/11 · ' + made.addresses[1]['label'] + ' (1.011)')
        assert says(last, '{count} complete blocks of ten still free in this trade and area.')
        assert last.values == {'count': 23}

    def test_one_block_left_is_named_in_the_singular(self):
        house, n = home()
        for base in range(20, 240, 10):
            house.group(f'1/0/{base}', f'Belegt {base}')

        made = plan(house.model(), n)

        assert made.reservation['remaining_blocks'] == 1
        assert made.descriptions[-1].source.startswith('{count} complete block of ten still free')

    def test_the_second_function_of_the_same_trade_and_area_gets_the_next_block(self):
        house, n = home()
        model, _ = build(house.model(), n)

        made = plan(model, n, name='Zwei', bindings={'switch': [n.channels[1]]})

        assert made.address == '1/0/20' and made.reservation['remaining_blocks'] == 22
        assert made.function['base'] == 20

    def test_a_function_in_another_floor_gets_the_next_middle_group(self):
        house, n = home()
        model, _ = build(house.model(), n)

        made = plan(model, n, name='Oben', room_id=n.bath, bindings={'switch': [n.channels[1]]})

        assert made.address == '1/1/10'
        assert made.changes[-1].area == {'space_id': n.upper, 'middle': 1}

    def test_a_function_in_a_known_area_keeps_the_middle_group_of_the_area(self):
        house, n = home()
        model, _ = build(house.model(), n)

        made = plan(model, n, name='Zwei', room_id=n.living, bindings={'switch': [n.channels[1]]})

        assert made.address == '1/0/20' and made.function['area_id'] == n.ground

    def test_the_lowest_free_middle_group_is_taken_for_a_new_area(self):
        house, n = home()
        extra = house.space('Anbau', 'Floor', n.building)
        room = house.space('Zimmer', 'Room', extra)
        house.extra['addressing'] = {'scheme': 'trade-area-function', 'version': 1, 'areas': {
            n.ground: {'space_id': n.ground, 'middle': 0}, n.upper: {'space_id': n.upper, 'middle': 2}}}

        made = plan(house.model(), n, room_id=room)

        assert made.address == '1/1/10' and made.changes[-1].area == {'space_id': extra, 'middle': 1}

    def test_a_new_area_is_a_change_of_the_function_only_and_not_of_the_model_that_was_passed(self):
        house, n = home()
        model = house.model()

        made = plan(model, n)

        assert made.changes[-1].area == {'space_id': n.ground, 'middle': 0}
        assert model.project_data().get('addressing', {}).get('areas', {}) == {}

    def test_the_name_is_cleaned_and_used_in_the_unit_the_address_names_and_the_description(self, german):
        house, n = home()

        made = plan(house.model(), n, name='  Licht    Kueche \n')

        assert made.function['name'] == 'Licht Kueche'
        assert made.changes[0].name.endswith('· Licht Kueche · ' + made.addresses[0]['label'])
        assert made.descriptions[0].values['name'] == 'Licht Kueche'

    def test_a_name_of_120_characters_is_allowed(self):
        house, n = home()

        assert plan(house.model(), n, name='x' * 120).ok

    def test_the_same_request_gives_the_same_token_and_the_same_id(self):
        house, n = home()
        model = house.model()

        first, second = plan(model, n), plan(model, n)

        assert first.preview_token == second.preview_token and first.function['id'] == second.function['id']
        assert len(first.preview_token) == 64

    def test_the_token_covers_the_project_and_every_part_of_the_request(self):
        house, n = home()
        model = house.model()
        base = plan(model, n)

        others = [
            plan(model, n, name='Anders'), plan(model, n, room_id=n.living), plan(model, n, trade=4),
            plan(model, n, bindings={'switch': [n.channels[1]]}), plan(model, n, addresses={'switch': '1/0/15'}),
            plan(model, n, bindings={'switch': [n.channels[0], n.key]})]
        tokens = {o.preview_token for o in others}

        assert base.preview_token not in tokens and len(tokens) == len(others)
        assert base.preview_token == digest({
            'raw': model.project_data(), 'template': 'switch', 'name': 'Licht', 'room': n.kitchen,
            'area': n.ground, 'trade': 1, 'scope': 'area', 'roles': base.function['roles']})
        assert base.function['id'] == uuid.uuid5(uuid.NAMESPACE_URL, 'knxplain:function:' + base.preview_token).hex

    def test_the_trade_of_the_request_overrides_the_trade_of_the_template(self):
        house, n = home()

        made = plan(house.model(), n, trade=4)

        assert made.function['trade'] == 4 and made.address == '4/0/10'

    def test_the_trade_of_the_template_is_the_default(self):
        house, n = home()

        made = plan(house.model(), n, template_id='socket', bindings={'switch': [n.channels[0]]})

        assert made.function['trade'] == 4 and made.address == '4/0/10'
        assert made.function['size'] == 10

    def test_a_template_with_a_bigger_block_reserves_it(self):
        house, n = home()

        made = plan(house.model(), n, template_id='roller_shutter', dpts={'move': '1.001'},
                    bindings={'move': [n.channels[0]]})

        assert made.reservation == {'start': '2/0/10', 'end': '2/0/29', 'size': 20, 'remaining_blocks': 22}
        assert made.function['size'] == 20

    def test_an_optional_role_without_objects_is_left_out(self):
        house, n = home()

        made = plan(house.model(), n, bindings={'switch': [n.channels[0]], 'switch_status': []})

        assert list(made.function['roles']) == ['switch'] and len(made.addresses) == 1

    def test_an_optional_role_without_objects_does_not_stop_the_roles_behind_it(self):
        house, n = home()
        house.receives(n.actuator, 'D-1', 21, text='Dimmen', dpt={'main': 3, 'sub': 7})

        made = plan(house.model(), n, template_id='dimming',
                    bindings={'switch': [n.channels[0]], 'switch_status': [], 'dim_relative': [f'{n.actuator}/D-1']})

        assert list(made.function['roles']) == ['switch', 'dim_relative']
        assert [a['address'] for a in made.addresses] == ['1/0/10', '1/0/12']

    def test_the_roles_are_planned_in_the_order_of_the_template(self):
        house, n = home()

        made = plan(house.model(), n, dpts={'switch_status': '1.011'},
                    bindings={'switch_status': [n.status], 'switch': [n.channels[0]]})

        assert [a['role'] for a in made.addresses] == ['switch', 'switch_status']

    def test_the_binding_dictionaries_of_the_caller_stay_as_they_are(self):
        house, n = home()
        bindings = {'switch': [n.channels[0]]}
        addresses, dpts = {'switch': '1/0/15'}, {'switch': '1.001'}

        plan_function(house.model(), template_id='switch', name='Licht', room_id=n.kitchen, bindings=bindings,
                      addresses=addresses, dpts=dpts)

        assert bindings == {'switch': [n.channels[0]]} and addresses == {'switch': '1/0/15'}
        assert dpts == {'switch': '1.001'}

    def test_the_objects_of_the_plan_are_copies(self):
        house, n = home()
        bindings = {'switch': [n.channels[0]]}

        made = plan(house.model(), n, bindings=bindings)
        bindings['switch'].append('x')

        assert made.addresses[0]['objects'] == [n.channels[0]]
        assert made.function['roles']['switch']['objects'] == [n.channels[0]]


class TestCentralFunction:
    def test_a_central_function_has_no_room_and_lives_in_the_middle_group_7(self, german):
        house, n = home()

        made = plan_function(house.model(), template_id='central', name='Alles aus', bindings={
            'command': [n.channels[0]]})

        assert made.ok and made.address == '0/7/10'
        assert (made.function['scope'], made.function['room_id'], made.function['area_id']) == ('central', None, None)
        assert made.changes[-1].area is None
        assert says(made.changes[0].name.split(' · ')[0], 'Cross-area')
        assert says(made.descriptions[0].values['location'], 'Cross-area')

    def test_the_scope_of_the_request_decides_before_the_default_of_the_template(self):
        house, n = home()

        made = plan(house.model(), n, scope='central', room_id=None)

        assert made.address == '1/7/10' and made.function['scope'] == 'central'

    def test_a_function_of_an_area_template_in_the_central_scope_needs_no_room(self):
        house, n = home()

        assert plan(house.model(), n, scope='central', room_id=None).ok

    @pytest.mark.parametrize('field,value', [('room_id', 'S-4'), ('area_id', 'S-2')])
    def test_a_central_function_must_not_name_a_room_or_an_area(self, field, value, german):
        house, n = home()
        model = house.model()

        made = plan_function(model, template_id='central', name='Alles aus',
                             bindings={'command': [n.channels[0]]}, **{field: value})

        refusal_of(made, 'Cross-area functions need no single room or area.')

    def test_a_function_that_exists_in_the_central_scope_keeps_it_on_an_edit(self):
        house, n = home()
        model, made = planned(house.model(), 'central', 'Alles aus', scope='central',
                              bindings={'command': [n.channels[0]]})

        edited = plan_function_edit(model, made.function['id'], name='Alles zu')

        assert edited.ok and edited.address == '0/7/10' and edited.function['name'] == 'Alles zu'


class TestFunctionRefusals:
    @pytest.fixture
    def world(self):
        house, n = home()
        return house, n

    def test_an_unknown_template_is_refused(self, world, german):
        house, n = world

        refusal_of(plan(house.model(), n, template_id='unknown'), 'Unknown function template.')

    @pytest.mark.parametrize('name', ['', ' ', ' \t\n ', 'x' * 121], ids=safe_id)
    def test_a_name_that_is_empty_or_longer_than_120_characters_is_refused(self, name, world, german):
        house, n = world

        refusal_of(plan(house.model(), n, name=name), 'Please give a name of at most 120 characters.')

    def test_the_length_counts_after_the_blanks_are_collapsed(self, world):
        house, n = world

        assert plan(house.model(), n, name='x' * 60 + '        ' + 'y' * 59).ok

    def test_only_the_three_level_style_is_supported(self, world, german):
        house, n = world
        house.extra['info'] = {'name': 'x'}
        raw = house.raw()
        raw['info']['group_address_style'] = 'TwoLevel'

        refusal_of(plan(ProjectModel(raw), n), 'The automatic scheme uses three-level group addresses.')

    def test_a_project_without_any_style_is_refused_too(self, world, german):
        house, n = world
        raw = house.raw()
        del raw['info']['group_address_style']

        refusal_of(plan(ProjectModel(raw), n), 'The automatic scheme uses three-level group addresses.')

    @pytest.mark.parametrize('trade', [-1, 32, 100, True, 1.0, '1', None.__class__])
    def test_a_trade_that_is_no_number_from_0_to_31_is_refused(self, trade, world, german):
        house, n = world

        refusal_of(plan(house.model(), n, trade=trade), 'The trade must have a number from 0 to 31.')

    @pytest.mark.parametrize('trade', [0, 11, 31])
    def test_the_edges_of_the_defined_trades_are_accepted(self, trade, world):
        house, n = world
        house.extra['function_groups'] = {
            f'{index:032x}': {'id': f'{index:032x}', 'name': f'Gewerk {index}', 'main_group': index, 'entries': []}
            for index in (0, 11, 31)}

        made = plan(house.model(), n, trade=trade)

        assert made.function['trade'] == trade and made.address.startswith(f'{trade}/0/')

    def test_a_trade_that_the_project_does_not_define_is_refused(self, world, german):
        house, n = world

        refusal_of(plan(house.model(), n, trade=12), 'This trade does not exist in the project. Create it under '
                                                    'Project → Trades.')

    def test_a_trade_that_was_created_in_the_project_is_accepted(self, world):
        house, n = world
        house.extra['function_groups'] = {'a' * 32: {'id': 'a' * 32, 'name': 'Meins', 'main_group': 20,
                                                     'entries': []}}

        made = plan(house.model(), n, trade=20)

        assert made.ok and made.address == '20/0/10'

    def test_a_trade_of_the_template_that_the_project_dropped_is_refused(self, world, german):
        house, n = world
        house.extra['function_groups'] = {'a' * 32: {'id': 'a' * 32, 'name': 'Meins', 'main_group': 20,
                                                     'entries': []}}

        refusal_of(plan(house.model(), n),
                   'This trade does not exist in the project. Create it under Project → Trades.')

    def test_a_function_that_exists_keeps_its_trade_even_if_the_group_is_gone(self, world):
        house, n = world
        model, made = build(house.model(), n)
        raw = model.project_data()
        raw['function_groups'] = {'a' * 32: {'id': 'a' * 32, 'name': 'Meins', 'main_group': 20, 'entries': []}}

        edited = plan_function_edit(ProjectModel(raw), made.function['id'], name='Anders')

        assert edited.ok and edited.function['trade'] == 1

    def test_the_trade_of_an_edit_is_the_one_the_function_has(self, world, german):
        house, n = world
        model, made = build(house.model(), n, trade=4)
        raw = model.project_data()
        raw['function_groups'] = {'a' * 32: {'id': 'a' * 32, 'name': 'Meins', 'main_group': 20, 'entries': []}}

        edited = plan_function_edit(ProjectModel(raw), made.function['id'], name='Anders')

        assert edited.ok and edited.function['trade'] == 4

    @pytest.mark.parametrize('scope', ['room', 'AREA', 'Central', ''])
    def test_an_unknown_scope_is_refused(self, scope, world, german):
        house, n = world

        refusal_of(plan(house.model(), n, scope=scope), 'Unknown function scope.')

    def test_a_function_in_an_area_needs_a_room(self, world, german):
        house, n = world

        refusal_of(plan(house.model(), n, room_id=None), 'Please choose the room of the consumer.')

    def test_a_room_that_does_not_exist_is_refused(self, world, german):
        house, n = world

        refusal_of(plan(house.model(), n, room_id='missing'), 'Please choose the room of the consumer.')

    def test_a_floor_is_no_consumer_room(self, world, german):
        house, n = world

        refusal_of(plan(house.model(), n, room_id=n.ground), 'Please choose the room of the consumer.')

    def test_an_area_that_does_not_hold_the_room_is_refused(self, world, german):
        house, n = world

        refusal_of(plan(house.model(), n, area_id=n.upper), 'The chosen area does not contain the consumer room.')

    def test_the_chosen_area_is_used(self, world):
        house, n = world
        house.space('Teil', 'BuildingPart', n.building)
        part = house.space('Anbau', 'BuildingPart', n.ground)
        room = house.space('Zimmer', 'Room', part)

        made = plan(house.model(), n, room_id=room, area_id=n.ground)

        assert made.function['area_id'] == n.ground

    def test_all_seven_middle_groups_taken_refuses_a_new_area(self, world, german):
        house, n = world
        floors = [house.space(f'Etage {i}', 'Floor', n.building) for i in range(7)]
        extra = house.space('Dach', 'Floor', n.building)
        room = house.space('Dachzimmer', 'Room', extra)
        house.extra['addressing'] = {'scheme': 'trade-area-function', 'version': 1, 'areas': {
            f: {'space_id': f, 'middle': i} for i, f in enumerate(floors)}}

        refusal_of(plan(house.model(), n, room_id=room),
                   'All seven address areas are taken. Please choose an existing area.')

    def test_six_taken_middle_groups_leave_the_seventh(self, world):
        house, n = world
        floors = [house.space(f'Etage {i}', 'Floor', n.building) for i in range(6)]
        extra = house.space('Dach', 'Floor', n.building)
        room = house.space('Dachzimmer', 'Room', extra)
        house.extra['addressing'] = {'scheme': 'trade-area-function', 'version': 1, 'areas': {
            f: {'space_id': f, 'middle': i} for i, f in enumerate(floors)}}

        made = plan(house.model(), n, room_id=room)

        assert made.address == '1/6/10'

    def test_a_role_that_the_template_does_not_know_is_refused_whether_it_is_bound_addressed_or_typed(
            self, world, german):
        house, n = world

        for request in ({'bindings': {'switch': [n.channels[0]], 'speed': []}},
                        {'addresses': {'speed': '1/0/15'}}, {'dpts': {'speed': '1.001'}}):
            refusal_of(plan(house.model(), n, **request), 'Unknown role in the function assignment.')

    def test_the_required_role_needs_objects(self, world, german):
        house, n = world

        for bindings in ({}, {'switch': []}, {'switch_status': [n.status]}):
            made = plan(house.model(), n, bindings=bindings, dpts={'switch_status': '1.011'})
            refusal_of(made, 'Please choose communication objects for “{role}”.')

    def test_the_missing_role_is_named(self, world, german):
        house, n = world

        made = plan(house.model(), n, bindings={})

        assert templates()['switch'].roles[0].label in made.errors[0]

    def test_a_function_without_devices_asked_for_gets_its_required_address_only(self, world):
        house, n = world

        made = plan(house.model(), n, bindings={}, unbound=True)

        assert made.ok and made.address == '1/0/10'
        assert made.function['roles'] == {'switch': {'address': '1/0/10', 'objects': [], 'dpt': '1.001',
                                                     'custom_address': False}}
        assert made.sender == '' and made.receiver == ''

    def test_a_function_without_devices_does_not_skip_a_bound_role(self, world):
        house, n = world

        made = plan(house.model(), n, bindings={'switch': [n.channels[0]]}, unbound=True)

        assert made.function['roles']['switch']['objects'] == [n.channels[0]]

    def test_a_function_without_devices_leaves_the_optional_roles_out(self, world):
        house, n = world

        made = plan(house.model(), n, bindings={'switch_status': []}, unbound=True)

        assert list(made.function['roles']) == ['switch']

    def test_objects_for_any_role_make_the_function_one_with_devices(self, world, german):
        house, n = world

        made = plan(house.model(), n, bindings={'switch_status': [n.status]}, unbound=True,
                    dpts={'switch_status': '1.011'})

        refusal_of(made, 'Please choose communication objects for “{role}”.')

    def test_a_function_without_a_flag_is_not_unbound(self, world, german):
        house, n = world

        refusal_of(plan(house.model(), n, bindings={}), 'Please choose communication objects for “{role}”.')

    @pytest.mark.parametrize('objects', ['abc', ('a',), frozenset(('a',)), None, 5], ids=safe_id)
    def test_the_objects_of_a_role_must_be_a_list(self, objects, world, german):
        house, n = world

        made = plan(house.model(), n, bindings={'switch': objects})

        assert not made.ok and made.errors

    def test_a_list_of_something_else_than_ids_is_refused(self, world, german):
        house, n = world

        refusal_of(plan(house.model(), n, bindings={'switch': [5]}), 'Roles need a list of object ids.')
        refusal_of(plan(house.model(), n, bindings={'switch': [n.channels[0], None]}),
                   'Roles need a list of object ids.')

    def test_an_object_twice_in_one_role_is_refused(self, world, german):
        house, n = world

        refusal_of(plan(house.model(), n, bindings={'switch': [n.channels[0], n.channels[0]]}),
                   'Communication objects may be assigned only once per function.')

    def test_an_object_in_two_roles_is_refused(self, world, german):
        house, n = world
        house.sends(n.actuator, 'O-9', 9)

        made = plan(house.model(), n, dpts={'switch_status': '1.001'},
                    bindings={'switch': [n.channels[0], f'{n.actuator}/O-9'],
                              'switch_status': [f'{n.actuator}/O-9']})

        refusal_of(made, 'Communication objects may be assigned only once per function.')

    def test_an_object_that_is_gone_is_refused(self, world, german):
        house, n = world

        refusal_of(plan(house.model(), n, bindings={'switch': ['x/O-1']}),
                   'A chosen communication object is no longer available.')

    def test_an_object_blocked_for_communication_is_refused(self, world, german):
        house, n = world
        house.objects[n.channels[0]]['flags']['communication'] = False

        made = plan(house.model(), n)

        refusal_of(made, '{object}: no fitting communication direction.')
        assert 'Kanal 1' in made.errors[0]

    def test_an_object_that_neither_sends_nor_receives_is_refused(self, world, german):
        house, n = world
        house.objects[n.channels[0]]['flags'].update(write=False, transmit=False)

        refusal_of(plan(house.model(), n), '{object}: no fitting communication direction.')

    def test_an_object_of_another_data_type_is_refused_naming_object_role_and_type(self, world, german):
        house, n = world
        house.objects[n.channels[0]]['dpts'] = [TEMPERATURE_DPT]
        house.objects[n.channels[0]]['function_text'] = 'Funktion'

        made = plan(house.model(), n)

        refusal_of(made, '{object}: data type does not fit “{role}” ({dpt}).')
        assert 'Kanal 1' in made.errors[0] and '1.001' in made.errors[0]
        assert role_label('switch', 'switch') in made.errors[0]

    def test_an_object_that_declares_the_main_type_only_fits(self, world):
        house, n = world
        house.objects[n.channels[0]]['dpts'] = [{'main': 1}]

        assert plan(house.model(), n).ok

    def test_one_of_several_declared_types_may_fit(self, world):
        house, n = world
        house.objects[n.channels[0]]['dpts'] = [TEMPERATURE_DPT, SWITCH_DPT]

        assert plan(house.model(), n).ok

    def test_an_object_without_a_declared_type_is_a_warning(self, world, german):
        house, n = world
        house.objects[n.channels[0]]['dpts'] = []
        house.objects[n.channels[0]]['function_text'] = 'Funktion'

        made = plan(house.model(), n)

        assert made.ok and len(made.warnings) == 1
        assert says(made.warnings[0], '{device} – {object}: data type unknown; {dpt} is intended for “{role}”.')
        assert 'Aktor' in made.warnings[0] and 'Kanal 1' in made.warnings[0] and '1.001' in made.warnings[0]
        assert role_label('switch', 'switch') in made.warnings[0]

    def test_an_object_that_is_already_linked_is_a_warning_naming_its_other_addresses(self, world, german):
        house, n = world
        house.group('5/5/5', 'Fremd')
        house.group('5/5/6', 'Fremd 2')
        house.objects[n.channels[0]]['group_address_links'] = ['5/5/5', '5/5/6']

        made = plan(house.model(), n)

        assert made.ok and len(made.warnings) == 1
        assert says(made.warnings[0],
                    '{device} – {object} is already linked with {addresses}; the new address is added.')
        assert '5/5/5, 5/5/6' in made.warnings[0]
        assert 'Aktor' in made.warnings[0] and 'Kanal 1' in made.warnings[0]

    def test_a_command_role_needs_a_receiver(self, world, german):
        house, n = world

        made = plan(house.model(), n, bindings={'switch': [n.key]})

        refusal_of(made, '“{role}” needs at least one receiver.')
        assert role_label('switch', 'switch') in made.errors[0]

    def test_one_receiver_among_senders_is_enough_for_a_command(self, world):
        house, n = world

        assert plan(house.model(), n, bindings={'switch': [n.key, n.channels[0]]}).ok

    def test_a_status_role_needs_a_sender(self, world, german):
        house, n = world
        house.object(n.actuator, 'O-9', 9, 'Nur', 'Empfang', write=True)

        made = plan(house.model(), n, dpts={'switch_status': '1.001'},
                    bindings={'switch': [n.channels[0]], 'switch_status': [f'{n.actuator}/O-9']})

        refusal_of(made, '“{role}” needs at least one sender.')
        assert role_label('switch', 'switch_status') in made.errors[0]

    def test_a_status_role_may_be_fed_by_an_object_that_also_receives(self, world):
        house, n = world
        house.object(n.actuator, 'O-9', 9, 'Beides', 'Test', write=True, transmit=True)

        made = plan(house.model(), n, dpts={'switch_status': '1.001'},
                    bindings={'switch': [n.channels[0]], 'switch_status': [f'{n.actuator}/O-9']})

        assert made.ok

    def test_a_function_without_devices_needs_neither_receiver_nor_sender(self, world):
        house, n = world

        assert plan(house.model(), n, bindings={}, unbound=True).ok

    def test_a_status_role_is_a_sender_role_in_the_template_and_a_command_role_a_receiver_role(self, world):
        house, n = world
        house.sends(n.actuator, 'O-9', 9)

        made = plan(house.model(), n, dpts={'switch_status': '1.001'},
                    bindings={'switch': [n.channels[0]], 'switch_status': [f'{n.actuator}/O-9']})

        assert made.ok


def tradeless():
    house, n = home()
    return house, n


class TestCustomAddressesAndTypes:
    def test_an_own_address_replaces_the_one_of_the_block_and_is_marked(self):
        house, n = home()

        made = plan(house.model(), n, addresses={'switch': '1/0/15'})

        assert made.ok and made.address == '1/0/15'
        role = made.function['roles']['switch']
        assert role['address'] == '1/0/15' and role['custom_address'] is True
        assert made.changes[0].address == '1/0/15'

    def test_an_address_of_the_block_is_not_marked_as_custom(self):
        house, n = home()

        made = plan(house.model(), n, addresses={'switch': '1/0/10'})

        assert made.function['roles']['switch']['custom_address'] is False

    def test_an_own_address_inside_the_reserved_block_of_another_function_asks_for_a_confirmation(self):
        house, n = home()
        model, first = build(house.model(), n)

        made = plan(model, n, name='Zwei', bindings={'switch': [n.channels[1]]}, addresses={'switch': '1/0/15'})

        warning, = made.reservation_warnings
        assert warning['owner_id'] == first.function['id']
        assert made.changes[0].reservation_override == first.function['id']

    def test_an_own_address_in_the_central_block_asks_for_a_confirmation(self):
        house, n = home()

        made = plan(house.model(), n, addresses={'switch': '1/0/5'})

        warning, = made.reservation_warnings
        assert warning['owner_id'] == 'central:1/0'
        assert made.changes[0].reservation_override == 'central:1/0'

    def test_the_block_of_the_own_function_needs_no_confirmation(self):
        house, n = home()

        made = plan(house.model(), n, addresses={'switch': '1/0/19'})

        assert made.reservation_warnings == () and made.changes[0].reservation_override is None

    def test_a_default_address_needs_no_confirmation_even_in_the_central_block(self):
        house, n = home()

        assert plan(house.model(), n).reservation_warnings == ()

    @pytest.mark.parametrize('address', ['1/0', 'x', '1/0/256', '32/0/1', '1/8/1', ' 1/0/15', 5, None.__class__])
    def test_an_address_that_is_no_group_address_is_refused(self, address, german):
        house, n = home()

        made = plan(house.model(), n, addresses={'switch': address})

        assert not made.ok and made.errors

    def test_an_address_of_the_project_is_taken(self, german):
        house, n = home()
        house.group('1/0/15', 'Fremd')

        made = plan(house.model(), n, addresses={'switch': '1/0/15'})

        refusal_of(made, 'The group address {address} is already taken.')
        assert '1/0/15' in made.errors[0]

    def test_an_edit_that_adds_a_role_cannot_take_an_address_that_the_project_holds_in_the_block(self, german):
        house, n = home()
        model, made = build(house.model(), n)
        raw = model.project_data()
        raw['group_addresses']['1/0/11'] = {'name': 'Fremd', 'dpt': None, 'communication_object_ids': [],
                                            'reservation_override': made.function['id']}
        model = ProjectModel(raw)

        edited = plan_function_edit(model, made.function['id'], name='Licht', dpts={'switch_status': '1.011'},
                                    bindings={'switch_status': [n.status]})

        refusal_of(edited, 'The group address {address} is already taken.')

    def test_two_roles_must_not_use_one_address(self, german):
        house, n = home()

        made = plan(house.model(), n, dpts={'switch_status': '1.011'}, addresses={'switch': '1/0/15',
                                                                                  'switch_status': '1/0/15'},
                    bindings={'switch': [n.channels[0]], 'switch_status': [n.status]})

        refusal_of(made, 'The group address {address} is already used for another role.')
        assert '1/0/15' in made.errors[0]

    def test_an_address_that_a_function_moves_away_from_does_not_leave_its_approval_behind(self):
        house, n = home()
        model, first = build(house.model(), n)
        model, second = build(model, n, name='Zwei', bindings={'switch': [n.channels[1]]},
                              addresses={'switch': '1/0/15'})
        assert second.changes[0].reservation_override == first.function['id']

        edited = plan_function_edit(model, second.function['id'], name='Zwei', addresses={'switch': '1/0/50'})

        assert edited.ok and edited.address == '1/0/50'
        assert edited.changes[1].reservation_override is None
        assert edited.reservation_warnings == ()

    def test_an_address_may_be_used_again_by_its_own_function_on_an_edit(self):
        house, n = home()
        model, made = build(house.model(), n, addresses={'switch': '1/0/15'})

        edited = plan_function_edit(model, made.function['id'], name='Anders')

        assert edited.ok and edited.address == '1/0/15'
        assert edited.function['roles']['switch']['custom_address'] is True

    def test_a_confirmed_exception_of_the_function_is_kept_on_an_edit(self):
        house, n = home()
        model, first = build(house.model(), n)
        model, second = build(model, n, name='Zwei', bindings={'switch': [n.channels[1]]},
                              addresses={'switch': '1/0/15'})
        assert second.reservation_warnings

        edited = plan_function_edit(model, second.function['id'], name='Zwei neu')

        assert edited.ok and edited.address == '1/0/15'
        assert edited.reservation_warnings == ()
        assert edited.changes[1].reservation_override == first.function['id']

    def test_the_data_type_of_a_role_can_be_chosen(self):
        house, n = home()
        house.objects[n.channels[0]]['dpts'] = [SWITCH_DPT, {'main': 1, 'sub': 2}]

        made = plan(house.model(), n, dpts={'switch': '1.002'})

        assert made.function['roles']['switch']['dpt'] == '1.002'
        assert made.changes[0].dpt == {'main': 1, 'sub': 2}
        assert made.addresses[0]['dpt'] == '1.002'

    def test_the_data_type_is_written_in_its_canonical_form(self):
        house, n = home()

        made = plan(house.model(), n, dpts={'switch': '1.1'})

        assert made.function['roles']['switch']['dpt'] == '1.001'

    def test_a_chosen_type_that_the_objects_do_not_fit_is_refused(self, german):
        house, n = home()

        refusal_of(plan(house.model(), n, dpts={'switch': '9.001'}),
                   '{object}: data type does not fit “{role}” ({dpt}).')

    @pytest.mark.parametrize('dpt', ['99.999', 'x', '1', 5])
    def test_a_type_that_is_unknown_is_refused(self, dpt, german):
        house, n = home()

        made = plan(house.model(), n, dpts={'switch': dpt})

        assert not made.ok

    def test_the_type_of_a_free_role_comes_from_its_first_sending_object(self):
        house, n = home()
        house.sends(n.button, 'O-9', 9, dpt=TEMPERATURE_DPT)

        made = plan(house.model(), n, template_id='measurement', bindings={'value': [f'{n.button}/O-9']})

        assert made.ok and made.function['roles']['value']['dpt'] == '9.001'

    def test_a_free_role_without_a_sending_object_is_refused(self, german):
        house, n = home()

        made = plan(house.model(), n, template_id='measurement', bindings={'value': [n.channels[0]]})

        refusal_of(made, '“{role}”: the data type comes from the sending object. Please choose a sending object with a '
                         'known data type.')
        assert role_label('measurement', 'value') in made.errors[0]

    def test_a_free_role_may_get_its_type_from_the_request(self):
        house, n = home()
        house.sends(n.button, 'O-9', 9, dpt=None)

        made = plan(house.model(), n, template_id='measurement', bindings={'value': [f'{n.button}/O-9']},
                    dpts={'value': '9.001'})

        assert made.ok and made.function['roles']['value']['dpt'] == '9.001'


class TestSenderDpt:
    def test_the_first_declared_type_of_the_first_sending_object_counts(self):
        house, n = home()
        house.sends(n.button, 'O-9', 9, dpt=TEMPERATURE_DPT)
        house.sends(n.button, 'O-8', 8, dpt=LEVEL_DPT)
        model = house.model()

        assert _sender_dpt(model, [f'{n.button}/O-9', f'{n.button}/O-8'], 'Wert') == '9.001'

    def test_an_object_that_does_not_send_is_skipped(self):
        house, n = home()
        house.sends(n.button, 'O-9', 9, dpt=TEMPERATURE_DPT)
        model = house.model()

        assert _sender_dpt(model, [n.channels[0], f'{n.button}/O-9'], 'Wert') == '9.001'

    def test_an_object_without_a_type_is_skipped(self):
        house, n = home()
        house.sends(n.button, 'O-9', 9, dpt=None)
        house.sends(n.button, 'O-8', 8, dpt=LEVEL_DPT)
        model = house.model()

        assert _sender_dpt(model, [f'{n.button}/O-9', f'{n.button}/O-8'], 'Wert') == '5.001'

    @pytest.mark.parametrize('objects', [
        lambda: [], lambda: ['missing'], lambda: [5], lambda: [None], lambda: 'abc', lambda: None, lambda: ('x',),
        lambda: [['unhashable']]],
        ids=['empty', 'unknown_id', 'number', 'none_in_list', 'text', 'none', 'tuple', 'list_in_list'])
    def test_without_a_usable_sending_object_the_type_is_refused_naming_the_role(self, objects):
        house, n = home()

        with refused() as caught:
            _sender_dpt(house.model(), objects(), 'Messwert')

        assert caught.value.args[0].values == {'role': 'Messwert'}

    def test_an_object_that_does_not_exist_does_not_stop_the_search(self):
        house, n = home()
        house.sends(n.button, 'O-9', 9, dpt=TEMPERATURE_DPT)

        assert _sender_dpt(house.model(), ['missing', f'{n.button}/O-9'], 'Wert') == '9.001'

    def test_an_id_that_is_no_text_does_not_stop_the_search(self):
        house, n = home()
        house.sends(n.button, 'O-9', 9, dpt=TEMPERATURE_DPT)

        assert _sender_dpt(house.model(), [5, f'{n.button}/O-9'], 'Wert') == '9.001'


class TestIsUnbound:
    @pytest.mark.parametrize('requested,existing_empty,counts,expected', [
        (True, None, (), True), (True, None, (0,), True), (True, None, (1,), False),
        (False, None, (), False), (False, True, (), True), (False, False, (), False),
        (False, True, (1,), False),
        (True, True, (0, 0), True), (True, True, (0, 1), False),
    ])
    def test_no_objects_at_all_and_either_asked_for_or_kept_from_a_function_without_objects(
            self, requested, existing_empty, counts, expected):
        """`counts` is the number of objects that each requested role holds."""
        bindings = {f'role{index}': ['x'] * count for index, count in enumerate(counts)}
        if existing_empty is None:
            existing = None
        else:
            existing = {'roles': {'switch': {'objects': [] if existing_empty else ['x']}}}

        assert bool(_is_unbound(requested, existing, bindings)) is expected

    def test_a_function_whose_roles_all_have_no_objects_had_none(self):
        existing = {'roles': {'a': {'objects': []}, 'b': {'objects': []}}}

        assert _is_unbound(False, existing, {}) is True

    def test_one_role_with_an_object_is_enough_to_have_had_some(self):
        existing = {'roles': {'a': {'objects': []}, 'b': {'objects': ['x']}}}

        assert not _is_unbound(False, existing, {})


class TestEditingAFunction:
    @pytest.fixture
    def stored(self):
        house, n = home()
        model, made = build(house.model(), n, dpts={'switch_status': '1.011'},
                            bindings={'switch': [n.channels[0], n.key], 'switch_status': [n.status]})
        return model, made.function['id'], n

    def test_a_function_that_does_not_exist_is_refused(self, stored, german):
        model, key, n = stored

        refusal_of(plan_function_edit(model, 'f' * 32, name='x'), 'This function no longer exists.')

    def test_a_project_without_function_units_refuses_too(self, german):
        house, n = home()

        refusal_of(plan_function_edit(house.model(), 'f' * 32, name='x'), 'This function no longer exists.')

    def test_the_name_changes_and_everything_else_stays(self, stored):
        model, key, n = stored

        edited = plan_function_edit(model, key, name='Anders')

        assert edited.ok and edited.function['name'] == 'Anders' and edited.function['id'] == key
        assert edited.address == '1/0/10' and edited.function['base'] == 10
        assert edited.function['roles'] == model.project_data()['function_units'][key]['roles']
        assert edited.function['room_id'] == n.kitchen and edited.function['area_id'] == n.ground

    def test_the_changes_remove_the_old_unit_first_and_restore_the_link_order(self, stored):
        model, key, n = stored

        edited = plan_function_edit(model, key, name='Anders')

        assert edited.changes[0] == RemoveFunctionUnit(key)
        kinds = [type(c) for c in edited.changes]
        assert kinds.index(AddFunctionUnit) < kinds.index(RestoreObjectLinkOrder)
        assert edited.changes[-1] == RestoreObjectLinkOrder(n.status, ['1/0/11'])
        assert {c.object_id for c in edited.changes if isinstance(c, RestoreObjectLinkOrder)} == {
            n.channels[0], n.key, n.status}

    def test_the_link_order_of_an_object_keeps_the_addresses_of_the_project_behind_the_function(self):
        house, n = home()
        house.group('5/5/5', 'Fremd')
        model, made = build(house.model(), n)
        raw = model.project_data()
        raw['communication_objects'][n.channels[0]]['group_address_links'] = ['5/5/5', '1/0/10']
        raw['group_addresses']['5/5/5']['communication_object_ids'].append(n.channels[0])
        model = ProjectModel(raw)

        edited = plan_function_edit(model, made.function['id'], name='Anders')

        restore, = [c for c in edited.changes if isinstance(c, RestoreObjectLinkOrder)]
        assert restore == RestoreObjectLinkOrder(n.channels[0], ['5/5/5', '1/0/10'])

    def test_an_object_that_is_not_linked_with_the_function_keeps_its_link_order(self, stored):
        model, key, n = stored

        edited = plan_function_edit(model, key, name='Anders')

        assert n.channels[1] not in {c.object_id for c in edited.changes if isinstance(c, RestoreObjectLinkOrder)}

    def test_the_new_objects_of_a_role_replace_its_old_ones(self, stored):
        model, key, n = stored

        edited = plan_function_edit(model, key, name='Licht', bindings={'switch': [n.channels[1]]})

        assert edited.ok and edited.function['roles']['switch']['objects'] == [n.channels[1]]
        assert edited.function['roles']['switch_status']['objects'] == [n.status]

    def test_an_empty_list_drops_a_role(self, stored):
        model, key, n = stored

        edited = plan_function_edit(model, key, name='Licht', bindings={'switch_status': []})

        assert edited.ok and list(edited.function['roles']) == ['switch']
        assert '1/0/11' not in {c.address for c in edited.changes if isinstance(c, CreateGroupAddress)}

    def test_the_bindings_override_replaces_the_bindings_of_the_function_altogether(self, stored):
        model, key, n = stored

        edited = plan_function_edit(model, key, name='Licht', bindings_override={'switch': [n.channels[2]]})

        assert edited.ok and list(edited.function['roles']) == ['switch']
        assert edited.function['roles']['switch']['objects'] == [n.channels[2]]

    def test_an_empty_bindings_override_is_an_override_too(self, stored, german):
        model, key, n = stored

        edited = plan_function_edit(model, key, name='Licht', bindings_override={})

        refusal_of(edited, 'Please choose communication objects for “{role}”.')

    def test_the_bindings_win_over_the_bindings_override(self, stored):
        model, key, n = stored

        edited = plan_function_edit(model, key, name='Licht', bindings_override={'switch': [n.channels[2]]},
                                    bindings={'switch': [n.channels[3]]})

        assert edited.function['roles']['switch']['objects'] == [n.channels[3]]

    def test_the_stored_type_of_a_role_is_kept_and_a_new_one_replaces_it(self, stored):
        model, key, n = stored

        kept = plan_function_edit(model, key, name='Licht')
        changed = plan_function_edit(model, key, name='Licht', dpts={'switch_status': '1.001'},
                                     bindings={'switch_status': [n.key_living]})

        assert kept.function['roles']['switch_status']['dpt'] == '1.011'
        assert changed.function['roles']['switch_status']['dpt'] == '1.001'
        assert changed.function['roles']['switch']['dpt'] == '1.001'

    def test_a_role_without_a_stored_type_takes_the_type_of_the_template(self):
        house, n = home()
        model, made = build(house.model(), n)
        raw = model.project_data()
        raw['function_units'][made.function['id']]['roles']['switch']['dpt'] = None
        model = ProjectModel(raw)

        edited = plan_function_edit(model, made.function['id'], name='Licht')

        assert edited.ok and edited.function['roles']['switch']['dpt'] == '1.001'

    def test_a_new_address_for_a_role_is_taken_and_the_others_stay(self, stored):
        model, key, n = stored

        edited = plan_function_edit(model, key, name='Licht', addresses={'switch': '1/0/15'})

        assert edited.ok
        assert edited.function['roles']['switch']['address'] == '1/0/15'
        assert edited.function['roles']['switch']['custom_address'] is True
        assert edited.function['roles']['switch_status']['address'] == '1/0/11'

    def test_a_room_in_the_same_area_changes_the_room_only(self, stored):
        model, key, n = stored

        edited = plan_function_edit(model, key, name='Licht', room_id=n.living)

        assert edited.ok and edited.function['room_id'] == n.living and edited.address_move is None
        assert edited.address == '1/0/10'

    def test_without_a_room_the_function_keeps_its_room(self, stored):
        model, key, n = stored

        assert plan_function_edit(model, key, name='Licht').function['room_id'] == n.kitchen

    def test_the_old_addresses_are_free_for_the_new_plan(self, stored):
        model, key, n = stored

        edited = plan_function_edit(model, key, name='Licht')

        assert edited.ok and edited.warnings == ()

    def test_a_refused_edit_gives_an_error_plan_with_the_reason(self, stored, german):
        model, key, n = stored

        refusal_of(plan_function_edit(model, key, name=''), 'Please give a name of at most 120 characters.')

    def test_a_template_that_no_longer_exists_gives_an_error_plan(self, stored):
        model, key, n = stored
        raw = model.project_data()
        raw['function_units'][key]['template_id'] = 'unknown'

        edited = functions.plan_function_edit(_Model(raw), key, name='x')

        assert not edited.ok and edited.errors


class _Model:
    """A model whose data is not validated: `plan_function_edit` must refuse a stored unit with an unknown template."""

    def __init__(self, raw):
        self._raw = raw

    def project_data(self):
        return copy.deepcopy(self._raw)


class TestMovingToAnotherArea:
    @pytest.fixture
    def stored(self):
        house, n = home()
        model, made = build(house.model(), n, dpts={'switch_status': '1.011'},
                            bindings={'switch': [n.channels[0], n.key], 'switch_status': [n.status]})
        return model, made.function['id'], n

    def test_a_room_of_another_floor_moves_the_function_into_that_area(self, stored):
        model, key, n = stored

        edited = plan_function_edit(model, key, name='Licht', room_id=n.bath)

        assert edited.ok
        assert edited.function['area_id'] == n.upper and edited.function['room_id'] == n.bath
        assert edited.address == '1/1/10'
        assert [a['address'] for a in edited.addresses] == ['1/1/10', '1/1/11']
        added = next(c for c in edited.changes if isinstance(c, AddFunctionUnit))
        assert added.area == {'space_id': n.upper, 'middle': 1}
        restored = {c.object_id: c.preferred for c in edited.changes if isinstance(c, RestoreObjectLinkOrder)}
        assert restored == {n.channels[0]: ['1/1/10'], n.key: ['1/1/10'], n.status: ['1/1/11']}

    def test_the_move_lists_the_changes_of_each_role_and_the_devices(self, stored):
        model, key, n = stored

        edited = plan_function_edit(model, key, name='Licht', room_id=n.bath)

        move = edited.address_move
        assert (move['from_area'], move['to_area']) == ('EG', 'OG')
        assert move['roles'] == [
            {'role': 'switch', 'label': templates()['switch'].roles[0].label, 'old': '1/0/10', 'new': '1/1/10'},
            {'role': 'switch_status', 'label': templates()['switch'].roles[1].label, 'old': '1/0/11',
             'new': '1/1/11'}]
        assert move['devices'] == [{'id': n.actuator, 'name': 'Aktor'}, {'id': n.button, 'name': 'Taster Kueche'}]

    def test_the_devices_of_a_move_are_listed_once_and_sorted_by_name(self, stored):
        model, key, n = stored

        move = plan_function_edit(model, key, name='Licht', room_id=n.bath).address_move

        assert [d['name'] for d in move['devices']] == ['Aktor', 'Taster Kueche']

    def test_the_dictionary_of_the_plan_carries_the_move(self, stored):
        model, key, n = stored

        edited = plan_function_edit(model, key, name='Licht', room_id=n.bath)

        assert function_plan_to_dict(edited)['address_move'] == edited.address_move

    def test_a_move_assigns_new_addresses_and_refuses_own_ones(self, stored, german):
        model, key, n = stored

        edited = plan_function_edit(model, key, name='Licht', room_id=n.bath, addresses={'switch': '1/1/15'})

        refusal_of(edited, 'A change of the address area assigns new addresses. Change own addresses afterwards in a '
                           'second step.')

    def test_a_move_drops_the_own_addresses_of_the_function(self):
        house, n = home()
        model, made = build(house.model(), n, addresses={'switch': '1/0/15'})

        edited = plan_function_edit(model, made.function['id'], name='Licht', room_id=n.bath)

        assert edited.ok and edited.address == '1/1/10'
        assert edited.function['roles']['switch']['custom_address'] is False

    def test_a_move_gets_a_new_block_in_the_new_area(self, stored):
        model, key, n = stored

        edited = plan_function_edit(model, key, name='Licht', room_id=n.bath)

        assert edited.function['base'] == 10 and edited.reservation['start'] == '1/1/10'

    def test_a_move_into_an_area_with_a_function_gets_the_next_block(self):
        house, n = home()
        model, first = build(house.model(), n)
        model, second = build(model, n, name='Oben', room=n.bath, bindings={'switch': [n.channels[1]]})

        edited = plan_function_edit(model, first.function['id'], name='Licht', room_id=n.bath)

        assert edited.address == '1/1/20'

    def test_a_move_keeps_the_area_that_the_function_has_when_it_holds_the_new_room(self):
        house, n = home()
        part = house.space('Anbau', 'BuildingPart', n.building)
        floor = house.space('Obergeschoss', 'Floor', part)
        room = house.space('Zimmer', 'Room', floor)
        sibling = house.space('Zimmer 2', 'Room', floor)
        model, made = build(house.model(), n, room=room, area_id=part)

        edited = plan_function_edit(model, made.function['id'], name='Licht', room_id=sibling)

        assert edited.ok and edited.function['area_id'] == part and edited.address_move is None

    def test_a_move_into_a_room_of_another_area_drops_the_chosen_area(self):
        house, n = home()
        part = house.space('Anbau', 'BuildingPart', n.building)
        floor = house.space('Obergeschoss', 'Floor', part)
        room = house.space('Zimmer', 'Room', floor)
        model, made = build(house.model(), n, room=room, area_id=part)

        edited = plan_function_edit(model, made.function['id'], name='Licht', room_id=n.kitchen)

        assert edited.ok and edited.function['area_id'] == n.ground and edited.address_move is not None

    def test_a_room_that_is_unknown_gives_an_error_plan(self, stored, german):
        model, key, n = stored

        edited = plan_function_edit(model, key, name='Licht', room_id='missing')

        refusal_of(edited, 'Please choose the room of the consumer.')

    def test_a_function_in_the_central_scope_of_an_area_template_keeps_its_scope_on_an_edit(self):
        house, n = home()
        model, made = planned(house.model(), 'switch', 'Alles', scope='central',
                              bindings={'switch': [n.channels[0]]})

        edited = plan_function_edit(model, made.function['id'], name='Alles aus')

        assert edited.ok and edited.function['scope'] == 'central' and edited.address == '1/7/10'

    def test_a_function_without_devices_stays_one_without_devices_on_an_edit(self):
        house, n = home()
        model, made = planned(house.model(), room=n.kitchen, unbound=True)

        edited = plan_function_edit(model, made.function['id'], name='Neuer Name')

        assert edited.ok and edited.function['roles']['switch']['objects'] == []
        assert edited.function['name'] == 'Neuer Name'

    def test_a_central_function_is_never_moved(self):
        house, n = home()
        model, made = planned(house.model(), 'central', 'Alles aus', scope='central',
                              bindings={'command': [n.channels[0]]})

        edited = plan_function_edit(model, made.function['id'], name='Alles zu')

        assert edited.ok and edited.address_move is None

    def test_a_central_function_with_a_room_in_an_edit_is_refused(self, german):
        house, n = home()
        model, made = planned(house.model(), 'central', 'Alles aus', scope='central',
                              bindings={'command': [n.channels[0]]})

        edited = plan_function_edit(model, made.function['id'], name='Alles zu', room_id=n.kitchen)

        refusal_of(edited, 'Cross-area functions need no single room or area.')


class TestAreaMove:
    def test_the_roles_are_listed_in_the_order_of_the_template_with_old_and_new_addresses(self):
        house, n = home()
        model, made = build(house.model(), n, dpts={'switch_status': '1.011'},
                            bindings={'switch': [n.channels[0]], 'switch_status': [n.status]})
        raw = model.project_data()
        existing = raw['function_units'][made.function['id']]
        spaces = space_index(raw)
        roles = {'switch_status': {'address': '1/1/11', 'objects': [n.status]},
                 'switch': {'address': '1/1/10', 'objects': [n.channels[0]]}}

        move = _area_move(model, spaces, templates()['switch'], existing, n.upper, roles)

        assert [(r['role'], r['old'], r['new']) for r in move['roles']] == [
            ('switch', '1/0/10', '1/1/10'), ('switch_status', '1/0/11', '1/1/11')]
        assert (move['from_area'], move['to_area']) == ('EG', 'OG')

    def test_a_role_that_the_function_gains_or_loses_has_one_side_empty(self):
        house, n = home()
        model, made = build(house.model(), n)
        raw = model.project_data()
        existing = raw['function_units'][made.function['id']]
        spaces = space_index(raw)
        roles = {'switch_status': {'address': '1/1/11', 'objects': [n.status]}}

        move = _area_move(model, spaces, templates()['switch'], existing, n.upper, roles)

        assert [(r['role'], r['old'], r['new']) for r in move['roles']] == [
            ('switch', '1/0/10', None), ('switch_status', None, '1/1/11')]

    def test_a_role_that_neither_side_has_is_not_listed(self):
        house, n = home()
        model, made = build(house.model(), n)
        raw = model.project_data()
        existing = raw['function_units'][made.function['id']]

        move = _area_move(model, space_index(raw), templates()['dimming'], existing, n.upper,
                          {'switch': {'address': '1/1/10', 'objects': []}})

        assert [r['role'] for r in move['roles']] == ['switch']

    def test_the_devices_of_the_old_and_of_the_new_objects_are_listed_once_sorted_by_name(self):
        house, n = home()
        model, made = build(house.model(), n, bindings={'switch': [n.channels[0], n.key]})
        raw = model.project_data()
        existing = raw['function_units'][made.function['id']]
        roles = {'switch': {'address': '1/1/10', 'objects': [n.key_living, n.channels[1]]}}

        move = _area_move(model, space_index(raw), templates()['switch'], existing, n.upper, roles)

        assert move['devices'] == [
            {'id': n.actuator, 'name': 'Aktor'}, {'id': n.button, 'name': 'Taster Kueche'},
            {'id': n.button_living, 'name': 'Taster Wohnen'}]


@pytest.fixture
def adopted():
    """A project with the adopted function `Altes Licht` (switch and status, own addresses 5/5/5 and 5/5/6)."""
    house, n = home()
    house.group('5/5/5', 'Licht Kueche')
    house.group('5/5/6', 'Licht Kueche Status', STATUS_DPT)
    house.receives(n.actuator, 'A-1', 11, links=['5/5/5'])
    house.sends(n.actuator, 'A-2', 12, dpt=SWITCH_DPT, links=['5/5/6'])
    key = 'c' * 32
    house.extra['function_units'] = {key: {
        'id': key, 'name': 'Altes Licht', 'template_id': 'switch', 'trade': 1, 'room_id': None, 'area_id': None,
        'scope': 'area', 'origin': 'adopted', 'base': None, 'size': None,
        'roles': {'switch': {'address': '5/5/5', 'objects': [f'{n.actuator}/A-1'], 'custom_address': True,
                             'dpt': None},
                  'switch_status': {'address': '5/5/6', 'objects': [f'{n.actuator}/A-2'], 'custom_address': True,
                                    'dpt': '1.011'}}}}
    return house, key, n


class TestEditingAnAdoptedFunction:
    def test_the_name_and_the_room_of_an_adopted_function_change(self, adopted):
        house, key, n = adopted

        edited = plan_function_edit(house.model(), key, name='  Neues   Licht ', room_id=n.kitchen)

        assert edited.ok
        assert edited.function['name'] == 'Neues Licht' and edited.function['room_id'] == n.kitchen
        assert edited.function['origin'] == 'adopted'
        assert edited.function['roles'] == house.model().project_data()['function_units'][key]['roles']

    def test_without_a_room_the_function_keeps_its_room(self, adopted):
        house, key, n = adopted
        raw = house.raw()
        raw['function_units'][key]['room_id'] = n.living

        edited = plan_function_edit(ProjectModel(raw), key, name='Anders')

        assert edited.function['room_id'] == n.living

    def test_the_changes_replace_the_unit_and_nothing_else(self, adopted):
        house, key, n = adopted

        edited = plan_function_edit(house.model(), key, name='Anders')

        assert edited.changes == (RemoveFunctionUnit(key), AddFunctionUnit(edited.function, None))

    def test_the_rows_list_every_role_with_its_label_address_type_and_objects(self, adopted):
        house, key, n = adopted

        edited = plan_function_edit(house.model(), key, name='Anders')

        labels = [r.label for r in templates()['switch'].roles]
        assert edited.addresses == (
            {'role': 'switch', 'label': labels[0], 'address': '5/5/5', 'dpt': None, 'objects': [f'{n.actuator}/A-1']},
            {'role': 'switch_status', 'label': labels[1], 'address': '5/5/6', 'dpt': '1.011',
             'objects': [f'{n.actuator}/A-2']})
        assert edited.address == '5/5/5'

    def test_the_token_covers_the_project_and_the_unit(self, adopted):
        house, key, n = adopted
        model = house.model()

        edited = plan_function_edit(model, key, name='Anders')
        other = plan_function_edit(model, key, name='Noch anders')

        assert edited.preview_token == digest({'raw': model.project_data(), 'unit': edited.function})
        assert edited.preview_token != other.preview_token

    def test_the_descriptions_name_the_function_and_say_that_the_addresses_stay(self, adopted, german):
        house, key, n = adopted

        edited = plan_function_edit(house.model(), key, name='Anders')

        first, second = edited.descriptions
        assert says(first, 'Adopted function “{name}”') and first.values == {'name': 'Anders'}
        assert says(second, 'The group addresses stay unchanged.')

    def test_the_other_parts_of_the_plan_stay_empty(self, adopted):
        house, key, n = adopted

        edited = plan_function_edit(house.model(), key, name='Anders')

        assert (edited.errors, edited.warnings, edited.reservation, edited.address_move) == ((), (), None, None)
        assert (edited.sender, edited.receiver) == ('', '')

    @pytest.mark.parametrize('part,role,value', [
        ('addresses', 'switch', '5/5/9'), ('dpts', 'switch', '1.002'), ('dpts', 'switch', '1.001'),
        ('bindings', 'switch', ''), ('bindings', 'switch', 'other'), ('addresses', 'mystery', '1/1/1'),
        ('dpts', 'mystery', '1.001'), ('bindings', 'mystery', ''),
    ])
    def test_the_addresses_types_and_links_of_an_adopted_function_cannot_change(self, part, role, value, adopted,
                                                                                german):
        """For `bindings` the value is the one object of the role, or none."""
        house, key, n = adopted
        request = {part: {role: [value] if value else []} if part == 'bindings' else {role: value}}

        edited = plan_function_edit(house.model(), key, name='Anders', **request)

        refusal_of(edited, 'Adopted functions keep their addresses.')

    @pytest.mark.parametrize('part,role,value', [
        ('addresses', 'switch', '5/5/5'), ('dpts', 'switch_status', '1.011'), ('bindings', 'switch', 'A-1'),
    ])
    def test_a_request_that_repeats_what_the_function_has_is_accepted(self, part, role, value, adopted):
        house, key, n = adopted
        value = f'{n.actuator}/{value}' if part == 'bindings' else value
        request = {part: {role: [value] if part == 'bindings' else value}}

        assert plan_function_edit(house.model(), key, name='Anders', **request).ok

    def test_the_objects_may_be_given_as_any_sequence(self, adopted):
        house, key, n = adopted

        edited = plan_function_edit(house.model(), key, name='Anders',
                                    bindings={'switch': (f'{n.actuator}/A-1',)})

        assert edited.ok

    @pytest.mark.parametrize('name', ['', '   ', 'x' * 121])
    def test_a_name_that_is_empty_or_too_long_is_refused(self, name, adopted, german):
        house, key, n = adopted

        refusal_of(plan_function_edit(house.model(), key, name=name),
                   'Please give a name of at most 120 characters.')

    def test_a_name_of_120_characters_is_accepted(self, adopted):
        house, key, n = adopted

        assert plan_function_edit(house.model(), key, name='x' * 120).ok

    def test_the_length_counts_after_the_blanks_are_collapsed(self, adopted):
        house, key, n = adopted

        assert plan_function_edit(house.model(), key, name='x' * 60 + '      ' + 'y' * 59).ok

    def test_a_room_that_is_no_room_is_refused_with_the_reason_of_the_project(self, adopted, german):
        house, key, n = adopted

        edited = plan_function_edit(house.model(), key, name='Anders', room_id=n.ground)

        assert not edited.ok and edited.changes == ()
        assert says(edited.errors[0], 'The room of the adopted function is missing in the project.')

    def test_the_check_of_the_addresses_comes_before_the_check_of_the_name(self, adopted, german):
        house, key, n = adopted

        edited = plan_function_edit(house.model(), key, name='', addresses={'switch': '5/5/9'})

        refusal_of(edited, 'Adopted functions keep their addresses.')

    def test_a_role_that_the_template_does_not_know_keeps_its_id_as_label(self, adopted):
        house, key, n = adopted
        raw = house.raw()
        raw['function_units'][key]['template_id'] = 'measurement'
        raw['function_units'][key]['roles'] = {'value': {
            'address': '5/5/6', 'objects': [f'{n.actuator}/A-2'], 'custom_address': True, 'dpt': '1.001'}}
        raw['group_addresses']['5/5/6']['dpt'] = {'main': 1, 'sub': 1}
        raw['communication_objects'][f'{n.actuator}/A-2']['dpts'] = [SWITCH_DPT]
        raw['communication_objects'][f'{n.actuator}/A-1']['group_address_links'] = []
        raw['group_addresses']['5/5/5']['communication_object_ids'] = []

        edited = plan_function_edit(ProjectModel(raw), key, name='Anders')

        assert edited.ok and edited.addresses[0]['label'] == templates()['measurement'].roles[0].label


class TestRefuseOutsideLinks:
    @staticmethod
    def scene():
        house, n = home()
        model, made = build(house.model(), n)
        raw = model.project_data()
        raw['communication_objects'][n.channels[1]]['group_address_links'].append('1/0/10')
        raw['group_addresses']['1/0/10']['communication_object_ids'].append(n.channels[1])
        model = ProjectModel(raw)
        original = model.project_data()
        return model, original, original['function_units'][made.function['id']], n

    def test_an_edit_that_keeps_the_address_cuts_nobody_off(self):
        model, original, existing, n = self.scene()

        _refuse_outside_links(model, original, existing, copy.deepcopy(existing['roles']))

    def test_an_edit_that_changes_the_address_refuses_an_object_outside_the_function(self, german):
        model, original, existing, n = self.scene()
        roles = {'switch': {**existing['roles']['switch'], 'address': '1/1/10'}}

        with refused() as caught:
            _refuse_outside_links(model, original, existing, roles)

        assert caught.value.args[0].source == (
            '{label} is linked with {address} outside this function. Undo this link first or keep the address.')
        assert caught.value.args[0].values['address'] == '1/0/10'
        assert 'Aktor' in caught.value.args[0].values['label'] and 'Kanal 2' in caught.value.args[0].values['label']
        assert ' – ' in caught.value.args[0].values['label']

    def test_an_edit_that_drops_a_role_refuses_the_same(self):
        model, original, existing, n = self.scene()

        with refused():
            _refuse_outside_links(model, original, existing, {})

    def test_the_objects_of_the_function_itself_do_not_count(self):
        house, n = home()
        model, made = build(house.model(), n, bindings={'switch': [n.channels[0], n.channels[1]]})
        original = model.project_data()
        existing = original['function_units'][made.function['id']]

        _refuse_outside_links(model, original, existing, {})

    def test_an_object_that_the_model_does_not_know_is_named_by_its_id(self):
        model, original, existing, n = self.scene()
        original['group_addresses']['1/0/10']['communication_object_ids'].append('ghost/O-1')

        with refused() as caught:
            _refuse_outside_links(model, original, existing, {})
        assert caught.value.args[0].values['label'] in {f'Aktor – {model.objects[n.channels[1]].label}', 'ghost/O-1'}

    def test_an_unknown_object_alone_is_named_by_its_id(self):
        house, n = home()
        model, made = build(house.model(), n)
        original = model.project_data()
        existing = original['function_units'][made.function['id']]
        original['group_addresses']['1/0/10']['communication_object_ids'].append('ghost/O-1')

        with refused() as caught:
            _refuse_outside_links(model, original, existing, {})

        assert caught.value.args[0].values['label'] == 'ghost/O-1'

    def test_an_address_that_the_project_does_not_hold_has_nobody_outside(self):
        house, n = home()
        model, made = build(house.model(), n)
        original = model.project_data()
        existing = original['function_units'][made.function['id']]
        del original['group_addresses']['1/0/10']

        _refuse_outside_links(model, original, existing, {})

    def test_an_address_without_a_list_of_objects_has_nobody_outside(self):
        house, n = home()
        model, made = build(house.model(), n)
        original = model.project_data()
        existing = original['function_units'][made.function['id']]
        del original['group_addresses']['1/0/10']['communication_object_ids']

        _refuse_outside_links(model, original, existing, {})

    def test_every_role_of_the_function_is_looked_at_not_only_the_first(self):
        house, n = home()
        model, made = build(house.model(), n, dpts={'switch_status': '1.011'},
                            bindings={'switch': [n.channels[0]], 'switch_status': [n.status]})
        raw = model.project_data()
        raw['communication_objects'][n.channels[1]]['group_address_links'].append('1/0/11')
        raw['group_addresses']['1/0/11']['communication_object_ids'].append(n.channels[1])
        model = ProjectModel(raw)
        original = model.project_data()
        existing = original['function_units'][made.function['id']]
        roles = copy.deepcopy(existing['roles'])
        roles['switch_status']['address'] = '1/1/11'

        with refused() as caught:
            _refuse_outside_links(model, original, existing, roles)

        assert caught.value.args[0].values['address'] == '1/0/11'

    def test_an_edit_through_the_planner_is_refused_and_names_the_object(self, german):
        model, original, existing, n = self.scene()

        edited = plan_function_edit(model, existing['id'], name='Licht', room_id=n.bath)

        assert not edited.ok
        assert says(edited.errors[0],
                    '{label} is linked with {address} outside this function. Undo this link first or keep the address.')
        assert '1/0/10' in edited.errors[0] and 'Kanal 2' in edited.errors[0]

    def test_an_edit_that_keeps_the_address_is_not_refused_by_the_planner(self):
        model, original, existing, n = self.scene()

        assert plan_function_edit(model, existing['id'], name='Anders').ok
