"""Tests of `projects.spaces`: add, rename, move and remove floors, rooms and what sits inside a room."""
import copy

import pytest

from configuration.conftest import translated
from knxplain.i18n import using_language
from knxplain.projects.editing import EditError, NotFound
from knxplain.projects.spaces import (
    CHILD_TYPES, TOP_LEVEL_TYPES, _identifiers, _label, _locate, _new_identifier, _require, add_space, move_space,
    remove_space, rename_space, space_labels, space_types)
from projects.linking_data import House, fresh_caches, german, home, mentions, planned, refusing, says  # noqa: F401

KINDS = ('Building', 'BuildingPart', 'Floor', 'Room', 'Corridor', 'Stairway', 'DistributionBoard')


def tree():
    """Haus (S-1) > EG (S-2) > Kueche (S-3), Wohnen (S-4); OG (S-5) > Bad (S-6) with the device `d`."""
    house = House()
    building = house.space('Haus', 'Building')
    ground = house.space('EG', 'Floor', building)
    house.space('Kueche', 'Room', ground)
    house.space('Wohnen', 'Room', ground)
    upper = house.space('OG', 'Floor', building)
    bath = house.space('Bad', 'Room', upper)
    house.place('d' * 32, bath)
    return house.raw()


def names(spaces):
    return {name: names(space['spaces']) for name, space in spaces.items()}


class TestSpaceTypes:
    def test_the_rule_for_the_user_interface_is_the_rule_of_the_code(self):
        types = space_types()

        assert types['top_level'] == ['Building']
        assert types['children'] == {kind: list(allowed) for kind, allowed in CHILD_TYPES.items()}
        assert types['labels'] == space_labels()

    def test_every_kind_has_a_translated_label(self, german):
        labels = space_labels()

        assert list(labels) == list(KINDS)
        assert all(translated(label) for label in labels.values())

    def test_the_labels_of_different_kinds_differ(self):
        assert len(set(space_labels().values())) == len(KINDS)

    def test_the_labels_follow_the_language(self):
        english = space_labels()
        with using_language('de'):
            german_labels = space_labels()

        assert english['Floor'] != german_labels['Floor']

    def test_an_unknown_kind_is_called_an_entry(self, german):
        assert translated(_label('Castle')) and _label('Castle') not in space_labels().values()
        assert says(_label('Castle'), 'Entry')

    def test_a_known_kind_has_its_own_label(self):
        assert _label('Room') == space_labels()['Room']

    def test_the_building_is_the_only_top_level_kind(self):
        assert TOP_LEVEL_TYPES == ('Building',)

    def test_a_distribution_board_holds_nothing(self):
        assert CHILD_TYPES['DistributionBoard'] == ()


class TestLookup:
    def test_every_identifier_of_the_tree_is_found(self):
        assert _identifiers(tree()['locations']) == {'S-1', 'S-2', 'S-3', 'S-4', 'S-5', 'S-6'}

    def test_a_space_without_identifier_is_not_listed_but_its_children_are(self):
        spaces = {'A': {'type': 'Floor', 'devices': [], 'spaces': {
            'B': {'identifier': 'S-7', 'type': 'Room', 'devices': [], 'spaces': {}}}}}

        assert _identifiers(spaces) == {'S-7'}

    def test_the_holder_and_the_name_of_a_space_are_found(self):
        locations = tree()['locations']

        holder, name = _locate(locations, 'S-3')

        assert name == 'Kueche'
        assert holder is locations['Haus']['spaces']['EG']['spaces']

    def test_a_space_at_the_top_is_found_in_the_top_dict(self):
        locations = tree()['locations']

        holder, name = _locate(locations, 'S-1')

        assert (holder is locations, name) == (True, 'Haus')

    def test_a_space_that_does_not_exist_is_not_found(self):
        assert _locate(tree()['locations'], 'S-99') is None

    def test_a_later_sibling_is_found_after_an_earlier_branch_without_it(self):
        _, name = _locate(tree()['locations'], 'S-6')

        assert name == 'Bad'

    def test_a_space_that_does_not_exist_is_refused_translated(self):
        with refusing('This entry does not exist in the building.', NotFound):
            _require(tree()['locations'], 'S-99')

    def test_a_space_that_exists_is_returned(self):
        assert _require(tree()['locations'], 'S-2')[1] == 'EG'


class TestNewIdentifier:
    def test_the_first_identifier_is_s_1(self):
        assert _new_identifier({}) == 'S-1'

    def test_the_identifier_after_the_last_one_is_next(self):
        assert _new_identifier(tree()['locations']) == 'S-7'

    def test_the_lowest_free_number_is_used(self):
        locations = tree()['locations']
        del locations['Haus']['spaces']['EG']['spaces']['Kueche']

        assert _new_identifier(locations) == 'S-3'

    def test_identifiers_of_inner_spaces_are_taken(self):
        spaces = {'A': {'identifier': 'S-1', 'type': 'Building', 'devices': [], 'spaces': {
            'B': {'identifier': 'S-2', 'type': 'Floor', 'devices': [], 'spaces': {}}}}}

        assert _new_identifier(spaces) == 'S-3'


class TestAddSpace:
    def test_a_building_is_added_at_the_top_level(self):
        raw = {'locations': {}}

        new, messages, identifier = add_space(raw, None, 'Haus', 'Building')

        assert identifier == 'S-1'
        assert new['locations'] == {'Haus': {'identifier': 'S-1', 'type': 'Building', 'devices': [], 'spaces': {}}}
        assert len(messages) == 1 and 'Haus' in messages[0]

    def test_the_project_that_is_passed_in_stays_as_it_was(self):
        raw = tree()
        before = copy.deepcopy(raw)

        add_space(raw, 'S-2', 'Flur', 'Corridor')

        assert raw == before

    def test_a_room_is_added_below_a_floor_with_the_next_identifier(self):
        new, messages, identifier = add_space(tree(), 'S-5', 'Schlafzimmer', 'Room')

        assert identifier == 'S-7'
        assert new['locations']['Haus']['spaces']['OG']['spaces']['Schlafzimmer'] == {
            'identifier': 'S-7', 'type': 'Room', 'devices': [], 'spaces': {}}

    def test_the_message_names_the_kind_and_the_name(self, german):
        _, messages, _ = add_space(tree(), 'S-5', 'Schlafzimmer', 'Room')

        assert says(messages[0], '{kind} “{name}” created')
        assert 'Schlafzimmer' in messages[0] and space_labels()['Room'] in messages[0]
        assert translated(messages[0])

    def test_the_name_is_trimmed_and_blanks_inside_are_collapsed(self):
        new, _, _ = add_space(tree(), 'S-5', '  Gaeste   zimmer ', 'Room')

        assert 'Gaeste zimmer' in new['locations']['Haus']['spaces']['OG']['spaces']

    def test_a_name_that_is_empty_after_trimming_is_refused(self):
        with refusing('The name must not be empty.', EditError):
            add_space(tree(), 'S-5', '   ', 'Room')

    def test_a_name_of_120_characters_is_allowed_and_121_is_refused(self):
        add_space(tree(), 'S-5', 'x' * 120, 'Room')

        with refusing('The name may be at most {count} characters long.', EditError):
            add_space(tree(), 'S-5', 'x' * 121, 'Room')

    @pytest.mark.parametrize('parent,kind', [
        (parent, kind) for parent, allowed in CHILD_TYPES.items() for kind in allowed])
    def test_every_kind_that_the_rule_allows_can_be_added(self, parent, kind):
        house = House()
        top = house.space('Haus', 'Building')
        holder = top if parent == 'Building' else house.space('Teil', parent, top)

        new, _, identifier = add_space(house.raw(), holder, 'Neu', kind)

        assert identifier == f'S-{len(house._spaces) + 1}'

    @pytest.mark.parametrize('parent,kind', [
        (parent, kind) for parent, allowed in CHILD_TYPES.items() for kind in KINDS if kind not in allowed])
    def test_every_kind_that_the_rule_does_not_allow_is_refused(self, parent, kind):
        house = House()
        top = house.space('Haus', 'Building')
        holder = top if parent == 'Building' else house.space('Teil', parent, top)

        with refusing('A {kind} cannot lie in {where}.', EditError):
            add_space(house.raw(), holder, 'Neu', kind)

    @pytest.mark.parametrize('kind', ['Floor', 'Room', 'DistributionBoard', 'BuildingPart'])
    def test_only_a_building_may_stand_at_the_top_level(self, kind):
        with refusing('A {kind} cannot lie in {where}.', EditError):
            add_space({'locations': {}}, None, 'Neu', kind)

    def test_the_refusal_names_the_kind_and_the_place(self, german):
        with pytest.raises(EditError) as caught:
            add_space(tree(), 'S-3', 'Neu', 'Floor')

        values = caught.value.args[0].values
        assert values['kind'] == space_labels()['Floor']
        assert says(values['where'], '“{name}”') and 'Kueche' in values['where']

    def test_the_refusal_at_the_top_level_names_the_top_level_as_the_place(self, german):
        with pytest.raises(EditError) as caught:
            add_space({'locations': {}}, None, 'Neu', 'Room')

        values = caught.value.args[0].values
        assert values['kind'] == space_labels()['Room']
        assert says(values['where'], 'the top level')

    def test_a_parent_of_an_unknown_kind_holds_nothing(self):
        raw = tree()
        raw['locations']['Haus']['spaces']['EG']['type'] = 'Castle'

        with refusing('A {kind} cannot lie in {where}.', EditError):
            add_space(raw, 'S-2', 'Neu', 'Room')

    @pytest.mark.parametrize('kind', ['Castle', '', 'building'])
    def test_a_kind_that_does_not_exist_is_refused_with_its_own_text(self, kind):
        with refusing('This kind of entry does not exist.', EditError):
            add_space(tree(), 'S-2', 'Neu', kind)

    def test_a_name_that_a_sibling_has_is_refused(self):
        with refusing('There already is an entry “{name}” here.', EditError) as caught:
            add_space(tree(), 'S-2', ' Kueche ', 'Room')

        assert caught.value.args[0].values == {'name': 'Kueche'}

    def test_the_same_name_below_another_parent_is_allowed(self):
        new, _, _ = add_space(tree(), 'S-5', 'Kueche', 'Room')

        assert 'Kueche' in new['locations']['Haus']['spaces']['OG']['spaces']

    def test_a_parent_that_does_not_exist_is_refused(self):
        with refusing('This entry does not exist in the building.', NotFound):
            add_space(tree(), 'S-99', 'Neu', 'Room')

    def test_the_checks_run_in_the_order_name_parent_kind(self):
        with refusing('The name must not be empty.', EditError):
            add_space(tree(), 'S-99', '', 'Castle')
        with refusing('This entry does not exist in the building.', NotFound):
            add_space(tree(), 'S-99', 'x', 'Castle')

    def test_the_kind_is_checked_before_the_name_is_compared(self):
        with refusing('A {kind} cannot lie in {where}.', EditError):
            add_space(tree(), 'S-2', 'Kueche', 'Floor')

    def test_the_place_is_named_by_the_parent(self):
        with pytest.raises(EditError) as caught:
            add_space(tree(), 'S-3', 'Neu', 'Room')

        assert caught.value.args[0].values['where'].count('Kueche') == 1

    def test_a_distribution_board_may_stand_in_a_room(self):
        new, _, _ = add_space(tree(), 'S-3', 'Schrank', 'DistributionBoard')

        assert new['locations']['Haus']['spaces']['EG']['spaces']['Kueche']['spaces']['Schrank']['type'] == (
            'DistributionBoard')


class TestRenameSpace:
    def test_a_space_gets_its_new_name_and_keeps_its_content(self):
        new, messages = rename_space(tree(), 'S-5', 'Obergeschoss')

        floors = new['locations']['Haus']['spaces']
        assert 'OG' not in floors
        assert floors['Obergeschoss']['identifier'] == 'S-5'
        assert list(floors['Obergeschoss']['spaces']) == ['Bad']

    def test_the_order_of_the_siblings_stays(self):
        new, _ = rename_space(tree(), 'S-3', 'Kochen')

        assert list(new['locations']['Haus']['spaces']['EG']['spaces']) == ['Kochen', 'Wohnen']

    def test_the_second_sibling_keeps_its_place_too(self):
        new, _ = rename_space(tree(), 'S-4', 'Salon')

        assert list(new['locations']['Haus']['spaces']['EG']['spaces']) == ['Kueche', 'Salon']

    def test_the_message_names_kind_old_and_new_name(self, german):
        _, messages = rename_space(tree(), 'S-3', 'Kochen')

        assert says(messages[0], '{kind} “{old}” renamed to “{new}”')
        assert 'Kueche' in messages[0] and 'Kochen' in messages[0] and space_labels()['Room'] in messages[0]

    def test_the_project_that_is_passed_in_stays_as_it_was(self):
        raw = tree()
        before = copy.deepcopy(raw)

        rename_space(raw, 'S-3', 'Kochen')

        assert raw == before

    def test_the_name_is_cleaned_before_it_is_used(self):
        new, _ = rename_space(tree(), 'S-3', '  Gross   Kueche ')

        assert 'Gross Kueche' in new['locations']['Haus']['spaces']['EG']['spaces']

    @pytest.mark.parametrize('name', ['Kueche', '  Kueche  '])
    def test_the_same_name_changes_nothing_and_is_refused(self, name):
        with refusing('There is nothing to change.', EditError):
            rename_space(tree(), 'S-3', name)

    def test_the_name_of_a_sibling_is_refused(self):
        with refusing('There already is an entry “{name}” here.', EditError) as caught:
            rename_space(tree(), 'S-3', ' Wohnen ')

        assert caught.value.args[0].values == {'name': 'Wohnen'}

    def test_a_space_that_does_not_exist_is_refused(self):
        with refusing('This entry does not exist in the building.', NotFound):
            rename_space(tree(), 'S-99', 'x')

    def test_an_empty_name_is_refused(self):
        with refusing('The name must not be empty.', EditError):
            rename_space(tree(), 'S-3', ' ')

    def test_a_missing_space_is_reported_before_a_bad_name(self):
        with refusing('This entry does not exist in the building.', NotFound):
            rename_space(tree(), 'S-99', ' ')


class TestMoveSpace:
    @staticmethod
    def wide():
        """Haus > Altbau (S-2, BuildingPart) > EG (S-3) > Kueche (S-4); Haus > OG (S-5) > Kueche (S-6)."""
        house = House()
        building = house.space('Haus', 'Building')
        part = house.space('Altbau', 'BuildingPart', building)
        ground = house.space('EG', 'Floor', part)
        kitchen = house.space('Kueche', 'Room', ground)
        house.place('d' * 32, kitchen)
        house.space('OG', 'Floor', building)
        return house.raw()

    def test_a_room_moves_with_its_devices_into_another_floor(self):
        new, messages = move_space(self.wide(), 'S-4', 'S-5')

        floors = new['locations']['Haus']['spaces']
        assert 'Kueche' not in floors['Altbau']['spaces']['EG']['spaces']
        assert floors['OG']['spaces']['Kueche']['devices'] == ['d' * 32]
        assert floors['OG']['spaces']['Kueche']['identifier'] == 'S-4'

    def test_a_floor_moves_with_its_rooms_into_a_building_part(self):
        new, _ = move_space(self.wide(), 'S-5', 'S-2')

        moved = new['locations']['Haus']['spaces']['Altbau']['spaces']['OG']
        assert moved['identifier'] == 'S-5'
        assert 'OG' not in new['locations']['Haus']['spaces']

    def test_the_message_names_kind_name_and_target(self, german):
        _, messages = move_space(self.wide(), 'S-4', 'S-5')

        assert says(messages[0], '{kind} “{name}” moved to “{target}”')
        assert 'Kueche' in messages[0] and 'OG' in messages[0] and space_labels()['Room'] in messages[0]

    def test_the_project_that_is_passed_in_stays_as_it_was(self):
        raw = self.wide()
        before = copy.deepcopy(raw)

        move_space(raw, 'S-4', 'S-5')

        assert raw == before

    def test_a_space_cannot_move_into_itself(self):
        with refusing('An entry cannot be moved into itself or into one of its own sub-areas.', EditError):
            move_space(self.wide(), 'S-3', 'S-3')

    @pytest.mark.parametrize('identifier,target', [('S-1', 'S-4'), ('S-2', 'S-3'), ('S-2', 'S-4'), ('S-3', 'S-4')])
    def test_a_space_cannot_move_below_itself(self, identifier, target):
        with refusing('An entry cannot be moved into itself or into one of its own sub-areas.', EditError):
            move_space(self.wide(), identifier, target)

    def test_a_space_that_does_not_exist_is_refused(self):
        with refusing('This entry does not exist in the building.', NotFound):
            move_space(self.wide(), 'S-99', 'S-5')

    def test_a_target_that_does_not_exist_is_refused(self):
        with refusing('This entry does not exist in the building.', NotFound):
            move_space(self.wide(), 'S-4', 'S-99')

    def test_a_space_that_already_lies_in_the_target_is_not_moved(self):
        with refusing('There is nothing to change.', EditError):
            move_space(self.wide(), 'S-4', 'S-3')

    def test_a_kind_that_does_not_fit_the_target_is_refused(self):
        with refusing('A {kind} cannot lie in “{target}”.', EditError):
            move_space(self.wide(), 'S-4', 'S-1')

    def test_a_floor_cannot_lie_in_a_room(self):
        with refusing('A {kind} cannot lie in “{target}”.', EditError):
            move_space(self.wide(), 'S-5', 'S-4')

    def test_a_name_that_the_target_already_has_is_refused(self):
        raw = self.wide()
        raw['locations']['Haus']['spaces']['OG']['spaces']['Kueche'] = {
            'identifier': 'S-9', 'type': 'Room', 'devices': [], 'spaces': {}}

        with refusing('There already is an entry “{name}” in “{target}”.', EditError) as caught:
            move_space(raw, 'S-4', 'S-5')

        assert caught.value.args[0].values == {'name': 'Kueche', 'target': 'OG'}

    def test_a_target_of_an_unknown_kind_holds_nothing(self):
        raw = self.wide()
        raw['locations']['Haus']['spaces']['OG']['type'] = 'Castle'

        with refusing('A {kind} cannot lie in “{target}”.', EditError):
            move_space(raw, 'S-4', 'S-5')

    def test_the_target_is_named_in_the_refusal_of_the_kind(self):
        with pytest.raises(EditError) as caught:
            move_space(self.wide(), 'S-4', 'S-1')

        assert caught.value.args[0].values['target'] == 'Haus'
        assert caught.value.args[0].values['kind'] == space_labels()['Room']

    def test_a_distribution_board_moves_from_a_room_into_a_corridor(self):
        house = House()
        building = house.space('Haus', 'Building')
        floor = house.space('EG', 'Floor', building)
        room = house.space('Raum', 'Room', floor)
        house.space('Flur', 'Corridor', floor)
        board = house.space('Schrank', 'DistributionBoard', room)

        new, _ = move_space(house.raw(), board, 'S-4')

        assert 'Schrank' in new['locations']['Haus']['spaces']['EG']['spaces']['Flur']['spaces']

    def test_the_checks_run_in_the_order_self_target_sibling_kind_name(self):
        raw = self.wide()
        with refusing('An entry cannot be moved into itself or into one of its own sub-areas.', EditError):
            move_space(raw, 'S-3', 'S-3')
        with refusing('There is nothing to change.', EditError):
            move_space(raw, 'S-4', 'S-3')
        with refusing('A {kind} cannot lie in “{target}”.', EditError):
            move_space(raw, 'S-4', 'S-1')


def with_function(raw, room, area, key='f' * 32):
    raw['function_units'] = {key: {'id': key, 'name': 'Licht', 'room_id': room, 'area_id': area}}
    return raw


class TestRemoveSpace:
    def test_an_empty_space_is_removed(self):
        new, messages = remove_space(tree(), 'S-3')

        assert list(new['locations']['Haus']['spaces']['EG']['spaces']) == ['Wohnen']
        assert len(messages) == 1

    def test_the_message_names_kind_and_name(self, german):
        _, messages = remove_space(tree(), 'S-3')

        assert says(messages[0], '{kind} “{name}” removed')
        assert 'Kueche' in messages[0] and space_labels()['Room'] in messages[0]

    def test_the_project_that_is_passed_in_stays_as_it_was(self):
        raw = tree()
        before = copy.deepcopy(raw)

        remove_space(raw, 'S-3')

        assert raw == before

    def test_a_space_that_does_not_exist_is_refused(self):
        with refusing('This entry does not exist in the building.', NotFound):
            remove_space(tree(), 'S-99')

    def test_a_space_with_a_device_stays(self):
        with pytest.raises(EditError) as caught:
            remove_space(tree(), 'S-6')

        assert caught.value.args[0].source.startswith('“{name}” is not empty')
        assert caught.value.args[0].values['name'] == 'Bad'
        assert translated(caught.value.args[0])

    def test_a_space_with_inner_spaces_stays(self):
        with pytest.raises(EditError) as caught:
            remove_space(tree(), 'S-2')

        assert caught.value.args[0].values['name'] == 'EG'

    @pytest.mark.parametrize('device_count,space_count,expected', [
        (1, 0, ('{count} device',)),
        (2, 0, ('{count} devices',)),
        (0, 1, ('{count} sub-entry',)),
        (0, 2, ('{count} sub-entries',)),
        (1, 2, ('{count} device', '{count} sub-entries')),
        (2, 1, ('{count} devices', '{count} sub-entry')),
    ])
    def test_the_refusal_counts_devices_and_inner_spaces_in_that_order(self, device_count, space_count, expected,
                                                                       german):
        raw = tree()
        space = raw['locations']['Haus']['spaces']['EG']['spaces']['Kueche']
        space['devices'] = [f'{index:032x}' for index in range(device_count)]
        space['spaces'] = {f'Innen {index}': {'identifier': f'S-{50 + index}', 'type': 'DistributionBoard',
                                              'devices': [], 'spaces': {}} for index in range(space_count)}

        with pytest.raises(EditError) as caught:
            remove_space(raw, 'S-3')

        contents = caught.value.args[0].values['contents'].split(', ')
        assert len(contents) == len(expected)
        for piece, source in zip(contents, expected):
            assert says(piece, source)
        counts = [int(piece.split()[0]) for piece in contents]
        assert counts == [n for n in (device_count, space_count) if n]

    def test_a_function_in_the_room_keeps_the_room(self):
        raw = with_function(tree(), 'S-3', 'S-2')

        with pytest.raises(EditError) as caught:
            remove_space(raw, 'S-3')

        assert caught.value.args[0].source.startswith('These functions use this room or area')
        assert caught.value.args[0].values == {'names': 'Licht'}

    def test_a_function_in_the_area_keeps_the_area(self):
        raw = with_function(tree(), 'S-4', 'S-2')

        with pytest.raises(EditError) as caught:
            remove_space(raw, 'S-2')

        assert caught.value.args[0].source.startswith('These functions use this room or area')

    def test_a_function_that_uses_another_space_does_not_matter(self):
        raw = with_function(tree(), 'S-4', 'S-2')

        new, _ = remove_space(raw, 'S-3')

        assert 'Kueche' not in new['locations']['Haus']['spaces']['EG']['spaces']

    def test_every_function_that_uses_the_space_is_named(self):
        raw = with_function(tree(), 'S-3', 'S-2')
        raw['function_units']['g' * 32] = {'id': 'g' * 32, 'name': 'Steckdose', 'room_id': 'S-4', 'area_id': 'S-3'}

        with pytest.raises(EditError) as caught:
            remove_space(raw, 'S-3')

        assert caught.value.args[0].values == {'names': 'Licht, Steckdose'}

    def test_the_function_check_comes_before_the_check_that_the_space_exists(self):
        raw = with_function(tree(), 'S-99', None)

        with pytest.raises(EditError) as caught:
            remove_space(raw, 'S-99')

        assert caught.value.args[0].source.startswith('These functions use this room or area')

    def test_the_function_check_comes_before_the_check_that_the_space_is_empty(self):
        raw = with_function(tree(), 'S-6', 'S-5')

        with pytest.raises(EditError) as caught:
            remove_space(raw, 'S-6')

        assert caught.value.args[0].source.startswith('These functions use this room or area')

    def test_a_project_without_function_units_is_fine(self):
        raw = tree()
        raw.pop('function_units', None)

        assert remove_space(raw, 'S-3')[0]['locations']

    def test_the_address_area_of_a_removed_floor_is_removed_too(self):
        raw = tree()
        raw['locations']['Haus']['spaces']['OG']['spaces'].clear()
        raw['addressing'] = {'areas': {'S-5': {'space_id': 'S-5', 'middle': 1},
                                       'S-2': {'space_id': 'S-2', 'middle': 0}}}

        new, _ = remove_space(raw, 'S-5')

        assert list(new['addressing']['areas']) == ['S-2']

    def test_a_project_without_addressing_is_fine(self):
        raw = tree()
        raw.pop('addressing', None)

        new, _ = remove_space(raw, 'S-3')

        assert 'addressing' not in new

    def test_a_space_without_an_address_area_leaves_the_areas_alone(self):
        raw = tree()
        raw['addressing'] = {'areas': {'S-2': {'space_id': 'S-2', 'middle': 0}}}

        new, _ = remove_space(raw, 'S-3')

        assert list(new['addressing']['areas']) == ['S-2']

    def test_the_areas_stay_if_the_removal_is_refused(self):
        raw = tree()
        raw['addressing'] = {'areas': {'S-2': {'space_id': 'S-2', 'middle': 0}}}

        with pytest.raises(EditError):
            remove_space(raw, 'S-2')

        assert list(raw['addressing']['areas']) == ['S-2']
