"""The changes of a draft: conversion to and from dicts, and applying each kind to the project data."""
import copy
import dataclasses

import pytest

from configuration.conftest import refused, translated
from downloads.ids import safe_id
from knxplain.i18n import using_language
from knxplain.projects.changes import (
    AddFunctionUnit, CreateGroupAddress, LinkObject, RemoveFunctionUnit, RestoreObjectLinkOrder, apply_change,
    change_from_dict, change_to_dict, is_device_placeholder, placeholder_group_name)
from knxplain.projects.function_groups import default_function_groups
from projects.storage_data import (
    ACTOR, ACTOR_STATUS, ACTOR_SWITCH, BUTTON_SEND, FUNCTION, GROUND, KITCHEN, fresh_caches,  # noqa: F401
    function_unit, house, space)

pytestmark = pytest.mark.usefixtures('fresh_caches')

DPT = {'main': 1, 'sub': 1}
NEW_FUNCTION = '5' * 32


def planned(**fields):
    """A new function unit of the template 'switch'. The default is a unit of the ground floor."""
    return {**function_unit(), 'id': NEW_FUNCTION, 'base': 20, **fields}


def empty_house():
    """The house without functions and without address areas."""
    return house(function=False)


def with_second_floor(raw):
    raw['locations']['House']['spaces']['Upper'] = space('F-2', 'Floor', Bedroom=space('R-2', 'Room'))
    return raw


class TestDictConversion:
    @pytest.mark.parametrize('make', [
        lambda: CreateGroupAddress('1/1/5', 'Lamp', {'main': 1, 'sub': 1}, 'f' * 32),
        lambda: CreateGroupAddress('1/1/5', 'Lamp', None),
        lambda: LinkObject(ACTOR_SWITCH, '1/1/5'),
        lambda: AddFunctionUnit(function_unit(), {'space_id': GROUND, 'middle': 1}),
        lambda: AddFunctionUnit(function_unit(), None),
        lambda: RemoveFunctionUnit(FUNCTION),
        lambda: RestoreObjectLinkOrder(ACTOR_SWITCH, ['1/1/5', '1/1/6'])],
        ids=['create_with_override', 'create', 'link', 'add_with_area', 'add_without_area', 'remove', 'restore'])
    def test_every_change_survives_a_round_trip(self, make):
        change = make()

        assert change_from_dict(change_to_dict(change)) == change

    @pytest.mark.parametrize(('make', 'kind'), [
        (lambda: CreateGroupAddress('1/1/5', 'Lamp', None), 'create_group_address'),
        (lambda: LinkObject('o', 'a'), 'link_object'),
        (lambda: AddFunctionUnit({}, None), 'add_function_unit'),
        (lambda: RemoveFunctionUnit('x'), 'remove_function_unit'),
        (lambda: RestoreObjectLinkOrder('o', []), 'restore_object_link_order')],
        ids=['create', 'link', 'add', 'remove', 'restore'])
    def test_the_dict_names_the_kind(self, make, kind):
        assert change_to_dict(make())['kind'] == kind

    def test_the_dict_holds_the_kind_and_all_fields(self):
        data = change_to_dict(CreateGroupAddress('1/1/5', 'Lamp', DPT))

        assert data == {'kind': 'create_group_address', 'address': '1/1/5', 'name': 'Lamp', 'dpt': DPT,
                        'reservation_override': None}

    def test_a_dict_without_an_optional_field_gets_its_default(self):
        change = change_from_dict({'kind': 'create_group_address', 'address': '1/1/5', 'name': 'Lamp', 'dpt': None})

        assert change.reservation_override is None

    def test_an_unknown_kind_raises_a_key_error(self):
        with pytest.raises(KeyError):
            change_from_dict({'kind': 'explode'})

    def test_a_dict_without_a_kind_raises_a_key_error(self):
        with pytest.raises(KeyError):
            change_from_dict({'address': '1/1/5'})

    def test_a_field_that_the_change_does_not_have_is_refused(self):
        with pytest.raises(TypeError):
            change_from_dict({'kind': 'remove_function_unit', 'function_id': 'x', 'other': 1})

    def test_a_missing_field_is_refused(self):
        with pytest.raises(TypeError):
            change_from_dict({'kind': 'link_object', 'object_id': 'o'})

    def test_the_conversion_does_not_share_nested_data_with_the_change(self):
        change = CreateGroupAddress('1/1/5', 'Lamp', {'main': 1, 'sub': 1})

        data = change_to_dict(change)
        data['dpt']['main'] = 9

        assert change.dpt == DPT

    def test_a_change_cannot_be_modified(self):
        change = LinkObject('o', 'a')

        with pytest.raises(dataclasses.FrozenInstanceError):
            change.address = 'b'


class TestPlaceholderName:
    def test_the_name_carries_the_address(self):
        name = placeholder_group_name('1/1/5')

        assert translated(name) and name.values == {'address': '1/1/5'}
        assert '1/1/5' in name

    def test_a_group_with_the_placeholder_name_is_recognized(self):
        assert is_device_placeholder('1/1/5', {'name': placeholder_group_name('1/1/5')}) is True

    def test_the_placeholder_is_recognized_in_every_language(self):
        with using_language('de'):
            german = placeholder_group_name('1/1/5')

        assert german != placeholder_group_name('1/1/5')
        assert is_device_placeholder('1/1/5', {'name': german}) is True
        with using_language('de'):
            assert is_device_placeholder('1/1/5', {'name': placeholder_group_name('1/1/5')}) is True

    def test_the_name_of_another_address_is_no_placeholder(self):
        assert is_device_placeholder('1/1/5', {'name': placeholder_group_name('1/1/6')}) is False

    @pytest.mark.parametrize('name', [None, '', 'Ceiling light'], ids=safe_id)
    def test_a_named_or_nameless_group_is_no_placeholder(self, name):
        assert is_device_placeholder('1/1/5', {'name': name}) is False
        assert is_device_placeholder('1/1/5', {}) is False


class TestCreateGroupAddress:
    def test_a_new_group_address_starts_without_participants(self):
        raw = house()

        apply_change(raw, CreateGroupAddress('2/2/2', 'Lamp', DPT))

        assert raw['group_addresses']['2/2/2'] == {'name': 'Lamp', 'dpt': DPT, 'communication_object_ids': []}

    def test_a_reservation_override_is_stored_when_given(self):
        raw = house()

        apply_change(raw, CreateGroupAddress('2/2/2', 'Lamp', DPT, FUNCTION))

        assert raw['group_addresses']['2/2/2']['reservation_override'] == FUNCTION

    def test_a_group_address_without_a_type_keeps_none(self):
        raw = house()

        apply_change(raw, CreateGroupAddress('2/2/2', 'Lamp', None))

        assert raw['group_addresses']['2/2/2']['dpt'] is None

    def test_an_existing_group_address_is_refused_and_unchanged(self):
        raw = house()
        before = copy.deepcopy(raw)

        with refused(ValueError) as caught:
            apply_change(raw, CreateGroupAddress('1/1/10', 'Other', DPT))

        assert caught.value.args[0].values == {'address': '1/1/10'}
        assert raw == before

    def test_a_placeholder_from_a_device_gets_the_name_and_type_of_the_user(self):
        raw = house()
        raw['group_addresses']['2/2/2'] = {'name': placeholder_group_name('2/2/2'), 'dpt': {'main': 9, 'sub': 1},
                                           'communication_object_ids': [ACTOR_SWITCH]}

        apply_change(raw, CreateGroupAddress('2/2/2', 'Lamp', DPT))

        assert raw['group_addresses']['2/2/2'] == {'name': 'Lamp', 'dpt': DPT,
                                                   'communication_object_ids': [ACTOR_SWITCH]}

    def test_a_placeholder_keeps_its_type_when_the_user_gives_none(self):
        raw = house()
        raw['group_addresses']['2/2/2'] = {'name': placeholder_group_name('2/2/2'), 'dpt': {'main': 9, 'sub': 1},
                                           'communication_object_ids': []}

        apply_change(raw, CreateGroupAddress('2/2/2', 'Lamp', None))

        assert raw['group_addresses']['2/2/2']['dpt'] == {'main': 9, 'sub': 1}
        assert raw['group_addresses']['2/2/2']['name'] == 'Lamp'

    def test_a_placeholder_without_any_type_stays_without_one(self):
        raw = house()
        raw['group_addresses']['2/2/2'] = {'name': placeholder_group_name('2/2/2'), 'communication_object_ids': []}

        apply_change(raw, CreateGroupAddress('2/2/2', 'Lamp', None))

        assert raw['group_addresses']['2/2/2']['dpt'] is None

    def test_a_placeholder_takes_the_override_only_when_one_is_given(self):
        raw = house()
        for address in ('2/2/2', '2/2/3'):
            raw['group_addresses'][address] = {'name': placeholder_group_name(address), 'communication_object_ids': []}

        apply_change(raw, CreateGroupAddress('2/2/2', 'Lamp', DPT, FUNCTION))
        apply_change(raw, CreateGroupAddress('2/2/3', 'Lamp', DPT))

        assert raw['group_addresses']['2/2/2']['reservation_override'] == FUNCTION
        assert 'reservation_override' not in raw['group_addresses']['2/2/3']

    def test_the_override_of_a_placeholder_stays_when_none_is_given(self):
        raw = house()
        raw['group_addresses']['2/2/2'] = {'name': placeholder_group_name('2/2/2'), 'reservation_override': 'old',
                                           'communication_object_ids': []}

        apply_change(raw, CreateGroupAddress('2/2/2', 'Lamp', DPT))

        assert raw['group_addresses']['2/2/2']['reservation_override'] == 'old'

    def test_a_group_with_the_placeholder_name_of_another_address_is_refused(self):
        raw = house()
        raw['group_addresses']['2/2/2'] = {'name': placeholder_group_name('2/2/3'), 'communication_object_ids': []}

        with refused(ValueError):
            apply_change(raw, CreateGroupAddress('2/2/2', 'Lamp', DPT))


class TestLinkObject:
    def test_the_link_is_recorded_on_the_object_and_on_the_group_address(self):
        raw = house()

        apply_change(raw, LinkObject(ACTOR_SWITCH, '1/1/11'))

        assert raw['communication_objects'][ACTOR_SWITCH]['group_address_links'] == ['1/1/10', '1/1/11']
        assert raw['group_addresses']['1/1/11']['communication_object_ids'] == [ACTOR_STATUS, ACTOR_SWITCH]

    def test_an_existing_link_is_refused_and_nothing_changes(self):
        raw = house()
        before = copy.deepcopy(raw)

        with refused(ValueError) as caught:
            apply_change(raw, LinkObject(ACTOR_SWITCH, '1/1/10'))

        assert caught.value.args[0].values == {'object_id': ACTOR_SWITCH, 'address': '1/1/10'}
        assert raw == before

    def test_an_unknown_group_address_is_a_key_error(self):
        with pytest.raises(KeyError):
            apply_change(house(), LinkObject(ACTOR_SWITCH, '9/9/9'))

    def test_an_unknown_object_is_a_key_error_and_the_group_stays_as_it_was(self):
        raw = house()

        with pytest.raises(KeyError):
            apply_change(raw, LinkObject('x/O-1', '1/1/11'))

        assert raw['group_addresses']['1/1/11']['communication_object_ids'] == [ACTOR_STATUS]

    def test_the_object_joins_the_role_that_uses_the_address(self):
        raw = house()
        raw['communication_objects'][BUTTON_SEND]['group_address_links'].remove('1/1/10')
        raw['function_units'][FUNCTION]['roles']['switch']['objects'].remove(BUTTON_SEND)

        apply_change(raw, LinkObject(BUTTON_SEND, '1/1/10'))

        assert raw['function_units'][FUNCTION]['roles']['switch']['objects'] == [ACTOR_SWITCH, BUTTON_SEND]
        assert raw['function_units'][FUNCTION]['roles']['switch_status']['objects'] == [ACTOR_STATUS]

    def test_an_object_that_is_in_the_role_already_is_not_added_twice(self):
        raw = house()
        raw['communication_objects'][BUTTON_SEND]['group_address_links'].remove('1/1/10')

        apply_change(raw, LinkObject(BUTTON_SEND, '1/1/10'))

        assert raw['function_units'][FUNCTION]['roles']['switch']['objects'] == [ACTOR_SWITCH, BUTTON_SEND]

    def test_a_role_with_another_address_is_not_touched(self):
        raw = house()

        apply_change(raw, LinkObject(BUTTON_SEND, '1/1/11'))

        assert raw['function_units'][FUNCTION]['roles']['switch_status']['objects'] == [ACTOR_STATUS, BUTTON_SEND]
        assert raw['function_units'][FUNCTION]['roles']['switch']['objects'] == [ACTOR_SWITCH, BUTTON_SEND]

    def test_every_function_with_the_address_gets_the_object(self):
        raw = house()
        raw['function_units']['u2'] = {'roles': {'a': {'address': '1/1/11', 'objects': []}}}

        apply_change(raw, LinkObject(BUTTON_SEND, '1/1/11'))

        assert raw['function_units']['u2']['roles']['a']['objects'] == [BUTTON_SEND]
        assert BUTTON_SEND in raw['function_units'][FUNCTION]['roles']['switch_status']['objects']

    def test_a_project_without_functions_links_all_the_same(self):
        raw = house()
        del raw['function_units']

        apply_change(raw, LinkObject(BUTTON_SEND, '1/1/11'))

        assert raw['communication_objects'][BUTTON_SEND]['group_address_links'] == ['1/1/10', '1/1/11']


class TestRestoreObjectLinkOrder:
    @staticmethod
    def linked(*links):
        raw = house()
        raw['communication_objects'][ACTOR_SWITCH]['group_address_links'] = list(links)
        return raw

    @pytest.mark.parametrize(('links', 'preferred', 'expected'), [
        (('a', 'b', 'c'), ('c', 'a'), ['c', 'a', 'b']),
        (('a', 'b', 'c'), ('b',), ['b', 'a', 'c']),
        (('a', 'b', 'c'), ('a', 'b', 'c'), ['a', 'b', 'c']),
        (('a', 'b', 'c'), (), ['a', 'b', 'c']),
        (('a', 'b'), ('z', 'b', 'y'), ['b', 'a']),
        (('a', 'b', 'c'), ('c', 'c', 'a', 'c'), ['c', 'a', 'b']),
        ((), ('a',), []),
    ], ids=safe_id)
    def test_the_preferred_links_come_first_and_the_others_follow_in_their_order(self, links, preferred, expected):
        raw = self.linked(*links)

        apply_change(raw, RestoreObjectLinkOrder(ACTOR_SWITCH, list(preferred)))

        assert raw['communication_objects'][ACTOR_SWITCH]['group_address_links'] == expected

    def test_no_link_is_lost_or_added(self):
        raw = self.linked('a', 'b', 'c')

        apply_change(raw, RestoreObjectLinkOrder(ACTOR_SWITCH, ['x', 'c']))

        assert sorted(raw['communication_objects'][ACTOR_SWITCH]['group_address_links']) == ['a', 'b', 'c']

    def test_other_objects_and_the_group_addresses_stay(self):
        raw = house()
        before = copy.deepcopy(raw)

        apply_change(raw, RestoreObjectLinkOrder(ACTOR_SWITCH, ['1/1/10']))

        assert raw == before

    def test_an_unknown_object_is_a_key_error(self):
        with pytest.raises(KeyError):
            apply_change(house(), RestoreObjectLinkOrder('x/O-1', []))


class TestRemoveFunctionUnit:
    def test_the_function_its_links_and_its_group_addresses_are_removed(self):
        raw = house()

        apply_change(raw, RemoveFunctionUnit(FUNCTION))

        assert raw['function_units'] == {}
        assert raw['group_addresses'] == {}
        assert all(obj['group_address_links'] == [] for obj in raw['communication_objects'].values())

    def test_a_link_to_another_group_address_stays_in_its_order(self):
        raw = house()
        raw['group_addresses']['2/2/2'] = {'name': 'Other', 'dpt': None, 'communication_object_ids': [ACTOR_SWITCH]}
        raw['group_addresses']['2/2/3'] = {'name': 'Third', 'dpt': None, 'communication_object_ids': [ACTOR_SWITCH]}
        raw['communication_objects'][ACTOR_SWITCH]['group_address_links'] = ['2/2/2', '1/1/10', '2/2/3']

        apply_change(raw, RemoveFunctionUnit(FUNCTION))

        assert raw['communication_objects'][ACTOR_SWITCH]['group_address_links'] == ['2/2/2', '2/2/3']
        assert set(raw['group_addresses']) == {'2/2/2', '2/2/3'}

    def test_a_group_address_that_is_gone_already_does_not_stop_the_removal(self):
        raw = house()
        del raw['group_addresses']['1/1/11']

        apply_change(raw, RemoveFunctionUnit(FUNCTION))

        assert raw['group_addresses'] == {}

    def test_an_adopted_function_loses_only_its_ownership(self):
        raw = house()
        raw['function_units'][FUNCTION]['origin'] = 'adopted'
        before = copy.deepcopy(raw)

        apply_change(raw, RemoveFunctionUnit(FUNCTION))

        assert raw['function_units'] == {}
        assert raw['group_addresses'] == before['group_addresses']
        assert raw['communication_objects'] == before['communication_objects']

    def test_a_function_that_is_gone_is_refused(self):
        raw = house()

        with refused(ValueError):
            apply_change(raw, RemoveFunctionUnit('1' * 32))

        assert set(raw['function_units']) == {FUNCTION}

    def test_a_project_without_functions_refuses_the_removal(self):
        raw = house()
        del raw['function_units']

        with refused(ValueError):
            apply_change(raw, RemoveFunctionUnit(FUNCTION))

        assert 'function_units' not in raw


class TestAddFunctionUnit:
    @staticmethod
    def add(raw, unit=None, area=None):
        apply_change(raw, AddFunctionUnit(unit if unit is not None else planned(), area))

    def test_the_unit_is_stored_under_its_id_as_a_copy(self):
        raw = empty_house()
        unit = planned()
        area = {'space_id': GROUND, 'middle': 1}

        self.add(raw, unit, area)
        unit['name'] = 'Changed afterwards'

        assert raw['function_units'][NEW_FUNCTION]['name'] == 'Ceiling light'

    def test_the_nested_parts_of_the_unit_are_copied_too(self):
        raw = empty_house()
        unit = planned()
        change = AddFunctionUnit(unit, {'space_id': GROUND, 'middle': 1})

        apply_change(raw, change)
        raw['function_units'][NEW_FUNCTION]['roles']['switch']['objects'].append('later')

        assert unit['roles']['switch']['objects'] == [ACTOR_SWITCH, BUTTON_SEND]

    def test_a_project_without_a_function_table_gets_one(self):
        raw = empty_house()
        del raw['function_units']

        self.add(raw, area={'space_id': GROUND, 'middle': 1})

        assert list(raw['function_units']) == [NEW_FUNCTION]

    def test_the_same_function_twice_is_refused_and_nothing_changes(self):
        raw = house()
        before = copy.deepcopy(raw)

        with refused(ValueError):
            self.add(raw, function_unit(), {'space_id': GROUND, 'middle': 1})

        assert raw == before

    def test_the_area_is_assigned_to_its_floor(self):
        raw = with_second_floor(empty_house())

        self.add(raw, planned(area_id='F-2'), {'space_id': 'F-2', 'middle': 2})

        assert raw['addressing']['areas'] == {'F-2': {'space_id': 'F-2', 'middle': 2}}

    def test_the_area_is_stored_as_a_copy(self):
        raw = empty_house()
        area = {'space_id': GROUND, 'middle': 1}

        self.add(raw, area=area)
        area['middle'] = 5

        assert raw['addressing']['areas'][GROUND]['middle'] == 1

    def test_a_project_without_an_addressing_block_gets_the_default_one(self):
        raw = empty_house()
        del raw['addressing']

        self.add(raw, area={'space_id': GROUND, 'middle': 1})

        assert raw['addressing'] == {'scheme': 'trade-area-function', 'version': 1,
                                     'areas': {GROUND: {'space_id': GROUND, 'middle': 1}}}

    def test_an_area_that_already_has_exactly_this_assignment_is_accepted(self):
        raw = house()

        self.add(raw, planned(), {'space_id': GROUND, 'middle': 1})

        assert raw['addressing']['areas'] == {GROUND: {'space_id': GROUND, 'middle': 1}}
        assert NEW_FUNCTION in raw['function_units']

    def test_an_area_assigned_differently_in_the_meantime_is_refused(self):
        raw = house()
        before = copy.deepcopy(raw)

        with refused(ValueError) as caught:
            self.add(raw, planned(), {'space_id': GROUND, 'middle': 3})

        assert caught.value.args[0].source.startswith('The assignment')
        assert raw['addressing'] == before['addressing']

    def test_an_area_number_taken_by_another_floor_is_refused(self):
        raw = with_second_floor(house())

        with refused(ValueError) as caught:
            self.add(raw, planned(area_id='F-2'), {'space_id': 'F-2', 'middle': 1})

        assert caught.value.args[0].source.startswith('This area number')

    def test_a_free_area_number_next_to_a_taken_one_is_accepted(self):
        raw = with_second_floor(house())

        self.add(raw, planned(area_id='F-2'), {'space_id': 'F-2', 'middle': 2})

        assert set(raw['addressing']['areas']) == {GROUND, 'F-2'}

    def test_a_unit_without_a_new_area_uses_the_existing_one(self):
        raw = house()
        raw['function_units'] = {}

        self.add(raw, planned(), None)

        assert raw['addressing']['areas'] == {GROUND: {'space_id': GROUND, 'middle': 1}}
        assert raw['group_ranges']['1']['group_ranges']['1/1'] == {'name': 'Ground', 'group_ranges': {}}

    def test_the_range_names_follow_the_function_group_and_the_room_tree(self):
        raw = empty_house()
        raw['group_ranges'] = {}

        self.add(raw, area={'space_id': GROUND, 'middle': 1})

        assert raw['group_ranges'] == {'1': {'name': 'Lighting', 'group_ranges': {
            '1/1': {'name': 'Ground', 'group_ranges': {}}}}}

    def test_the_trade_takes_the_name_of_its_function_group(self):
        raw = empty_house()
        groups = default_function_groups()
        next(group for group in groups.values() if group['main_group'] == 1)['name'] = 'Lamps'
        raw['function_groups'] = groups

        self.add(raw, area={'space_id': GROUND, 'middle': 1})

        assert raw['group_ranges']['1']['name'] == 'Lamps'

    def test_a_trade_without_a_group_takes_the_name_of_the_built_in_trade(self):
        raw = empty_house()
        raw['function_groups'] = {}
        raw['group_ranges'] = {}

        self.add(raw, planned(trade=4), {'space_id': GROUND, 'middle': 1})

        assert raw['group_ranges']['4']['name'].source == 'Sockets and switched loads'

    def test_a_trade_that_nobody_knows_is_named_by_its_number(self):
        raw = empty_house()
        raw['function_groups'] = {}
        raw['group_ranges'] = {}

        self.add(raw, planned(trade=17), {'space_id': GROUND, 'middle': 1})

        name = raw['group_ranges']['17']['name']
        assert translated(name) and name.values == {'number': 17}

    def test_an_existing_main_range_is_renamed_and_keeps_its_other_ranges(self):
        raw = empty_house()
        raw['group_ranges'] = {'1': {'name': 'Old name', 'group_ranges': {'1/4': {'name': 'Keep', 'group_ranges': {}}}}}

        self.add(raw, area={'space_id': GROUND, 'middle': 1})

        main = raw['group_ranges']['1']
        assert main['name'] == 'Lighting'
        assert main['group_ranges']['1/4'] == {'name': 'Keep', 'group_ranges': {}}
        assert main['group_ranges']['1/1']['name'] == 'Ground'

    def test_an_existing_middle_range_is_replaced_by_an_empty_one(self):
        raw = empty_house()
        raw['group_ranges'] = {'1': {'name': 'x', 'group_ranges': {'1/1': {'name': 'Old', 'group_ranges': {'z': {}}}}}}

        self.add(raw, area={'space_id': GROUND, 'middle': 1})

        assert raw['group_ranges']['1']['group_ranges']['1/1'] == {'name': 'Ground', 'group_ranges': {}}

    def test_a_main_range_without_children_gets_them(self):
        raw = empty_house()
        raw['group_ranges'] = {'1': {'name': 'x'}}

        self.add(raw, area={'space_id': GROUND, 'middle': 1})

        assert list(raw['group_ranges']['1']['group_ranges']) == ['1/1']

    def test_a_project_without_ranges_gets_them(self):
        raw = empty_house()
        del raw['group_ranges']

        self.add(raw, area={'space_id': GROUND, 'middle': 1})

        assert list(raw['group_ranges']) == ['1']

    def test_a_cross_area_function_uses_the_seventh_middle_group_without_an_area(self):
        raw = empty_house()
        raw['group_ranges'] = {}
        unit = planned(scope='central', area_id=None, room_id=None)

        self.add(raw, unit, None)

        entry = raw['group_ranges']['1']['group_ranges']['1/7']
        assert translated(entry['name']) and entry['name'].source == 'Cross-area'
        assert raw['addressing']['areas'] == {}

    def test_an_adopted_function_changes_no_range_names(self):
        raw = empty_house()
        raw['group_ranges'] = {'1': {'name': 'Mine', 'group_ranges': {}}}
        unit = planned(origin='adopted', scope='area', area_id=None, base=None, size=None)

        self.add(raw, unit, None)

        assert raw['group_ranges'] == {'1': {'name': 'Mine', 'group_ranges': {}}}
        assert NEW_FUNCTION in raw['function_units']

    def test_an_adopted_function_still_records_a_given_area(self):
        raw = empty_house()
        unit = planned(origin='adopted', area_id=None, base=None, size=None)

        self.add(raw, unit, {'space_id': GROUND, 'middle': 1})

        assert raw['addressing']['areas'][GROUND]['middle'] == 1
