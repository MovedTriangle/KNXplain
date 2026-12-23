"""Tests of `projects.addressing`: the area and function records, the room tree, the block allocation and the
validation of a project."""
import copy

import pytest
from pydantic import ValidationError

from devices.profile_data import SWITCH_DPT
from downloads.ids import safe_id
from knxplain.projects import addressing
from knxplain.projects.addressing import (
    AddressArea, AddressingConfig, FunctionUnit, RoleBinding, allocate_block, consumer_area, dpt_matches,
    free_ten_blocks, is_adopted, object_dpt_fits, space_index, validate_addressing)
from projects.linking_data import House, fresh_caches, german, home, mentions, planned, refusing  # noqa: F401

ID = 'a' * 32
BASE = {'id': ID, 'name': 'Licht', 'template_id': 'switch', 'trade': 1, 'room_id': 'S-4', 'area_id': 'S-2',
        'scope': 'area', 'base': 10, 'size': 10, 'roles': {'switch': {'address': '1/0/10', 'objects': ['x/O-1']}}}
ADOPTED = {'id': ID, 'name': 'Licht', 'template_id': 'switch', 'trade': 1, 'room_id': None, 'area_id': None,
           'origin': 'adopted', 'roles': {'switch': {'address': '1/0/10', 'objects': ['x/O-1'],
                                                     'custom_address': True}}}


def unit(**changes):
    return {**copy.deepcopy(BASE), **changes}


class TestAddressArea:
    @pytest.mark.parametrize('middle', [0, 3, 6])
    def test_a_middle_group_from_0_to_6_is_accepted(self, middle):
        assert AddressArea(space_id='S-2', middle=middle).middle == middle

    @pytest.mark.parametrize('middle', [-1, 7])
    def test_the_middle_group_7_belongs_to_the_central_functions(self, middle):
        with pytest.raises(ValidationError):
            AddressArea(space_id='S-2', middle=middle)

    def test_a_number_given_as_text_is_not_converted(self):
        with pytest.raises(ValidationError):
            AddressArea(space_id='S-2', middle='1')

    def test_an_unknown_field_is_refused(self):
        with pytest.raises(ValidationError):
            AddressArea(space_id='S-2', middle=1, color='red')

    def test_the_configuration_starts_with_the_fixed_scheme_and_no_area(self):
        config = AddressingConfig()

        assert (config.scheme, config.version, config.areas) == ('trade-area-function', 1, {})
        assert addressing.SCHEME == 'trade-area-function'

    def test_the_default_areas_of_two_configurations_are_independent(self):
        first, second = AddressingConfig(), AddressingConfig()

        first.areas['S-2'] = AddressArea(space_id='S-2', middle=0)

        assert second.areas == {}

    @pytest.mark.parametrize('field,value', [('scheme', 'other'), ('version', 2)])
    def test_another_scheme_or_version_is_refused(self, field, value):
        with pytest.raises(ValidationError):
            AddressingConfig(**{field: value})


class TestRoleBinding:
    def test_the_data_type_is_optional_and_the_address_is_not_custom_by_default(self):
        binding = RoleBinding(address='1/0/10', objects=[])

        assert (binding.dpt, binding.custom_address) == (None, False)


class TestFunctionUnitFields:
    @pytest.mark.parametrize('field,value', [
        ('id', 'A' * 32), ('id', 'a' * 31), ('id', 'a' * 33), ('id', 'g' * 32),
        ('name', ''), ('name', 'x' * 201),
        ('trade', -1), ('trade', 32), ('base', 5), ('base', 15), ('base', 250), ('base', 0),
        ('size', 5), ('size', 15), ('scope', 'room'), ('origin', 'other'), ('template_version', 2),
    ])
    def test_a_field_out_of_its_range_is_refused(self, field, value):
        with pytest.raises(ValidationError):
            FunctionUnit.model_validate(unit(**{field: value}))

    @pytest.mark.parametrize('field,value', [
        ('id', 'a' * 32), ('name', 'x'), ('name', 'x' * 200), ('trade', 0), ('trade', 31), ('base', 10), ('base', 240),
        ('size', 10),
    ])
    def test_a_field_at_the_edge_of_its_range_is_accepted(self, field, value):
        assert FunctionUnit.model_validate(unit(**{field: value})).model_dump()[field] == value

    def test_defaults_are_a_planned_function_in_an_area_with_the_first_template_version(self):
        parsed = FunctionUnit.model_validate(BASE)

        assert (parsed.scope, parsed.origin, parsed.template_version) == ('area', 'planned', 1)

    def test_an_unknown_field_is_refused(self):
        with pytest.raises(ValidationError):
            FunctionUnit.model_validate(unit(color='red'))


class TestFunctionUnitBlock:
    def test_a_planned_function_needs_base_and_size(self, german):
        for missing in ('base', 'size'):
            with pytest.raises(ValidationError) as caught:
                FunctionUnit.model_validate(unit(**{missing: None}))
            assert mentions(str(caught.value), 'A planned function lacks its address block.')

    @pytest.mark.parametrize('base,size', [(240, 10), (230, 20), (10, 240), (10, 230)])
    def test_a_block_that_ends_at_249_or_before_is_accepted(self, base, size):
        assert FunctionUnit.model_validate(unit(base=base, size=size)).base == base

    @pytest.mark.parametrize('base,size', [(240, 20), (230, 30), (10, 250)])
    def test_a_block_that_ends_after_249_is_refused(self, base, size, german):
        with pytest.raises(ValidationError) as caught:
            FunctionUnit.model_validate(unit(base=base, size=size))

        assert mentions(str(caught.value), 'A complete function block must lie within 10–249.')


class TestAdoptedFunctionUnit:
    def test_an_adopted_function_without_block_and_with_own_addresses_is_accepted(self):
        parsed = FunctionUnit.model_validate(ADOPTED)

        assert (parsed.base, parsed.size, parsed.area_id, parsed.scope) == (None, None, None, 'area')

    @pytest.mark.parametrize('field,value', [('base', 10), ('size', 10), ('scope', 'central'), ('area_id', 'S-2')])
    def test_an_adopted_function_has_no_block_no_area_and_no_central_scope(self, field, value, german):
        with pytest.raises(ValidationError) as caught:
            FunctionUnit.model_validate({**ADOPTED, field: value})

        assert mentions(str(caught.value), 'An adopted function has no address block.')

    def test_an_adopted_function_needs_roles(self, german):
        with pytest.raises(ValidationError) as caught:
            FunctionUnit.model_validate({**ADOPTED, 'roles': {}})

        assert mentions(str(caught.value), 'An adopted function keeps its own addresses.')

    def test_every_role_of_an_adopted_function_needs_its_own_address(self, german):
        roles = {'switch': {'address': '1/0/10', 'objects': [], 'custom_address': True},
                 'switch_status': {'address': '1/0/11', 'objects': []}}

        with pytest.raises(ValidationError) as caught:
            FunctionUnit.model_validate({**ADOPTED, 'roles': roles})

        assert mentions(str(caught.value), 'An adopted function keeps its own addresses.')

    def test_is_adopted_reads_the_origin(self):
        assert is_adopted({'origin': 'adopted'})
        assert not is_adopted({'origin': 'planned'})
        assert not is_adopted({})


class TestSpaceIndex:
    @staticmethod
    def tree():
        house = House()
        building = house.space('Haus', 'Building')
        floor = house.space('EG', 'Floor', building)
        house.space('Kueche', 'Room', floor)
        return house.raw()

    def test_every_space_knows_its_ancestors_and_its_path(self):
        index = space_index(self.tree())

        assert index['S-3'] == {'id': 'S-3', 'name': 'Kueche', 'type': 'Room', 'ancestors': ('S-1', 'S-2'),
                                'path': ['Haus', 'EG', 'Kueche']}
        assert index['S-1'] == {'id': 'S-1', 'name': 'Haus', 'type': 'Building', 'ancestors': (), 'path': ['Haus']}

    def test_a_project_without_locations_has_no_space(self):
        assert space_index({}) == {}

    def test_a_space_without_an_entry_for_inner_spaces_is_a_leaf(self):
        raw = {'locations': {'Haus': {'identifier': 'S-1', 'type': 'Building'}}}

        assert list(space_index(raw)) == ['S-1']

    def test_a_space_without_identifier_is_skipped_but_its_children_stay(self):
        raw = {'locations': {'Haus': {'type': 'Building', 'spaces': {
            'EG': {'identifier': 'S-2', 'type': 'Floor', 'spaces': {}}}}}}

        index = space_index(raw)

        assert list(index) == ['S-2']
        assert index['S-2']['ancestors'] == ()
        assert index['S-2']['path'] == ['Haus', 'EG']


class TestConsumerArea:
    @staticmethod
    def spaces():
        house = House()
        building = house.space('Haus', 'Building')
        part = house.space('Anbau', 'BuildingPart', building)
        floor = house.space('EG', 'Floor', part)
        house.space('Kueche', 'Room', floor)
        house.space('Flur', 'Corridor', floor)
        house.space('Treppe', 'Stairway', floor)
        house.space('Verteiler', 'DistributionBoard', floor)
        lonely = house.space('Halle', 'Room', part)
        return space_index(house.raw()), lonely

    @pytest.mark.parametrize('room', ['S-4', 'S-5', 'S-6'])
    def test_a_room_corridor_or_stairway_belongs_to_its_nearest_floor(self, room):
        spaces, _ = self.spaces()

        assert consumer_area(spaces, room) == 'S-3'

    def test_a_room_without_a_floor_belongs_to_its_nearest_building_part(self):
        spaces, lonely = self.spaces()

        assert consumer_area(spaces, lonely) == 'S-2'

    def test_the_requested_area_is_returned_when_it_holds_the_room(self):
        spaces, _ = self.spaces()

        assert consumer_area(spaces, 'S-4', 'S-2') == 'S-2'
        assert consumer_area(spaces, 'S-4', 'S-3') == 'S-3'

    def test_an_empty_request_means_no_request(self):
        spaces, _ = self.spaces()

        assert consumer_area(spaces, 'S-4', '') == 'S-3'

    def test_the_building_is_no_area(self):
        spaces, _ = self.spaces()

        with refusing('The chosen area does not contain the consumer room.'):
            consumer_area(spaces, 'S-4', 'S-1')

    @pytest.mark.parametrize('room', ['S-1', 'S-2', 'S-3', 'S-7', 'missing', None])
    def test_only_a_room_a_corridor_or_a_stairway_is_a_consumer_room(self, room):
        spaces, _ = self.spaces()

        with refusing('Please choose the room of the consumer.'):
            consumer_area(spaces, room)

    def test_a_room_directly_below_the_building_lacks_a_floor(self):
        house = House()
        building = house.space('Haus', 'Building')
        room = house.space('Keller', 'Room', building)

        with refusing('The room lacks a floor or a building area.'):
            consumer_area(space_index(house.raw()), room)

    def test_a_floor_wins_over_a_building_part_that_lies_deeper(self):
        raw = {'locations': {'A': {'identifier': 'S-1', 'type': 'Floor', 'spaces': {
            'B': {'identifier': 'S-2', 'type': 'BuildingPart', 'spaces': {
                'C': {'identifier': 'S-3', 'type': 'Room', 'spaces': {}}}}}}}}

        assert consumer_area(space_index(raw), 'S-3') == 'S-1'

    def test_of_several_floors_the_innermost_wins(self):
        raw = {'locations': {'A': {'identifier': 'S-1', 'type': 'Floor', 'spaces': {
            'B': {'identifier': 'S-2', 'type': 'Floor', 'spaces': {
                'C': {'identifier': 'S-3', 'type': 'Room', 'spaces': {}}}}}}}}

        assert consumer_area(space_index(raw), 'S-3') == 'S-2'


class TestDptMatching:
    @pytest.mark.parametrize('actual,expected,fits', [
        ('1.001', '1.001', True), ('1.002', '1.001', False), ('1', '1.001', True), ('1', '1.002', True),
        ('2', '1.001', False), ('1.001', '1', False), ('1', '1', True), ('10', '1.001', False),
    ])
    def test_a_generic_main_type_may_be_narrowed_but_a_conflicting_subtype_may_not(self, actual, expected, fits):
        assert dpt_matches(actual, expected) is fits

    @pytest.mark.parametrize('label,dpt,origin,fits', [
        ('1.002', '1.001', 'planned', False), ('1.002', '1.001', 'adopted', True),
        ('2.001', '1.001', 'adopted', False), ('1.001', '1.001', 'planned', True),
        ('1', '1.001', 'planned', True), ('1.002', '1.001', 'other', False),
    ])
    def test_an_adopted_function_accepts_another_subtype_of_the_same_main_type(self, label, dpt, origin, fits):
        assert object_dpt_fits(label, dpt, origin) is fits

    def test_the_origin_defaults_to_planned(self):
        assert object_dpt_fits('1.002', '1.001') is False


class TestFreeTenBlocks:
    def test_without_addresses_every_block_from_10_to_240_is_free(self):
        assert free_ten_blocks({}, 1, 0) == set(range(10, 250, 10))

    def test_a_group_address_of_the_area_occupies_its_block(self):
        raw = {'group_addresses': {'1/0/10': {}, '1/0/29': {}, '1/0/240': {}}}

        assert free_ten_blocks(raw, 1, 0) == set(range(30, 240, 10))

    def test_an_address_in_another_area_or_trade_occupies_nothing(self):
        raw = {'group_addresses': {'1/1/10': {}, '2/0/10': {}, '11/0/10': {}, '1/0/9': {}}}

        assert free_ten_blocks(raw, 1, 0) == set(range(10, 250, 10))

    def test_a_planned_function_reserves_its_whole_block(self):
        raw = {'addressing': {'areas': {'S-2': {'space_id': 'S-2', 'middle': 0}}},
               'function_units': {ID: unit(base=20, size=30)}}

        assert free_ten_blocks(raw, 1, 0) == set(range(10, 250, 10)) - {20, 30, 40}

    def test_a_function_of_another_trade_or_area_reserves_nothing_here(self):
        raw = {'addressing': {'areas': {'S-2': {'space_id': 'S-2', 'middle': 1}}},
               'function_units': {ID: unit(base=20), 'b' * 32: unit(base=40, trade=2)}}

        assert free_ten_blocks(raw, 1, 0) == set(range(10, 250, 10))

    def test_a_central_function_reserves_the_middle_group_7(self):
        raw = {'function_units': {ID: unit(base=20, scope='central', area_id=None, room_id=None)}}

        assert free_ten_blocks(raw, 1, 7) == set(range(10, 250, 10)) - {20}
        assert free_ten_blocks(raw, 1, 0) == set(range(10, 250, 10))

    def test_an_adopted_function_reserves_nothing(self):
        raw = {'function_units': {ID: {**ADOPTED, 'base': 20, 'size': 10, 'trade': 1}}}

        assert free_ten_blocks(raw, 1, 0) == set(range(10, 250, 10))

    def test_the_functions_after_an_adopted_one_still_reserve_their_blocks(self):
        raw = {'addressing': {'areas': {'S-2': {'space_id': 'S-2', 'middle': 0}}},
               'function_units': {'c' * 32: ADOPTED, ID: unit(base=20, size=10)}}

        assert free_ten_blocks(raw, 1, 0) == set(range(10, 250, 10)) - {20}


class TestAllocateBlock:
    def test_the_lowest_free_block_is_returned_with_the_number_of_blocks_that_stay_free(self):
        assert allocate_block({}, 1, 0, 10) == (10, 23)

    def test_a_block_of_twenty_takes_two_blocks_of_ten(self):
        assert allocate_block({}, 1, 0, 20) == (10, 22)

    def test_an_occupied_block_is_skipped(self):
        assert allocate_block({'group_addresses': {'1/0/10': {}}}, 1, 0, 10) == (20, 22)

    def test_a_block_must_be_contiguous(self):
        raw = {'group_addresses': {'1/0/20': {}, '1/0/40': {}}}

        assert allocate_block(raw, 1, 0, 20) == (50, 20)
        assert allocate_block(raw, 1, 0, 10) == (10, 21)

    def test_the_last_block_ends_at_249(self):
        raw = {'group_addresses': {f'1/0/{n}': {} for n in range(10, 240, 10)}}

        assert allocate_block(raw, 1, 0, 10) == (240, 0)

    def test_a_block_that_would_end_after_249_is_not_free(self):
        raw = {'group_addresses': {f'1/0/{n}': {} for n in range(10, 240, 10)}}

        with refusing('In the area {trade}/{middle} no contiguous block of {size} addresses is free. '
                      'Please split the area.'):
            allocate_block(raw, 1, 0, 20)

    def test_the_whole_range_is_one_block(self):
        assert allocate_block({}, 1, 0, 240) == (10, 0)

    def test_the_number_of_free_blocks_is_a_whole_number(self):
        assert type(allocate_block({}, 1, 0, 20)[1]) is int

    @pytest.mark.parametrize('trade,middle,size', [
        (0, 0, 10), (31, 7, 10), (1, 7, 10), (1, 0, 20),
    ])
    def test_the_edges_of_the_trade_the_area_and_the_size_are_accepted(self, trade, middle, size):
        assert allocate_block({}, trade, middle, size)[0] == 10

    @pytest.mark.parametrize('trade,middle,size', [
        (-1, 0, 10), (32, 0, 10), (1, -1, 10), (1, 8, 10), (1, 0, 0), (1, 0, 9), (1, 0, 15), (1, 0, -10),
        (True, 0, 10), (1, True, 10), (1, 0, True), (1.0, 0, 10), (1, 0.0, 10), (1, 0, 10.0), ('1', 0, 10),
        (1, '0', 10),
        (1, 0, '10'), (None, 0, 10), (1, None, 10), (1, 0, None),
    ], ids=safe_id)
    def test_an_invalid_trade_area_or_size_is_refused_before_anything_is_allocated(self, trade, middle, size):
        with refusing('Invalid address area or block: at least ten addresses in steps of ten.'):
            allocate_block({}, trade, middle, size)

    def test_the_message_names_area_and_size_when_nothing_is_free(self, german):
        raw = {'group_addresses': {f'1/0/{n}': {} for n in range(10, 250, 10)}}

        with pytest.raises(ValueError) as caught:
            allocate_block(raw, 1, 0, 10)

        assert '1/0' in str(caught.value) and '10' in str(caught.value)


@pytest.fixture
def function_project():
    """A valid project with one planned function `switch` that binds a command and a feedback object."""
    house, n = home()
    model, plan = planned(house.model(), room=n.kitchen, dpts={'switch_status': '1.011'},
                          bindings={'switch': [n.channels[0]], 'switch_status': [n.status]})
    return model.project_data(), plan.function['id'], n


class TestValidateAddressing:
    def test_a_project_without_functions_and_areas_is_valid(self):
        validate_addressing({'locations': {}, 'group_addresses': {}})

    def test_a_planned_function_with_command_and_feedback_is_valid(self, function_project):
        raw, _, _ = function_project

        validate_addressing(raw)

    @pytest.mark.parametrize('pairs', [
        (('S-9', 'S-9', 0),),
        (('S-2', 'S-3', 0),),
        (('S-4', 'S-4', 0),),
        (('S-1', 'S-1', 0),),
        (('S-2', 'S-2', 0), ('S-3', 'S-3', 0)),
    ], ids=['unknown_space', 'key_differs_from_space', 'a_room', 'the_building', 'two_areas_with_one_middle_group'])
    def test_an_area_must_be_a_unique_floor_or_building_part(self, pairs, function_project):
        """Each pair is (key, space_id, middle group) of one configured area."""
        raw, _, _ = function_project
        raw['function_units'] = {}
        areas = {key: {'space_id': space, 'middle': middle} for key, space, middle in pairs}
        raw['addressing'] = {'scheme': 'trade-area-function', 'version': 1, 'areas': areas}

        with refusing('Address areas must refer to unique floors or building areas.'):
            validate_addressing(raw)

    def test_two_floors_with_different_middle_groups_are_valid(self, function_project):
        raw, _, n = function_project
        raw['addressing']['areas'][n.upper] = {'space_id': n.upper, 'middle': 1}

        validate_addressing(raw)

    def test_a_building_part_is_a_valid_area(self):
        house = House()
        house.space('Anbau', 'BuildingPart')
        raw = house.raw()
        raw['addressing'] = {'areas': {'S-1': {'space_id': 'S-1', 'middle': 6}}}

        validate_addressing(raw)

    def test_the_scheme_of_the_configuration_is_checked(self, function_project):
        raw, _, _ = function_project
        raw['addressing']['scheme'] = 'other'

        with pytest.raises(ValidationError):
            validate_addressing(raw)

    def test_a_function_record_is_checked_by_its_model(self, function_project):
        raw, key, _ = function_project
        raw['function_units'][key]['base'] = 15

        with pytest.raises(ValidationError):
            validate_addressing(raw)


class TestValidateUnits:
    def test_the_key_of_a_function_is_its_id(self, function_project):
        raw, key, _ = function_project
        raw['function_units']['b' * 32] = raw['function_units'].pop(key)

        with refusing('Invalid function unit or block size of the function template.'):
            validate_addressing(raw)

    def test_the_template_must_exist(self, function_project):
        raw, key, _ = function_project
        raw['function_units'][key]['template_id'] = 'unknown'

        with refusing('Invalid function unit or block size of the function template.'):
            validate_addressing(raw)

    def test_the_block_size_is_the_size_of_the_template(self, function_project):
        raw, key, _ = function_project
        raw['function_units'][key]['size'] = 20

        with refusing('Invalid function unit or block size of the function template.'):
            validate_addressing(raw)

    def test_a_name_of_blanks_is_no_name(self, function_project):
        raw, key, _ = function_project
        raw['function_units'][key]['name'] = '   '

        with refusing('A function needs a name.'):
            validate_addressing(raw)

    def test_a_central_function_has_no_room_and_no_area(self):
        house, n = home()
        model, plan = planned(house.model(), 'central', 'Alles aus', scope='central',
                              bindings={'command': [home()[1].channels[0]]})
        raw = model.project_data()
        validate_addressing(raw)
        key = plan.function['id']

        for field in ('room_id', 'area_id'):
            changed = copy.deepcopy(raw)
            changed['function_units'][key][field] = 'S-2'
            with refusing('Cross-area functions have no single consumer room.'):
                validate_addressing(changed)

    @pytest.mark.parametrize('field', ['area_id', 'room_id'])
    def test_a_function_in_an_area_needs_area_and_room(self, field, function_project):
        raw, key, _ = function_project
        raw['function_units'][key][field] = None

        with refusing('The function lacks its address area or consumer room.'):
            validate_addressing(raw)

    def test_a_function_whose_area_is_not_configured_is_refused(self, function_project):
        raw, key, _ = function_project
        raw['addressing']['areas'] = {}

        with refusing('The function lacks its address area or consumer room.'):
            validate_addressing(raw)

    def test_the_room_must_lie_in_the_area_of_the_function(self, function_project):
        raw, key, n = function_project
        raw['addressing']['areas'][n.upper] = {'space_id': n.upper, 'middle': 1}
        raw['function_units'][key]['area_id'] = n.upper

        with refusing('The chosen area does not contain the consumer room.'):
            validate_addressing(raw)

    def test_the_room_must_be_a_room(self, function_project):
        raw, key, n = function_project
        raw['function_units'][key]['room_id'] = n.ground

        with refusing('Please choose the room of the consumer.'):
            validate_addressing(raw)

    def test_two_functions_of_one_trade_and_area_must_not_overlap(self, function_project):
        raw, key, n = function_project
        other = copy.deepcopy(raw['function_units'][key])
        other['id'] = 'b' * 32
        raw['function_units']['b' * 32] = other

        with refusing('Reserved function blocks overlap.'):
            validate_addressing(raw)

    def test_functions_with_adjacent_blocks_are_valid(self):
        house, n = home()
        model, _ = planned(house.model(), room=n.kitchen, bindings={'switch': [n.channels[0]]})
        model, plan = planned(model, name='Licht 2', room=n.kitchen, bindings={'switch': [n.channels[1]]})

        assert plan.reservation['start'] == '1/0/20'
        validate_addressing(model.project_data())

    def test_a_function_that_starts_inside_an_earlier_block_overlaps(self):
        house, n = home()
        model, plan = planned(house.model(), 'roller_shutter', 'Rollo', n.kitchen, bindings={'move': [n.channels[0]]},
                              dpts={'move': '1.001'})
        raw = model.project_data()
        later = {**copy.deepcopy(raw['function_units'][plan.function['id']]), 'id': 'b' * 32, 'base': 20, 'size': 10,
                 'template_id': 'switch'}
        raw['function_units']['b' * 32] = later

        with refusing('Reserved function blocks overlap.'):
            validate_addressing(raw)

    def test_a_function_that_reaches_into_an_earlier_block_overlaps(self):
        house, n = home()
        house.group('1/0/10', 'fremd')
        model, plan = planned(house.model(), room=n.kitchen, bindings={'switch': [n.channels[0]]})
        raw = model.project_data()
        assert plan.reservation['start'] == '1/0/20'
        later = {**copy.deepcopy(raw['function_units'][plan.function['id']]), 'id': 'b' * 32, 'base': 10, 'size': 20,
                 'template_id': 'roller_shutter'}
        raw['function_units']['b' * 32] = later

        with refusing('Reserved function blocks overlap.'):
            validate_addressing(raw)

    def test_two_functions_of_different_trades_do_not_overlap(self, function_project):
        raw, key, n = function_project
        other = copy.deepcopy(raw['function_units'][key])
        other.update(id='b' * 32, trade=4)
        other['roles'] = {'switch': {'address': '4/0/10', 'objects': [n.channels[1]]}}
        raw['function_units']['b' * 32] = other
        raw['group_addresses']['4/0/10'] = {'name': 'x', 'dpt': {'main': 1, 'sub': 1},
                                            'communication_object_ids': [n.channels[1]]}
        raw['communication_objects'][n.channels[1]]['group_address_links'].append('4/0/10')

        validate_addressing(raw)

    def test_a_role_address_may_belong_to_one_function_role_only(self, function_project):
        raw, key, n = function_project
        roles = raw['function_units'][key]['roles']
        roles['switch_status'].update(address='1/0/10', custom_address=True, dpt='1.001')
        raw['communication_objects'][n.status]['dpts'] = [SWITCH_DPT]
        raw['communication_objects'][n.status]['group_address_links'].append('1/0/10')

        with refusing('A group address may belong to only one function role.'):
            validate_addressing(raw)

    def test_the_first_address_of_the_block_is_reserved_when_no_role_uses_it(self):
        house, n = home()
        model, _ = planned(house.model(), room=n.kitchen, bindings={'switch': [n.channels[0]]},
                           addresses={'switch': '1/0/15'})
        raw = model.project_data()
        validate_addressing(raw)
        raw['group_addresses']['1/0/10'] = {'name': 'fremd', 'dpt': None, 'communication_object_ids': []}

        with refusing('A foreign group address takes a reserved function block.'):
            validate_addressing(raw)

    def test_a_foreign_group_address_must_not_lie_in_the_block_of_a_central_function(self):
        house, n = home()
        model, _ = planned(house.model(), 'central', 'Alles aus', scope='central',
                           bindings={'command': [n.channels[0]]})
        raw = model.project_data()
        raw['group_addresses']['0/7/15'] = {'name': 'fremd', 'dpt': None, 'communication_object_ids': []}

        with refusing('A foreign group address takes a reserved function block.'):
            validate_addressing(raw)

    def test_a_foreign_group_address_must_not_lie_in_a_reserved_block(self, function_project):
        raw, _, _ = function_project
        raw['group_addresses']['1/0/15'] = {'name': 'fremd', 'dpt': None, 'communication_object_ids': []}

        with refusing('A foreign group address takes a reserved function block.'):
            validate_addressing(raw)

    @pytest.mark.parametrize('address', ['1/0/9', '1/0/20', '1/1/15', '2/0/15', '11/0/15'])
    def test_a_foreign_group_address_outside_the_block_is_valid(self, address, function_project):
        raw, _, _ = function_project
        raw['group_addresses'][address] = {'name': 'fremd', 'dpt': None, 'communication_object_ids': []}

        validate_addressing(raw)

    def test_the_last_address_of_the_block_is_reserved(self, function_project):
        raw, _, _ = function_project
        raw['group_addresses']['1/0/19'] = {'name': 'fremd', 'dpt': None, 'communication_object_ids': []}

        with refusing('A foreign group address takes a reserved function block.'):
            validate_addressing(raw)

    def test_a_confirmed_exception_may_lie_in_the_block_of_its_owner(self, function_project):
        raw, key, _ = function_project
        raw['group_addresses']['1/0/15'] = {'name': 'fremd', 'dpt': None, 'communication_object_ids': [],
                                            'reservation_override': key}

        validate_addressing(raw)

    def test_the_exception_of_another_function_does_not_count(self, function_project):
        raw, key, _ = function_project
        raw['group_addresses']['1/0/15'] = {'name': 'fremd', 'dpt': None, 'communication_object_ids': [],
                                            'reservation_override': 'b' * 32}

        with refusing('A foreign group address takes a reserved function block.'):
            validate_addressing(raw)


class TestValidateBindings:
    @staticmethod
    def check(raw):
        validate_addressing(raw)

    def role(self, raw, key, role='switch'):
        return raw['function_units'][key]['roles'][role]

    def test_a_role_that_the_template_does_not_know_is_refused(self, function_project):
        raw, key, _ = function_project
        raw['function_units'][key]['roles']['speed'] = {'address': '1/0/12', 'objects': ['x']}

        with refusing('The function holds unknown roles or lacks required roles.'):
            self.check(raw)

    def test_a_required_role_must_be_present(self, function_project):
        raw, key, _ = function_project
        del raw['function_units'][key]['roles']['switch']

        with refusing('The function holds unknown roles or lacks required roles.'):
            self.check(raw)

    def test_an_optional_role_may_be_missing(self):
        house, n = home()
        model, plan = planned(house.model(), room=n.kitchen, bindings={'switch': [n.channels[0]]})

        assert list(plan.function['roles']) == ['switch']
        self.check(model.project_data())

    def test_a_function_without_devices_holds_only_required_roles(self):
        house, n = home()
        model, plan = planned(house.model(), room=n.kitchen, unbound=True)
        raw = model.project_data()
        self.check(raw)
        raw['function_units'][plan.function['id']]['roles']['switch_status'] = {
            'address': '1/0/11', 'objects': []}
        raw['group_addresses']['1/0/11'] = {'name': 'Status', 'dpt': SWITCH_DPT, 'communication_object_ids': []}

        with refusing('A function without devices has only its required roles.'):
            self.check(raw)

    def test_a_function_without_devices_checks_the_data_type_of_its_address(self):
        house, n = home()
        model, plan = planned(house.model(), room=n.kitchen, unbound=True)
        raw = model.project_data()
        raw['group_addresses']['1/0/10']['dpt'] = {'main': 9, 'sub': 1}

        with refusing('The datapoint type does not fit the function role.'):
            self.check(raw)

    def test_a_function_without_devices_takes_the_data_type_of_the_binding_before_that_of_the_role(self):
        house, n = home()
        model, plan = planned(house.model(), room=n.kitchen, unbound=True, dpts={'switch': '1.002'})
        raw = model.project_data()
        self.check(raw)
        assert raw['group_addresses']['1/0/10']['dpt'] == {'main': 1, 'sub': 2}
        self.role(raw, plan.function['id'])['dpt'] = None

        with refusing('The datapoint type does not fit the function role.'):
            self.check(raw)

    def test_a_function_without_devices_does_not_look_at_objects(self):
        house, n = home()
        model, plan = planned(house.model(), room=n.kitchen, unbound=True)
        raw = model.project_data()

        assert self.role(raw, plan.function['id'])['objects'] == []
        self.check(raw)

    @pytest.mark.parametrize('address', ['1/0/11', '1/1/10', '2/0/10'])
    def test_a_role_address_off_its_block_position_is_refused(self, address, function_project):
        raw, key, _ = function_project
        self.role(raw, key)['address'] = address
        raw['group_addresses'][address] = copy.deepcopy(raw['group_addresses']['1/0/10'])

        with refusing('Role address is not at its intended block position.'):
            self.check(raw)

    def test_a_custom_address_may_lie_anywhere_if_the_project_holds_it(self, function_project):
        raw, key, n = function_project
        self.role(raw, key).update(address='2/1/5', custom_address=True)
        raw['group_addresses']['2/1/5'] = raw['group_addresses'].pop('1/0/10')
        raw['communication_objects'][n.channels[0]]['group_address_links'] = ['2/1/5']

        self.check(raw)

    def test_a_role_address_that_the_project_lacks_is_refused(self, function_project):
        raw, key, _ = function_project
        del raw['group_addresses']['1/0/10']

        with refusing('Role address is not at its intended block position.'):
            self.check(raw)

    def test_a_role_address_is_checked_as_an_address(self, function_project):
        raw, key, _ = function_project
        self.role(raw, key)['address'] = '1/0/300'

        with refusing('Group addresses must lie within 0–31/0–7/0–255; 0/0/0 is not allowed.'):
            self.check(raw)

    def test_a_role_needs_objects(self, function_project):
        raw, key, _ = function_project
        self.role(raw, key)['objects'] = []

        with refusing('Roles need unique communication objects.'):
            self.check(raw)

    def test_a_role_must_not_hold_an_object_twice(self, function_project):
        raw, key, n = function_project
        self.role(raw, key)['objects'] = [n.channels[0], n.channels[0]]

        with refusing('Roles need unique communication objects.'):
            self.check(raw)

    def test_an_object_has_one_role_only(self, function_project):
        raw, key, n = function_project
        self.role(raw, key, 'switch_status')['objects'] = [n.channels[0]]

        with refusing('A communication object may have only one role within a function.'):
            self.check(raw)

    def test_the_data_type_of_the_address_must_fit_the_role(self, function_project):
        raw, key, _ = function_project
        raw['group_addresses']['1/0/10']['dpt'] = {'main': 1, 'sub': 2}

        with refusing('The datapoint type does not fit the function role.'):
            self.check(raw)

    def test_a_group_address_without_data_type_does_not_fit_a_role(self, function_project):
        raw, key, _ = function_project
        raw['group_addresses']['1/0/10']['dpt'] = None

        with refusing('The datapoint type does not fit the function role.'):
            self.check(raw)

    def test_the_binding_decides_the_data_type_before_the_template(self, function_project):
        raw, key, n = function_project
        self.role(raw, key)['dpt'] = '1.002'
        raw['group_addresses']['1/0/10']['dpt'] = {'main': 1, 'sub': 2}
        raw['communication_objects'][n.channels[0]]['dpts'] = [{'main': 1, 'sub': 2}]

        self.check(raw)

    def test_a_binding_without_data_type_uses_the_one_of_the_template(self, function_project):
        raw, key, _ = function_project
        self.role(raw, key)['dpt'] = None

        self.check(raw)

    def test_an_object_that_the_project_lacks_is_refused(self, function_project):
        raw, key, n = function_project
        self.role(raw, key)['objects'] = [n.channels[1]]
        del raw['communication_objects'][n.channels[1]]

        with refusing('The role link is missing in the project.'):
            self.check(raw)

    def test_an_object_that_is_not_linked_with_the_address_is_refused(self, function_project):
        raw, key, n = function_project
        self.role(raw, key)['objects'] = [n.channels[1]]

        with refusing('The role link is missing in the project.'):
            self.check(raw)

    def test_the_second_object_of_a_role_is_checked_too(self, function_project):
        raw, key, n = function_project
        self.role(raw, key)['objects'] = [n.channels[0], n.channels[1]]

        with refusing('The role link is missing in the project.'):
            self.check(raw)

    def test_an_object_blocked_for_communication_is_refused(self, function_project):
        raw, key, n = function_project
        raw['communication_objects'][n.channels[0]]['flags']['communication'] = False

        with refusing('The communication object has no fitting communication direction.'):
            self.check(raw)

    def test_an_object_that_neither_sends_nor_receives_is_refused(self, function_project):
        raw, key, n = function_project
        raw['communication_objects'][n.channels[0]]['flags'].update(write=False, transmit=False)

        with refusing('The communication object has no fitting communication direction.'):
            self.check(raw)

    def test_a_sending_object_is_not_a_receiver_of_a_command(self, function_project):
        raw, key, n = function_project
        raw['communication_objects'][n.channels[0]]['flags'].update(write=False, transmit=True)

        with refusing('Commands need a receiver, feedback needs a sender.'):
            self.check(raw)

    def test_a_receiving_object_is_not_a_sender_of_a_feedback(self, function_project):
        raw, key, n = function_project
        raw['communication_objects'][n.status]['flags'].update(write=True, transmit=False)

        with refusing('Commands need a receiver, feedback needs a sender.'):
            self.check(raw)

    @pytest.mark.parametrize('fitting_first', [True, False])
    def test_one_fitting_object_of_a_role_is_enough_wherever_it_stands(self, fitting_first, function_project):
        raw, key, n = function_project
        order = [n.channels[0], n.channels[1]]
        self.role(raw, key)['objects'] = order if fitting_first else order[::-1]
        raw['communication_objects'][n.channels[1]]['flags'].update(write=False, transmit=True)
        raw['communication_objects'][n.channels[1]]['group_address_links'].append('1/0/10')

        self.check(raw)

    def test_an_object_without_a_list_of_links_is_not_linked(self, function_project):
        raw, key, n = function_project
        del raw['communication_objects'][n.channels[0]]['group_address_links']

        with refusing('The role link is missing in the project.'):
            self.check(raw)

    def test_an_object_without_flags_has_no_communication_direction(self, function_project):
        raw, key, n = function_project
        del raw['communication_objects'][n.channels[0]]['flags']

        with refusing('The communication object has no fitting communication direction.'):
            self.check(raw)

    def test_an_object_of_an_unknown_device_has_no_profile_problem(self, function_project):
        raw, key, n = function_project
        raw['communication_objects'][n.channels[0]]['device_id'] = 'unknown'

        self.check(raw)

    def test_an_object_with_a_problem_in_its_profile_is_not_judged_by_its_flags(self, function_project):
        raw, key, n = function_project
        raw['devices'][n.actuator]['profile_problem'] = {'kind': 'corrupt'}
        raw['communication_objects'][n.channels[0]]['flags'].update(write=False, transmit=False)
        raw['communication_objects'][n.channels[0]]['dpts'] = [{'main': 9, 'sub': 1}]

        self.check(raw)

    def test_an_object_with_a_profile_problem_does_not_stop_the_check_of_the_next_object(self, function_project):
        raw, key, n = function_project
        other = n.channels[1]
        self.role(raw, key)['objects'] = [n.channels[0], other]
        raw['communication_objects'][other]['group_address_links'].append('1/0/10')
        raw['communication_objects'][other]['device_id'] = n.button
        raw['devices'][n.actuator]['profile_problem'] = {'kind': 'corrupt'}
        raw['communication_objects'][other]['flags'].update(communication=False)

        with refusing('The communication object has no fitting communication direction.'):
            self.check(raw)

    @pytest.mark.parametrize('declared,fits', [
        ((), True), (((1, 1),), True), (((1, 2),), False), (((1, '-'),), True), (((1, None),), True),
        (((9, 1),), False), (((9, 1), (1, 1)), True),
        (((1, 0),), False), (((11, '-'),), False),
    ], ids=safe_id)
    def test_the_declared_data_types_of_an_object_must_fit_the_role(self, declared, fits, function_project):
        """Each declared type is (main, sub); the sub type '-' leaves the key out of the record."""
        raw, key, n = function_project
        raw['communication_objects'][n.channels[0]]['dpts'] = [
            {'main': main} if sub == '-' else {'main': main, 'sub': sub} for main, sub in declared]
        if fits:
            self.check(raw)
            return

        with refusing('The object data type does not fit the function role.'):
            self.check(raw)

    def test_an_object_without_a_list_of_data_types_fits_any_role(self, function_project):
        raw, key, n = function_project
        del raw['communication_objects'][n.channels[0]]['dpts']

        self.check(raw)

    def test_a_central_function_lives_in_the_middle_group_7(self):
        house, n = home()
        model, plan = planned(house.model(), 'central', 'Alles aus', scope='central',
                              bindings={'command': [n.channels[0]]})
        raw = model.project_data()

        assert plan.address == '0/7/10'
        self.check(raw)

    def test_a_central_function_in_the_wrong_middle_group_is_refused(self):
        house, n = home()
        model, plan = planned(house.model(), 'central', 'Alles aus', scope='central',
                              bindings={'command': [n.channels[0]]})
        raw = model.project_data()
        key = plan.function['id']
        raw['function_units'][key]['scope'] = 'area'
        raw['function_units'][key].update(area_id=n.ground, room_id=n.kitchen)
        raw['addressing']['areas'] = {n.ground: {'space_id': n.ground, 'middle': 0}}

        with refusing('Role address is not at its intended block position.'):
            self.check(raw)

    def test_the_area_of_a_function_gives_its_middle_group(self, function_project):
        raw, key, n = function_project
        raw['addressing']['areas'][n.ground]['middle'] = 1

        with refusing('Role address is not at its intended block position.'):
            self.check(raw)


@pytest.fixture
def adopted_project():
    """A project whose function `switch` was adopted from the devices: own addresses, no block, no room."""
    house, n = home()
    house.group('5/5/5', 'Licht Kueche')
    house.group('5/5/6', 'Licht Kueche Status', {'main': 1, 'sub': 11})
    house.receives(n.actuator, 'A-1', 11, links=['5/5/5'])
    house.sends(n.actuator, 'A-2', 12, dpt=SWITCH_DPT, links=['5/5/6'])
    key = 'c' * 32
    house.extra['function_units'] = {key: {
        'id': key, 'name': 'Licht', 'template_id': 'switch', 'trade': 1, 'room_id': None, 'area_id': None,
        'scope': 'area', 'origin': 'adopted', 'base': None, 'size': None,
        'roles': {'switch': {'address': '5/5/5', 'objects': [f'{n.actuator}/A-1'], 'custom_address': True,
                             'dpt': None},
                  'switch_status': {'address': '5/5/6', 'objects': [f'{n.actuator}/A-2'], 'custom_address': True,
                                    'dpt': '1.011'}}}}
    return house.raw(), key, n


class TestAdoptedFunctions:
    def test_an_adopted_function_with_its_own_addresses_is_valid(self, adopted_project):
        raw, _, _ = adopted_project

        validate_addressing(raw)

    def test_the_block_size_of_the_template_is_not_checked(self, adopted_project):
        raw, key, _ = adopted_project
        raw['function_units'][key]['template_id'] = 'dimming'
        raw['function_units'][key]['roles'] = {'switch': raw['function_units'][key]['roles']['switch']}

        validate_addressing(raw)

    def test_the_room_of_an_adopted_function_is_optional_but_must_be_a_room(self, adopted_project):
        raw, key, n = adopted_project
        raw['function_units'][key]['room_id'] = n.kitchen
        validate_addressing(raw)

        raw['function_units'][key]['room_id'] = n.ground
        with refusing('The room of the adopted function is missing in the project.'):
            validate_addressing(raw)

    @pytest.mark.parametrize('room', ['missing', 'S-1'])
    def test_a_room_that_is_no_room_of_the_project_is_refused(self, room, adopted_project):
        raw, key, _ = adopted_project
        raw['function_units'][key]['room_id'] = room

        with refusing('The room of the adopted function is missing in the project.'):
            validate_addressing(raw)

    @pytest.mark.parametrize('kind', ['Corridor', 'Stairway'])
    def test_a_corridor_and_a_stairway_are_rooms_of_an_adopted_function(self, kind, adopted_project):
        raw, key, n = adopted_project
        raw['locations']['Haus']['spaces']['EG']['spaces']['Flur'] = {
            'identifier': 'S-9', 'type': kind, 'devices': [], 'spaces': {}}
        raw['function_units'][key]['room_id'] = 'S-9'

        validate_addressing(raw)

    def test_an_address_belongs_to_one_function_only(self, adopted_project):
        raw, key, n = adopted_project
        other = copy.deepcopy(raw['function_units'][key])
        other['id'] = 'd' * 32
        raw['function_units']['d' * 32] = other

        with refusing('A group address may belong to only one function role.'):
            validate_addressing(raw)

    def test_the_bindings_of_an_adopted_function_are_checked(self, adopted_project):
        raw, key, _ = adopted_project
        raw['group_addresses']['5/5/5']['dpt'] = {'main': 9, 'sub': 1}

        with refusing('The datapoint type does not fit the function role.'):
            validate_addressing(raw)

    def test_an_adopted_function_accepts_a_subtype_of_the_same_main_type(self, adopted_project):
        raw, key, n = adopted_project
        raw['communication_objects'][f'{n.actuator}/A-1']['dpts'] = [{'main': 1, 'sub': 2}]

        validate_addressing(raw)

    def test_an_adopted_function_does_not_accept_another_main_type(self, adopted_project):
        raw, key, n = adopted_project
        raw['communication_objects'][f'{n.actuator}/A-1']['dpts'] = [{'main': 5, 'sub': 1}]

        with refusing('The object data type does not fit the function role.'):
            validate_addressing(raw)

    def test_an_adopted_function_does_not_reserve_a_block_for_foreign_addresses(self, adopted_project):
        raw, _, _ = adopted_project
        raw['group_addresses']['1/0/15'] = {'name': 'fremd', 'dpt': None, 'communication_object_ids': []}

        validate_addressing(raw)

    def test_an_adopted_function_needs_a_name(self, adopted_project):
        raw, key, _ = adopted_project
        raw['function_units'][key]['name'] = ' '

        with refusing('A function needs a name.'):
            validate_addressing(raw)
