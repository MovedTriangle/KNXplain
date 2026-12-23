"""Dummy devices made in knxplain: devices and objects that stand in for an outside system."""
import copy
from types import SimpleNamespace

import pytest

from configuration.conftest import refused, translated
from downloads.ids import safe_id
from knxplain.projects.dummies import (
    DIRECTIONS, KEEP_SPACE, MAX_NAME_LENGTH, VALUE_TYPES, add_dummy, add_dummy_object, describe_dummy_object,
    next_dummy_address, remove_dummy, remove_dummy_object, update_dummy, update_dummy_object)
from knxplain.projects.editing import EditError, NotFound
from knxplain.projects.model import ProjectModel
from projects.parameter_data import DUMMY, REAL, SWITCH, TEMPERATURE, dummy_project

NEW_ID = '9' * 32
O1, O3 = f'{DUMMY}/O-1', f'{DUMMY}/O-3'


@pytest.fixture
def new_id(monkeypatch):
    """`add_dummy` builds the id of the new device from `uuid.uuid4().hex`. The tests pin it."""
    monkeypatch.setattr('knxplain.projects.dummies.uuid', SimpleNamespace(uuid4=lambda: SimpleNamespace(hex=NEW_ID)))
    return NEW_ID


def with_function(raw, *object_ids, name='Evening light'):
    new = copy.deepcopy(raw)
    new.setdefault('function_units', {})[f'unit-{name}'] = {
        'name': name, 'roles': {'switch': {'objects': list(object_ids), 'address': '1/1/1'}}}
    return new


def room_of(raw, device_id):
    """The identifier of the space that holds the device in `raw`, searched in every depth."""
    def search(spaces):
        for space in spaces.values():
            if device_id in space['devices']:
                return space['identifier']
            found = search(space['spaces'])
            if found:
                return found
        return None
    return search(raw['locations'])


def untyped_groups():
    """The dummy project in which no group address has a datapoint type: the type of an object can change freely."""
    raw = dummy_project()
    for group in raw['group_addresses'].values():
        del group['dpt']
    return raw


def source_of(call):
    with refused(EditError) as caught:
        call()
    return caught.value.args[0].source


class TestNextAddress:
    def test_the_first_address_of_an_empty_line_is_one(self):
        assert next_dummy_address({'devices': {}}) == '0.0.1'

    def test_addresses_in_use_are_skipped_and_the_lowest_free_one_is_taken(self):
        raw = {'devices': {'a': {'individual_address': '0.0.1'}, 'b': {'individual_address': '0.0.3'}}}

        assert next_dummy_address(raw) == '0.0.2'

    def test_addresses_of_other_lines_do_not_count(self):
        raw = {'devices': {'a': {'individual_address': '1.1.1'}, 'b': {'individual_address': '0.1.1'}}}

        assert next_dummy_address(raw) == '0.0.1'
        assert next_dummy_address(raw, '1.1') == '1.1.2'

    def test_the_line_of_the_dummy_project_is_the_zero_line(self):
        assert next_dummy_address(dummy_project()) == '0.0.2'

    def test_the_last_device_number_of_a_line_can_still_be_taken(self):
        raw = {'devices': {str(n): {'individual_address': f'2.3.{n}'} for n in range(1, 255)}}

        assert next_dummy_address(raw, '2.3') == '2.3.255'

    def test_a_full_line_has_no_free_address(self):
        raw = {'devices': {str(n): {'individual_address': f'2.3.{n}'} for n in range(1, 256)}}

        with refused(EditError) as caught:
            next_dummy_address(raw, '2.3')

        assert caught.value.args[0].values == {'line': '2.3'}

    def test_the_number_zero_is_never_given(self):
        raw = {'devices': {'a': {'individual_address': '0.0.1'}}}

        assert next_dummy_address(raw) != '0.0.0'

    @pytest.mark.parametrize('line', ['0.0', '1.1', '15.15', '9.12', '12.3'], ids=safe_id)
    def test_a_line_of_one_or_two_digits_on_each_side_is_valid(self, line):
        assert next_dummy_address({'devices': {}}, line) == f'{line}.1'

    @pytest.mark.parametrize('line', ['', '1', '1.1.1', '123.1', '1.123', 'a.b', '.1', '1.', ' 1.1', '1.1 ', '1,1'],
                             ids=safe_id)
    def test_a_line_in_another_form_is_refused(self, line):
        with refused(EditError) as caught:
            next_dummy_address({'devices': {}}, line)

        assert caught.value.args[0].values == {'line': line}

    def test_a_line_with_a_trailing_newline_is_refused(self):
        with refused(EditError):
            next_dummy_address({'devices': {}}, '0.0\n')

    def test_the_two_refusals_answer_with_different_texts(self):
        full = {'devices': {str(n): {'individual_address': f'2.3.{n}'} for n in range(1, 256)}}

        assert source_of(lambda: next_dummy_address({'devices': {}}, 'x')) != source_of(
            lambda: next_dummy_address(full, '2.3'))


class TestAddDummy:
    def test_the_device_is_a_placeholder_hardware_with_the_next_free_address(self, new_id):
        raw = dummy_project()

        new, messages, device_id = add_dummy(raw, 'Alexa', None)

        assert device_id == NEW_ID
        device = new['devices'][NEW_ID]
        assert {k: v for k, v in device.items() if k != 'profile_name'} == {
            'device_id': NEW_ID, 'individual_address': '0.0.2', 'name': 'Alexa', 'manufacturer_name': 'KNXplain',
            'hardware_name': 'Dummy', 'order_number': 'Dummy', 'communication_object_ids': []}
        assert device['profile_name'].endswith('_' + NEW_ID)
        assert len(messages) == 1 and translated(messages[0]) and messages[0].values == {'name': 'Alexa'}

    def test_the_given_project_is_not_changed_and_the_result_loads_as_a_dummy(self, new_id):
        raw = dummy_project()
        before = copy.deepcopy(raw)

        new, _, device_id = add_dummy(raw, 'Alexa', None)

        assert raw == before and NEW_ID not in raw['devices']
        assert ProjectModel(new).is_dummy(device_id)

    def test_a_device_without_a_room_is_in_no_space(self, new_id):
        new, _, _ = add_dummy(dummy_project(), 'Alexa', None)

        assert room_of(new, NEW_ID) is None

    def test_a_device_in_a_room_is_moved_there_and_the_move_is_reported(self, new_id):
        new, messages, _ = add_dummy(dummy_project(), 'Alexa', 'r-hall')

        assert room_of(new, NEW_ID) == 'r-hall'
        assert len(messages) == 2 and all(translated(m) for m in messages)

    def test_an_unknown_room_is_not_found_and_nothing_is_added(self, new_id):
        with refused(NotFound):
            add_dummy(dummy_project(), 'Alexa', 'r-nowhere')

    def test_the_name_is_collapsed_to_single_blanks(self, new_id):
        new, _, _ = add_dummy(dummy_project(), '  Home \t Hub  ', None)

        assert new['devices'][NEW_ID]['name'] == 'Home Hub'

    @pytest.mark.parametrize('name', ['', '   ', 'home assistant', 'HOME ASSISTANT', 'Actuator', 'x' * 41, 'y' * 121],
                             ids=safe_id)
    def test_an_empty_too_long_or_taken_name_is_refused(self, new_id, name):
        with refused(EditError):
            add_dummy(dummy_project(), name, None)

    def test_a_name_of_the_maximum_length_is_accepted(self, new_id):
        name = 'x' * MAX_NAME_LENGTH

        assert add_dummy(dummy_project(), name, None)[0]['devices'][NEW_ID]['name'] == name

    def test_a_name_one_character_too_long_is_refused_with_the_limit_of_a_dummy(self, new_id):
        with refused(EditError) as caught:
            add_dummy(dummy_project(), 'x' * (MAX_NAME_LENGTH + 1), None)

        assert caught.value.args[0].values == {'count': MAX_NAME_LENGTH}

    def test_names_are_compared_without_regard_to_the_case_of_special_letters(self, new_id):
        raw = dummy_project()
        raw['devices'][REAL]['name'] = 'Straße'

        with refused(EditError):
            add_dummy(raw, 'STRASSE', None)

    def test_a_taken_name_is_named_in_the_refusal(self, new_id):
        with refused(EditError) as caught:
            add_dummy(dummy_project(), ' Home   Assistant ', None)

        assert caught.value.args[0].values == {'name': 'Home Assistant'}

    def test_the_refusal_for_a_name_that_is_too_long_differs_from_the_one_for_a_taken_name(self, new_id):
        assert source_of(lambda: add_dummy(dummy_project(), 'x' * 41, None)) != source_of(
            lambda: add_dummy(dummy_project(), 'Actuator', None))

    def test_the_address_is_the_lowest_free_one(self, new_id):
        raw = dummy_project()
        raw['devices'][REAL]['individual_address'] = '0.0.2'

        assert add_dummy(raw, 'Alexa', None)[0]['devices'][NEW_ID]['individual_address'] == '0.0.3'


class TestUpdateDummy:
    def test_a_new_name_is_stored_and_reported_with_the_old_and_the_new_name(self):
        raw = dummy_project()

        new, messages = update_dummy(raw, DUMMY, name='Alexa')

        assert new['devices'][DUMMY]['name'] == 'Alexa' and raw['devices'][DUMMY]['name'] == 'Home Assistant'
        assert len(messages) == 1 and translated(messages[0])
        assert messages[0].values == {'old': 'Home Assistant', 'new': 'Alexa'}

    def test_a_name_that_only_changes_in_case_is_a_rename(self):
        new, messages = update_dummy(dummy_project(), DUMMY, name='HOME ASSISTANT')

        assert new['devices'][DUMMY]['name'] == 'HOME ASSISTANT' and len(messages) == 1

    def test_the_name_of_another_device_is_taken(self):
        with refused(EditError) as caught:
            update_dummy(dummy_project(), DUMMY, name='actuator')

        assert caught.value.args[0].values == {'name': 'actuator'}

    @pytest.mark.parametrize('name', ['', ' ', 'x' * 41], ids=safe_id)
    def test_an_empty_or_too_long_name_is_refused(self, name):
        with refused(EditError):
            update_dummy(dummy_project(), DUMMY, name=name)

    def test_the_room_is_changed_and_the_move_is_reported(self):
        raw = dummy_project()

        new, messages = update_dummy(raw, DUMMY, space_id='r-hall')

        assert room_of(new, DUMMY) == 'r-hall' and room_of(raw, DUMMY) == 'r-kitchen'
        assert len(messages) == 1 and translated(messages[0])

    def test_none_takes_the_device_out_of_its_room(self):
        new, messages = update_dummy(dummy_project(), DUMMY, space_id=None)

        assert room_of(new, DUMMY) is None and len(messages) == 1

    def test_name_and_room_can_change_together(self):
        new, messages = update_dummy(dummy_project(), DUMMY, name='Alexa', space_id='r-hall')

        assert new['devices'][DUMMY]['name'] == 'Alexa' and room_of(new, DUMMY) == 'r-hall' and len(messages) == 2

    def test_a_device_in_a_room_that_it_already_has_is_not_moved(self):
        with refused(EditError):
            update_dummy(dummy_project(), DUMMY, space_id='r-kitchen')

    def test_a_device_without_a_room_stays_without_one(self):
        raw = update_dummy(dummy_project(), DUMMY, space_id=None)[0]

        with refused(EditError):
            update_dummy(raw, DUMMY, space_id=None)

    def test_a_device_in_a_room_of_a_deeper_level_is_found_there(self):
        raw = update_dummy(dummy_project(), DUMMY, space_id='f-ground')[0]
        assert room_of(raw, DUMMY) == 'f-ground'

        with refused(EditError):
            update_dummy(raw, DUMMY, space_id='f-ground')
        assert room_of(update_dummy(raw, DUMMY, space_id='r-hall')[0], DUMMY) == 'r-hall'

    def test_the_room_of_a_nested_space_counts_when_the_device_stands_in_it(self):
        raw = dummy_project()

        with refused(EditError):
            update_dummy(raw, DUMMY, space_id='r-kitchen')
        moved = update_dummy(raw, DUMMY, space_id='r-hall')[0]
        with refused(EditError):
            update_dummy(moved, DUMMY, space_id='r-hall')

    def test_an_unknown_room_is_not_found(self):
        with refused(NotFound):
            update_dummy(dummy_project(), DUMMY, space_id='r-nowhere')

    def test_an_update_that_changes_nothing_is_refused(self):
        raw = dummy_project()

        with refused(EditError):
            update_dummy(raw, DUMMY)
        with refused(EditError):
            update_dummy(raw, DUMMY, name='Home Assistant')
        with refused(EditError):
            update_dummy(raw, DUMMY, name='  Home   Assistant ', space_id=KEEP_SPACE)

    def test_a_device_that_is_not_a_dummy_cannot_be_changed(self):
        with refused(EditError) as caught:
            update_dummy(dummy_project(), REAL, name='Other')

        assert not isinstance(caught.value, NotFound)

    def test_an_unknown_device_is_not_found(self):
        with refused(NotFound):
            update_dummy(dummy_project(), 'f' * 32, name='Other')

    def test_the_refusal_for_an_unknown_device_names_its_id(self):
        with refused(NotFound) as caught:
            update_dummy(dummy_project(), 'f' * 32, name='Other')

        assert caught.value.args[0].values == {'address': 'f' * 32}

    def test_the_given_project_is_not_changed(self):
        raw = dummy_project()
        before = copy.deepcopy(raw)

        update_dummy(raw, DUMMY, name='Alexa', space_id='r-hall')

        assert raw == before

    def test_the_marker_for_an_unchanged_room_has_a_name_in_its_representation(self):
        assert repr(KEEP_SPACE) == 'KEEP_SPACE'

    def test_the_refusals_of_a_device_that_is_missing_and_one_that_is_no_dummy_differ(self):
        with refused(NotFound) as missing:
            update_dummy(dummy_project(), 'f' * 32, name='x')

        assert missing.value.args[0].source != source_of(lambda: update_dummy(dummy_project(), REAL, name='x'))


class TestRemoveDummy:
    def test_the_device_goes_with_its_objects_and_links(self):
        raw = dummy_project()

        new, messages = remove_dummy(raw, DUMMY)

        assert DUMMY not in new['devices'] and O1 not in new['communication_objects']
        assert new['group_addresses']['1/1/1']['communication_object_ids'] == [f'{REAL}/O-1']
        assert room_of(new, DUMMY) is None
        assert DUMMY in raw['devices'] and messages and all(translated(m) for m in messages)

    def test_a_device_that_is_not_a_dummy_is_not_removed_here(self):
        with refused(EditError) as caught:
            remove_dummy(dummy_project(), REAL)

        assert not isinstance(caught.value, NotFound)

    def test_an_unknown_device_is_not_found(self):
        with refused(NotFound):
            remove_dummy(dummy_project(), 'f' * 32)

    def test_a_function_that_uses_an_object_of_the_device_stops_the_removal(self):
        with refused(EditError):
            remove_dummy(with_function(dummy_project(), O3), DUMMY)


class TestValueTypes:
    def test_the_value_types_map_to_the_datapoint_types(self):
        assert VALUE_TYPES == {'switch': (1, 1), 'percent': (5, 1), 'temperature': (9, 1), 'number': (14, 56),
                               'time': (10, 1), 'scene': (17, 1)}

    def test_the_directions_map_to_the_flags(self):
        assert DIRECTIONS == {'receives': 'write', 'answers': 'read', 'sends': 'transmit'}


class TestDescribeDummyObject:
    @pytest.mark.parametrize('dpt, value_type', [
        ('1.001', 'switch'), ('5.001', 'percent'), ('9.001', 'temperature'), ('14.056', 'number'),
        ('10.001', 'time'), ('17.001', 'scene'), ('1.1', 'switch')], ids=safe_id)
    def test_the_value_type_is_the_one_with_exactly_this_main_and_sub_type(self, dpt, value_type):
        assert describe_dummy_object([dpt], {})['value_type'] == value_type

    @pytest.mark.parametrize('dpt', ['5.010', '14.068', '9.002', '1.002', '2.001', '9', '', '5'], ids=safe_id)
    def test_other_types_have_no_value_type(self, dpt):
        assert describe_dummy_object([dpt], {})['value_type'] is None

    def test_an_object_without_a_datapoint_type_has_no_value_type(self):
        assert describe_dummy_object([], {})['value_type'] is None

    def test_only_the_first_datapoint_type_counts(self):
        assert describe_dummy_object(['9.001', '1.001'], {})['value_type'] == 'temperature'
        assert describe_dummy_object(['5.010', '9.001'], {})['value_type'] is None

    def test_the_directions_follow_the_flags_in_the_order_of_the_table(self):
        everything = {'write': True, 'read': True, 'transmit': True}

        assert describe_dummy_object(['1.001'], everything)['directions'] == ['receives', 'answers', 'sends']
        assert describe_dummy_object(['1.001'], {'transmit': True})['directions'] == ['sends']
        assert describe_dummy_object(['1.001'], {'write': True, 'transmit': True})['directions'] == [
            'receives', 'sends']
        assert describe_dummy_object(['1.001'], {'read': True})['directions'] == ['answers']

    def test_flags_that_are_off_or_missing_give_no_direction(self):
        assert describe_dummy_object(['1.001'], {'write': False, 'communication': True})['directions'] == []
        assert describe_dummy_object(['1.001'], {})['directions'] == []

    def test_the_answer_has_exactly_the_two_fields(self):
        assert set(describe_dummy_object([], {})) == {'value_type', 'directions'}


class TestAddObject:
    def add(self, raw=None, name='Dimmer', value_type='percent', directions=('receives',), device=DUMMY):
        return add_dummy_object(dummy_project() if raw is None else raw, device, name, value_type, directions)

    def test_the_object_gets_the_next_number_the_datapoint_type_and_the_flags_of_its_directions(self):
        new, messages, object_id = self.add(directions=('receives', 'sends'))

        assert object_id == f'{DUMMY}/O-4'
        assert new['communication_objects'][object_id] == {
            'number': 4, 'text': 'Dimmer', 'function_text': '', 'dpts': [{'main': 5, 'sub': 1}],
            'flags': {'read': False, 'write': True, 'communication': True, 'update': False, 'read_on_init': False,
                      'transmit': True},
            'device_id': DUMMY, 'group_address_links': []}
        assert new['devices'][DUMMY]['communication_object_ids'] == [O1, O3, object_id]
        assert len(messages) == 1 and translated(messages[0])
        assert messages[0].values == {'name': 'Dimmer', 'device': 'Home Assistant'}

    def test_the_first_object_of_an_empty_device_has_the_number_one(self, new_id):
        raw, _, device_id = add_dummy(dummy_project(), 'Alexa', None)

        _, _, object_id = self.add(raw, device=device_id)

        assert object_id == f'{NEW_ID}/O-1'

    def test_the_number_follows_the_highest_number_and_not_the_count(self):
        raw = dummy_project()
        raw['communication_objects'][O1]['number'] = 7

        assert self.add(raw)[2] == f'{DUMMY}/O-8'

    def test_the_given_project_is_not_changed(self):
        raw = dummy_project()
        before = copy.deepcopy(raw)

        self.add(raw)

        assert raw == before

    @pytest.mark.parametrize('direction, flag', [('receives', 'write'), ('answers', 'read'), ('sends', 'transmit')],
                             ids=safe_id)
    def test_each_direction_switches_on_only_its_own_flag(self, direction, flag):
        new, _, object_id = self.add(directions=(direction,))
        stored = new['communication_objects'][object_id]['flags']

        assert [name for name, value in stored.items() if value] == sorted(['communication', flag],
                                                                           key=list(stored).index)

    @pytest.mark.parametrize('value_type, dpt', [
        ('switch', (1, 1)), ('percent', (5, 1)), ('temperature', (9, 1)), ('number', (14, 56)), ('time', (10, 1)),
        ('scene', (17, 1))], ids=safe_id)
    def test_each_value_type_gets_its_datapoint_type(self, value_type, dpt):
        new, _, object_id = self.add(value_type=value_type)

        assert new['communication_objects'][object_id]['dpts'] == [{'main': dpt[0], 'sub': dpt[1]}]

    def test_directions_can_be_given_as_any_iterable_and_repeated(self):
        new, _, object_id = self.add(directions=iter(['sends', 'sends']))

        assert new['communication_objects'][object_id]['flags']['transmit'] is True

    def test_the_name_is_collapsed_to_single_blanks(self):
        new, _, object_id = self.add(name='  Wall   dimmer ')

        assert new['communication_objects'][object_id]['text'] == 'Wall dimmer'

    @pytest.mark.parametrize('name', ['', '  ', 'light', 'LIGHT', 'Temperature', 'x' * 41], ids=safe_id)
    def test_an_empty_taken_or_too_long_name_is_refused(self, name):
        with refused(EditError):
            self.add(name=name)

    def test_a_name_of_the_maximum_length_is_accepted(self):
        new, _, object_id = self.add(name='x' * MAX_NAME_LENGTH)

        assert new['communication_objects'][object_id]['text'] == 'x' * MAX_NAME_LENGTH

    def test_a_name_that_another_device_uses_is_free(self):
        new, _, object_id = self.add(name='Switch')

        assert new['communication_objects'][object_id]['text'] == 'Switch'

    def test_an_unknown_value_type_is_refused(self):
        with refused(EditError):
            self.add(value_type='colour')

    def test_no_direction_is_refused(self):
        with refused(EditError):
            self.add(directions=())

    def test_an_unknown_direction_is_refused_even_next_to_a_known_one(self):
        with refused(EditError):
            self.add(directions=('receives', 'listens'))

    def test_the_refusals_for_value_type_and_directions_differ(self):
        assert len({source_of(lambda: self.add(value_type='colour')), source_of(lambda: self.add(directions=())),
                    source_of(lambda: self.add(directions=('listens',))),
                    source_of(lambda: self.add(name=''))}) == 4

    def test_the_name_is_checked_before_the_value_type_and_the_value_type_before_the_directions(self):
        name_first = source_of(lambda: self.add(name='', value_type='colour', directions=()))
        type_first = source_of(lambda: self.add(value_type='colour', directions=()))

        assert name_first == source_of(lambda: self.add(name=''))
        assert type_first == source_of(lambda: self.add(value_type='colour'))
        assert name_first != type_first

    def test_a_device_that_is_not_a_dummy_gets_no_object(self):
        with refused(EditError) as caught:
            self.add(device=REAL)

        assert not isinstance(caught.value, NotFound)

    def test_an_unknown_device_is_not_found(self):
        with refused(NotFound):
            self.add(device='f' * 32)


class TestUpdateObject:
    def update(self, raw=None, object_id=O1, **changes):
        return update_dummy_object(dummy_project() if raw is None else raw, DUMMY, object_id, **changes)

    def test_a_new_name_is_stored_and_reported(self):
        raw = dummy_project()

        new, messages = self.update(raw, name='Ceiling light')

        assert new['communication_objects'][O1]['text'] == 'Ceiling light'
        assert raw['communication_objects'][O1]['text'] == 'Light'
        assert len(messages) == 1 and translated(messages[0])
        assert messages[0].values == {'name': 'Ceiling light', 'device': 'Home Assistant'}

    def test_a_name_that_only_changes_in_case_is_a_change(self):
        new, _ = self.update(name='LIGHT')

        assert new['communication_objects'][O1]['text'] == 'LIGHT'

    def test_the_name_of_another_object_of_the_device_is_taken(self):
        with refused(EditError):
            self.update(name='temperature')

    def test_a_name_that_is_empty_or_too_long_is_refused(self):
        with refused(EditError):
            self.update(name=' ')
        with refused(EditError):
            self.update(name='x' * 41)

    def test_a_new_value_type_replaces_the_datapoint_type(self):
        new, _ = self.update(untyped_groups(), value_type='percent')

        assert new['communication_objects'][O1]['dpts'] == [{'main': 5, 'sub': 1}]

    def test_the_same_value_type_changes_nothing(self):
        with refused(EditError):
            self.update(value_type='switch')

    def test_an_unknown_value_type_is_refused(self):
        with refused(EditError):
            self.update(value_type='colour')

    def test_the_directions_replace_all_three_flags_and_leave_the_others(self):
        raw = dummy_project()
        raw['communication_objects'][O1]['flags']['update'] = True

        new, _ = self.update(raw, directions=['sends', 'answers'])

        assert new['communication_objects'][O1]['flags'] == {
            'read': True, 'write': False, 'communication': True, 'update': True, 'read_on_init': False,
            'transmit': True}

    def test_all_three_directions_can_be_chosen_together(self):
        new, _ = self.update(directions=['receives', 'answers', 'sends'])

        flags = new['communication_objects'][O1]['flags']
        assert (flags['write'], flags['read'], flags['transmit']) == (True, True, True)

    def test_the_same_directions_change_nothing(self):
        with refused(EditError):
            self.update(directions=['receives'])

    @pytest.mark.parametrize('directions', [(), ('listens',)], ids=safe_id)
    def test_no_or_an_unknown_direction_is_refused(self, directions):
        with refused(EditError):
            self.update(directions=directions)

    def test_all_three_fields_can_change_together(self):
        new, messages = self.update(untyped_groups(), name='Dimmer', value_type='percent', directions=['sends'])

        stored = new['communication_objects'][O1]
        assert (stored['text'], stored['dpts'], stored['flags']['transmit']) == (
            'Dimmer', [{'main': 5, 'sub': 1}], True)
        assert len(messages) == 1

    def test_without_any_field_nothing_changes_and_that_is_refused(self):
        with refused(EditError):
            self.update()

    def test_a_name_that_stays_the_same_is_no_change(self):
        with refused(EditError):
            self.update(name='Light')

    def test_the_given_project_is_not_changed(self):
        raw = untyped_groups()
        before = copy.deepcopy(raw)

        self.update(raw, name='Dimmer', value_type='percent', directions=['sends'])

        assert raw == before

    def test_an_object_that_the_device_does_not_hold_is_not_found(self):
        with refused(NotFound):
            self.update(object_id=f'{REAL}/O-1', name='x')
        with refused(NotFound):
            self.update(object_id=f'{DUMMY}/O-9', name='x')

    def test_a_device_that_is_not_a_dummy_is_refused_and_an_unknown_one_is_not_found(self):
        with refused(EditError) as caught:
            update_dummy_object(dummy_project(), REAL, f'{REAL}/O-1', name='x')
        with refused(NotFound):
            update_dummy_object(dummy_project(), 'f' * 32, O1, name='x')

        assert not isinstance(caught.value, NotFound)

    def test_a_group_address_with_another_main_type_stops_the_change_of_the_value_type(self):
        raw = dummy_project()

        with refused(EditError) as caught:
            self.update(raw, value_type='temperature')

        assert caught.value.args[0].values == {'address': '1/1/1'}

    def test_a_group_address_with_the_same_main_and_another_sub_type_stops_the_change(self):
        raw = dummy_project()
        raw['group_addresses']['1/1/1']['dpt'] = {'main': 9, 'sub': 2}

        with refused(EditError):
            self.update(raw, value_type='temperature')

    def test_a_group_address_with_the_same_type_does_not_stop_the_change(self):
        raw = dummy_project()
        raw['group_addresses']['1/1/1']['dpt'] = {'main': 9, 'sub': 1}

        new, _ = self.update(raw, value_type='temperature')

        assert new['communication_objects'][O1]['dpts'] == [TEMPERATURE]

    def test_a_group_address_with_the_same_main_type_and_no_sub_type_does_not_stop_the_change(self):
        raw = dummy_project()
        raw['group_addresses']['1/1/1']['dpt'] = {'main': 9, 'sub': None}

        assert self.update(raw, value_type='temperature')[0]['communication_objects'][O1]['dpts'] == [TEMPERATURE]

    def test_a_group_address_with_the_same_main_type_and_a_missing_sub_type_does_not_stop_the_change(self):
        raw = dummy_project()
        raw['group_addresses']['1/1/1']['dpt'] = {'main': 9}

        assert self.update(raw, value_type='temperature')[0]['communication_objects'][O1]['dpts'] == [TEMPERATURE]

    @pytest.mark.parametrize('dpt', [None, 'absent'], ids=['none', 'absent'])
    def test_a_group_address_without_a_type_does_not_stop_the_change(self, dpt):
        raw = dummy_project()
        if dpt is None:
            raw['group_addresses']['1/1/1']['dpt'] = None
        else:
            del raw['group_addresses']['1/1/1']['dpt']

        assert self.update(raw, value_type='temperature')[0]['communication_objects'][O1]['dpts'] == [TEMPERATURE]

    def test_every_linked_group_address_is_checked(self):
        raw = dummy_project()
        raw['communication_objects'][O1]['group_address_links'] = ['1/1/1', '1/1/2']
        raw['group_addresses']['1/1/1']['dpt'] = {'main': 9, 'sub': 1}
        raw['group_addresses']['1/1/2']['dpt'] = {'main': 1, 'sub': 1}

        with refused(EditError) as caught:
            self.update(raw, value_type='temperature')

        assert caught.value.args[0].values == {'address': '1/1/2'}

    def test_the_links_are_not_checked_when_the_value_type_stays(self):
        raw = dummy_project()
        raw['group_addresses']['1/1/1']['dpt'] = {'main': 9, 'sub': 1}

        new, _ = self.update(raw, name='Dimmer', value_type='switch')

        assert new['communication_objects'][O1]['text'] == 'Dimmer'

    def test_the_links_are_not_checked_without_a_value_type(self):
        raw = dummy_project()
        raw['group_addresses']['1/1/1']['dpt'] = {'main': 9, 'sub': 1}

        assert self.update(raw, name='Dimmer')[0]['communication_objects'][O1]['text'] == 'Dimmer'

    def test_the_datapoint_type_of_an_object_without_one_is_set(self):
        raw = dummy_project()
        raw['communication_objects'][O1]['dpts'] = []

        assert self.update(raw, value_type='switch')[0]['communication_objects'][O1]['dpts'] == [SWITCH]


class TestRemoveObject:
    def test_the_object_goes_with_its_links_and_its_entry_in_the_device(self):
        raw = dummy_project()

        new, messages = remove_dummy_object(raw, DUMMY, O1)

        assert O1 not in new['communication_objects'] and O1 not in new['devices'][DUMMY]['communication_object_ids']
        assert new['devices'][DUMMY]['communication_object_ids'] == [O3]
        assert new['group_addresses']['1/1/1']['communication_object_ids'] == [f'{REAL}/O-1']
        assert O1 in raw['communication_objects']
        assert len(messages) == 1 and translated(messages[0])
        assert messages[0].values == {'name': 'Light', 'device': 'Home Assistant'}

    def test_other_objects_and_group_addresses_stay(self):
        new, _ = remove_dummy_object(dummy_project(), DUMMY, O1)

        assert O3 in new['communication_objects'] and f'{REAL}/O-1' in new['communication_objects']
        assert new['group_addresses']['1/1/2']['communication_object_ids'] == [O3]
        assert set(new['group_addresses']) == {'1/1/1', '1/1/2'}

    def test_an_object_in_a_function_cannot_be_removed(self):
        with refused(EditError) as caught:
            remove_dummy_object(with_function(dummy_project(), O1, name='Evening light'), DUMMY, O1)

        assert caught.value.args[0].values == {'names': 'Evening light'}

    def test_every_function_that_uses_the_object_is_named(self):
        raw = with_function(with_function(dummy_project(), O1, name='B'), O1, name='A')
        raw = with_function(raw, O3, name='Other')

        with refused(EditError) as caught:
            remove_dummy_object(raw, DUMMY, O1)

        assert caught.value.args[0].values == {'names': 'B, A'}

    def test_a_function_that_uses_another_object_does_not_stop_the_removal(self):
        new, _ = remove_dummy_object(with_function(dummy_project(), O3), DUMMY, O1)

        assert O1 not in new['communication_objects']

    def test_a_function_that_uses_an_object_of_another_device_does_not_stop_the_removal(self):
        new, _ = remove_dummy_object(with_function(dummy_project(), f'{REAL}/O-1'), DUMMY, O1)

        assert O1 not in new['communication_objects']

    def test_a_function_that_uses_the_object_in_its_second_role_stops_the_removal(self):
        raw = dummy_project(units={'u': {'name': 'Two', 'roles': {
            'switch': {'objects': [O3]}, 'status': {'objects': ['x', O1]}}}})

        with refused(EditError):
            remove_dummy_object(raw, DUMMY, O1)

    def test_the_removal_is_refused_with_other_texts_than_a_missing_object(self):
        function = source_of(lambda: remove_dummy_object(with_function(dummy_project(), O1), DUMMY, O1))
        with refused(NotFound) as missing:
            remove_dummy_object(dummy_project(), DUMMY, f'{DUMMY}/O-9')

        assert function != missing.value.args[0].source

    def test_an_object_of_another_device_is_not_found(self):
        with refused(NotFound):
            remove_dummy_object(dummy_project(), DUMMY, f'{REAL}/O-1')

    def test_a_device_that_is_not_a_dummy_is_refused_and_an_unknown_one_is_not_found(self):
        with refused(EditError) as caught:
            remove_dummy_object(dummy_project(), REAL, f'{REAL}/O-1')
        with refused(NotFound):
            remove_dummy_object(dummy_project(), 'f' * 32, O1)

        assert not isinstance(caught.value, NotFound)

    def test_the_given_project_is_not_changed(self):
        raw = dummy_project()
        before = copy.deepcopy(raw)

        remove_dummy_object(raw, DUMMY, O1)

        assert raw == before
