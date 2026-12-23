"""Offline selection rules of a partial download: `AppliesTo`, the `TransformAuto` stage and the AP1/AP2 checks."""
import pytest

from configuration.conftest import make_app, refused
from downloads.ids import safe_id
from downloads.plan_products import interface_objects, mask_xml, with_mask
from downloads.preflight_fakes import thaw
from knxplain.downloads.selection import (applies_to, evaluate_preliminaries, object_type, product_context,
                                          transform_auto)

AP1 = {'manufacturer': 100, 'number': 200, 'version': 3}
AP2 = {'manufacturer': 100, 'number': 201, 'version': 4}
CONDITIONS = ('full', 'par', 'grp', 'full,par', 'full,grp', 'par,grp', 'full,par,grp', 'all', 'auto')
# Which condition applies in which download mode, in the order of CONDITIONS (T = applies)
APPLIES = {'full': 'TFFTTFTTT', 'par': 'FTFTFFTTT', 'grp': 'FFTFTFTTT', 'par,grp': 'FTTTTTTTT'}


def app_of_types(*types, legacy=''):
    """An application whose mask has the interface objects 0, 1, 2 ... of these object types."""
    return with_mask(make_app(), mask_xml(objects=interface_objects(*types), legacy=legacy))


def types_app():
    """Interface objects: 0 device (0), 1 address table (1), 2 association table (2), 3 application (3), 4 second
    application (4), 5 router (6), 6 security (17), 7 object 9."""
    return app_of_types(0, 1, 2, 3, 4, 6, 17, 9)


def kind_attributes(kind, **extra):
    """The attributes of a control for an object type. The interface object of the type sits at index 'kind'."""
    return {'LsmIdx': {0: '0', 1: '1', 2: '2', 3: '3', 4: '4', 6: '5', 17: '6', 9: '7'}[kind]} | extra


def keep(name, kind, mode, context=None, **extra):
    return transform_auto(types_app(), name, kind_attributes(kind, **extra), mode, {} if context is None else context)


class TestAppliesTo:
    @pytest.mark.parametrize('mode,condition,expected', [
        (mode, condition, APPLIES[mode][n] == 'T') for mode in APPLIES for n, condition in enumerate(CONDITIONS)])
    def test_a_condition_applies_to_the_download_modes_of_the_table(self, mode, condition, expected):
        assert applies_to(condition, mode) is expected

    @pytest.mark.parametrize('mode', tuple(APPLIES))
    def test_an_unknown_condition_is_refused_in_every_mode(self, mode):
        with refused():
            applies_to('partial', mode)

    def test_a_condition_with_another_case_is_unknown(self):
        with refused():
            applies_to('Full', 'full')


class TestObjectType:
    def test_a_control_names_its_type_directly(self):
        assert object_type(types_app(), {'ObjType': '3'}) == 3

    def test_a_control_without_any_reference_has_no_type(self):
        assert object_type(types_app(), {}) is None

    @pytest.mark.parametrize('key', ('LsmIdx', 'ObjIdx'))
    def test_the_index_of_a_control_selects_the_object_type_in_the_mask(self, key):
        assert object_type(types_app(), {key: '4'}) == 4

    def test_the_lsm_index_wins_over_the_object_index(self):
        assert object_type(types_app(), {'LsmIdx': '3', 'ObjIdx': '4'}) == 3

    def test_the_index_wins_over_the_direct_object_type(self):
        assert object_type(types_app(), {'LsmIdx': '3', 'ObjType': '4'}) == 3

    def test_the_type_is_an_integer(self):
        assert type(object_type(types_app(), {'LsmIdx': '4'})) is int

    def test_an_index_that_the_mask_does_not_list_has_no_type(self):
        assert object_type(types_app(), {'LsmIdx': '99'}) is None

    def test_an_index_without_object_type_in_the_mask_has_no_type(self):
        app = with_mask(make_app(), mask_xml(objects='<InterfaceObject Index="3"/>'))

        assert object_type(app, {'LsmIdx': '3'}) is None

    def test_an_index_that_the_mask_lists_twice_has_no_type(self):
        assert object_type(app_of_types(3, 3), {'LsmIdx': '1'}) == 3
        duplicate = with_mask(make_app(), mask_xml(
            objects='<InterfaceObject Index="1" ObjectType="3"/><InterfaceObject Index="1" ObjectType="4"/>'))

        assert object_type(duplicate, {'LsmIdx': '1'}) is None

    def test_a_legacy_configuration_does_not_count(self):
        legacy = ('<HawkConfigurationData LegacyVersion="1"><InterfaceObjects>'
                  '<InterfaceObject Index="1" ObjectType="9"/></InterfaceObjects></HawkConfigurationData>')

        assert object_type(app_of_types(0, 3, legacy=legacy), {'LsmIdx': '1'}) == 3

    def test_a_second_current_configuration_makes_the_type_unresolved(self):
        current = ('<HawkConfigurationData><InterfaceObjects>'
                   '<InterfaceObject Index="1" ObjectType="3"/></InterfaceObjects></HawkConfigurationData>')

        assert object_type(app_of_types(0, 3, legacy=current), {'LsmIdx': '1'}) is None

    def test_a_mask_without_current_configuration_has_no_type(self):
        legacy = ('<HawkConfigurationData LegacyVersion="1"><InterfaceObjects>'
                  '<InterfaceObject Index="1" ObjectType="9"/></InterfaceObjects></HawkConfigurationData>')
        app = with_mask(make_app(), f'<MaskVersion>{legacy}</MaskVersion>')

        assert object_type(app, {'LsmIdx': '1'}) is None


class TestBaseControls:
    @pytest.mark.parametrize('name', (
        'Connect', 'Disconnect', 'Restart', 'Delay', 'MapError', 'ProgressText', 'ClearCachedObjectTypes',
        'DeclarePropDesc', 'ClearLCFilterTable', 'LoadImageProp', 'LoadImageMem', 'LoadImageRelMem',
        'ReadFunctionProp', 'WriteMem', 'WriteRelMem', 'InvokeFunctionProp', 'CompareProp', 'CompareMem',
        'CompareRelMem', 'MaxLength'))
    @pytest.mark.parametrize('prefix', ('', 'LdCtrl'))
    def test_a_base_control_is_kept_in_a_partial_download(self, name, prefix):
        assert transform_auto(types_app(), prefix + name, {}, 'par', {}) is True

    @pytest.mark.parametrize('mode', tuple(APPLIES))
    def test_a_full_download_keeps_every_control(self, mode):
        assert transform_auto(types_app(), 'Anything', {}, 'full', {}) is True
        assert transform_auto(types_app(), 'TaskPtr', {}, 'full', {}) is True

    @pytest.mark.parametrize('name', ('TaskPtr', 'TaskCtrl1', 'TaskCtrl2', 'LdCtrlTaskPtr', 'LdCtrlTaskCtrl1',
                                      'LdCtrlTaskCtrl2'))
    def test_the_task_pointer_and_task_controls_are_removed_from_a_partial_download(self, name):
        assert transform_auto(types_app(), name, {}, 'par,grp', {}) is False

    @pytest.mark.parametrize('name', ('Foo', 'Segment', 'LdCtrlCompareFoo', 'RelSegments', ''))
    def test_an_unknown_control_is_reported_as_unsupported(self, name):
        assert transform_auto(types_app(), name, {'LsmIdx': '3'}, 'par', {}) == 'partial_auto_transform_unsupported'

    def test_only_the_first_prefix_is_removed_from_the_name(self):
        assert transform_auto(types_app(), 'LdCtrlLdCtrlConnect', {}, 'par', {}) == 'partial_auto_transform_unsupported'


class TestSetControlVariable:
    VARIABLES = ('EnableSegmentWrite', 'EnableVerifyOnWriteDirect', 'EnableOptimisticWrite', 'EnableMemoryAutoVerify')

    @pytest.mark.parametrize('variable', VARIABLES)
    @pytest.mark.parametrize('value,expected', (('true', True), ('1', True), ('false', False), ('0', False)))
    def test_a_known_variable_is_kept_and_recorded_in_the_context(self, variable, value, expected):
        context = {}

        result = transform_auto(types_app(), 'SetControlVariable', {'Name': variable, 'Value': value}, 'par', context)

        assert result is True
        assert context == {'load_control_variables': {variable: expected}}

    def test_a_second_variable_keeps_the_first(self):
        context = {}

        transform_auto(types_app(), 'SetControlVariable', {'Name': 'EnableSegmentWrite', 'Value': 'false'}, 'par',
                       context)
        transform_auto(types_app(), 'SetControlVariable', {'Name': 'EnableOptimisticWrite', 'Value': '1'}, 'par',
                       context)

        assert context['load_control_variables'] == {'EnableSegmentWrite': False, 'EnableOptimisticWrite': True}

    @pytest.mark.parametrize('attributes', (
        (('Name', 'Other'), ('Value', 'true')), (('Name', 'EnableSegmentWrite'), ('Value', 'yes')),
        (('Name', 'EnableSegmentWrite'), ('Value', 'True')), (('Name', 'enablesegmentwrite'), ('Value', 'true')),
        (('Value', 'true'),), (('Name', 'EnableSegmentWrite'),), ()), ids=safe_id)
    def test_an_unknown_variable_or_value_is_refused_and_records_nothing(self, attributes):
        context = {}

        with refused():
            transform_auto(types_app(), 'SetControlVariable', dict(attributes), 'par', context)

        assert context == {}

    def test_the_variable_of_a_full_download_is_not_checked(self):
        context = {}

        assert transform_auto(types_app(), 'SetControlVariable', {'Name': 'Other', 'Value': 'x'}, 'full', context)
        assert context == {}


class TestUnresolvedObjectType:
    @pytest.mark.parametrize('name', ('WriteProp', 'RelSegment', 'Load', 'LoadCompleted', 'Unload', 'TaskSegment',
                                      'AbsSegment', 'LdCtrlWriteProp'))
    def test_a_control_on_an_object_without_type_is_reported(self, name):
        assert transform_auto(types_app(), name, {}, 'par', {}) == 'partial_object_type_unresolved'

    def test_an_index_outside_the_mask_is_reported(self):
        assert transform_auto(types_app(), 'Load', {'LsmIdx': '42'}, 'par', {}) == 'partial_object_type_unresolved'


class TestAbsSegment:
    ABS = {'MemType': '3', 'Address': '256', 'Size': '16'}

    @pytest.mark.parametrize('kind', (1, 2, 9))
    @pytest.mark.parametrize('mode,expected', (('par', False), ('grp', True), ('par,grp', True)))
    def test_a_segment_of_a_group_object_table_follows_the_group_part(self, kind, mode, expected):
        assert keep('AbsSegment', kind, mode, **self.ABS) is expected

    @pytest.mark.parametrize('kind', (0, 6, 17))
    def test_a_segment_of_another_object_is_kept(self, kind):
        assert keep('AbsSegment', kind, 'par', **self.ABS) is True

    @pytest.mark.parametrize('mode', ('par', 'grp', 'par,grp'))
    def test_a_segment_of_the_application_becomes_a_standard_memory_write(self, mode):
        result = keep('AbsSegment', 3, mode, **self.ABS)

        assert result == {'operation': 'LdCtrlWriteMem', 'attributes': {
            'AddressSpace': 'Standard', 'Address': '256', 'Size': '16', 'Verify': 'true'}}

    @pytest.mark.parametrize('mem_type', ('0', '1', '2', '4'))
    def test_a_segment_of_another_memory_type_is_removed(self, mem_type):
        assert keep('AbsSegment', 3, 'par', **(self.ABS | {'MemType': mem_type})) is False

    def test_a_disabled_segment_write_removes_the_segment(self):
        context = {'load_control_variables': {'EnableSegmentWrite': False}}

        assert keep('AbsSegment', 3, 'par', context, **self.ABS) is False

    def test_another_disabled_variable_keeps_the_segment(self):
        context = {'load_control_variables': {'EnableOptimisticWrite': False}}

        assert isinstance(keep('AbsSegment', 3, 'par', context, **self.ABS), dict)

    def test_an_enabled_segment_write_keeps_the_segment(self):
        context = {'load_control_variables': {'EnableSegmentWrite': True}}

        assert isinstance(keep('AbsSegment', 3, 'par', context, **self.ABS), dict)

    def test_the_second_application_needs_the_parameter_part(self):
        assert keep('AbsSegment', 4, 'grp', {'expected_ap2': AP2}, **self.ABS) is False

    def test_the_second_application_needs_a_known_context(self):
        assert keep('AbsSegment', 4, 'par', {}, **self.ABS) == 'partial_ap2_context_unknown'

    def test_a_missing_second_application_removes_its_segment(self):
        assert keep('AbsSegment', 4, 'par', {'expected_ap2': None}, **self.ABS) is False

    def test_a_present_second_application_becomes_a_memory_write(self):
        result = keep('AbsSegment', 4, 'par', {'expected_ap2': AP2}, **self.ABS)

        assert result['operation'] == 'LdCtrlWriteMem'

    def test_a_present_second_application_with_another_memory_type_is_removed(self):
        assert keep('AbsSegment', 4, 'par', {'expected_ap2': AP2}, **(self.ABS | {'MemType': '2'})) is False


class TestWriteProp:
    @pytest.mark.parametrize('kind,pid', ((1, 23), (2, 23), (9, 51), (9, 52)))
    @pytest.mark.parametrize('mode,expected', (('par', False), ('grp', True), ('par,grp', True)))
    def test_the_group_properties_follow_the_group_part(self, kind, pid, mode, expected):
        assert keep('WriteProp', kind, mode, PropId=str(pid)) is expected

    @pytest.mark.parametrize('kind,pid', ((1, 24), (2, 22), (9, 23), (9, 50), (9, 53), (3, 23), (4, 51), (0, 52)))
    def test_another_property_is_kept(self, kind, pid):
        assert keep('WriteProp', kind, 'par', PropId=str(pid)) is True


class TestUnloadAndTaskSegment:
    @pytest.mark.parametrize('name', ('Unload', 'TaskSegment'))
    @pytest.mark.parametrize('kind', (3, 4))
    def test_the_application_objects_are_never_unloaded_or_given_a_task_segment(self, kind, name):
        assert keep(name, kind, 'par,grp') is False

    def test_the_object_9_is_not_unloaded(self):
        assert keep('Unload', 9, 'par,grp') is False

    @pytest.mark.parametrize('name,kind', (('TaskSegment', 9), ('TaskSegment', 1), ('Unload', 1), ('Unload', 2)))
    @pytest.mark.parametrize('mode,expected', (('par', False), ('grp', True)))
    def test_the_group_tables_follow_the_group_part(self, name, kind, mode, expected):
        assert keep(name, kind, mode) is expected

    @pytest.mark.parametrize('name', ('Unload', 'TaskSegment'))
    @pytest.mark.parametrize('kind', (0, 6, 17))
    def test_another_object_is_kept(self, name, kind):
        assert keep(name, kind, 'par') is True


class TestLoadControlsOfAnObject:
    @pytest.mark.parametrize('name', ('Load', 'LoadCompleted', 'RelSegment'))
    @pytest.mark.parametrize('kind', (1, 2, 9))
    @pytest.mark.parametrize('mode,expected', (('par', False), ('grp', True), ('par,grp', True)))
    def test_the_group_tables_follow_the_group_part(self, name, kind, mode, expected):
        assert keep(name, kind, mode) is expected

    @pytest.mark.parametrize('name', ('Load', 'LoadCompleted', 'RelSegment'))
    @pytest.mark.parametrize('kind', (0, 3, 6, 17))
    def test_another_object_is_kept(self, name, kind):
        assert keep(name, kind, 'par') is True

    @pytest.mark.parametrize('name', ('Load', 'LoadCompleted'))
    def test_the_second_application_is_removed_without_the_parameter_part(self, name):
        assert keep(name, 4, 'grp', {'expected_ap2': AP2}) is False

    @pytest.mark.parametrize('name', ('Load', 'LoadCompleted'))
    def test_the_second_application_load_waits_for_the_context(self, name):
        assert keep(name, 4, 'par', {}) == 'partial_ap2_context_unknown'

    def test_a_segment_of_the_second_application_does_not_need_the_parameter_part(self):
        assert keep('RelSegment', 4, 'grp', {'expected_ap2': AP2}) is True

    def test_a_segment_of_the_second_application_waits_for_the_context(self):
        assert keep('RelSegment', 4, 'grp', {}) == 'partial_ap2_context_unknown'

    @pytest.mark.parametrize('name', ('Load', 'LoadCompleted', 'RelSegment'))
    def test_a_missing_second_application_removes_its_controls(self, name):
        assert keep(name, 4, 'par', {'expected_ap2': None}) is False

    @pytest.mark.parametrize('name', ('Load', 'LoadCompleted', 'RelSegment'))
    def test_a_present_second_application_keeps_its_controls(self, name):
        assert keep(name, 4, 'par', {'expected_ap2': AP2}) is True

    @pytest.mark.parametrize('identity', (
        (('manufacturer', 1), ('number', 2)), 'text', (), (('manufacturer', 1), ('number', 2), ('version', 3),
                                                          ('extra', 4))), ids=safe_id)
    def test_an_invalid_second_application_identity_is_refused(self, identity):
        value = dict(identity) if isinstance(identity, tuple) else identity

        with refused():
            keep('Load', 4, 'par', {'expected_ap2': value})


class TestProductContext:
    def test_the_options_of_the_program_join_the_context(self):
        app = make_app(static='<Options LegacyPatchManufacturerIdInTaskSegment="true" Other="x"/>')

        assert product_context(app) == {'options': {'LegacyPatchManufacturerIdInTaskSegment': 'true', 'Other': 'x'}}

    def test_a_program_without_options_has_empty_options(self):
        assert product_context(make_app()) == {'options': {}}

    def test_an_application_without_download_bindings_has_only_the_options(self):
        app = make_app(static='<Options A="1"/>')
        del app.download_program_context

        assert product_context(app) == {'options': {'A': '1'}}

    def test_the_explicit_bindings_of_the_product_stay_in_the_context(self):
        app = make_app()
        app.download_program_context = {'expected_ap2': None}

        assert product_context(app) == {'expected_ap2': None, 'options': {}}

    def test_the_context_is_a_copy(self):
        app = make_app(static='<Options A="1"/>')
        app.download_program_context = {'expected_ap2': AP2}

        context = product_context(app)
        context['expected_ap2'] = None

        assert app.download_program_context == {'expected_ap2': AP2}
        assert 'options' not in app.download_program_context

    def test_the_options_of_the_program_replace_an_options_binding(self):
        app = make_app(static='<Options A="1"/>')
        app.download_program_context = {'options': {'B': '2'}}

        assert product_context(app) == {'options': {'A': '1'}}


def observed(**changes):
    """A clean observation of a device with AP1, no AP2 and an unloaded AP2 state."""
    return {'mask_compatible': True, 'ap1_state': 1, 'ap1': dict(AP1), 'ap2_state': 0} | changes


def preliminaries(*, mode='par', expected_ap1=None, context=None, prefer_partial=False, **changes):
    return evaluate_preliminaries(mode=mode, expected_ap1=dict(AP1) if expected_ap1 is None else expected_ap1,
                                  context={'expected_ap2': None} if context is None else context,
                                  observed=observed(**changes), prefer_partial=prefer_partial)


class TestRequestedMode:
    def test_a_full_download_needs_no_observation(self):
        result = evaluate_preliminaries(mode='full', expected_ap1=dict(AP1), context={}, observed={})

        assert result == {'requested_mode': 'full', 'decision': 'full', 'blockers': [], 'observations_required': [],
                          'warnings': [], 'written': False, 'executable': False}

    @pytest.mark.parametrize('mode', ('par', 'grp', 'par,grp'))
    def test_a_partial_mode_is_partial_even_if_a_partial_download_is_preferred(self, mode):
        result = preliminaries(mode=mode, prefer_partial=True)

        assert result['decision'] == 'partial'
        assert result['requested_mode'] == mode

    def test_a_full_download_that_prefers_partial_checks_the_device(self):
        assert preliminaries(mode='full', prefer_partial=True)['decision'] == 'partial'

    def test_a_full_download_that_prefers_partial_is_blocked_by_a_missing_observation(self):
        result = evaluate_preliminaries(mode='full', expected_ap1=dict(AP1), context={'expected_ap2': None},
                                        observed={}, prefer_partial=True)

        assert result['decision'] == 'blocked'

    def test_a_clean_partial_observation_is_executable_by_nobody(self):
        result = preliminaries()

        assert result == {'requested_mode': 'par', 'decision': 'partial', 'blockers': [],
                          'observations_required': [], 'warnings': [], 'written': False, 'executable': False}

    @pytest.mark.parametrize('mode', ('', 'Full', 'partial', None))
    def test_an_unknown_mode_is_refused(self, mode):
        with refused():
            evaluate_preliminaries(mode=mode, expected_ap1=dict(AP1), context={}, observed={})

    @pytest.mark.parametrize('identity', (
        (65535, 65535, 255), (0, 0, 0)), ids=safe_id)
    def test_an_identity_at_its_limits_is_valid(self, identity):
        expected = dict(zip(('manufacturer', 'number', 'version'), identity))

        assert preliminaries(expected_ap1=expected, ap1=dict(expected))['decision'] == 'partial'

    @pytest.mark.parametrize('identity', (
        (65536, 1, 1), (1, 65536, 1), (1, 1, 256), (-1, 1, 1), (1, -1, 1), (1, 1, -1), (True, 1, 1),
        (1, 1.0, 1), (1, 1, '1'), (None, 1, 1)), ids=safe_id)
    def test_an_expected_identity_out_of_range_or_of_another_type_is_refused(self, identity):
        expected = dict(zip(('manufacturer', 'number', 'version'), identity))

        with refused():
            preliminaries(expected_ap1=expected)

    @pytest.mark.parametrize('expected', (None, 'text', 5, (), ('manufacturer', 'number', 'version')), ids=safe_id)
    def test_an_expected_identity_that_is_no_dictionary_is_refused(self, expected):
        with refused():
            evaluate_preliminaries(mode='par', expected_ap1=expected, context={}, observed={})

    @pytest.mark.parametrize('keys', (('manufacturer', 'number'), ('manufacturer', 'number', 'version', 'x'),
                                      ('number', 'version', 'build')))
    def test_an_expected_identity_with_other_fields_is_refused(self, keys):
        with refused():
            preliminaries(expected_ap1=dict.fromkeys(keys, 1))


class TestMaskCompatibility:
    def test_a_compatible_mask_adds_nothing(self):
        result = preliminaries(mask_compatible=True)

        assert (result['blockers'], result['observations_required']) == ([], [])

    def test_an_incompatible_mask_blocks(self):
        result = preliminaries(mask_compatible=False)

        assert result['blockers'] == ['mask_incompatible']
        assert result['observations_required'] == []
        assert result['decision'] == 'blocked'

    @pytest.mark.parametrize('value', (None, 0, 1, 'yes', ''), ids=safe_id)
    def test_an_unclear_mask_compatibility_is_an_open_observation(self, value):
        result = preliminaries(mask_compatible=value)

        assert result['observations_required'] == ['mask_compatibility']
        assert result['blockers'] == []

    def test_an_absent_mask_compatibility_is_an_open_observation(self):
        result = evaluate_preliminaries(mode='par', expected_ap1=dict(AP1), context={'expected_ap2': None},
                                        observed={'ap1_state': 1, 'ap1': dict(AP1), 'ap2_state': 0})

        assert result['observations_required'] == ['mask_compatibility']


class TestFirstApplicationState:
    def test_a_loaded_first_application_adds_nothing(self):
        assert preliminaries(ap1_state=1)['blockers'] == []

    @pytest.mark.parametrize('state', (0, 2, 255, True, False, '1', 1.0, None), ids=safe_id)
    def test_a_first_application_that_is_not_loaded_blocks(self, state):
        result = preliminaries(ap1_state=state)

        assert result['blockers'] == ['ap1_loaded_state']
        assert result['observations_required'] == []

    def test_an_unobserved_state_is_an_open_observation(self):
        result = evaluate_preliminaries(mode='par', expected_ap1=dict(AP1), context={'expected_ap2': None},
                                        observed={'mask_compatible': True, 'ap1': dict(AP1), 'ap2_state': 0})

        assert result['observations_required'] == ['ap1_loaded_state']
        assert result['blockers'] == []


class TestFirstApplicationIdentity:
    @pytest.mark.parametrize('field', ('manufacturer', 'number', 'version'))
    def test_another_identity_blocks(self, field):
        actual = AP1 | {field: AP1[field] + 1}

        result = preliminaries(ap1=actual)

        assert result['blockers'] == ['ap1_identity_mismatch']
        assert result['decision'] == 'blocked'

    @pytest.mark.parametrize('value', (None, 'text', (), (('manufacturer', 100),), 5), ids=safe_id)
    def test_an_unreadable_identity_is_an_open_observation(self, value):
        result = preliminaries(ap1=thaw(value))

        assert result['observations_required'] == ['ap1_identity']
        assert result['blockers'] == []

    def test_an_identity_with_a_value_out_of_range_is_an_open_observation(self):
        result = preliminaries(ap1=AP1 | {'version': 256})

        assert result['observations_required'] == ['ap1_identity']

    def test_an_unobserved_identity_is_an_open_observation(self):
        result = evaluate_preliminaries(mode='par', expected_ap1=dict(AP1), context={'expected_ap2': None},
                                        observed={'mask_compatible': True, 'ap1_state': 1, 'ap2_state': 0})

        assert result['observations_required'] == ['ap1_identity']

    PATCH = {'options': {'LegacyPatchManufacturerIdInTaskSegment': 'true'}, 'expected_ap2': None}

    def test_the_legacy_patch_accepts_the_manufacturer_two(self):
        result = preliminaries(ap1=AP1 | {'manufacturer': 2}, context=self.PATCH)

        assert result['blockers'] == []
        assert result['decision'] == 'partial'

    @pytest.mark.parametrize('actual', (
        (('manufacturer', 3),), (('manufacturer', 2), ('number', 1)), (('manufacturer', 2), ('version', 9)),
        (('manufacturer', 1),)), ids=safe_id)
    def test_the_legacy_patch_accepts_nothing_else(self, actual):
        result = preliminaries(ap1=AP1 | dict(actual), context=self.PATCH)

        assert result['blockers'] == ['ap1_identity_mismatch']

    @pytest.mark.parametrize('value', ('false', 'True', '1', ''))
    def test_the_legacy_patch_needs_the_exact_option_value(self, value):
        context = {'options': {'LegacyPatchManufacturerIdInTaskSegment': value}, 'expected_ap2': None}

        result = preliminaries(ap1=AP1 | {'manufacturer': 2}, context=context)

        assert result['blockers'] == ['ap1_identity_mismatch']

    def test_the_legacy_patch_does_not_change_an_equal_identity(self):
        assert preliminaries(context=self.PATCH)['blockers'] == []

    def test_a_legacy_patch_for_another_expected_manufacturer_still_matches_two(self):
        result = preliminaries(expected_ap1=AP1 | {'manufacturer': 7}, ap1=AP1 | {'manufacturer': 2},
                               context=self.PATCH)

        assert result['blockers'] == []


class TestSecondApplicationNotExpected:
    """The product expects no second application (`expected_ap2` is None)."""

    def test_the_context_must_name_the_second_application(self):
        result = preliminaries(context={})

        assert result['observations_required'] == ['expected_ap2']

    def test_the_option_that_allows_a_mismatch_skips_every_check(self):
        context = {'options': {'LegacyAllowPartialDownloadIfAp2Mismatch': 'true'}}

        result = preliminaries(context=context, ap2_state=7, ap2_error='x')

        assert result['blockers'] == []
        assert result['observations_required'] == []
        assert result['warnings'] == []

    @pytest.mark.parametrize('value', ('false', 'True', '1', ''))
    def test_the_option_needs_the_exact_value(self, value):
        context = {'options': {'LegacyAllowPartialDownloadIfAp2Mismatch': value}}

        assert preliminaries(context=context)['observations_required'] == ['expected_ap2']

    def test_a_missing_second_application_is_clean(self):
        result = preliminaries(ap2_state=0)

        assert (result['blockers'], result['observations_required'], result['warnings']) == ([], [], [])

    def test_a_second_application_that_the_device_does_not_have_is_tolerated(self):
        result = preliminaries(ap2_error='DeviceManagementException', ap2_state=None)

        assert (result['blockers'], result['observations_required']) == ([], [])

    @pytest.mark.parametrize('error', ('TimeoutError', 'PropertyAccessError', 'devicemanagementexception', 'x'))
    def test_another_read_error_blocks(self, error):
        result = preliminaries(ap2_error=error)

        assert result['blockers'] == ['ap2_read_error']
        assert result['decision'] == 'blocked'

    @pytest.mark.parametrize('state', (None, -1, 256, '0', 0.0, True, False), ids=safe_id)
    def test_an_unreadable_state_is_an_open_observation(self, state):
        result = preliminaries(ap2_state=state)

        assert result['observations_required'] == ['ap2_loaded_state']

    def test_an_absent_state_is_an_open_observation(self):
        result = evaluate_preliminaries(mode='par', expected_ap1=dict(AP1), context={'expected_ap2': None},
                                        observed={'mask_compatible': True, 'ap1_state': 1, 'ap1': dict(AP1)})

        assert result['observations_required'] == ['ap2_loaded_state']

    def test_a_loaded_second_application_is_a_warning(self):
        result = preliminaries(ap2_state=1)

        assert result['warnings'] == ['unexpected_ap2_loaded']
        assert result['decision'] == 'partial'

    @pytest.mark.parametrize('state', (2, 3, 128, 255))
    def test_another_state_with_a_foreign_identity_blocks(self, state):
        result = preliminaries(ap2_state=state, ap2=dict(AP2))

        assert result['blockers'] == ['ap2_loaded_state']

    @pytest.mark.parametrize('state', (2, 255))
    def test_another_state_with_an_empty_identity_is_a_warning(self, state):
        result = preliminaries(ap2_state=state, ap2={'manufacturer': 0, 'number': 0, 'version': 0})

        assert result['warnings'] == ['ap2_state_with_empty_identity']
        assert result['blockers'] == []

    def test_one_non_zero_field_makes_the_identity_foreign(self):
        result = preliminaries(ap2_state=2, ap2={'manufacturer': 0, 'number': 0, 'version': 1})

        assert result['blockers'] == ['ap2_loaded_state']

    @pytest.mark.parametrize('identity', (
        None, 'text', (('manufacturer', 1),), (('manufacturer', 0), ('number', 0), ('version', 256))), ids=safe_id)
    def test_another_state_without_a_readable_identity_is_an_open_observation(self, identity):
        result = preliminaries(ap2_state=2, ap2=thaw(identity))

        assert result['observations_required'] == ['ap2_identity']

    def test_another_state_without_any_identity_is_an_open_observation(self):
        assert preliminaries(ap2_state=2)['observations_required'] == ['ap2_identity']


class TestSecondApplicationExpected:
    """The product expects a second application (`expected_ap2` is an identity)."""

    def check(self, **changes):
        return preliminaries(context={'expected_ap2': dict(AP2)}, **changes)

    def test_a_loaded_matching_second_application_is_clean(self):
        result = self.check(ap2_state=1, ap2=dict(AP2))

        assert (result['blockers'], result['observations_required'], result['warnings']) == ([], [], [])

    def test_a_read_error_blocks(self):
        result = self.check(ap2_error='DeviceManagementException')

        assert result['blockers'] == ['ap2_read_error']

    def test_a_read_error_blocks_even_with_a_loaded_state(self):
        assert self.check(ap2_error='x', ap2_state=1, ap2=dict(AP2))['blockers'] == ['ap2_read_error']

    @pytest.mark.parametrize('state', (None, -1, 256, '1', 1.0, True), ids=safe_id)
    def test_an_unreadable_state_is_an_open_observation(self, state):
        result = self.check(ap2_state=state, ap2=dict(AP2))

        assert result['observations_required'] == ['ap2_loaded_state']
        assert result['blockers'] == []

    @pytest.mark.parametrize('state', (0, 2, 255))
    def test_a_second_application_that_is_not_loaded_blocks(self, state):
        result = self.check(ap2_state=state, ap2=dict(AP2))

        assert result['blockers'] == ['ap2_loaded_state']

    @pytest.mark.parametrize('identity', (
        None, 'text', (('manufacturer', 100),), (('manufacturer', 100), ('number', 201), ('version', 256))),
        ids=safe_id)
    def test_a_loaded_second_application_without_readable_identity_is_an_open_observation(self, identity):
        assert self.check(ap2_state=1, ap2=thaw(identity))['observations_required'] == ['ap2_identity']

    @pytest.mark.parametrize('field', ('manufacturer', 'number', 'version'))
    def test_another_identity_blocks(self, field):
        result = self.check(ap2_state=1, ap2=AP2 | {field: AP2[field] + 1})

        assert result['blockers'] == ['ap2_identity_mismatch']

    @pytest.mark.parametrize('expected', (
        'text', (('manufacturer', 1), ('number', 2)), (('manufacturer', 1), ('number', 2), ('version', 256))),
        ids=safe_id)
    def test_an_invalid_expected_identity_is_refused(self, expected):
        value = dict(expected) if isinstance(expected, tuple) else expected

        with refused():
            preliminaries(context={'expected_ap2': value})

    def test_an_invalid_expected_identity_is_not_checked_when_the_mismatch_is_allowed(self):
        context = {'expected_ap2': 'text', 'options': {'LegacyAllowPartialDownloadIfAp2Mismatch': 'true'}}

        assert preliminaries(context=context)['decision'] == 'partial'


class TestDecision:
    """Blockers and open observations decide; a full download that prefers partial may fall back to a recompile."""

    def test_a_blocker_blocks_a_partial_download(self):
        assert preliminaries(ap1_state=0)['decision'] == 'blocked'

    def test_an_open_observation_blocks_a_partial_download(self):
        assert preliminaries(mask_compatible=None)['decision'] == 'blocked'

    def test_a_blocker_of_a_full_download_that_prefers_partial_asks_for_a_full_recompile(self):
        result = preliminaries(mode='full', prefer_partial=True, ap1_state=0)

        assert result['decision'] == 'full_recompile_required'
        assert result['blockers'] == ['ap1_loaded_state']

    def test_the_identity_mismatch_of_a_full_download_asks_for_a_full_recompile(self):
        result = preliminaries(mode='full', prefer_partial=True, ap1=AP1 | {'number': 1})

        assert result['decision'] == 'full_recompile_required'

    def test_a_partial_mode_never_asks_for_a_full_recompile(self):
        assert preliminaries(mode='par', prefer_partial=True, ap1_state=0)['decision'] == 'blocked'

    def test_an_open_observation_of_a_full_download_that_prefers_partial_blocks(self):
        result = preliminaries(mode='full', prefer_partial=True, ap1=None)

        assert result['decision'] == 'blocked'

    def test_a_blocker_together_with_an_open_observation_blocks(self):
        result = preliminaries(mode='full', prefer_partial=True, ap1_state=0, ap1=None)

        assert result['decision'] == 'blocked'

    def test_an_incompatible_mask_blocks_even_a_full_download_that_prefers_partial(self):
        result = preliminaries(mode='full', prefer_partial=True, mask_compatible=False)

        assert result['decision'] == 'blocked'

    def test_a_second_application_read_error_blocks_a_full_download_that_prefers_partial(self):
        result = preliminaries(mode='full', prefer_partial=True, ap2_error='TimeoutError')

        assert result['decision'] == 'blocked'

    def test_a_warning_alone_does_not_block(self):
        assert preliminaries(ap2_state=1)['decision'] == 'partial'

    def test_the_result_is_never_executable_or_written(self):
        for decision in (preliminaries(), preliminaries(ap1_state=0), preliminaries(mode='full')):
            assert decision['executable'] is False
            assert decision['written'] is False
