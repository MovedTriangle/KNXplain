"""Logical object references of the mask file and the zero-based occurrences of the profile operations."""
import pytest

from configuration.conftest import make_app
from downloads.resource_images import (PROPERTY_MASK, add_config, add_image_location, attrs, duplicate_resource,
                                       edit_resource, mark_legacy, op, property_app, relative_app, remove_configs,
                                       rename_resource, set_interface_objects)
from knxplain.downloads.targets import (lsm_locations, occurrences, profile_objects, resolve_targets,
                                        resource_objects, runtime_mapping)
from knxplain.transport.apdu import APDUError

SYSTEM_B_OBJECTS = {0: 0, 1: 1, 2: 2, 3: 9, 4: 3, 5: 4}
LEGACY_MASK = 'MV-0300-01000000000000000000'


class TestProfileObjects:
    def test_the_indexed_interface_objects_of_the_mask_give_their_object_types(self):
        assert profile_objects(relative_app()) == SYSTEM_B_OBJECTS

    def test_a_mask_without_indexed_objects_takes_them_from_its_resources(self):
        app = property_app()

        assert profile_objects(app) == resource_objects(app) == {1: 1, 2: 2, 3: 3, 9: 9}

    def test_an_object_without_index_is_skipped_and_the_others_stay(self):
        app = set_interface_objects(relative_app(), (None, 7), (4, 9), (1, 3))

        assert profile_objects(app) == {4: 9, 1: 3}

    def test_a_duplicate_logical_reference_is_refused(self):
        app = set_interface_objects(relative_app(), (1, 3), (1, 4))

        with pytest.raises(APDUError):
            profile_objects(app)

    def test_a_mask_without_a_definition_has_no_objects(self):
        assert profile_objects(make_app('MV-9999')) == {}

    def test_a_mask_without_resource_configuration_has_no_objects(self):
        assert profile_objects(remove_configs(relative_app())) == {}

    def test_a_legacy_configuration_does_not_count(self):
        assert profile_objects(mark_legacy(relative_app())) == {}

    def test_a_second_current_configuration_makes_the_objects_ambiguous(self):
        assert profile_objects(add_config(relative_app())) == {}

    def test_an_additional_legacy_configuration_is_ignored(self):
        assert profile_objects(add_config(relative_app(), LegacyVersion='1')) == SYSTEM_B_OBJECTS


class TestLsmLocations:
    def test_system_b_controls_sit_in_the_system_property_space_of_their_own_object(self):
        assert lsm_locations(relative_app()) == {i: ('SystemProperty', i) for i in (1, 2, 3, 4, 5)}

    def test_system_300_controls_sit_in_the_property_space_by_object_type(self):
        assert lsm_locations(property_app()) == {1: ('Property', 1), 2: ('Property', 2), 3: ('Property', 3)}

    def test_the_image_location_of_a_legacy_control_names_the_image_state_machine(self):
        result = lsm_locations(make_app(LEGACY_MASK))

        assert result == {1: ('SystemProperty', 1), 2: ('SystemProperty', 6), 3: ('SystemProperty', 7)}

    def test_an_image_location_in_the_system_property_space_names_the_image_state_machine(self):
        app = add_image_location(relative_app(), 'ApplicationLoadControl', AddressSpace='SystemProperty',
                                 InterfaceObjectRef='9')

        assert lsm_locations(app)[9] == ('SystemProperty', 4) and 4 not in lsm_locations(app)

    @pytest.mark.parametrize('image', ['AddressSpace=StandardMemory InterfaceObjectRef=9', 'InterfaceObjectRef=9'])
    def test_another_image_location_leaves_the_state_machine_of_the_location(self, image):
        app = add_image_location(relative_app(), 'ApplicationLoadControl', **attrs(image))

        assert lsm_locations(app)[4] == ('SystemProperty', 4) and 9 not in lsm_locations(app)

    @pytest.mark.parametrize('change', [
        lambda a: edit_resource(a, 'ApplicationLoadControl', access='local2'),
        lambda a: edit_resource(a, 'ApplicationLoadControl', access='remoteX local2'),
        lambda a: rename_resource(a, 'ApplicationLoadControl', 'ApplicationLoadStatus'),
        lambda a: rename_resource(a, 'ApplicationLoadControl', 'ApplicationLoadControlX'),
        lambda a: edit_resource(a, 'ApplicationLoadControl', kind={'Flavour': 'LoadControl_M112'}),
        lambda a: edit_resource(a, 'ApplicationLoadControl', kind={'Flavour': None}),
        lambda a: edit_resource(a, 'ApplicationLoadControl', drop='ResourceType'),
        lambda a: edit_resource(a, 'ApplicationLoadControl', location={'PropertyID': '6'}),
        lambda a: edit_resource(a, 'ApplicationLoadControl', location={'PropertyID': None}),
        lambda a: edit_resource(a, 'ApplicationLoadControl', drop='Location'),
        lambda a: edit_resource(a, 'ApplicationLoadControl', access=''),
        lambda a: rename_resource(a, 'ApplicationLoadControl', None),
    ])
    def test_a_resource_that_is_no_remote_load_control_is_skipped(self, change):
        result = lsm_locations(change(relative_app()))

        assert set(result) == {1, 2, 3, 5}

    def test_a_resource_named_only_load_control_counts(self):
        app = rename_resource(relative_app(), 'ApplicationLoadControl', 'LoadControl')

        assert lsm_locations(app)[4] == ('SystemProperty', 4)

    def test_two_controls_for_one_image_state_machine_are_refused(self):
        with pytest.raises(APDUError):
            lsm_locations(duplicate_resource(relative_app(), 'ApplicationLoadControl'))

    def test_a_mask_without_resource_configuration_has_no_controls(self):
        assert lsm_locations(remove_configs(relative_app())) == {}

    def test_a_mask_without_load_controls_has_none(self):
        assert lsm_locations(make_app('MV-0010')) == {}


class TestResourceObjects:
    def test_the_references_of_the_load_controls_and_the_property_resources_are_their_object_types(self):
        assert resource_objects(property_app()) == {1: 1, 2: 2, 3: 3, 9: 9}

    def test_a_system_b_mask_gives_only_its_load_controls(self):
        assert resource_objects(relative_app()) == {i: i for i in (1, 2, 3, 4, 5)}

    @pytest.mark.parametrize('change', [
        lambda a, name: edit_resource(a, name, access='local'),
        lambda a, name: edit_resource(a, name, access='remoteX'),
        lambda a, name: edit_resource(a, name, location={'AddressSpace': 'SystemProperty'}),
        lambda a, name: edit_resource(a, name, drop='Location'),
    ])
    def test_a_resource_that_is_no_remote_property_resource_adds_no_object(self, change):
        # object 9 is named by two resources, so both have to change
        app = property_app()
        for name in ('GroupObjectTable', 'GroupObjectTableLoadStatus'):
            change(app, name)

        assert resource_objects(app) == {1: 1, 2: 2, 3: 3}

    def test_a_mask_without_resource_configuration_has_no_objects(self):
        assert resource_objects(remove_configs(property_app())) == {}

    def test_a_mask_without_definition_has_no_objects(self):
        assert resource_objects(make_app('MV-9999')) == {}


class TestOccurrences:
    def test_the_occurrence_counts_the_objects_of_the_same_type_by_their_reference(self):
        types = {5: 7, 0: 7, 3: 9, 2: 7}

        assert occurrences(types) == {0: 0, 2: 1, 5: 2, 3: 0}

    def test_no_objects_have_no_occurrences(self):
        assert occurrences({}) == {}


class TestResolveTargets:
    def test_an_object_type_becomes_the_reference_of_the_object_that_has_it(self):
        operations = [op('LdCtrlWriteProp', {'ObjType': '9', 'PropId': '5'})]

        result = resolve_targets(relative_app(), operations)

        assert result[0]['attributes'] == {'PropId': '5', 'ObjIdx': '3'}
        assert result[0]['source_target'] == {'ObjType': '9', 'PropId': '5'}

    def test_the_operations_of_the_caller_stay_unchanged(self):
        operations = [op('LdCtrlWriteProp', {'ObjType': '9'})]

        resolve_targets(relative_app(), operations)

        assert operations == [op('LdCtrlWriteProp', {'ObjType': '9'})]

    @pytest.mark.parametrize('name', ['LdCtrlUnload', 'LdCtrlLoad', 'LdCtrlLoadCompleted', 'LdCtrlRelSegment',
                                      'LdCtrlAbsSegment', 'LdCtrlTaskSegment', 'LdCtrlTaskPtr', 'LdCtrlTaskCtrl1',
                                      'LdCtrlTaskCtrl2'])
    def test_a_load_state_machine_operation_gets_an_lsm_index(self, name):
        result = resolve_targets(relative_app(), [op(name, {'ObjType': '3'})])

        assert result[0]['attributes'] == {'LsmIdx': '4'}

    @pytest.mark.parametrize('name', ['LdCtrlWriteProp', 'LdCtrlWriteRelMem', 'LdCtrlCompareProp'])
    def test_any_other_operation_gets_an_object_index(self, name):
        result = resolve_targets(relative_app(), [op(name, {'ObjType': '3'})])

        assert result[0]['attributes'] == {'ObjIdx': '4'}

    def test_the_occurrence_selects_among_objects_of_one_type_by_reference(self):
        app = set_interface_objects(relative_app(), (4, 5), (0, 5), (2, 5), (1, 6))
        operations = [op('LdCtrlWriteProp', {'ObjType': '5', 'Occurrence': str(n)}) for n in range(3)]

        result = resolve_targets(app, operations)

        assert [o['attributes'] for o in result] == [{'ObjIdx': '0'}, {'ObjIdx': '2'}, {'ObjIdx': '4'}]

    def test_without_an_occurrence_the_first_object_of_the_type_counts(self):
        app = set_interface_objects(relative_app(), (4, 5), (2, 5))

        assert resolve_targets(app, [op('LdCtrlWriteProp', {'ObjType': '5'})])[0]['attributes'] == {'ObjIdx': '2'}

    @pytest.mark.parametrize('attributes', ['ObjType=9 Occurrence=1', 'ObjType=4711',
                                            'ObjType=65535 Occurrence=255'])
    def test_a_target_without_such_an_object_stays_symbolic(self, attributes):
        operations = [op('LdCtrlWriteProp', attrs(attributes))]

        result = resolve_targets(relative_app(), operations)

        assert result == operations and 'source_target' not in result[0]

    @pytest.mark.parametrize('attributes', ['ObjType=9 ObjIdx=3', 'ObjType=9 LsmIdx=3'])
    def test_an_operation_with_a_second_target_is_refused(self, attributes):
        with pytest.raises(APDUError):
            resolve_targets(relative_app(), [op('LdCtrlWriteProp', attrs(attributes))])

    def test_an_operation_without_such_an_object_does_not_stop_the_resolution_of_the_next(self):
        operations = [op('LdCtrlWriteProp', {'ObjType': '9', 'Occurrence': '1'}),
                      op('LdCtrlWriteProp', {'ObjType': '9'}, index=1)]

        result = resolve_targets(relative_app(), operations)

        assert result[0] == operations[0] and result[1]['attributes'] == {'ObjIdx': '3'}

    def test_a_declaration_keeps_its_object_type_and_the_other_target(self):
        operations = [op('LdCtrlDeclarePropDesc', {'ObjType': '9', 'ObjIdx': '3'})]

        assert resolve_targets(relative_app(), operations) == operations

    def test_an_operation_without_object_type_stays_as_it_is(self):
        operations = [op('LdCtrlWriteProp', {'ObjIdx': '3'}), op('LdCtrlDelay', {})]

        assert resolve_targets(relative_app(), operations) == operations

    @pytest.mark.parametrize('attributes', ['ObjType=65536', 'ObjType=9 Occurrence=256'])
    def test_an_object_type_or_occurrence_over_its_limit_is_refused(self, attributes):
        with pytest.raises(APDUError):
            resolve_targets(relative_app(), [op('LdCtrlWriteProp', attrs(attributes))])

    def test_the_highest_object_type_and_occurrence_are_accepted(self):
        operations = [op('LdCtrlWriteProp', {'ObjType': '65535', 'Occurrence': '255'})]

        assert resolve_targets(relative_app(), operations) == operations

    def test_only_the_operations_with_an_object_type_are_resolved(self):
        operations = [op('LdCtrlWriteProp', {'ObjType': '9'}), op('LdCtrlWriteProp', {'ObjIdx': '1'}, index=1),
                      op('LdCtrlWriteProp', {'ObjType': '3'}, index=2)]

        result = resolve_targets(relative_app(), operations)

        assert [o['attributes'] for o in result] == [{'ObjIdx': '3'}, {'ObjIdx': '1'}, {'ObjIdx': '4'}]

    def test_a_mask_without_objects_leaves_every_target_symbolic(self):
        operations = [op('LdCtrlWriteProp', {'ObjType': '9'})]

        assert resolve_targets(make_app('MV-0010'), operations) == operations

    def test_system_300_resolves_by_resource_objects(self):
        result = resolve_targets(make_app(PROPERTY_MASK), [op('LdCtrlWriteProp', {'ObjType': '9'})])

        assert result[0]['attributes'] == {'ObjIdx': '9'}


class TestRuntimeMapping:
    def test_a_unique_object_type_maps_to_its_position_in_the_device(self):
        assert runtime_mapping([4, 9, 3], {'types': {0: 3, 1: 9}}) == {0: 2, 1: 1}

    def test_the_occurrence_of_a_reference_selects_among_objects_of_one_type(self):
        contract = {'types': {0: 5, 1: 5}, 'occurrences': {0: 0, 1: 1}}

        assert runtime_mapping([5, 2, 5], contract) == {0: 0, 1: 2}

    def test_an_occurrence_for_only_one_reference_leaves_the_other_unique(self):
        contract = {'types': {0: 5, 1: 2}, 'occurrences': {0: 1}}

        assert runtime_mapping([5, 2, 5], contract) == {0: 2, 1: 1}

    def test_a_contract_without_types_maps_nothing(self):
        assert runtime_mapping([1, 2], {'types': {}}) == {}

    @pytest.mark.parametrize('case', [
        lambda: ([1, 2], {'types': {0: 9}}),
        lambda: ([9, 9], {'types': {0: 9}}),
        lambda: ([9, 9], {'types': {0: 9}, 'occurrences': {0: 2}}),
        lambda: ([9], {'types': {0: 9}, 'occurrences': {0: 1}}),
        lambda: ([9, 9], {'types': {0: 9}, 'occurrences': {0: -1}}),
        lambda: ([9, 9], {'types': {0: 9}, 'occurrences': {0: '0'}}),
        lambda: ([9, 9], {'types': {0: 9}, 'occurrences': {0: True}}),
    ])
    def test_a_missing_ambiguous_or_invalid_object_is_refused(self, case):
        with pytest.raises(APDUError):
            runtime_mapping(*case())

    def test_two_references_for_one_runtime_object_are_refused(self):
        contract = {'types': {0: 5, 1: 5}, 'occurrences': {0: 0, 1: 0}}

        with pytest.raises(APDUError):
            runtime_mapping([5, 5], contract)

    def test_occurrence_255_is_valid_and_256_is_not(self):
        kinds = [5] * 257

        assert runtime_mapping(kinds, {'types': {0: 5}, 'occurrences': {0: 255}}) == {0: 255}
        with pytest.raises(APDUError):
            runtime_mapping(kinds, {'types': {0: 5}, 'occurrences': {0: 256}})
