"""ETS control preparation: control variables, error policies, program identity, table counts, dynamic tables."""
import copy
import re

import pytest

from configuration.conftest import make_app, refused
from downloads.plan_products import ctrl, mask_xml, on_error, plan_app, procedure, resource
from knxplain.downloads.load_rules import (CONTROL_DEFAULTS, DYNAMIC_TABLE_BASES, _acknowledge_write,
                                           _system300_removal, identity_bytes, memory_write_option, normalize_controls,
                                           program_identity, resources)

DEFAULT_STATE = {'EnableSegmentWrite': True, 'EnableVerifyOnWriteDirect': False, 'EnableOptimisticWrite': True,
                 'EnableMemoryAutoVerify': None}
IDENTITY = 'ApplicationNumber="513" ApplicationVersion="7"'
PROGRAM = {'manufacturer': 0x83, 'number': 513, 'version': 7}


def op(name, attributes=None, **extra):
    return {'operation': name, 'attributes': dict(attributes or {}), 'effect': 'write', 'source': 'product', **extra}


def variable(name, value):
    return op('LdCtrlSetControlVariable', {'Name': name, 'Value': value})


def bare(**parts):
    """A product whose mask declares no resources."""
    return plan_app(masked=mask_xml(), **parts)


def run(operations, app=None, image=None, **options):
    return normalize_controls(app or bare(), image or {}, operations, **options)


class TestResources:
    def test_a_mask_without_a_configuration_has_no_resource_list(self):
        assert resources(plan_app(masked='<MaskVersion ManagementModel="Bcu2"/>')) is None

    def test_the_resources_of_the_configuration_are_listed(self):
        app = plan_app(masked=mask_xml(resources=[resource('A'), resource('B')]))

        assert [r.get('Name') for r in resources(app)] == ['A', 'B']

    def test_a_configuration_without_resources_gives_an_empty_list(self):
        assert resources(plan_app(masked='<MaskVersion><HawkConfigurationData/></MaskVersion>')) == []

    def test_a_legacy_configuration_is_ignored(self):
        legacy = ('<HawkConfigurationData LegacyVersion="1"><Resources>'
                  f'{resource("Old")}</Resources></HawkConfigurationData>')
        app = plan_app(masked=mask_xml(resources=[resource('New')], legacy=legacy))

        assert [r.get('Name') for r in resources(app)] == ['New']

    def test_only_a_legacy_configuration_leaves_no_resource_list(self):
        legacy = '<HawkConfigurationData LegacyVersion="1"/>'

        assert resources(plan_app(masked=f'<MaskVersion>{legacy}</MaskVersion>')) is None

    def test_two_current_configurations_are_refused(self):
        other = f'<HawkConfigurationData><Resources>{resource("Other")}</Resources></HawkConfigurationData>'

        with refused():
            resources(plan_app(masked=mask_xml(legacy=other)))


class TestIdentity:
    def test_the_identity_bytes_are_manufacturer_number_and_version(self):
        assert identity_bytes({'manufacturer': 0x0102, 'number': 0x0304, 'version': 5}) == bytes.fromhex('0102030405')

    def test_the_program_identity_comes_from_the_application(self):
        assert program_identity(bare(program=IDENTITY)) == PROGRAM

    def test_the_manufacturer_is_read_from_the_four_digits_after_the_prefix(self):
        app = bare(program=IDENTITY)
        app.id = 'M-1234_A-00B0-32-0B5E'

        assert program_identity(app)['manufacturer'] == 0x1234

    def test_the_manufacturer_ends_at_the_first_underscore(self):
        app = bare(program=IDENTITY)
        app.id = 'M-0102_A-00B0_32_0B5E'

        assert program_identity(app)['manufacturer'] == 0x102


class TestControlVariables:
    def test_a_plain_control_keeps_its_attributes_and_gets_the_default_state(self):
        original = op('LdCtrlWriteMem', {'Address': '1'})

        result, records = run([original])

        assert records == []
        assert result[0]['control_state'] == DEFAULT_STATE == CONTROL_DEFAULTS
        assert result[0]['source_operation_index'] == 0
        assert result[0]['attributes'] == {'Address': '1'}

    def test_the_attributes_of_the_input_stay_when_a_rule_changes_the_control(self):
        control = op('LdCtrlWriteProp', {'ObjIdx': '1', 'PropId': '53'})

        result, _ = run([control], make_app('MV-17B0'), {'tables': {'acknowledge_hex': 'a0'}})

        assert result[0]['attributes']['Count'] == '1'
        assert control['attributes'] == {'ObjIdx': '1', 'PropId': '53'}
        assert 'source_attributes' not in control

    def test_the_input_is_not_changed(self):
        original = [op('LdCtrlWriteMem', {'Address': '1'}), variable('EnableSegmentWrite', 'false')]
        before = copy.deepcopy(original)

        run(original)

        assert original == before

    @pytest.mark.parametrize(('value', 'expected'), [('true', True), ('1', True), ('false', False), ('0', False)])
    @pytest.mark.parametrize('name', sorted(DEFAULT_STATE))
    def test_a_control_variable_changes_the_state_of_the_later_controls(self, name, value, expected):
        result, records = run([variable(name, value), op('LdCtrlWriteMem')])

        assert [o['operation'] for o in result] == ['LdCtrlWriteMem']
        assert result[0]['control_state'] == {**DEFAULT_STATE, name: expected}
        assert records == [{'source_operation_index': 0, 'rule': 'ets_control_variable', 'name': name,
                            'value': expected}]

    def test_the_state_of_a_control_does_not_follow_later_changes(self):
        result, _ = run([op('LdCtrlWriteMem'), variable('EnableSegmentWrite', 'false'), op('LdCtrlWriteMem')])

        assert [o['control_state']['EnableSegmentWrite'] for o in result] == [True, False]
        assert [o['source_operation_index'] for o in result] == [0, 2]

    def test_the_variables_start_from_the_defaults_in_every_run(self):
        run([variable('EnableSegmentWrite', 'false')])

        assert run([op('LdCtrlWriteMem')])[0][0]['control_state'] == DEFAULT_STATE

    @pytest.mark.parametrize(('name', 'value'), [
        ('Unknown', 'true'), ('EnableSegmentWrite', 'yes'), ('EnableSegmentWrite', 'True'),
        ('EnableSegmentWrite', '2'), ('EnableSegmentWrite', ''), ('EnableSegmentWrite', None),
        (None, 'true'), ('', 'true')])
    def test_an_unknown_variable_or_a_value_that_is_no_truth_value_is_refused(self, name, value):
        attributes = {k: v for k, v in (('Name', name), ('Value', value)) if v is not None}

        with refused():
            run([op('LdCtrlSetControlVariable', attributes)])


class TestGroupObjectTableControl:
    def declared(self, *resources_):
        return plan_app(masked=mask_xml(resources=list(resources_)))

    @pytest.mark.parametrize('name', ['LdCtrlLoad', 'LdCtrlTaskSegment'])
    def test_the_control_of_an_absent_resource_is_removed_and_recorded(self, name):
        result, records = run([op('LdCtrlWriteMem'), op(name, {'LsmIdx': '5'})], self.declared())

        assert [o['operation'] for o in result] == ['LdCtrlWriteMem']
        assert records == [{'source_operation_index': 1, 'rule': 'ets_optional_group_object_control_absent',
                            'operation': name}]

    def test_a_resource_that_the_device_cannot_reach_remotely_counts_as_absent(self):
        app = self.declared(resource('GroupObjectTableLoadControl', 'local2'))

        assert run([op('LdCtrlLoad', {'LsmIdx': '5'})], app)[0] == []

    def test_a_resource_with_a_name_that_only_contains_remote_counts_as_absent(self):
        app = self.declared(resource('GroupObjectTableLoadControl', 'notremote'))

        assert run([op('LdCtrlLoad', {'LsmIdx': '5'})], app)[0] == []

    def test_the_controls_after_an_absent_one_are_still_prepared(self):
        result, records = run([op('LdCtrlLoad', {'LsmIdx': '5'}), op('LdCtrlWriteMem')], self.declared())

        assert [o['operation'] for o in result] == ['LdCtrlWriteMem']
        assert [r['source_operation_index'] for r in records] == [0]

    def test_a_resource_without_an_access_attribute_counts_as_absent(self):
        app = self.declared('<Resource Name="GroupObjectTableLoadControl"/>')

        assert run([op('LdCtrlLoad', {'LsmIdx': '5'})], app)[0] == []

    def test_a_resource_of_another_name_does_not_count(self):
        app = self.declared(resource('OtherLoadControl'))

        assert run([op('LdCtrlLoad', {'LsmIdx': '5'})], app)[0] == []

    @pytest.mark.parametrize('access', ['remote', 'local2 remote', 'remote local2'])
    def test_the_control_stays_when_the_remote_resource_is_declared(self, access):
        app = self.declared(resource('GroupObjectTableLoadControl', access))

        result, records = run([op('LdCtrlLoad', {'LsmIdx': '5'})], app)

        assert [o['operation'] for o in result] == ['LdCtrlLoad']
        assert records == []

    def test_a_second_remote_resource_makes_the_control_ambiguous(self):
        app = self.declared(resource('GroupObjectTableLoadControl'), resource('GroupObjectTableLoadControl'))

        with refused():
            run([op('LdCtrlLoad', {'LsmIdx': '5'})], app)

    @pytest.mark.parametrize(('name', 'attributes'), [
        ('LdCtrlLoad', {'LsmIdx': '4'}), ('LdCtrlLoad', {}), ('LdCtrlWriteMem', {'LsmIdx': '5'}),
        ('LdCtrlUnload', {'LsmIdx': '5'})])
    def test_other_controls_stay_without_the_resource(self, name, attributes):
        assert [o['operation'] for o in run([op(name, attributes)], self.declared())[0]] == [name]

    def test_a_mask_without_a_configuration_keeps_the_control(self):
        app = plan_app(masked='<MaskVersion ManagementModel="Bcu2"/>')

        assert [o['operation'] for o in run([op('LdCtrlLoad', {'LsmIdx': '5'})], app)[0]] == ['LdCtrlLoad']


class TestErrorPolicy:
    def with_handlers(self, *handlers, extra_static='', twice=False):
        control = ctrl('WriteMem', *handlers, Address='1', Size='1')
        app = plan_app(procedure(control, control if twice else ''), static=extra_static)
        return app, op('LdCtrlWriteMem', {'Address': '1', 'Size': '1'}, handlers=[
            {'operation': 'OnError', 'attributes': dict(_attributes(h))} for h in handlers])

    def test_ignore_handlers_become_an_error_policy_and_leave_the_handlers_as_source(self):
        app, control = self.with_handlers(on_error(Cause='CompareMismatch', Ignore='true'),
                                          on_error(Cause='ResourceNotFound', Ignore='false', MessageRef='m'))
        source = copy.deepcopy(control['handlers'])

        result, records = run([control], app)

        assert result[0]['error_policy'] == [{'Cause': 'CompareMismatch', 'Ignore': 'true'},
                                             {'Cause': 'ResourceNotFound', 'Ignore': 'false', 'MessageRef': 'm'}]
        assert result[0]['source_handlers'] == source
        assert 'handlers' not in result[0]
        assert records == []

    def test_the_control_of_a_resolved_object_type_is_found_by_its_source_target(self):
        app = plan_app(procedure(ctrl('WriteProp', on_error(Cause='CompareMismatch', Ignore='true'), ObjType='9',
                                      PropId='1')))
        control = op('LdCtrlWriteProp', {'ObjIdx': '2', 'PropId': '1'}, source_target={'ObjType': '9', 'PropId': '1'},
                     handlers=[{'operation': 'OnError', 'attributes': {'Cause': 'CompareMismatch', 'Ignore': 'true'}}])

        assert 'error_policy' in run([control], app)[0][0]

    def test_a_cause_that_occurs_twice_is_refused(self):
        app, control = self.with_handlers(on_error(Cause='CompareMismatch', Ignore='true'),
                                          on_error(Cause='CompareMismatch', Ignore='false'))

        with refused():
            run([control], app)

    @pytest.mark.parametrize('handler', [
        lambda: {'operation': 'Other', 'attributes': {'Cause': 'CompareMismatch', 'Ignore': 'true'}},
        lambda: {'operation': 'OnError', 'attributes': {'Cause': 'CompareMismatch'}},
        lambda: {'operation': 'OnError', 'attributes': {'Cause': 'CompareMismatch', 'Ignore': 'true', 'Extra': '1'}},
        lambda: {'operation': 'OnError', 'attributes': {'Cause': 'Other', 'Ignore': 'true'}},
        lambda: {'operation': 'OnError', 'attributes': {'Ignore': 'true'}},
        lambda: {'operation': 'OnError', 'attributes': {'Cause': 'CompareMismatch', 'Ignore': 'True'}},
    ])
    def test_a_handler_outside_the_known_form_keeps_all_handlers_open(self, handler):
        app = plan_app(procedure(ctrl('WriteMem', Address='1', Size='1')))
        control = op('LdCtrlWriteMem', {'Address': '1', 'Size': '1'}, handlers=[
            {'operation': 'OnError', 'attributes': {'Cause': 'ResourceNotFound', 'Ignore': 'true'}}, handler()])

        result, records = run([control], app)

        assert 'error_policy' not in result[0]
        assert len(result[0]['handlers']) == 2
        assert records == []

    def test_other_controls_of_the_product_do_not_make_the_source_ambiguous(self):
        handler = on_error(Cause='CompareMismatch', Ignore='true')
        app = plan_app(procedure(ctrl('WriteMem', handler, Address='1', Size='1'),
                                 ctrl('WriteMem', Address='2', Size='2'), ctrl('CompareMem', Address='1', Size='1')))
        control = op('LdCtrlWriteMem', {'Address': '1', 'Size': '1'}, handlers=[
            {'operation': 'OnError', 'attributes': {'Cause': 'CompareMismatch', 'Ignore': 'true'}}])

        assert 'error_policy' in run([control], app)[0][0]

    def test_a_control_that_the_product_holds_twice_is_not_a_unique_source(self):
        app, control = self.with_handlers(on_error(Cause='CompareMismatch', Ignore='true'), twice=True)

        assert 'error_policy' not in run([control], app)[0][0]

    def test_a_control_whose_handler_has_children_is_not_a_plain_source(self):
        app = plan_app(procedure(f'<LdCtrlWriteMem Address="1" Size="1"><OnError Cause="CompareMismatch" '
                                 f'Ignore="true"><Deep/></OnError></LdCtrlWriteMem>'))
        control = op('LdCtrlWriteMem', {'Address': '1', 'Size': '1'}, handlers=[
            {'operation': 'OnError', 'attributes': {'Cause': 'CompareMismatch', 'Ignore': 'true'}}])

        assert 'error_policy' not in run([control], app)[0][0]

    def test_a_control_that_the_product_does_not_hold_with_these_attributes_is_not_a_source(self):
        app = plan_app(procedure(ctrl('WriteMem', on_error(Cause='CompareMismatch', Ignore='true'), Address='2')))
        control = op('LdCtrlWriteMem', {'Address': '1'}, handlers=[
            {'operation': 'OnError', 'attributes': {'Cause': 'CompareMismatch', 'Ignore': 'true'}}])

        assert 'error_policy' not in run([control], app)[0][0]


class TestMessageOnlyHandlers:
    MESSAGES = '<Messages><Message Id="m1" Text="First"/><Message Id="m2"/><Message Id="dup" Text="a"/>' \
               '<Message Id="dup" Text="b"/></Messages>'

    def case(self, handlers, twice=False):
        control = ctrl('WriteMem', *(on_error(**h) for h in handlers), Address='1', Size='1')
        app = plan_app(procedure(control, control if twice else ''), static=self.MESSAGES)
        return app, op('LdCtrlWriteMem', {'Address': '1', 'Size': '1'}, handlers=[
            {'operation': 'OnError', 'attributes': dict(h)} for h in handlers])

    def test_handlers_with_only_a_message_become_error_messages_and_are_recorded(self):
        handlers = [{'Cause': 'ResourceNotFound', 'MessageRef': 'm1'}, {'Cause': 'CompareMismatch', 'MessageRef': 'm2'}]
        app, control = self.case(handlers)

        result, records = run([control], app)

        assert result[0]['error_messages'] == {'ResourceNotFound': {'reference': 'm1', 'text': 'First'},
                                               'CompareMismatch': {'reference': 'm2', 'text': ''}}
        assert [h['attributes'] for h in result[0]['source_handlers']] == handlers
        assert 'handlers' not in result[0]
        assert records == [{'source_operation_index': 0, 'rule': 'message_only_error_annotations'}]

    @pytest.mark.parametrize('second', [
        lambda: {'Cause': 'ResourceNotFound'}, lambda: {'Cause': 'ResourceNotFound', 'MessageRef': 'dup'},
        lambda: {'Cause': 'ResourceNotFound', 'MessageRef': 'missing'},
        lambda: {'Cause': 'Other', 'MessageRef': 'm1'}, lambda: {'MessageRef': 'm1'},
        lambda: {'Cause': 'ResourceNotFound', 'MessageRef': 'm1', 'Ignore': 'true'}])
    def test_one_handler_outside_the_form_leaves_all_handlers_open(self, second):
        app, control = self.case([{'Cause': 'CompareMismatch', 'MessageRef': 'm1'}, second()])

        result, records = run([control], app)

        assert 'error_messages' not in result[0]
        assert len(result[0]['handlers']) == 2
        assert records == []

    def test_a_handler_that_is_no_error_handler_leaves_the_handlers_open(self):
        app, control = self.case([{'Cause': 'CompareMismatch', 'MessageRef': 'm1'}])
        control['handlers'][0]['operation'] = 'Other'

        assert 'error_messages' not in run([control], app)[0][0]

    def test_a_control_that_the_product_holds_twice_leaves_the_handlers_open(self):
        app, control = self.case([{'Cause': 'CompareMismatch', 'MessageRef': 'm1'}], twice=True)

        assert 'error_messages' not in run([control], app)[0][0]

    def test_the_message_only_control_of_a_resolved_object_type_is_found_by_its_source_target(self):
        handler = {'Cause': 'ResourceNotFound', 'MessageRef': 'm1'}
        app = plan_app(procedure(ctrl('WriteProp', on_error(**handler), ObjType='9', PropId='1')),
                       static=self.MESSAGES)
        control = op('LdCtrlWriteProp', {'ObjIdx': '2', 'PropId': '1'},
                     source_target={'ObjType': '9', 'PropId': '1'},
                     handlers=[{'operation': 'OnError', 'attributes': dict(handler)}])

        assert 'error_messages' in run([control], app)[0][0]

    def test_other_controls_of_the_product_do_not_make_the_message_source_ambiguous(self):
        handler = {'Cause': 'ResourceNotFound', 'MessageRef': 'm1'}
        app = plan_app(procedure(ctrl('WriteMem', on_error(**handler), Address='1', Size='1'),
                                 ctrl('WriteMem', Address='2', Size='2'), ctrl('CompareMem', Address='1', Size='1')),
                       static=self.MESSAGES)
        control = op('LdCtrlWriteMem', {'Address': '1', 'Size': '1'},
                     handlers=[{'operation': 'OnError', 'attributes': dict(handler)}])

        assert 'error_messages' in run([control], app)[0][0]

    def test_an_empty_handler_list_stays_as_it_is(self):
        control = op('LdCtrlWriteMem', handlers=[])

        result, records = run([control])

        assert result[0]['handlers'] == []
        assert records == []


def _attributes(handler):
    """Attribute dictionary of a handler element built by `on_error`."""
    return dict(re.findall(r'(\w+)="([^"]*)"', handler))


def program_app(*resources_, **parts):
    return plan_app(masked=mask_xml(resources=list(resources_)), program=IDENTITY, **parts)


def identity_resource(name, *, reference='3', prop='13', space='SystemProperty', length='5', start='0',
                      access='remote'):
    return resource(name, access, space=space, reference_to=reference, prop=prop, start=start, flavour=None,
                    length=length)


class TestPropertyComparisonRecipe:
    @pytest.mark.parametrize(('pid', 'size'), [(12, 2), (13, 5), (78, 6)])
    def test_the_recipe_is_cut_to_the_size_of_the_property_for_each_element(self, pid, size):
        control = op('LdCtrlCompareProp', {'PropId': str(pid), 'Count': '2'}, inline_data_hex='ab' * 40)

        result, _ = run([control])

        assert result[0]['prepared_data_hex'] == 'ab' * size * 2

    def test_the_count_defaults_to_one_element(self):
        control = op('LdCtrlCompareProp', {'PropId': '78'}, inline_data_hex='ab' * 40)

        assert run([control])[0][0]['prepared_data_hex'] == 'ab' * 6

    def test_a_recipe_of_exactly_the_size_is_complete(self):
        control = op('LdCtrlCompareProp', {'PropId': '13'}, inline_data_hex='01' * 5)

        assert run([control])[0][0]['prepared_data_hex'] == '01' * 5

    def test_a_recipe_that_is_one_byte_short_is_refused(self):
        with refused():
            run([op('LdCtrlCompareProp', {'PropId': '13'}, inline_data_hex='01' * 4)])

    def test_the_mask_is_cut_to_the_same_size(self):
        control = op('LdCtrlCompareProp', {'PropId': '13', 'Mask': 'ff00ff00ff00'}, inline_data_hex='01' * 5)

        assert run([control])[0][0]['prepared_mask_hex'] == 'ff00ff00ff'

    def test_a_mask_of_exactly_the_size_is_complete(self):
        control = op('LdCtrlCompareProp', {'PropId': '13', 'Mask': 'ff00ff00ff'}, inline_data_hex='01' * 5)

        assert run([control])[0][0]['prepared_mask_hex'] == 'ff00ff00ff'

    def test_a_mask_that_is_one_byte_short_is_refused(self):
        with refused():
            run([op('LdCtrlCompareProp', {'PropId': '13', 'Mask': 'ff00ff00'}, inline_data_hex='01' * 5)])

    def test_an_empty_mask_is_no_mask(self):
        control = op('LdCtrlCompareProp', {'PropId': '13', 'Mask': ''}, inline_data_hex='01' * 5)

        assert 'prepared_mask_hex' not in run([control])[0][0]

    def test_without_a_mask_no_mask_is_prepared(self):
        control = op('LdCtrlCompareProp', {'PropId': '13'}, inline_data_hex='01' * 5)

        assert 'prepared_mask_hex' not in run([control])[0][0]

    @pytest.mark.parametrize(('name', 'pid'), [('LdCtrlCompareProp', 14), ('LdCtrlWriteProp', 13),
                                               ('LdCtrlWriteProp', 12)])
    def test_other_properties_and_writes_are_not_prepared_here(self, name, pid):
        control = op(name, {'PropId': str(pid)}, inline_data_hex='01' * 8)

        assert 'prepared_data_hex' not in run([control])[0][0]

    def test_a_comparison_without_recipe_data_is_left_alone(self):
        assert 'prepared_data_hex' not in run([op('LdCtrlCompareProp', {'PropId': '13'})])[0][0]


class TestProgramIdentity:
    def write(self, attributes=None, raw='ff' * 7, **extra):
        return op('LdCtrlWriteProp', {'ObjIdx': '3', 'PropId': '13', **(attributes or {})}, inline_data_hex=raw,
                  **extra)

    def test_the_recipe_gets_the_identity_of_the_program_and_keeps_its_rest(self):
        app = program_app(identity_resource('ApplicationId'))

        result, records = run([self.write()], app)

        assert result[0]['prepared_data_hex'] == '0083' '0201' '07' 'ffff'
        assert records == [{'source_operation_index': 0, 'rule': 'ets_program_identity_resource',
                            'recipe_hex': 'ff' * 7, 'prepared_hex': '0083020107ffff'}]

    def test_the_identity_of_the_second_program_comes_from_the_product_context(self):
        app = program_app(identity_resource('PeiprogId', reference='4'))
        app.download_program_context = {'expected_ap2': {'manufacturer': 1, 'number': 2, 'version': 3}}

        result, _ = run([self.write({'ObjIdx': '4'})], app)

        assert result[0]['prepared_data_hex'] == '0001' '0002' '03' 'ffff'

    def test_a_product_without_second_program_sends_zeros(self):
        app = program_app(identity_resource('PeiprogId', reference='4'))
        app.download_program_context = {'expected_ap2': None}

        assert run([self.write({'ObjIdx': '4'})], app)[0][0]['prepared_data_hex'] == '00' * 5 + 'ffff'

    def test_an_unknown_second_program_is_not_replaced(self):
        app = program_app(identity_resource('PeiprogId', reference='4'))

        assert 'prepared_data_hex' not in run([self.write({'ObjIdx': '4'})], app)[0][0]

    def test_a_mask_without_application_id_resource_does_not_replace_the_identity(self):
        app = program_app(identity_resource('Other'))

        assert 'prepared_data_hex' not in run([self.write()], app)[0][0]

    def test_a_resource_in_the_space_by_object_type_matches_the_type_of_the_control(self):
        app = program_app(identity_resource('ApplicationId', space='SystemPropertyByObjectType', reference='3'))
        control = op('LdCtrlWriteProp', {'ObjIdx': '9', 'PropId': '13'}, inline_data_hex='ff' * 5,
                     source_target={'ObjType': '3', 'PropId': '13'})

        assert run([control], app)[0][0]['prepared_data_hex'] == '0083020107'

    def test_the_type_of_the_attributes_is_used_when_the_control_has_no_source_target(self):
        app = program_app(identity_resource('ApplicationId', space='SystemPropertyByObjectType', reference='3'))
        control = op('LdCtrlWriteProp', {'ObjType': '3', 'PropId': '13'}, inline_data_hex='ff' * 5)

        assert run([control], app)[0][0]['prepared_data_hex'] == '0083020107'

    def test_a_resource_in_another_space_never_matches(self):
        app = program_app(identity_resource('ApplicationId', space='StandardMemory', reference='3'))

        assert 'prepared_data_hex' not in run([self.write()], app)[0][0]
        assert 'prepared_data_hex' not in run([self.write({'ObjType': '3'})], app)[0][0]

    @pytest.mark.parametrize('resource_', [
        identity_resource('ApplicationId', reference='4'), identity_resource('ApplicationId', prop='14'),
        identity_resource('ApplicationId', access='local1'), identity_resource('ApplicationId', length='4'),
        identity_resource('ApplicationId', start='1'),
        resource('ApplicationId', 'remote', space='SystemProperty', reference_to='3', prop='13', start='0'),
        resource('ApplicationId', 'remote', length='5')])
    def test_a_resource_that_does_not_describe_this_write_leaves_the_recipe_as_it_is(self, resource_):
        assert 'prepared_data_hex' not in run([self.write()], program_app(resource_))[0][0]

    @pytest.mark.parametrize('first', [
        identity_resource('ApplicationId', access='local1'), identity_resource('ApplicationId', length='4'),
        identity_resource('Other'), identity_resource('ApplicationId', start='1'),
        '<Resource Name="ApplicationId"><Location AddressSpace="SystemProperty" InterfaceObjectRef="3" '
        'PropertyID="13" StartAddress="0"/><ResourceType Length="5"/></Resource>'])
    def test_a_resource_that_does_not_match_does_not_hide_the_one_after_it(self, first):
        app = program_app(first, identity_resource('ApplicationId'))

        assert run([self.write()], app)[0][0]['prepared_data_hex'] == '0083020107ffff'

    def test_a_resource_without_a_location_does_not_hide_the_one_after_it(self):
        app = program_app('<Resource Name="ApplicationId" Access="remote"><ResourceType Length="5"/></Resource>',
                          identity_resource('ApplicationId'))

        assert 'prepared_data_hex' in run([self.write()], app)[0][0]

    def test_a_resource_without_a_type_does_not_hide_the_one_after_it(self):
        app = program_app('<Resource Name="ApplicationId" Access="remote"><Location AddressSpace="SystemProperty" '
                          'InterfaceObjectRef="3" PropertyID="13"/></Resource>', identity_resource('ApplicationId'))

        assert 'prepared_data_hex' in run([self.write()], app)[0][0]

    def test_a_missing_start_address_counts_as_zero(self):
        location = '<Location AddressSpace="SystemProperty" InterfaceObjectRef="3" PropertyID="13"/>'
        app = program_app(f'<Resource Name="ApplicationId" Access="remote">{location}<ResourceType Length="5"/>'
                          '</Resource>')

        assert 'prepared_data_hex' in run([self.write()], app)[0][0]

    @pytest.mark.parametrize('attributes', [(('Count', '2'),), (('StartElement', '2'),),
                                            (('Count', '2'), ('StartElement', '2'))])
    def test_only_a_write_of_the_first_single_element_is_replaced(self, attributes):
        app = program_app(identity_resource('ApplicationId'))

        assert 'prepared_data_hex' not in run([self.write(dict(attributes))], app)[0][0]

    def test_an_explicit_first_single_element_is_replaced(self):
        app = program_app(identity_resource('ApplicationId'))

        assert 'prepared_data_hex' in run([self.write({'Count': '1', 'StartElement': '1'})], app)[0][0]

    def test_a_comparison_is_not_replaced(self):
        app = program_app(identity_resource('ApplicationId'))
        control = op('LdCtrlCompareProp', {'ObjIdx': '3', 'PropId': '1'}, inline_data_hex='ff' * 7)

        assert 'prepared_data_hex' not in run([control], app)[0][0]

    def test_two_resources_for_one_write_are_refused(self):
        app = program_app(identity_resource('ApplicationId'), identity_resource('ApplicationId'))

        with refused():
            run([self.write()], app)

    def test_a_recipe_of_five_bytes_is_complete_and_four_bytes_are_refused(self):
        app = program_app(identity_resource('ApplicationId'))

        assert run([self.write(raw='ff' * 5)], app)[0][0]['prepared_data_hex'] == '0083020107'
        with refused():
            run([self.write(raw='ff' * 4)], app)

    def test_a_mask_without_configuration_replaces_nothing(self):
        app = plan_app(masked='<MaskVersion ManagementModel="Bcu2"/>', program=IDENTITY)

        assert 'prepared_data_hex' not in run([self.write()], app)[0][0]


class TestSystem300:
    COUNTS = {'address': 2, 'association': 3, 'objects': 2}

    @pytest.mark.parametrize(('object_type', 'pid', 'table'), [(1, 23, 'address'), (2, 23, 'association'),
                                                                (9, 51, 'objects')])
    def test_the_write_of_an_empty_table_is_removed(self, object_type, pid, table):
        control = op('LdCtrlWriteProp', {'ObjType': str(object_type), 'PropId': str(pid)})

        record = _system300_removal(control, {**self.COUNTS, table: 0}, False)

        assert record == {'rule': 'ets_system300_empty_table', 'object_type': object_type, 'property_id': pid}

    @pytest.mark.parametrize(('object_type', 'pid'), [(1, 23), (2, 23), (9, 51), (1, 51), (9, 23)])
    def test_the_write_of_a_table_with_elements_stays(self, object_type, pid):
        control = op('LdCtrlWriteProp', {'ObjType': str(object_type), 'PropId': str(pid)})

        assert _system300_removal(control, self.COUNTS, False) is None
        assert control['attributes'] == {'ObjType': str(object_type), 'PropId': str(pid)}

    def test_the_type_of_a_resolved_reference_decides(self):
        control = op('LdCtrlWriteProp', {'ObjIdx': '5', 'PropId': '23'}, source_target={'ObjType': '1'})

        assert _system300_removal(control, {'address': 0}, False)['rule'] == 'ets_system300_empty_table'

    def test_a_missing_table_count_is_no_empty_table(self):
        control = op('LdCtrlWriteProp', {'ObjType': '1', 'PropId': '23'})

        assert _system300_removal(control, {}, False) is None

    @pytest.mark.parametrize('control', [
        lambda: op('LdCtrlWriteMem', {'ObjType': '1', 'PropId': '23'}),
        lambda: op('LdCtrlWriteProp', {'PropId': '23'}), lambda: op('LdCtrlWriteProp', {'ObjType': '1'})])
    def test_a_control_that_is_no_table_write_is_not_touched(self, control):
        assert _system300_removal(control(), {'address': 0}, False) is None

    @pytest.mark.parametrize(('partial', 'counts'), [(False, 2), (True, 0), (True, None), (False, None)])
    def test_the_object_table_property_is_removed_without_a_partial_load_of_objects(self, partial, counts):
        control = op('LdCtrlWriteProp', {'ObjType': '9', 'PropId': '52'})

        record = _system300_removal(control, {} if counts is None else {'objects': counts}, partial)

        assert record == {'rule': 'ets_system300_partial_object_table', 'object_type': 9, 'property_id': 52}

    def test_the_object_table_property_of_a_partial_load_gets_the_count_of_the_objects(self):
        control = op('LdCtrlWriteProp', {'ObjType': '9', 'PropId': '52', 'Count': '1'})

        assert _system300_removal(control, {'objects': 3}, True) is None
        assert control['attributes']['Count'] == '3'
        assert control['source_attributes'] == {'ObjType': '9', 'PropId': '52', 'Count': '1'}

    def test_the_empty_object_table_is_removed_before_the_partial_rule(self):
        control = op('LdCtrlWriteProp', {'ObjType': '9', 'PropId': '51'})

        assert _system300_removal(control, {'objects': 0}, True)['rule'] == 'ets_system300_empty_table'


def system300_image(address='08010802', association='01010203', objects='009c00010001' * 2, layout='property_compact'):
    return {'tables': {'layout': layout, 'address_hex': address, 'association_hex': association},
            'group_object_table': {'data_hex': objects}}


class TestSystem300Image:
    def app(self):
        return make_app('MV-0300-01000001000000000000')

    def table_write(self, object_type, pid):
        return op('LdCtrlWriteProp', {'ObjType': str(object_type), 'PropId': str(pid)})

    def test_an_empty_address_table_of_the_image_removes_its_write(self):
        image = system300_image(address='')

        result, records = run([self.table_write(1, 23), self.table_write(2, 23)], self.app(), image)

        assert [o['attributes']['ObjType'] for o in result] == ['2']
        assert records == [{'source_operation_index': 0, 'rule': 'ets_system300_empty_table', 'object_type': 1,
                            'property_id': 23}]

    def test_a_table_with_elements_keeps_its_write(self):
        result, records = run([self.table_write(1, 23), self.table_write(9, 51)], self.app(), system300_image())

        assert len(result) == 2
        assert records == []

    def test_the_association_entries_have_two_bytes_in_the_compact_layout(self):
        image = system300_image(association='01010203')

        control = self.table_write(2, 23)
        assert len(run([control], self.app(), image)[0]) == 1
        assert len(run([control], self.app(), system300_image(association='', layout='property_compact'))[0]) == 0

    def test_the_association_entries_have_four_bytes_in_the_wide_layout(self):
        image = system300_image(association='0101' '0000', layout='property')

        assert run([self.table_write(2, 23)], self.app(), image)[1] == []

    def test_a_two_byte_association_is_an_incomplete_entry_in_the_wide_layout_only(self):
        control = self.table_write(2, 23)

        assert len(run([control], self.app(), system300_image(association='0101'))[0]) == 1
        with pytest.raises(ValueError):
            run([control], self.app(), system300_image(association='0101', layout='property'))

    def test_an_empty_association_table_of_the_wide_layout_removes_its_write(self):
        image = system300_image(association='', layout='property')

        assert run([self.table_write(2, 23)], self.app(), image)[0] == []

    def test_a_partial_load_gets_the_object_count_of_the_image(self):
        control = self.table_write(9, 52)

        result, _ = run([control], self.app(), system300_image(), partial_parameters=True)

        assert result[0]['attributes']['Count'] == '2'

    def test_a_full_load_removes_the_object_table_property(self):
        result, records = run([self.table_write(9, 52)], self.app(), system300_image())

        assert result == []
        assert records[0]['rule'] == 'ets_system300_partial_object_table'

    @pytest.mark.parametrize('image', [
        lambda: {}, lambda: {'tables': {}}, lambda: system300_image(layout='memory'),
        lambda: {'tables': system300_image()['tables'], 'group_object_table': {}},
        lambda: {'tables': system300_image()['tables'], 'group_object_table': None}])
    def test_an_image_without_complete_tables_has_no_counts_and_removes_only_the_partial_property(self, image):
        result, records = run([self.table_write(1, 23), self.table_write(9, 52)], self.app(), image())

        assert [o['attributes']['ObjType'] for o in result] == ['1']
        assert [r['rule'] for r in records] == ['ets_system300_partial_object_table']

    def test_another_formatter_does_not_remove_table_writes(self):
        app = make_app('MV-0020')

        assert len(run([self.table_write(1, 23), self.table_write(9, 52)], app, system300_image(address=''))[0]) == 2


class TestAcknowledgeTable:
    TARGET = (1, 53)

    def app(self):
        return make_app('MV-17B0')

    def write(self, index=1, pid=53, name='LdCtrlWriteProp'):
        return op(name, {'ObjIdx': str(index), 'PropId': str(pid)})

    def test_the_count_of_the_acknowledge_write_is_the_size_of_the_captured_bitfield(self):
        control = self.write()

        assert _acknowledge_write(control, self.TARGET, b'\x01\x02\x03') is None
        assert control['attributes']['Count'] == '3'
        assert control['prepared_data_hex'] == '010203'
        assert control['source_attributes'] == {'ObjIdx': '1', 'PropId': '53'}

    def test_an_empty_bitfield_removes_the_control(self):
        control = self.write()

        assert _acknowledge_write(control, self.TARGET, b'') == {
            'rule': 'ets_system_b_acknowledge_removed', 'object_index': 1, 'property_id': 53}
        assert 'Count' not in control['attributes']

    @pytest.mark.parametrize('make', [
        lambda: op('LdCtrlWriteMem', {'ObjIdx': '1', 'PropId': '53'}),
        lambda: op('LdCtrlWriteProp', {'ObjIdx': '2', 'PropId': '53'}),
        lambda: op('LdCtrlWriteProp', {'ObjIdx': '1', 'PropId': '54'}),
        lambda: op('LdCtrlWriteProp', {'ObjIdx': '1'}), lambda: op('LdCtrlWriteProp', {'PropId': '53'}),
        lambda: op('LdCtrlWriteProp', {})])
    def test_another_control_is_not_touched(self, make):
        control = make()
        before = copy.deepcopy(control)

        assert _acknowledge_write(control, self.TARGET, b'\x01') is None
        assert control == before

    def test_the_image_bitfield_sets_the_write_of_the_acknowledge_table(self):
        image = {'tables': {'acknowledge_hex': 'a0ff'}}

        result, records = run([self.write(), self.write(1, 54)], self.app(), image)

        assert [(o['attributes'].get('Count'), o.get('prepared_data_hex')) for o in result] == [
            ('2', 'a0ff'), (None, None)]
        assert records == []

    def test_an_empty_bitfield_of_the_image_removes_the_write_and_records_it(self):
        result, records = run([self.write()], self.app(), {'tables': {'acknowledge_hex': ''}})

        assert result == []
        assert records == [{'source_operation_index': 0, 'rule': 'ets_system_b_acknowledge_removed',
                            'object_index': 1, 'property_id': 53}]

    @pytest.mark.parametrize('image', [{}, {'tables': {}}, {'tables': None}, {'tables': {'address_hex': '00'}}])
    def test_an_image_without_a_bitfield_leaves_the_write_alone(self, image):
        assert run([self.write()], self.app(), image)[0][0]['attributes'] == {'ObjIdx': '1', 'PropId': '53'}

    def test_a_mask_without_an_acknowledge_resource_leaves_the_write_alone(self):
        app = make_app('MV-07B0')

        assert 'Count' not in run([self.write()], app, {'tables': {'acknowledge_hex': 'a0'}})[0][0]['attributes']

    def test_another_formatter_leaves_the_write_alone(self):
        app = make_app('MV-0020')

        assert 'Count' not in run([self.write()], app, {'tables': {'acknowledge_hex': 'a0'}})[0][0]['attributes']

    def test_the_system_300_rule_comes_first(self):
        control = self.write()

        assert run([control], make_app('MV-0300-01000001000000000000'), {'tables': {'acknowledge_hex': ''}})[1] == []


BASE = DYNAMIC_TABLE_BASES['System2']
NOT_VERIFIED = 'The reservation of the dynamic tables is not verified.'
USED_UP = 'The reservation of the dynamic tables is used up.'
NOT_UNIQUE = 'The allocation of the dynamic tables is not unique.'
INVALID_TABLE = 'The captured address table is invalid.'
NO_MATCH = 'The addresses or sizes of the captured tables do not match the expected layout.'


def segment(index, address, size, hex_size=None):
    return {'object_index': index, 'address': address, 'size': size, 'data_hex': '00' * (size if hex_size is None
                                                                                          else hex_size)}


def allocation(ref, address, size, mem='3', seg='0'):
    return op('LdCtrlAbsSegment', {'LsmIdx': ref, 'Address': str(address), 'Size': str(size), 'MemType': mem,
                                   'SegType': seg})


def dynamic_app(model='Bcu2', mask='MV-0020', value='true'):
    return plan_app(masked=mask_xml(model=model), mask=mask, program=f'DynamicTableManagement="{value}"')


def dynamic_image(base=BASE, count=3, first=0x20, second=0x40):
    """Image for allocations of `first` bytes at `base` and `second` bytes behind them, for an address table of
    `count` entries: the captured address table is `3 + 2 * (count - 1)` bytes long."""
    size = 3 + 2 * (count - 1)
    end = base + first + second
    return {'tables': {'address_hex': bytes([count]).hex() + '00' * (2 * count)},
            'table_segments': [segment(1, base, size), segment(2, base + size, end - base - size)]}


def dynamic_ops(base=BASE, first=0x20, second=0x40):
    return [allocation('1', base, first), allocation('2', base + first, second),
            op('LdCtrlTaskSegment', {'LsmIdx': '2', 'Address': '1'}), op('LdCtrlTaskSegment', {'LsmIdx': '1'})]


class TestDynamicTables:
    def test_the_allocations_follow_the_captured_tables_of_system_2(self):
        result, records = run(dynamic_ops(), dynamic_app(), dynamic_image())

        first, second, task_two, task_one = result
        assert first['attributes'] == {'LsmIdx': '1', 'Address': str(BASE), 'Size': '7', 'MemType': '3',
                                       'SegType': '0'}
        assert first['source_attributes']['Size'] == str(0x20)
        assert second['attributes']['Address'] == str(BASE + 7)
        assert second['attributes']['Size'] == str(0x60 - 7)
        assert second['source_attributes']['Address'] == str(BASE + 0x20)
        assert task_two['attributes']['Address'] == str(BASE + 7)
        assert task_two['source_attributes'] == {'LsmIdx': '2', 'Address': '1'}
        assert 'source_attributes' not in task_one
        assert records == [
            {'source_operation_index': 0, 'rule': 'ets_system2_dynamic_table', 'address': BASE, 'size': 7},
            {'source_operation_index': 1, 'rule': 'ets_system2_dynamic_table', 'address': BASE + 7, 'size': 0x59}]

    def test_the_allocations_follow_the_captured_tables_of_system_7(self):
        base = DYNAMIC_TABLE_BASES['System7']
        app = dynamic_app('BimM112', 'MV-0701')

        result, records = run(dynamic_ops(base), app, dynamic_image(base))

        assert result[0]['attributes']['Address'] == str(base)
        assert [r['rule'] for r in records] == ['ets_system7_dynamic_table'] * 2

    def test_a_product_without_dynamic_table_management_is_not_adjusted(self):
        before = dynamic_ops()

        result, records = run(before, dynamic_app(value='false'), dynamic_image())

        assert [o['attributes'] for o in result] == [o['attributes'] for o in before]
        assert records == []

    def test_system_1_has_no_adjustment(self):
        app = dynamic_app('Bcu1', 'MV-0010')

        result, records = run(dynamic_ops(), app, {})

        assert len(result) == 4
        assert records == []

    def test_without_allocations_nothing_is_checked_or_changed(self):
        result, records = run([op('LdCtrlWriteMem', {'Address': '1'})], dynamic_app(), {})

        assert len(result) == 1
        assert records == []

    def test_one_allocation_without_the_other_is_refused(self):
        with refused() as caught:
            run(dynamic_ops()[:1], dynamic_app(), dynamic_image())

        assert caught.value.args[0].source == NOT_UNIQUE

    def test_an_allocation_that_occurs_twice_is_refused(self):
        with refused() as caught:
            run([*dynamic_ops(), allocation('1', BASE, 0x20)], dynamic_app(), dynamic_image())

        assert caught.value.args[0].source == NOT_UNIQUE

    @pytest.mark.parametrize('changed', [
        lambda o: o[0]['attributes'].update(Address=str(BASE + 1)),
        lambda o: (o[0]['attributes'].update(Address=str(BASE + 1)),
                   o[1]['attributes'].update(Address=str(BASE + 0x21))),
        lambda o: o[1]['attributes'].update(Address=str(BASE + 0x21)),
        lambda o: o[1]['attributes'].update(Address=str(BASE + 0x1f)),
        lambda o: o[0]['attributes'].update(MemType='2'),
        lambda o: o[1]['attributes'].update(MemType='2'),
        lambda o: o[0]['attributes'].update(SegType='1'),
        lambda o: o[1]['attributes'].update(SegType='1'),
        lambda o: o[0]['attributes'].pop('MemType'),
        lambda o: o[1]['attributes'].pop('SegType')])
    def test_a_reservation_that_is_not_the_expected_one_is_refused(self, changed):
        operations = dynamic_ops()
        changed(operations)

        with refused() as caught:
            run(operations, dynamic_app(), dynamic_image())

        assert caught.value.args[0].source == NOT_VERIFIED

    @pytest.mark.parametrize('address_hex', ['', '00', '0300', '03' + '00' * 5, '03' + '00' * 7, 'zz'])
    def test_a_captured_address_table_that_is_not_complete_is_refused(self, address_hex):
        image = dynamic_image()
        image['tables'] = {'address_hex': address_hex}

        with pytest.raises(ValueError) as caught:
            run(dynamic_ops(), dynamic_app(), image)

        if address_hex != 'zz':
            assert caught.value.args[0].source == INVALID_TABLE

    def test_a_missing_address_table_is_refused(self):
        with refused() as caught:
            run(dynamic_ops(), dynamic_app(), {'table_segments': dynamic_image()['table_segments']})

        assert caught.value.args[0].source == INVALID_TABLE

    def test_an_address_table_of_one_entry_is_valid(self):
        result, _ = run(dynamic_ops(), dynamic_app(), dynamic_image(count=1))

        assert result[0]['attributes']['Size'] == '3'

    def test_an_address_table_of_255_entries_is_valid(self):
        result, _ = run(dynamic_ops(first=0x200), dynamic_app(), dynamic_image(count=255, first=0x200))

        assert result[0]['attributes']['Size'] == str(3 + 2 * 254)

    @pytest.mark.parametrize(('first', 'second', 'valid'), [(0x20, 0x40, True), (7, 1, True), (3, 5, True),
                                                            (6, 1, False), (7, 0, False), (3, 3, False)])
    def test_the_second_reservation_must_keep_room_behind_the_address_table(self, first, second, valid):
        operations, image = dynamic_ops(first=first, second=second), dynamic_image(first=first, second=second)
        image['table_segments'] = [segment(1, BASE, 7), segment(2, BASE + 7, max(1, first + second - 7))]

        if valid:
            run(operations, dynamic_app(), image)
        else:
            with refused() as caught:
                run(operations, dynamic_app(), image)
            assert caught.value.args[0].source == USED_UP

    def test_the_reservation_may_end_at_the_end_of_the_address_space(self):
        base = DYNAMIC_TABLE_BASES['System7']
        second = 65536 - base - 0x20
        image = dynamic_image(base, second=second)

        result, _ = run(dynamic_ops(base, second=second), dynamic_app('BimM112', 'MV-0701'), image)

        assert result[1]['attributes']['Size'] == str(65536 - base - 7)

    def test_a_reservation_beyond_the_address_space_is_refused(self):
        base = DYNAMIC_TABLE_BASES['System7']
        second = 65536 - base - 0x20 + 1

        with refused() as caught:
            run(dynamic_ops(base, second=second), dynamic_app('BimM112', 'MV-0701'), dynamic_image(base, second=second))

        assert caught.value.args[0].source == USED_UP

    @pytest.mark.parametrize('segments', [
        lambda: [], lambda: [segment(1, BASE, 7)], lambda: [segment(2, BASE + 7, 0x59)],
        lambda: [segment(1, BASE, 7), segment(1, BASE, 7), segment(2, BASE + 7, 0x59)],
        lambda: [segment(1, BASE + 1, 7), segment(2, BASE + 7, 0x59)],
        lambda: [segment(1, BASE, 8), segment(2, BASE + 7, 0x59)],
        lambda: [segment(1, BASE, 7, 6), segment(2, BASE + 7, 0x59)],
        lambda: [segment(1, BASE, 7, 8), segment(2, BASE + 7, 0x59)],
        lambda: [segment(1, BASE, 7), segment(2, BASE + 8, 0x59)],
        lambda: [segment(1, BASE, 7), segment(2, BASE + 7, 0x58)],
        lambda: [segment(1, BASE, 7), segment(2, BASE + 7, 0x59, 0x58)],
        lambda: [segment(1, BASE, 7), segment(2, BASE + 7, 0x59, 0x5a)]])
    def test_captured_tables_that_do_not_match_the_layout_are_refused(self, segments):
        image = dynamic_image()
        image['table_segments'] = segments()

        with refused() as caught:
            run(dynamic_ops(), dynamic_app(), image)

        assert caught.value.args[0].source == NO_MATCH

    def test_the_tables_of_the_source_snapshot_are_used_when_the_image_holds_none(self):
        image = {'source_snapshot': dynamic_image()}

        result, records = run(dynamic_ops(), dynamic_app(), image)

        assert result[0]['attributes']['Size'] == '7'
        assert len(records) == 2

    def test_the_segments_of_the_image_win_over_those_of_the_source_snapshot(self):
        image = {**dynamic_image(), 'source_snapshot': {'tables': {'address_hex': ''}, 'table_segments': []}}

        assert len(run(dynamic_ops(), dynamic_app(), image)[1]) == 2

    def test_an_image_without_any_table_segments_is_refused(self):
        with refused() as caught:
            run(dynamic_ops(), dynamic_app(), {'tables': dynamic_image()['tables']})

        assert caught.value.args[0].source == NO_MATCH


class TestMemoryWriteOption:
    @pytest.mark.parametrize('auto', [None, True, False])
    def test_no_verification_writes_plain(self, auto):
        controls = {**CONTROL_DEFAULTS, 'EnableMemoryAutoVerify': auto}

        assert memory_write_option(controls, verify=False, supports_verify_mode=True) == 0

    @pytest.mark.parametrize(('auto', 'supported', 'expected'), [
        (True, False, 3), (True, True, 3), (False, True, 2), (False, False, 2), (None, True, 3), (None, False, 2)])
    def test_the_auto_verify_variable_or_the_device_selects_the_verify_mode(self, auto, supported, expected):
        controls = {**CONTROL_DEFAULTS, 'EnableMemoryAutoVerify': auto}

        assert memory_write_option(controls, verify=True, supports_verify_mode=supported) == expected

    @pytest.mark.parametrize(('relative', 'space'), [(True, 0), (False, 3), (False, 'SystemProperty'), (True, 3)])
    def test_relative_memory_and_the_property_spaces_never_write_optimistically(self, relative, space):
        assert memory_write_option(CONTROL_DEFAULTS, verify=True, address_space=space, relative=relative) == 1

    @pytest.mark.parametrize(('optimistic', 'expected'), [(True, 2), (False, 1)])
    def test_the_optimistic_variable_decides_for_standard_memory(self, optimistic, expected):
        controls = {**CONTROL_DEFAULTS, 'EnableOptimisticWrite': optimistic}

        assert memory_write_option(controls, verify=True, address_space=1) == expected

    def test_the_verify_mode_wins_over_the_space_and_the_relative_form(self):
        controls = {**CONTROL_DEFAULTS, 'EnableMemoryAutoVerify': True}

        assert memory_write_option(controls, verify=True, address_space=3, relative=True) == 3

    def test_the_defaults_write_optimistically_to_standard_memory(self):
        assert memory_write_option(CONTROL_DEFAULTS, verify=True) == 2
