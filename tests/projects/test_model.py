"""The domain model built from project data: text helpers, objects, group addresses, rooms and the device views."""
import copy
import dataclasses

import pytest

from configuration.conftest import refused
from devices.profile_data import hex_id
from downloads.ids import safe_id
from knxplain.devices.tables import DeviceTables
from knxplain.projects.changes import CreateGroupAddress, LinkObject
from knxplain.projects.format import META_KEY
from knxplain.projects.model import (
    ObjectInfo, ProjectModel, _device_locations, _device_space_ids, _group_names, _spaces, clean_text, dpt_label,
    fill_text_parameter)
from knxplain.projects.object_flags import _CHANGES
from projects.storage_data import (
    ACTOR, ACTOR_STATUS, ACTOR_SWITCH, BUTTON, BUTTON_SEND, GROUND, HOUSE, KITCHEN, LONELY, create,  # noqa: F401
    fresh_caches, house, model, space)

pytestmark = pytest.mark.usefixtures('fresh_caches')

MISSING = 'f' * 32


class TestCleanText:
    @pytest.mark.parametrize(('text', 'cleaned'), [
        ('Channel {{ChNo}}:', 'Channel'), ('Channel A', 'Channel A'), ('  Channel A  ', 'Channel A'),
        ('A: ', 'A'), ('A:', 'A'), (': :', ''), ('A: B', 'A: B'), ('{{x}}', ''), ('{{x}}: ', ''),
        ('A {{x}} B', 'A  B'), ('{{x}} A {{y}}', 'A'), ('A {{x}}{{y}}:', 'A'), ('', ''), (None, ''),
        ('A\t:\n', 'A'), ('{{0:Default}}', '')], ids=safe_id)
    def test_placeholders_and_trailing_colons_go(self, text, cleaned):
        assert clean_text(text) == cleaned

    def test_a_placeholder_ends_at_its_own_closing_braces(self):
        assert clean_text('A {{x}} and {{y}} B') == 'A  and  B'


class TestFillTextParameter:
    @pytest.mark.parametrize(('text', 'value', 'filled'), [
        ('Out {{0}}', 'X', 'Out X'),
        ('Out {{0:Def}}', None, 'Out Def'),
        ('Out {{0:Def}}', '', 'Out Def'),
        ('Out {{0:Def}}', 'X', 'Out X'),
        ('{{0}} and {{0}}', 'X', 'X and X'),
        ('{{0:A}} and {{0}}', None, 'A and A'),
        ('Out {{0:}}', None, 'Out'),
        ('Out {{0:Def}}:', 'X', 'Out X:'),
        ('Channel {{ChNo}} {{0}}', 'X', 'Channel {{ChNo}} X'),
        ('Channel {{ChNo}}', 'X', 'Channel {{ChNo}}'),
        ('{{01}}', 'X', '{{01}}'),
        ('A {{0}} B', None, 'A  B'),
        ('Output {{0}}: ', None, 'Output'),
        ('Output {{0}}:', None, 'Output'),
        ('Output {{0}} ', None, 'Output'),
        ('Out {{0}}', r'C:\temp', r'Out C:\temp'),
        ('Out {{0}}', r'\1', r'Out \1'),
    ], ids=safe_id)
    def test_the_placeholder_takes_the_value_or_its_default(self, text, value, filled):
        assert fill_text_parameter(text, value) == filled

    @pytest.mark.parametrize(('text', 'filled'), [
        ('Foo: ', 'Foo'), ('Foo:', 'Foo'), ('Foo:   ', 'Foo'), ('Foo', 'Foo'), ('Foo: bar', 'Foo: bar'),
        ('Foo::', 'Foo:'), (' : ', ' '), ('', ''), (None, None)], ids=safe_id)
    def test_a_text_without_a_placeholder_loses_a_trailing_colon(self, text, filled):
        assert fill_text_parameter(text, 'ignored') == filled

    def test_the_value_of_a_text_without_a_placeholder_is_not_used(self):
        assert fill_text_parameter('Plain', 'X') == 'Plain'

    def test_without_a_value_and_a_default_the_trailing_blanks_go_with_the_placeholder(self):
        assert fill_text_parameter('Name {{0}}   ', None) == 'Name'


class TestDptLabel:
    @pytest.mark.parametrize(('main', 'sub', 'label'), [
        (1, 1, '1.001'), (9, 12, '9.012'), (5, 0, '5.000'), (20, 102, '20.102'), (7, 1000, '7.1000')], ids=safe_id)
    def test_a_main_and_sub_type_give_its_label(self, main, sub, label):
        assert dpt_label({'main': main, 'sub': sub}) == label

    def test_a_main_type_without_a_sub_type_is_its_number(self):
        assert dpt_label({'main': 1}) == '1'
        assert dpt_label({'main': 14, 'sub': None}) == '14'

    @pytest.mark.parametrize('dpt', [None, ()], ids=safe_id)
    def test_no_type_has_no_label(self, dpt):
        assert dpt_label(dpt) is None

    def test_an_empty_dict_has_no_label(self):
        assert dpt_label({}) is None


class TestObjectInfoLabel:
    @staticmethod
    def info(**fields):
        base = dict(id='o', device='d', device_name='n', number=3, text='Channel A', function='Switch', dpts=(),
                    sends=False, receives=False, group_addresses=(), location=())
        return ObjectInfo(**{**base, **fields})

    def test_the_label_names_text_function_and_number(self):
        assert self.info().label == 'Channel A \u2013 Switch (Objekt 3)'

    def test_without_a_function_the_label_has_no_dash(self):
        assert self.info(function='').label == 'Channel A (Objekt 3)'

    def test_placeholders_and_colons_of_the_text_are_cleaned(self):
        assert self.info(text='Channel {{ChNo}}:').label == 'Channel \u2013 Switch (Objekt 3)'

    def test_the_function_text_is_not_cleaned(self):
        assert self.info(function='Switch {{x}}').label == 'Channel A \u2013 Switch {{x}} (Objekt 3)'

    def test_an_object_cannot_be_modified(self):
        with pytest.raises(dataclasses.FrozenInstanceError):
            self.info().number = 4


class TestGroupNames:
    RANGES = {'1': {'name': 'Lighting', 'group_ranges': {'1/1': {'name': 'Ground', 'group_ranges': {}}}}}

    def test_both_names_come_from_the_ranges(self):
        assert _group_names(copy.deepcopy(self.RANGES), '1/1/10') == ('Lighting', 'Ground')

    def test_an_unknown_main_group_is_named_by_its_number_and_so_is_its_middle_group(self):
        assert _group_names(copy.deepcopy(self.RANGES), '2/3/1') == ('2', '2/3')

    def test_an_unknown_middle_group_is_named_by_its_key(self):
        assert _group_names(copy.deepcopy(self.RANGES), '1/2/1') == ('Lighting', '1/2')

    def test_a_main_group_without_children_has_a_middle_group_named_by_its_key(self):
        assert _group_names({'1': {'name': 'Lighting'}}, '1/1/1') == ('Lighting', '1/1')

    def test_a_main_group_without_a_name_is_named_by_its_number(self):
        assert _group_names({'1': {'group_ranges': {'1/1': {'name': 'x'}}}}, '1/1/1') == ('1', 'x')

    def test_a_middle_group_without_a_name_is_named_by_its_key(self):
        assert _group_names({'1': {'name': 'L', 'group_ranges': {'1/1': {}}}}, '1/1/1') == ('L', '1/1')

    def test_a_middle_group_is_found_by_its_full_key_only(self):
        ranges = {'1': {'name': 'L', 'group_ranges': {'1': {'name': 'wrong'}, '1/1': {'name': 'right'}}}}

        assert _group_names(ranges, '1/1/5') == ('L', 'right')

    def test_a_two_level_address_uses_its_two_parts(self):
        assert _group_names({'1': {'name': 'L', 'group_ranges': {'1/5': {'name': 'M'}}}}, '1/5') == ('L', 'M')

    def test_a_missing_name_is_not_replaced_by_none(self):
        assert _group_names({}, '3/4/5') == ('3', '3/4')


class TestSpaces:
    def test_the_tree_of_the_rooms_keeps_the_identifier_name_type_and_devices(self):
        tree = _spaces(house()['locations'])

        assert tree == [{'id': HOUSE, 'name': 'House', 'type': 'Building', 'devices': [], 'spaces': [
            {'id': GROUND, 'name': 'Ground', 'type': 'Floor', 'devices': [], 'spaces': [
                {'id': KITCHEN, 'name': 'Kitchen', 'type': 'Room', 'devices': [ACTOR, BUTTON], 'spaces': []}]}]}]

    def test_a_space_without_an_identifier_has_the_id_none(self):
        tree = _spaces({'Imported': {'type': 'Room', 'devices': [], 'spaces': {}}})

        assert tree[0]['id'] is None

    def test_siblings_keep_their_order(self):
        tree = _spaces({'B': space('1', 'Room'), 'A': space('2', 'Room')})

        assert [entry['name'] for entry in tree] == ['B', 'A']

    def test_the_room_of_a_device_is_the_identifier_of_its_space(self):
        assert _device_space_ids(house()['locations']) == {ACTOR: KITCHEN, BUTTON: KITCHEN}

    def test_a_device_in_a_space_without_an_identifier_has_the_id_none(self):
        found = _device_space_ids({'X': {'type': 'Room', 'devices': [ACTOR], 'spaces': {}}})

        assert found == {ACTOR: None}

    def test_a_device_in_two_spaces_belongs_to_the_inner_one(self):
        locations = {'A': space('s1', 'Building', [ACTOR], B=space('s2', 'Room', [ACTOR]))}

        assert _device_space_ids(locations) == {ACTOR: 's2'}

    def test_the_place_of_a_device_is_the_path_of_names_without_the_building(self):
        assert _device_locations(house()['locations']) == {ACTOR: ('Ground', 'Kitchen'), BUTTON: ('Ground', 'Kitchen')}

    def test_a_device_in_the_building_itself_has_no_place(self):
        assert _device_locations({'House': space('b', 'Building', [ACTOR])}) == {ACTOR: ()}

    def test_a_building_inside_a_floor_does_not_add_its_name_either(self):
        locations = {'F': space('f', 'Floor', X=space('b', 'Building', Y=space('r', 'Room', [ACTOR])))}

        assert _device_locations(locations) == {ACTOR: ('F', 'Y')}

    def test_only_a_building_is_left_out_of_the_path(self):
        locations = {'P': space('p', 'BuildingPart', Q=space('r', 'Room', [ACTOR]))}

        assert _device_locations(locations) == {ACTOR: ('P', 'Q')}

    def test_a_device_in_two_spaces_is_placed_in_the_inner_one(self):
        locations = {'A': space('s1', 'Floor', [ACTOR], B=space('s2', 'Room', [ACTOR]))}

        assert _device_locations(locations) == {ACTOR: ('A', 'B')}


class TestConstruction:
    def test_the_model_knows_the_info_and_the_tree(self):
        m = model()

        assert m.info == {'name': 'Test'}
        assert m.tree[0]['name'] == 'House'

    def test_a_device_that_is_not_referenced_by_a_permanent_id_is_refused(self):
        raw = house()
        raw['devices']['1.1.1'] = raw['devices'].pop(ACTOR)

        with pytest.raises(ValueError):
            ProjectModel(raw)

    def test_a_function_that_does_not_fit_the_project_is_refused(self):
        raw = house()
        raw['function_units'][hex_id(77)]['roles']['switch']['address'] = '1/1/12'

        with pytest.raises(ValueError):
            ProjectModel(raw)

    def test_function_groups_that_are_no_dict_are_refused(self):
        raw = house()
        raw['function_groups'] = 'nothing'

        with pytest.raises(ValueError):
            ProjectModel(raw)

    def test_an_object_of_an_unknown_device_is_refused(self):
        raw = house()
        raw['communication_objects'][f'{MISSING}/O-1'] = {**raw['communication_objects'][ACTOR_SWITCH],
                                                           'device_id': MISSING}

        with refused(ValueError):
            ProjectModel(raw)

    def test_an_object_without_an_owner_is_refused(self):
        raw = house()
        del raw['communication_objects'][ACTOR_SWITCH]['device_id']

        with refused(ValueError):
            ProjectModel(raw)

    def test_an_object_under_the_key_of_another_device_is_refused(self):
        raw = house()
        raw['communication_objects'][f'{BUTTON}/O-9'] = raw['communication_objects'].pop(ACTOR_STATUS)

        with refused(ValueError):
            ProjectModel(raw)

    def test_an_owner_that_is_only_the_start_of_the_key_is_refused(self):
        raw = house()
        raw['communication_objects'][f'{ACTOR}extra/O-1'] = raw['communication_objects'].pop(ACTOR_STATUS)

        with refused(ValueError):
            ProjectModel(raw)

    def test_an_object_with_an_old_device_address_is_refused(self):
        raw = house()
        raw['communication_objects'][ACTOR_SWITCH]['device_address'] = '1.1.1'

        with refused(ValueError):
            ProjectModel(raw)

    def test_a_correct_project_is_accepted(self):
        assert set(model().objects) == {ACTOR_SWITCH, ACTOR_STATUS, BUTTON_SEND}

    def test_the_model_is_built_from_a_stored_project(self, tmp_path):
        store = create(tmp_path)

        loaded = ProjectModel.load(store.path)

        assert set(loaded.objects) == {ACTOR_SWITCH, ACTOR_STATUS, BUTTON_SEND}
        assert loaded.device_name(ACTOR) == 'Actor'


class TestObjects:
    def test_an_object_carries_its_device_text_function_and_directions(self):
        info = model().objects[ACTOR_SWITCH]

        assert info == ObjectInfo(id=ACTOR_SWITCH, device=ACTOR, device_name='Actor', number=1, text='Channel A',
                                  function='Switch', dpts=('1.001',), sends=False, receives=True,
                                  group_addresses=('1/1/10',), location=('Ground', 'Kitchen'))

    def test_an_object_that_sends_is_no_receiver(self):
        info = model().objects[BUTTON_SEND]

        assert info.sends is True and info.receives is False

    def test_the_links_of_an_object_are_a_tuple_in_their_order(self):
        raw = house()
        raw['communication_objects'][ACTOR_SWITCH]['group_address_links'] = ['1/1/11', '1/1/10']
        raw['group_addresses']['1/1/11']['communication_object_ids'].append(ACTOR_SWITCH)
        raw['group_addresses']['1/1/10']['communication_object_ids'] = [BUTTON_SEND, ACTOR_SWITCH]

        info = ProjectModel(raw).objects[ACTOR_SWITCH]

        assert info.group_addresses == ('1/1/11', '1/1/10')

    def test_a_device_outside_every_room_has_no_place(self):
        raw = house(lonely=True)
        project_object = copy.deepcopy(raw['communication_objects'][ACTOR_SWITCH])
        project_object['device_id'] = LONELY
        raw['communication_objects'][f'{LONELY}/O-1_R-1'] = {**project_object, 'group_address_links': []}
        raw['devices'][LONELY]['communication_object_ids'] = [f'{LONELY}/O-1_R-1']

        assert ProjectModel(raw).objects[f'{LONELY}/O-1_R-1'].location == ()

    @pytest.mark.parametrize(('dpts', 'expected'), [
        ((), ()), (({'main': 1, 'sub': 1},), ('1.001',)), (({'main': 9},), ('9',)),
        (({'main': 1}, {'main': 1, 'sub': 1}), ('1.001',)),
        (({'main': 1, 'sub': 1}, {'main': 1, 'sub': 1}), ('1.001',)),
        (({'main': 9, 'sub': 1}, {'main': 1}), ('9.001', '1')), (({}, {'main': 5, 'sub': 1}), ('5.001',)),
        ((None, {'main': 5, 'sub': 1}), ('5.001',))], ids=safe_id)
    def test_the_datapoint_types_are_listed_without_a_general_type_that_a_specific_one_covers(self, dpts, expected):
        raw = house(function=False)
        raw['communication_objects'][ACTOR_SWITCH]['dpts'] = copy.deepcopy(list(dpts))

        assert ProjectModel(raw).objects[ACTOR_SWITCH].dpts == expected

    def test_an_object_without_datapoint_types_has_none(self):
        raw = house(function=False)
        raw['communication_objects'][ACTOR_SWITCH]['dpts'] = None

        assert ProjectModel(raw).objects[ACTOR_SWITCH].dpts == ()

    def test_objects_keep_the_order_of_the_project(self):
        assert list(model().objects) == [ACTOR_SWITCH, ACTOR_STATUS, BUTTON_SEND]

    def test_the_first_object_with_a_number_is_found_by_the_number(self):
        raw = house()
        raw['communication_objects'][f'{ACTOR}/O-1_R-2'] = {**copy.deepcopy(raw['communication_objects'][ACTOR_SWITCH]),
                                                            'text': 'Second', 'group_address_links': []}
        raw['devices'][ACTOR]['communication_object_ids'].append(f'{ACTOR}/O-1_R-2')

        found = ProjectModel(raw).object_by_number(ACTOR, 1)

        assert found.id == ACTOR_SWITCH

    def test_an_object_is_found_by_device_and_number_and_otherwise_none(self):
        m = model()

        assert m.object_by_number(ACTOR, 2).id == ACTOR_STATUS
        assert m.object_by_number(BUTTON, 1).id == BUTTON_SEND
        assert m.object_by_number(BUTTON, 2) is None
        assert m.object_by_number(MISSING, 1) is None


class TestGroupAddresses:
    def test_a_group_address_has_its_name_type_and_range_names(self):
        group = model().group_addresses['1/1/10']

        assert (group.address, group.name, group.dpt) == ('1/1/10', 'Ceiling light on/off', '1.001')
        assert (group.main_group, group.middle_group) == ('Lighting', 'Ground floor')

    def test_a_group_address_without_a_type_has_none(self):
        raw = house(function=False)
        del raw['group_addresses']['1/1/10']['dpt']

        assert ProjectModel(raw).group_addresses['1/1/10'].dpt is None

    def test_a_group_address_with_a_null_type_has_none(self):
        raw = house(function=False)
        raw['group_addresses']['1/1/10']['dpt'] = None

        assert ProjectModel(raw).group_addresses['1/1/10'].dpt is None

    def test_the_participants_are_sorted_by_device_name_and_object_number(self):
        raw = house()
        raw['communication_objects'][ACTOR_STATUS]['group_address_links'].append('1/1/10')
        raw['group_addresses']['1/1/10']['communication_object_ids'] = [BUTTON_SEND, ACTOR_STATUS, ACTOR_SWITCH]

        participants = ProjectModel(raw).group_addresses['1/1/10'].participants

        assert [(p.device_name, p.object_number) for p in participants] == [('Actor', 1), ('Actor', 2), ('Button', 1)]
        assert isinstance(participants, tuple)

    def test_a_participant_carries_its_object_and_directions(self):
        participant = model().group_addresses['1/1/10'].participants[0]

        assert (participant.object_id, participant.device, participant.device_name) == (ACTOR_SWITCH, ACTOR, 'Actor')
        assert (participant.object_number, participant.object_text, participant.function) == (1, 'Channel A', 'Switch')
        assert (participant.sends, participant.receives) == (False, True)

    def test_senders_and_receivers_are_told_apart(self):
        group = model().group_addresses['1/1/10']

        assert [p.object_id for p in group.senders] == [BUTTON_SEND]
        assert [p.object_id for p in group.receivers] == [ACTOR_SWITCH]
        assert isinstance(group.senders, tuple) and isinstance(group.receivers, tuple)

    def test_an_object_that_sends_and_receives_is_in_both_lists(self):
        raw = house()
        raw['communication_objects'][ACTOR_SWITCH]['flags']['transmit'] = True

        group = ProjectModel(raw).group_addresses['1/1/10']

        assert {p.object_id for p in group.senders} == {ACTOR_SWITCH, BUTTON_SEND}
        assert [p.object_id for p in group.receivers] == [ACTOR_SWITCH]

    def test_a_group_address_nobody_uses_has_no_participants(self):
        raw = house()
        raw['group_addresses']['9/9/9'] = {'name': 'Spare', 'communication_object_ids': []}

        group = ProjectModel(raw).group_addresses['9/9/9']

        assert group.participants == () and group.senders == () and group.receivers == ()
        assert (group.main_group, group.middle_group) == ('9', '9/9')

    def test_the_group_addresses_keep_the_order_of_the_project(self):
        assert list(model().group_addresses) == ['1/1/10', '1/1/11']

    def test_the_list_of_group_addresses_has_plain_dicts_with_their_participants(self):
        listed = model().group_address_list()

        assert [entry['address'] for entry in listed] == ['1/1/10', '1/1/11']
        first = listed[0]
        assert set(first) == {'address', 'name', 'dpt', 'main_group', 'middle_group', 'participants'}
        assert [p['object_id'] for p in first['participants']] == [ACTOR_SWITCH, BUTTON_SEND] or \
            [p['object_id'] for p in first['participants']] == [BUTTON_SEND, ACTOR_SWITCH]
        assert all(isinstance(p, dict) for p in first['participants'])

    def test_the_reactions_are_the_receivers_as_dicts(self):
        reactions = model().reactions('1/1/10')

        assert [r['object_id'] for r in reactions] == [ACTOR_SWITCH]
        assert reactions[0]['device_name'] == 'Actor' and reactions[0]['receives'] is True

    def test_the_reactions_leave_out_the_device_that_is_named(self):
        m = model()

        assert m.reactions('1/1/10', ACTOR) == []
        assert [r['object_id'] for r in m.reactions('1/1/10', BUTTON)] == [ACTOR_SWITCH]
        assert [r['object_id'] for r in m.reactions('1/1/10', None)] == [ACTOR_SWITCH]

    def test_an_unknown_address_has_no_reactions(self):
        assert model().reactions('9/9/9') == []

    def test_the_options_for_a_new_address_are_the_middle_groups_with_readable_labels(self):
        raw = house()
        raw['group_ranges']['1']['group_ranges']['1/2'] = {'name': 'Upper', 'group_ranges': {}}
        raw['group_ranges']['2'] = {'name': 'Shading', 'group_ranges': {'2/1': {'name': 'Blinds', 'group_ranges': {}}}}
        raw['group_ranges']['3'] = {'name': 'Heating'}

        options = ProjectModel(raw).group_range_options()

        assert options == [{'key': '1/1', 'label': 'Lighting \u203a Ground floor (1/1)'},
                           {'key': '1/2', 'label': 'Lighting \u203a Upper (1/2)'},
                           {'key': '2/1', 'label': 'Shading \u203a Blinds (2/1)'}]

    def test_a_project_without_ranges_has_no_options(self):
        raw = house()
        raw['group_ranges'] = {}

        assert ProjectModel(raw).group_range_options() == []

    def test_the_type_mapping_lists_only_the_addresses_with_a_type(self):
        raw = house(function=False)
        raw['group_addresses']['1/1/10']['dpt'] = None
        raw['group_addresses']['1/1/12'] = {'name': 'None', 'communication_object_ids': []}

        assert ProjectModel(raw).dpt_mapping == {'1/1/11': {'main': 1, 'sub': 1}}

    def test_the_type_mapping_is_a_property_of_all_typed_addresses(self):
        assert model().dpt_mapping == {'1/1/10': {'main': 1, 'sub': 1}, '1/1/11': {'main': 1, 'sub': 1}}


class TestWithChanges:
    def test_the_changes_give_a_new_model_and_leave_the_old_one_alone(self):
        old = model()

        new = old.with_changes([CreateGroupAddress('2/2/2', 'Lamp', {'main': 1, 'sub': 1})])

        assert '2/2/2' in new.group_addresses and '2/2/2' not in old.group_addresses
        assert new is not old

    def test_the_changes_are_applied_in_their_order(self):
        old = model()

        new = old.with_changes([CreateGroupAddress('2/2/2', 'Lamp', None), LinkObject(ACTOR_STATUS, '2/2/2')])

        assert [p.object_id for p in new.group_addresses['2/2/2'].participants] == [ACTOR_STATUS]
        assert new.objects[ACTOR_STATUS].group_addresses == ('1/1/11', '2/2/2')

    def test_no_changes_give_an_equal_but_separate_model(self):
        old = model()

        new = old.with_changes([])

        assert new is not old and new.project_data() == old.project_data()

    def test_a_change_that_does_not_fit_is_refused_and_the_model_stays_whole(self):
        old = model()
        before = old.project_data()

        with pytest.raises(ValueError):
            old.with_changes([CreateGroupAddress('2/2/2', 'Lamp', None), CreateGroupAddress('2/2/2', 'Again', None)])

        assert old.project_data() == before

    def test_the_data_of_the_new_model_do_not_share_parts_with_the_old_one(self):
        old = model()

        new = old.with_changes([])
        new._raw['devices'][ACTOR]['name'] = 'Changed'

        assert old.device_name(ACTOR) == 'Actor'

    def test_the_project_data_are_an_isolated_copy(self):
        m = model()

        data = m.project_data()
        data['devices'][ACTOR]['name'] = 'Changed'
        data['group_addresses'].clear()

        assert m.device_name(ACTOR) == 'Actor' and '1/1/10' in m.project_data()['group_addresses']
        assert m.project_data() == house()


class TestDeviceQueries:
    def test_a_device_is_known_by_its_identifier(self):
        m = model()

        assert m.has_device(ACTOR) is True and m.has_device(MISSING) is False and m.has_device('1.1.1') is False

    def test_the_individual_address_of_a_device(self):
        assert model().individual_address(BUTTON) == '1.1.2'

    def test_an_unknown_device_has_no_individual_address(self):
        with pytest.raises(KeyError):
            model().individual_address(MISSING)

    def test_a_device_is_found_by_its_individual_address(self):
        m = model(lonely=True)

        assert m.device_id_at_address('1.1.2') == BUTTON
        assert m.device_id_at_address('1.1.3') == LONELY
        assert m.device_id_at_address('9.9.9') is None

    def test_an_address_that_two_devices_share_is_ambiguous(self):
        m = model()
        # The constructor refuses this, so only a defect can reach the check.
        m._raw['devices'][BUTTON]['individual_address'] = '1.1.1'

        with refused(ValueError):
            m.device_id_at_address('1.1.1')

    def test_the_name_of_a_device_or_nothing(self):
        m = model()

        assert m.device_name(ACTOR) == 'Actor'
        assert m.device_name(MISSING) == ''

    @pytest.mark.parametrize(('hardware', 'actuator'), [
        ('Switch Actuator', True), ('Dimmer', True), ('DIMMER 4-fold', True), ('Rollladen 4f', True),
        ('Shutter module', True), ('Jalousie', True), ('Venetian Blind', True), ('Aktor 8x', True),
        ('Push Button', False), ('Weather Station', False), ('', False), ('Acting', False)], ids=safe_id)
    def test_a_device_with_an_actuator_hardware_name_is_an_actuator(self, hardware, actuator):
        raw = house()
        raw['devices'][ACTOR]['hardware_name'] = hardware

        assert ProjectModel(raw).is_actuator(ACTOR) is actuator

    def test_an_unknown_device_or_one_without_hardware_is_no_actuator(self):
        raw = house()
        del raw['devices'][ACTOR]['hardware_name']
        m = ProjectModel(raw)

        assert m.is_actuator(ACTOR) is False and m.is_actuator(MISSING) is False

    def test_a_dummy_device_is_no_real_device(self):
        raw = house()
        raw['devices'][ACTOR]['hardware_name'] = 'Dummy'
        m = ProjectModel(raw)

        assert m.is_dummy(ACTOR) is True and m.is_dummy(BUTTON) is False and m.is_dummy(MISSING) is False
        assert m.real_devices() == [BUTTON]

    def test_the_real_devices_keep_the_order_of_the_project(self):
        assert model(lonely=True).real_devices() == [ACTOR, BUTTON, LONELY]

    def test_the_application_version_comes_from_the_application_id_in_hexadecimal(self):
        raw = house()
        raw['devices'][ACTOR]['application'] = 'M-0083_A-0137-20-7EB2'
        raw['devices'][BUTTON]['application'] = 'M-0001_A-00B0-32-0B5E'

        m = ProjectModel(raw)

        assert m.project_application_version(ACTOR) == (0x137, 0x20) == (311, 32)
        assert m.project_application_version(BUTTON) == (176, 50)

    @pytest.mark.parametrize('application', [
        'M-0083', 'M-0083_A-', 'M-0083_A-0137', 'M-0083_A-ZZ-20-1', 'M-0083_A-0137-XY-1', '', None, 'A-0137-20-7EB2',
        'M-0083_A--20'], ids=safe_id)
    def test_an_application_id_without_a_readable_version_gives_none(self, application):
        raw = house()
        raw['devices'][ACTOR]['application'] = application

        assert ProjectModel(raw).project_application_version(ACTOR) is None

    def test_a_device_without_an_application_or_an_unknown_device_gives_none(self):
        raw = house()
        del raw['devices'][ACTOR]['application']
        m = ProjectModel(raw)

        assert m.project_application_version(ACTOR) is None and m.project_application_version(MISSING) is None

    def test_the_application_number_is_the_part_after_the_first_marker(self):
        raw = house()
        raw['devices'][ACTOR]['application'] = 'M-0083_A-0137-20-7EB2_A-0001-02-0003'

        assert ProjectModel(raw).project_application_version(ACTOR) == (0x137, 0x20)

    def test_the_table_capacity_is_the_one_the_application_declares(self):
        raw = house()
        raw['devices'][ACTOR]['table_capacity'] = {'address_table': 10}
        m = ProjectModel(raw)

        assert m.table_capacity(ACTOR) == {'address_table': 10}
        assert m.table_capacity(BUTTON) is None and m.table_capacity(MISSING) is None

    def test_the_expected_tables_follow_the_links_of_the_device(self):
        tables = model().expected_tables(ACTOR)

        assert isinstance(tables, DeviceTables)
        assert tables.links == {(1, '1/1/10'), (2, '1/1/11')}
        assert tables.group_addresses == ('1/1/10', '1/1/11')
        assert tables.own_address == '1.1.1'

    def test_the_configuration_identity_holds_the_device_and_the_flags_of_its_objects(self):
        m = model()

        identity = m.device_configuration_identity(ACTOR)

        assert identity['name'] == 'Actor' and identity['individual_address'] == '1.1.1'
        objects = m.project_data()['communication_objects']
        assert identity['communication_flags'] == {ACTOR_SWITCH: objects[ACTOR_SWITCH]['flags'],
                                                   ACTOR_STATUS: objects[ACTOR_STATUS]['flags']}

    def test_the_configuration_identity_does_not_share_data_with_the_model(self):
        m = model()

        identity = m.device_configuration_identity(ACTOR)
        identity['communication_flags'][ACTOR_SWITCH]['write'] = 'x'
        identity['communication_object_ids'].append('x')
        identity['name'] = 'x'

        assert m.device_name(ACTOR) == 'Actor'
        assert m.project_data() == house()

    def test_an_unknown_device_has_no_configuration_identity(self):
        with pytest.raises(KeyError):
            model().device_configuration_identity(MISSING)


class TestDeviceSummaries:
    def test_every_device_has_a_summary_in_the_order_of_the_project(self):
        summaries = model().device_summaries()

        assert [s['id'] for s in summaries] == [ACTOR, BUTTON]

    def test_a_summary_names_the_device_and_its_place(self):
        summary = model().device_summaries()[0]

        assert summary == {
            'id': ACTOR, 'address': '1.1.1', 'profile_name': f'acme_a_{ACTOR}', 'profile_problem': None,
            'name': 'Actor', 'manufacturer': 'Acme', 'hardware': 'Switch Actuator',
            'location': ['Ground', 'Kitchen'], 'space_id': KITCHEN, 'identity_only': False, 'serial_known': False}

    def test_a_device_without_a_room_has_an_empty_place_and_no_room_id(self):
        summary = model(lonely=True).device_summaries()[2]

        assert summary['location'] == [] and summary['space_id'] is None and isinstance(summary['location'], list)

    def test_a_profile_problem_is_part_of_the_summary_as_a_copy(self):
        raw = house()
        raw['devices'][ACTOR]['profile_problem'] = {'status': 'missing', 'detail': 'x'}
        m = ProjectModel(raw)

        summary = m.device_summaries()[0]
        summary['profile_problem']['status'] = 'changed'

        assert m.device_summaries()[0]['profile_problem'] == {'status': 'missing', 'detail': 'x'}

    def test_an_identity_device_is_marked(self):
        raw = house()
        raw['devices'][ACTOR]['product_source'] = 'identity'

        assert ProjectModel(raw).device_summaries()[0]['identity_only'] is True

    @pytest.mark.parametrize(('serial', 'identity', 'known'), [
        ('0083:0000AB12', {'a': 1}, True), ('0083:0000AB12', None, False), ('0083:0000AB12', {}, False),
        (None, {'a': 1}, False), (5, {'a': 1}, False), ('', {'a': 1}, True)], ids=safe_id)
    def test_the_serial_number_is_known_when_there_is_a_text_and_an_identity(self, serial, identity, known):
        raw = house()
        raw['devices'][ACTOR].update(knx_serial_number=copy.deepcopy(serial), knx_identity=copy.deepcopy(identity))

        assert ProjectModel(raw).device_summaries()[0]['serial_known'] is known

    def test_a_missing_serial_number_is_not_known(self):
        raw = house()
        raw['devices'][ACTOR]['knx_identity'] = {'a': 1}

        assert ProjectModel(raw).device_summaries()[0]['serial_known'] is False


class TestDeviceDetail:
    def test_an_unknown_device_has_no_detail(self):
        assert model().device_detail(MISSING) is None

    def test_the_detail_holds_the_summary_the_order_number_and_the_objects_by_number(self):
        detail = model().device_detail(ACTOR)

        assert detail['id'] == ACTOR and detail['name'] == 'Actor' and detail['order_number'] == 'A'
        assert detail['flag_changes'] == {}
        assert [o['number'] for o in detail['objects']] == [1, 2]
        assert 'knx_serial_number' not in detail and 'knx_identity' not in detail

    def test_the_objects_are_sorted_by_number_whatever_the_order_of_the_device(self):
        raw = house()
        raw['devices'][ACTOR]['communication_object_ids'].reverse()

        detail = ProjectModel(raw).device_detail(ACTOR)

        assert [o['number'] for o in detail['objects']] == [1, 2]

    def test_an_object_has_its_texts_label_types_directions_links_and_flags(self):
        detail = model().device_detail(ACTOR)

        assert detail['objects'][0] == {
            'id': ACTOR_SWITCH, 'number': 1, 'text': 'Channel A', 'function': 'Switch',
            'label': 'Channel A \u2013 Switch (Objekt 1)', 'dpts': ['1.001'], 'sends': False, 'receives': True,
            'group_addresses': ['1/1/10'],
            'flags': {'read': False, 'write': True, 'communication': True, 'update': False, 'read_on_init': False,
                      'transmit': False}}

    def test_the_flags_of_the_detail_are_copies(self):
        m = model()

        m.device_detail(ACTOR)['objects'][0]['flags']['write'] = 'x'

        assert m.device_detail(ACTOR)['objects'][0]['flags']['write'] is True

    def test_the_serial_number_and_identity_of_a_device_that_has_one_are_shown_as_copies(self):
        raw = house()
        raw['devices'][ACTOR].update(knx_serial_number='0083:0000AB12', knx_identity={'mask': [1, 2]})
        m = ProjectModel(raw)

        detail = m.device_detail(ACTOR)
        detail['knx_identity']['mask'].append(3)

        assert detail['knx_serial_number'] == '0083:0000AB12'
        assert m.device_detail(ACTOR)['knx_identity'] == {'mask': [1, 2]}

    def test_a_serial_number_without_an_identity_shows_none(self):
        raw = house()
        raw['devices'][ACTOR]['knx_serial_number'] = '0083:0000AB12'

        detail = ProjectModel(raw).device_detail(ACTOR)

        assert detail['knx_serial_number'] == '0083:0000AB12' and detail['knx_identity'] is None

    def test_an_empty_serial_number_is_not_shown(self):
        raw = house()
        raw['devices'][ACTOR]['knx_serial_number'] = ''

        assert 'knx_serial_number' not in ProjectModel(raw).device_detail(ACTOR)

    def test_the_pending_flag_changes_of_the_device_are_shown_with_before_and_requested(self):
        raw = house()
        before = {**raw['communication_objects'][ACTOR_SWITCH]['flags'], 'write': False}
        raw[META_KEY] = {'settings': {_CHANGES: {ACTOR_SWITCH: before}}}

        detail = ProjectModel(raw).device_detail(ACTOR)

        requested = raw['communication_objects'][ACTOR_SWITCH]['flags']
        assert detail['flag_changes'] == {ACTOR_SWITCH: {'before': before, 'requested': requested}}

    def test_the_texts_of_the_objects_take_the_value_of_their_text_parameter(self):
        raw = house()
        raw['communication_objects'][ACTOR_SWITCH].update(text='Output {{0}}: ', function_text='Switch {{0:Default}}')
        m = ProjectModel(raw)

        filled = m.device_detail(ACTOR, {ACTOR_SWITCH: 'B'})['objects'][0]
        default = m.device_detail(ACTOR, {})['objects'][0]
        none = m.device_detail(ACTOR)['objects'][0]

        assert (filled['text'], filled['function']) == ('Output B: ', 'Switch B')
        assert filled['label'] == 'Output B \u2013 Switch B (Objekt 1)'
        assert (default['text'], default['function']) == ('Output', 'Switch Default')
        assert (none['text'], none['function']) == ('Output', 'Switch Default')

    def test_a_value_for_another_object_is_not_used(self):
        raw = house()
        raw['communication_objects'][ACTOR_SWITCH]['text'] = 'Output {{0:Default}}'

        detail = ProjectModel(raw).device_detail(ACTOR, {ACTOR_STATUS: 'B'})

        assert detail['objects'][0]['text'] == 'Output Default'


class TestObjectList:
    def test_every_object_is_listed_with_its_device_place_and_links(self):
        entry = model().object_list()[0]

        assert entry['id'] == ACTOR_SWITCH and entry['device'] == ACTOR and entry['device_name'] == 'Actor'
        assert entry['device_kind'] == 'actuator' and entry['location'] == ['Ground', 'Kitchen']
        assert entry['links'] == [{'address': '1/1/10', 'name': 'Ceiling light on/off'}]
        assert entry['flags']['write'] is True and isinstance(entry['location'], list)

    def test_a_device_that_is_no_actuator_is_a_sensor(self):
        entries = {e['id']: e for e in model().object_list()}

        assert entries[BUTTON_SEND]['device_kind'] == 'sensor'
        assert entries[ACTOR_STATUS]['device_kind'] == 'actuator'

    def test_the_list_keeps_the_order_of_the_objects(self):
        assert [e['id'] for e in model().object_list()] == [ACTOR_SWITCH, ACTOR_STATUS, BUTTON_SEND]

    def test_an_entry_has_the_fields_of_an_object_plus_those_of_the_list(self):
        entry = model().object_list()[0]

        assert set(entry) == {'id', 'number', 'text', 'function', 'label', 'dpts', 'sends', 'receives',
                              'group_addresses', 'flags', 'device', 'device_name', 'device_kind', 'location', 'links'}

    def test_the_flags_of_an_entry_are_copies(self):
        m = model()

        m.object_list()[0]['flags']['write'] = 'x'

        assert m.object_list()[0]['flags']['write'] is True

    def test_the_texts_take_the_value_of_their_text_parameter(self):
        raw = house()
        raw['communication_objects'][ACTOR_SWITCH]['text'] = 'Output {{0:Default}}'
        m = ProjectModel(raw)

        assert m.object_list({ACTOR_SWITCH: 'B'})[0]['text'] == 'Output B'
        assert m.object_list()[0]['text'] == 'Output Default'

    def test_a_dummy_device_shows_the_value_type_and_directions_of_its_objects(self):
        raw = house()
        raw['devices'][ACTOR]['hardware_name'] = 'Dummy'
        raw['communication_objects'][ACTOR_SWITCH]['flags'].update(write=True, read=True)

        entries = {e['id']: e for e in ProjectModel(raw).object_list()}

        assert entries[ACTOR_SWITCH]['value_type'] == 'switch'
        assert entries[ACTOR_SWITCH]['directions'] == ['receives', 'answers']
        assert 'value_type' not in entries[BUTTON_SEND] and 'directions' not in entries[BUTTON_SEND]

    def test_an_entry_of_a_dummy_without_datapoint_types_has_no_value_type(self):
        raw = house()
        raw['devices'][ACTOR]['hardware_name'] = 'Dummy'
        raw['communication_objects'][ACTOR_SWITCH]['dpts'] = []

        entry = ProjectModel(raw).object_list()[0]

        assert entry['value_type'] is None and entry['directions'] == ['receives']

    def test_the_value_type_of_a_dummy_is_the_first_datapoint_type(self):
        raw = house()
        raw['devices'][ACTOR]['hardware_name'] = 'Dummy'
        raw['communication_objects'][ACTOR_SWITCH]['dpts'] = [{'main': 9, 'sub': 1}, {'main': 1, 'sub': 1}]

        assert ProjectModel(raw).object_list()[0]['value_type'] == 'temperature'
