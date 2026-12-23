"""Changes by hand: renaming, moving into a room and removing a device. Pure functions on project data."""
import copy

import pytest

from configuration.conftest import refused, translated
from downloads.ids import safe_id
from knxplain.projects.editing import (
    MAX_NAME_LENGTH, EditError, NotFound, _clean_name, _find_space, move_device, remove_device, rename_device,
    rename_group_address)
from projects.storage_data import (
    ACTOR, ACTOR_STATUS, ACTOR_SWITCH, BUTTON, BUTTON_SEND, GROUND, HOUSE, KITCHEN, LONELY, fresh_caches,  # noqa: F401
    house, space)

pytestmark = pytest.mark.usefixtures('fresh_caches')

MISSING = 'f' * 32


def free_house():
    """The house without its function, so that every device can be removed."""
    return house(lonely=True, function=False)


def second_floor(raw):
    """A second floor with a room next to the ground floor, so that a search has to leave the first subtree."""
    raw['locations']['House']['spaces']['Upper'] = space('F-2', 'Floor', Bedroom=space('R-2', 'Room'))
    return raw


def placed(spaces, address):
    """The names of every space that lists the device."""
    found = []
    for name, entry in spaces.items():
        if address in entry['devices']:
            found.append(name)
        found.extend(placed(entry['spaces'], address))
    return found


class TestCleanName:
    def test_blanks_are_collapsed_and_trimmed(self):
        assert _clean_name('  Living \t  room\n') == 'Living room'

    @pytest.mark.parametrize('name', ['', ' ', '\t\n  '], ids=safe_id)
    def test_an_empty_name_is_refused(self, name):
        with refused(EditError) as caught:
            _clean_name(name)

        assert caught.type is EditError and caught.value.args[0].values == {}

    def test_a_name_of_exactly_the_longest_length_is_accepted(self):
        assert _clean_name('a' * MAX_NAME_LENGTH) == 'a' * MAX_NAME_LENGTH

    def test_a_name_one_character_too_long_is_refused_with_the_limit(self):
        with refused(EditError) as caught:
            _clean_name('a' * (MAX_NAME_LENGTH + 1))

        assert caught.value.args[0].values == {'count': MAX_NAME_LENGTH}

    def test_the_length_counts_after_the_blanks_are_collapsed(self):
        assert _clean_name('a' * MAX_NAME_LENGTH + ' ' * 30) == 'a' * MAX_NAME_LENGTH
        assert len(_clean_name(' '.join(['ab'] * 40))) == 119

    def test_the_longest_name_is_a_hundred_and_twenty_characters(self):
        assert MAX_NAME_LENGTH == 120


class TestRenameDevice:
    def test_the_device_gets_its_cleaned_name(self):
        new, _ = rename_device(house(), ACTOR, '  Ceiling   actuator ')

        assert new['devices'][ACTOR]['name'] == 'Ceiling actuator'

    def test_the_message_names_address_old_and_new_name(self):
        _, messages = rename_device(house(), ACTOR, 'New')

        assert len(messages) == 1 and translated(messages[0])
        assert messages[0].values == {'address': '1.1.1', 'old': 'Actor', 'new': 'New'}

    def test_the_input_stays_as_it_was_and_nothing_else_changes(self):
        raw = house()
        before = copy.deepcopy(raw)

        new, _ = rename_device(raw, ACTOR, 'New')

        assert raw == before
        new['devices'][ACTOR]['name'] = 'Actor'
        assert new == before

    def test_an_unknown_device_is_not_found(self):
        with refused(NotFound) as caught:
            rename_device(house(), MISSING, 'New')

        assert caught.value.args[0].values == {'address': MISSING}

    def test_the_device_is_looked_up_before_the_name_is_checked(self):
        with refused(NotFound):
            rename_device(house(), MISSING, '')

    def test_an_empty_name_is_refused_as_an_edit_error(self):
        with refused(EditError) as caught:
            rename_device(house(), ACTOR, ' ')

        assert caught.type is EditError


class TestRenameGroupAddress:
    def test_the_group_address_gets_its_cleaned_name(self):
        new, _ = rename_group_address(house(), '1/1/10', ' Ceiling  light ')

        assert new['group_addresses']['1/1/10']['name'] == 'Ceiling light'
        assert new['group_addresses']['1/1/11']['name'] == 'Ceiling light status'

    def test_the_message_names_the_address_old_and_new_name(self):
        _, messages = rename_group_address(house(), '1/1/10', 'Lamp')

        assert len(messages) == 1 and translated(messages[0])
        assert messages[0].values == {'address': '1/1/10', 'old': 'Ceiling light on/off', 'new': 'Lamp'}

    def test_the_input_stays_as_it_was(self):
        raw = house()
        before = copy.deepcopy(raw)

        rename_group_address(raw, '1/1/10', 'Lamp')

        assert raw == before

    def test_an_unknown_group_address_is_not_found(self):
        with refused(NotFound) as caught:
            rename_group_address(house(), '9/9/9', 'Lamp')

        assert caught.value.args[0].values == {'address': '9/9/9'}

    def test_the_address_is_looked_up_before_the_name_is_checked(self):
        with refused(NotFound):
            rename_group_address(house(), '9/9/9', '')

    def test_an_empty_name_is_refused_as_an_edit_error(self):
        with refused(EditError) as caught:
            rename_group_address(house(), '1/1/10', '')

        assert caught.type is EditError


class TestFindSpace:
    def test_a_space_is_found_with_its_name_path(self):
        found = _find_space(house()['locations'], KITCHEN)

        assert found[1] == ('House', 'Ground', 'Kitchen')
        assert found[0]['identifier'] == KITCHEN

    def test_a_top_level_space_has_a_path_of_one_name(self):
        assert _find_space(house()['locations'], HOUSE)[1] == ('House',)

    def test_the_search_goes_on_after_a_subtree_without_the_space(self):
        found = _find_space(second_floor(house())['locations'], 'R-2')

        assert found[1] == ('House', 'Upper', 'Bedroom')

    def test_a_second_top_level_space_is_found(self):
        locations = {'A': space('X-1', 'Building', Room=space('X-2', 'Room')), 'B': space('Y-1', 'Building')}

        assert _find_space(locations, 'Y-1')[1] == ('B',)

    def test_an_unknown_identifier_gives_none(self):
        assert _find_space(house()['locations'], 'R-99') is None

    def test_a_space_without_an_identifier_does_not_stop_the_search(self):
        locations = {'Imported': {'type': 'Room', 'devices': [], 'spaces': {}}, 'Other': space('R-5', 'Room')}

        assert _find_space(locations, 'R-5')[1] == ('Other',)

    def test_an_empty_tree_has_no_space(self):
        assert _find_space({}, 'R-1') is None


class TestMoveDevice:
    def test_a_device_moves_from_one_room_to_another(self):
        raw = second_floor(house())

        new, _ = move_device(raw, ACTOR, 'R-2')

        assert placed(new['locations'], ACTOR) == ['Bedroom']
        assert placed(new['locations'], BUTTON) == ['Kitchen']

    def test_the_message_names_the_address_and_the_room_below_the_building(self):
        _, messages = move_device(second_floor(house()), ACTOR, 'R-2')

        assert len(messages) == 1 and translated(messages[0])
        assert messages[0].values == {'address': '1.1.1', 'room': 'Upper › Bedroom'}

    def test_a_floor_is_named_without_the_building(self):
        _, messages = move_device(house(), ACTOR, GROUND)

        assert messages[0].values['room'] == 'Ground'

    def test_a_building_has_only_its_own_name(self):
        new, messages = move_device(house(), ACTOR, HOUSE)

        assert messages[0].values['room'] == 'House'
        assert placed(new['locations'], ACTOR) == ['House']

    def test_a_device_that_moves_into_its_own_room_is_listed_once(self):
        new, _ = move_device(house(), ACTOR, KITCHEN)

        assert placed(new['locations'], ACTOR) == ['Kitchen']
        kitchen = new['locations']['House']['spaces']['Ground']['spaces']['Kitchen']
        assert kitchen['devices'] == [BUTTON, ACTOR]

    def test_a_device_without_a_room_can_be_placed(self):
        new, _ = move_device(free_house(), LONELY, KITCHEN)

        assert placed(new['locations'], LONELY) == ['Kitchen']

    def test_a_device_listed_in_several_spaces_leaves_all_of_them(self):
        raw = second_floor(house())
        raw['locations']['House']['spaces']['Upper']['devices'].append(ACTOR)
        raw['locations']['House']['spaces']['Upper']['spaces']['Bedroom']['devices'].append(ACTOR)

        new, _ = move_device(raw, ACTOR, GROUND)

        assert placed(new['locations'], ACTOR) == ['Ground']

    def test_no_room_takes_the_device_out_of_every_space(self):
        new, messages = move_device(house(), ACTOR, None)

        assert placed(new['locations'], ACTOR) == []
        assert placed(new['locations'], BUTTON) == ['Kitchen']
        assert len(messages) == 1 and translated(messages[0])
        assert messages[0].values == {'address': '1.1.1'}

    def test_a_device_without_a_room_stays_without_one(self):
        new, messages = move_device(free_house(), LONELY, None)

        assert placed(new['locations'], LONELY) == [] and len(messages) == 1

    def test_an_unknown_room_is_not_found_and_changes_nothing(self):
        raw = house()
        before = copy.deepcopy(raw)

        with refused(NotFound) as caught:
            move_device(raw, ACTOR, 'R-99')

        assert caught.value.args[0].values == {}
        assert raw == before

    def test_an_unknown_device_is_not_found(self):
        with refused(NotFound) as caught:
            move_device(house(), MISSING, KITCHEN)

        assert caught.value.args[0].values == {'address': MISSING}

    def test_the_device_is_checked_before_the_room(self):
        with refused(NotFound) as caught:
            move_device(house(), MISSING, 'R-99')

        assert caught.value.args[0].values == {'address': MISSING}

    def test_the_input_stays_as_it_was(self):
        raw = house()
        before = copy.deepcopy(raw)

        move_device(raw, ACTOR, GROUND)

        assert raw == before

    def test_the_device_is_kept_when_the_room_is_not_found(self):
        raw = house()

        with pytest.raises(NotFound):
            move_device(raw, ACTOR, 'R-99')

        assert placed(raw['locations'], ACTOR) == ['Kitchen']


class TestRemoveDevice:
    def test_the_device_its_objects_and_its_room_entries_are_gone(self):
        new, _ = remove_device(free_house(), ACTOR)

        assert ACTOR not in new['devices'] and BUTTON in new['devices']
        assert set(new['communication_objects']) == {BUTTON_SEND}
        assert placed(new['locations'], ACTOR) == []
        assert placed(new['locations'], BUTTON) == ['Kitchen']

    def test_the_removed_objects_leave_the_participants_of_every_group_address(self):
        new, _ = remove_device(free_house(), ACTOR)

        assert new['group_addresses']['1/1/10']['communication_object_ids'] == [BUTTON_SEND]
        assert new['group_addresses']['1/1/11']['communication_object_ids'] == []

    def test_group_addresses_stay_even_when_nobody_uses_them(self):
        new, _ = remove_device(free_house(), ACTOR)

        assert set(new['group_addresses']) == {'1/1/10', '1/1/11'}

    def test_a_group_address_without_a_removed_object_is_untouched(self):
        raw = free_house()
        raw['group_addresses']['9/9/9'] = {'name': 'Spare', 'dpt': None, 'communication_object_ids': []}

        new, messages = remove_device(raw, ACTOR)

        assert new['group_addresses']['9/9/9'] == raw['group_addresses']['9/9/9']
        assert '9/9/9' not in messages[1].values['addresses']

    def test_the_order_of_the_remaining_participants_is_kept(self):
        raw = free_house()
        raw['group_addresses']['1/1/10']['communication_object_ids'] = [BUTTON_SEND, ACTOR_SWITCH, 'x/other']

        new, _ = remove_device(raw, ACTOR)

        assert new['group_addresses']['1/1/10']['communication_object_ids'] == [BUTTON_SEND, 'x/other']

    def test_the_first_message_names_address_name_and_the_object_count(self):
        _, messages = remove_device(free_house(), ACTOR)

        assert translated(messages[0])
        assert messages[0].values == {'address': '1.1.1', 'name': 'Actor', 'count': 2}

    def test_one_object_uses_the_singular_and_other_counts_the_plural(self):
        _, one = remove_device(free_house(), BUTTON)
        _, two = remove_device(free_house(), ACTOR)
        _, none = remove_device(free_house(), LONELY)

        assert one[0].values['count'] == 1 and none[0].values['count'] == 0
        assert one[0].source != two[0].source and none[0].source == two[0].source
        assert translated(one[0]) and translated(two[0]) and translated(none[0])

    def test_a_group_address_that_loses_its_last_participant_is_reported(self):
        _, messages = remove_device(free_house(), ACTOR)

        assert len(messages) == 2 and translated(messages[1])
        assert messages[1].values == {'count': 1, 'addresses': '1/1/11'}

    def test_several_unused_group_addresses_are_listed_in_sorted_order(self):
        raw = free_house()
        raw['communication_objects'][BUTTON_SEND]['group_address_links'] = []
        raw['group_addresses']['1/1/10']['communication_object_ids'] = [ACTOR_SWITCH]

        _, messages = remove_device(raw, ACTOR)

        assert messages[1].values == {'count': 2, 'addresses': '1/1/10, 1/1/11'}
        assert messages[1].source != remove_device(free_house(), ACTOR)[1][1].source
        assert translated(messages[1])

    def test_no_second_message_while_every_group_address_keeps_a_participant(self):
        _, messages = remove_device(free_house(), BUTTON)

        assert len(messages) == 1

    def test_a_device_without_objects_changes_only_the_device_and_its_room(self):
        raw = free_house()
        raw['locations']['House']['spaces']['Ground']['spaces']['Kitchen']['devices'].append(LONELY)

        new, messages = remove_device(raw, LONELY)

        assert LONELY not in new['devices'] and placed(new['locations'], LONELY) == []
        assert new['communication_objects'] == raw['communication_objects']
        assert len(messages) == 1

    def test_an_object_that_is_already_gone_does_not_stop_the_removal(self):
        raw = free_house()
        del raw['communication_objects'][ACTOR_STATUS]

        new, _ = remove_device(raw, ACTOR)

        assert ACTOR not in new['devices']

    def test_a_device_that_belongs_to_a_function_cannot_be_removed(self):
        with refused(EditError) as caught:
            remove_device(house(), ACTOR)

        assert caught.type is EditError
        assert caught.value.args[0].values == {'names': 'Ceiling light'}

    def test_an_object_in_any_role_of_a_function_blocks_the_removal(self):
        raw = free_house()
        roles = {'a': {'objects': []}, 'b': {'objects': [ACTOR_STATUS]}}
        raw['function_units'] = {'u': {'name': 'Status only', 'roles': roles}}

        with refused(EditError) as caught:
            remove_device(raw, ACTOR)

        assert caught.value.args[0].values == {'names': 'Status only'}

    def test_every_function_that_uses_the_device_is_named_but_no_other(self):
        raw = free_house()
        raw['function_units'] = {
            'u1': {'name': 'First', 'roles': {'a': {'objects': [ACTOR_SWITCH]}}},
            'u2': {'name': 'Foreign', 'roles': {'a': {'objects': [BUTTON_SEND]}}},
            'u3': {'name': 'Third', 'roles': {'a': {'objects': [ACTOR_STATUS, BUTTON_SEND]}}},
            'u4': {'name': 'Empty', 'roles': {}}}

        with refused(EditError) as caught:
            remove_device(raw, ACTOR)

        assert caught.value.args[0].values == {'names': 'First, Third'}

    def test_a_function_of_another_device_does_not_block_the_removal(self):
        new, _ = remove_device(house(lonely=True), LONELY)

        assert LONELY not in new['devices'] and ACTOR in new['devices']

    def test_a_project_without_functions_can_lose_a_device(self):
        raw = free_house()
        del raw['function_units']

        new, _ = remove_device(raw, ACTOR)

        assert ACTOR not in new['devices']

    def test_an_unknown_device_is_not_found(self):
        with refused(NotFound) as caught:
            remove_device(free_house(), MISSING)

        assert caught.value.args[0].values == {'address': MISSING}

    def test_the_input_stays_as_it_was(self):
        raw = free_house()
        before = copy.deepcopy(raw)

        remove_device(raw, ACTOR)

        assert raw == before

    def test_a_refused_removal_changes_nothing(self):
        raw = house()
        before = copy.deepcopy(raw)

        with pytest.raises(EditError):
            remove_device(raw, ACTOR)

        assert raw == before


class TestErrors:
    def test_a_missing_device_is_an_edit_error_too(self):
        assert issubclass(NotFound, EditError) and issubclass(EditError, ValueError)
