"""Offline execution preview: the operating case, the session evidence and the size of what a download would write."""
import copy

import pytest

from downloads.test_system_b import mcb
from knxplain.downloads.contracts import execution_preview
from knxplain.transport.apdu import APDUError

SNAPSHOT = {'mask': '0x07B0', 'program': {'manufacturer': 0x0083, 'number': 0x0B5E, 'version': 0x0B}}
IDENTITY = '07b0' '0083' '0b5e' '0b'
NEW_PROGRAM = '07b0' '0001' '0002' '03'


def session(identity=IDENTITY, **changes):
    values = {'identity_hex': identity, 'connection_epoch': 3, 'route_evidence_digest': 'abc',
              'load_states': {'1': 1, '2': 1}}
    return values | changes


def restore_image(**changes):
    return {'source_snapshot': copy.deepcopy(SNAPSHOT), 'mask_version': 0x07B0, 'bound_load_plan': {'operations': []}
            } | changes


def project_image(**changes):
    return {'source_snapshot': None, 'generation_mode': 'product_project', 'mask_version': 0x07B0,
            'bound_load_plan': {'operations': []}} | changes


def blockers_of(image, **arguments):
    return execution_preview(image, **arguments)['blockers']


def relative_write(*bindings, index=0):
    return {'operation': 'LdCtrlWriteRelMem', 'index': index, 'image_bindings': list(bindings)}


def memory_write(*bindings, index=0):
    return {'operation': 'LdCtrlWriteMem', 'index': index, 'image_bindings': list(bindings)}


def property_write(data=None, count=None, **extra):
    request = {'object_index': 3, 'property_id': 60, 'start_index': 1}
    if count is not None:
        request['count'] = count
    op = {'operation': 'LdCtrlWriteProp', 'index': 0, 'attributes': {}, 'property_request': request}
    if data is not None:
        op['inline_data_hex'] = data
    return op | extra


def preview_of(*operations, **plan):
    image = restore_image(bound_load_plan={'operations': list(operations)} | plan)
    return execution_preview(image, session=session())


class TestRestore:
    def test_a_verified_capture_and_a_complete_session_have_no_blockers(self):
        result = execution_preview(restore_image(), session=session())

        assert result['blockers'] == [] and result['offline_preconditions_complete'] is True

    def test_a_restore_is_the_default_operating_case(self):
        assert execution_preview(restore_image(), session=session())['operating_case'] == 'restore'

    def test_a_restore_needs_no_qualified_execution_profile(self):
        assert 'qualified_execution_profile_required' not in blockers_of(restore_image(), session=session())

    def test_a_restore_without_capture_is_blocked(self):
        assert blockers_of(restore_image(source_snapshot=None), session=session()) == ['verified_capture_required']

    @pytest.mark.parametrize('capture', [None, {}])
    def test_an_empty_capture_is_no_capture(self, capture):
        assert 'verified_capture_required' in blockers_of(restore_image(source_snapshot=capture),
                                                          session=session())

    def test_an_image_without_capture_key_is_blocked(self):
        image = restore_image()
        del image['source_snapshot']

        assert 'verified_capture_required' in blockers_of(image, session=session())

    def test_the_identity_of_the_device_must_equal_the_one_of_the_capture(self):
        assert blockers_of(restore_image(), session=session(IDENTITY[:-2] + '0c')) == ['source_identity_changed']

    @pytest.mark.parametrize('identity', ['07b1' '0083' '0b5e' '0b', '07b0' '0084' '0b5e' '0b',
                                          '07b0' '0083' '0b5f' '0b', '07b0' '0083' '0b5e' '0c'])
    def test_every_part_of_the_identity_is_compared(self, identity):
        assert blockers_of(restore_image(), session=session(identity)) == ['source_identity_changed']

    def test_the_identity_is_compared_in_lower_case_hex(self):
        assert blockers_of(restore_image(), session=session(IDENTITY.upper())) == ['source_identity_changed']

    def test_without_a_capture_the_identity_is_not_compared(self):
        blockers = blockers_of(restore_image(source_snapshot=None), session=session('00' * 7))

        assert blockers == ['verified_capture_required']

    def test_a_restore_does_not_check_the_length_of_the_identity(self):
        assert blockers_of(restore_image(source_snapshot=None), session=session('00')) == ['verified_capture_required']

    def test_a_restore_ignores_the_mask_version_of_the_image(self):
        assert blockers_of(restore_image(mask_version=0x0701), session=session()) == []

    def test_a_restore_ignores_a_previous_identity(self):
        assert blockers_of(restore_image(), session=session(previous_identity_hex='00')) == []


class TestSessionEvidence:
    def test_an_empty_session_lists_every_missing_piece_in_order(self):
        blockers = blockers_of(restore_image(source_snapshot=None, blockers=[{'code': 'x'}],
                                             bound_load_plan={'operations': [], 'blockers': [{'code': 'y'}]}))

        assert blockers == ['verified_capture_required', 'image_prerequisites_unresolved', 'fresh_identity_required',
                            'session_epoch_required', 'route_evidence_required', 'loaded_states_required',
                            'load_recipe_prerequisites_unresolved']

    def test_a_missing_session_is_an_empty_session(self):
        assert blockers_of(restore_image()) == blockers_of(restore_image(), session={})

    def test_a_missing_identity_needs_a_fresh_one(self):
        assert blockers_of(restore_image(), session=session(None)) == ['fresh_identity_required']

    @pytest.mark.parametrize('epoch', [None, 0, '', False])
    def test_a_missing_connection_epoch_is_blocked(self, epoch):
        assert blockers_of(restore_image(), session=session(connection_epoch=epoch)) == ['session_epoch_required']

    def test_the_first_connection_epoch_counts(self):
        assert blockers_of(restore_image(), session=session(connection_epoch=1)) == []

    @pytest.mark.parametrize('digest', [None, '', 0])
    def test_missing_route_evidence_is_blocked(self, digest):
        assert blockers_of(restore_image(), session=session(route_evidence_digest=digest)) == \
            ['route_evidence_required']

    def test_a_route_flag_is_no_route_evidence(self):
        result = execution_preview(restore_image(), session=session(route_evidence_digest=None, route_verified=True))

        assert result['blockers'] == ['route_evidence_required'] and result['live_route_verified'] is False

    def test_an_empty_load_state_is_blocked(self):
        assert blockers_of(restore_image(), session=session(load_states={})) == ['loaded_states_required']

    def test_a_session_without_load_states_is_blocked(self):
        data = session()
        del data['load_states']

        assert blockers_of(restore_image(), session=data) == ['loaded_states_required']

    @pytest.mark.parametrize('states', [{'1': 0}, {'1': 1, '2': 0}, {'1': 2}, {'1': '1'}, {'1': True}, {'1': 1.0},
                                        {'1': None}], ids=repr)
    def test_a_restore_needs_every_state_to_be_loaded(self, states):
        assert blockers_of(restore_image(), session=session(load_states=states)) == ['loaded_states_required']

    @pytest.mark.parametrize('session_data', [['x'], 'x', 5, ('a',)])
    def test_a_session_that_is_no_dict_is_refused(self, session_data):
        with pytest.raises(APDUError):
            execution_preview(restore_image(), session=session_data)

    @pytest.mark.parametrize('session_data', [[], '', 0, None])
    def test_an_empty_session_value_is_an_empty_session(self, session_data):
        assert execution_preview(restore_image(), session=session_data)['session']['connection_epoch'] is None

    @pytest.mark.parametrize('states', [[1], '11', (1,), 5, None])
    def test_load_states_that_are_no_dict_are_refused(self, states):
        with pytest.raises(APDUError):
            execution_preview(restore_image(), session=session(load_states=states))

    def test_an_unknown_operating_case_is_refused(self):
        with pytest.raises(APDUError):
            execution_preview(restore_image(), operating_case='update', session=session())

    def test_the_image_prerequisites_are_listed_when_the_image_has_blockers(self):
        assert blockers_of(restore_image(blockers=[{'code': 'x'}]), session=session()) == \
            ['image_prerequisites_unresolved']

    def test_an_empty_blocker_list_of_the_image_is_no_blocker(self):
        assert blockers_of(restore_image(blockers=[]), session=session()) == []


class TestApduCapacity:
    def test_the_default_capacity_is_reported(self):
        capacity = execution_preview(restore_image(), session=session())['session']['apdu_capacity']

        assert capacity == {'request_limit': 16, 'response_limit': 16}

    def test_the_capacity_of_the_session_is_reported(self):
        data = session(apdu_capacity={'request_limit': 30, 'response_limit': 40})

        capacity = execution_preview(restore_image(), session=data)['session']['apdu_capacity']

        assert capacity == {'request_limit': 30, 'response_limit': 40}

    @pytest.mark.parametrize('capacity', [{'request_limit': 1}, {'response_limit': 256}, {'request_limit': '16'},
                                          {'other': 1}], ids=repr)
    def test_an_invalid_capacity_is_refused(self, capacity):
        with pytest.raises((APDUError, TypeError)):
            execution_preview(restore_image(), session=session(apdu_capacity=capacity))

    def test_the_session_evidence_is_reported(self):
        result = execution_preview(restore_image(), session=session(connection_epoch=7, route_evidence_digest='d1'))

        assert (result['session']['connection_epoch'], result['session']['route_evidence_digest']) == (7, 'd1')


class TestFirstProgramming:
    def preview(self, image=None, **changes):
        data = session(NEW_PROGRAM, load_states={'1': 0, '2': 0}) | changes
        return execution_preview(image or project_image(), operating_case='first_programming', session=data)

    def test_a_clean_session_still_lacks_the_qualified_execution_profile(self):
        result = self.preview()

        assert result['blockers'] == ['qualified_execution_profile_required']
        assert result['offline_preconditions_complete'] is False

    def test_the_device_must_be_unloaded(self):
        result = self.preview()

        assert result['required_initial_state'] == 'Unloaded'

    @pytest.mark.parametrize('states', [{'1': 1}, {'1': 0, '2': 1}, {}, {'1': False}, {'1': '0'}], ids=repr)
    def test_loaded_states_are_blocked(self, states):
        assert 'unloaded_states_required' in self.preview(load_states=states)['blockers']

    def test_a_first_programming_needs_an_image_of_the_product_project(self):
        image = project_image(generation_mode='capture')

        assert 'explicit_product_project_image_required' in self.preview(image)['blockers']

    def test_an_image_without_generation_mode_is_no_project_image(self):
        image = project_image()
        del image['generation_mode']

        assert 'explicit_product_project_image_required' in self.preview(image)['blockers']

    def test_a_capture_is_not_required(self):
        assert 'verified_capture_required' not in self.preview()['blockers']

    def test_the_identity_of_the_target_must_have_seven_bytes(self):
        for identity in ('07b0' '0083' '0b5e', NEW_PROGRAM + '00'):
            with pytest.raises(APDUError):
                self.preview(identity_hex=identity)

    def test_the_target_mask_must_be_the_mask_of_the_image(self):
        assert 'target_mask_incompatible' in self.preview(identity_hex='07b1' + NEW_PROGRAM[4:])['blockers']

    def test_the_mask_of_the_target_is_read_big_endian(self):
        image = project_image(mask_version=0xB007)

        assert 'target_mask_incompatible' in self.preview(image)['blockers']

    def test_a_matching_mask_is_compatible(self):
        assert 'target_mask_incompatible' not in self.preview()['blockers']

    def test_an_image_without_a_mask_version_is_incompatible(self):
        image = project_image()
        del image['mask_version']

        assert 'target_mask_incompatible' in self.preview(image)['blockers']

    def test_an_identity_that_is_no_hex_is_refused(self):
        with pytest.raises(ValueError):
            self.preview(identity_hex='zz' * 7)

    def test_a_previous_identity_is_not_required(self):
        assert 'explicit_previous_application_identity_required' not in self.preview()['blockers']

    def test_without_an_identity_only_a_fresh_one_is_missing(self):
        blockers = self.preview(identity_hex=None)['blockers']

        assert 'fresh_identity_required' in blockers and 'target_mask_incompatible' not in blockers


class TestApplicationChange:
    def preview(self, **changes):
        data = session(NEW_PROGRAM, load_states={'1': 1}, previous_identity_hex=NEW_PROGRAM) | changes
        return execution_preview(project_image(), operating_case='application_change', session=data)

    def test_a_complete_session_lacks_only_the_qualified_execution_profile(self):
        assert self.preview()['blockers'] == ['qualified_execution_profile_required']

    def test_the_device_must_be_loaded(self):
        result = self.preview()

        assert result['required_initial_state'] == 'Loaded'
        assert 'loaded_states_required' in self.preview(load_states={'1': 0})['blockers']

    def test_a_different_previous_identity_is_blocked(self):
        assert 'explicit_previous_application_identity_required' in self.preview(
            previous_identity_hex='07b0' '0001' '0002' '04')['blockers']

    def test_a_missing_previous_identity_is_blocked(self):
        assert 'explicit_previous_application_identity_required' in self.preview(previous_identity_hex=None)['blockers']

    def test_a_missing_identity_is_blocked_twice_over(self):
        blockers = self.preview(identity_hex=None, previous_identity_hex=None)['blockers']

        assert 'fresh_identity_required' in blockers
        assert 'explicit_previous_application_identity_required' in blockers

    def test_the_blockers_come_in_the_order_of_the_checks(self):
        blockers = self.preview(connection_epoch=None, previous_identity_hex=None,
                                load_states={})['blockers']

        assert blockers == ['session_epoch_required', 'loaded_states_required',
                            'explicit_previous_application_identity_required', 'qualified_execution_profile_required']

    def test_it_needs_an_image_of_the_product_project(self):
        data = session(NEW_PROGRAM, previous_identity_hex=NEW_PROGRAM)

        blockers = execution_preview(restore_image(), operating_case='application_change', session=data)['blockers']

        assert 'explicit_product_project_image_required' in blockers


class TestPlanSelection:
    def test_the_bound_plan_wins_over_the_load_plan(self):
        image = restore_image(bound_load_plan={'operations': [], 'mode': 'bound'}, load_plan={'mode': 'plain'})

        assert execution_preview(image, session=session())['scope']['download_mode'] == 'bound'

    def test_the_load_plan_serves_without_a_bound_plan(self):
        image = restore_image(load_plan={'operations': [{'operation': 'LdCtrlConnect'}], 'mode': 'plain'})
        del image['bound_load_plan']

        scope = execution_preview(image, session=session())['scope']

        assert (scope['download_mode'], scope['operation_count']) == ('plain', 1)

    def test_an_image_without_plan_has_an_empty_one(self):
        image = restore_image()
        del image['bound_load_plan']

        result = execution_preview(image, session=session())

        assert result['scope']['operation_count'] == 0 and result['blockers'] == []

    def test_the_download_mode_defaults_to_full(self):
        assert preview_of()['scope']['download_mode'] == 'full'

    def test_open_blockers_of_the_plan_block_the_preview(self):
        result = preview_of(blockers=[{'code': 'x'}])

        assert result['blockers'] == ['load_recipe_prerequisites_unresolved']

    def test_a_plan_without_blockers_is_fine(self):
        assert preview_of(blockers=[])['blockers'] == []


class TestScope:
    def test_the_operation_count_is_the_length_of_the_plan(self):
        ops = [{'operation': 'LdCtrlConnect'}, {'operation': 'LdCtrlDelay'}, {'operation': 'LdCtrlDisconnect'}]

        assert preview_of(*ops)['scope']['operation_count'] == 3

    def test_an_empty_plan_has_an_empty_scope(self):
        assert preview_of()['scope'] == {'download_mode': 'full', 'operation_count': 0, 'relative_bytes': 0,
                                         'property_payload_bytes': 0, 'state_control_operations': 0,
                                         'absolute_bytes': 0}

    def test_relative_and_absolute_bytes_are_counted_apart(self):
        scope = preview_of(relative_write({'size': 5}), memory_write({'size': 3}, {'size': 2}))['scope']

        assert (scope['relative_bytes'], scope['absolute_bytes']) == (5, 5)

    def test_the_bytes_of_several_writes_add_up(self):
        scope = preview_of(relative_write({'size': 5}, index=0), relative_write({'size': 2}, index=1),
                           memory_write({'size': 3}, index=2), memory_write({'size': 7}, index=3))['scope']

        assert (scope['relative_bytes'], scope['absolute_bytes']) == (7, 10)

    def test_only_bytes_with_a_nonzero_write_mask_count(self):
        scope = preview_of(relative_write({'size': 4, 'write_mask_hex': 'ff00ff00'}))['scope']

        assert scope['relative_bytes'] == 2

    def test_a_partial_mask_byte_counts_as_one_byte(self):
        scope = preview_of(memory_write({'size': 3, 'write_mask_hex': '0f01f0'}))['scope']

        assert scope['absolute_bytes'] == 3

    def test_the_masks_of_several_bindings_add_up(self):
        scope = preview_of(memory_write({'size': 2, 'write_mask_hex': 'ff00'},
                                        {'size': 2, 'write_mask_hex': '00ff'}, {'size': 1}))['scope']

        assert scope['absolute_bytes'] == 3

    def test_a_write_without_bindings_counts_nothing(self):
        scope = preview_of({'operation': 'LdCtrlWriteMem'}, {'operation': 'LdCtrlWriteRelMem'})['scope']

        assert (scope['relative_bytes'], scope['absolute_bytes']) == (0, 0)

    def test_other_operations_do_not_count_as_writes(self):
        op = {'operation': 'LdCtrlCompareMem', 'image_bindings': [{'size': 4}]}

        scope = preview_of(op)['scope']

        assert (scope['relative_bytes'], scope['absolute_bytes']) == (0, 0)

    def test_absolute_transfers_add_to_the_absolute_bytes(self):
        scope = preview_of(memory_write({'size': 1}),
                           absolute_transfers=[{'size': 4, 'write_mask_hex': '0f0f0000'}, {'size': 2}])['scope']

        assert scope['absolute_bytes'] == 1 + 2 + 2

    def test_a_property_write_counts_its_payload(self):
        assert preview_of(property_write('1122'))['scope']['property_payload_bytes'] == 2

    def test_a_property_write_with_elements_counts_the_elements_that_are_written(self):
        op = property_write('11223344', count=2, write_mask_hex='ff000000')

        assert preview_of(op)['scope']['property_payload_bytes'] == 2

    def test_all_elements_count_without_a_mask(self):
        assert preview_of(property_write('11223344', count=2))['scope']['property_payload_bytes'] == 4

    def test_an_element_counts_once_even_if_all_its_bytes_are_written(self):
        op = property_write('112233445566', count=3, write_mask_hex='ffff' '0000' '00ff')

        assert preview_of(op)['scope']['property_payload_bytes'] == 4

    def test_the_prepared_data_wins_over_the_inline_data(self):
        op = property_write('1122', prepared_data_hex='11223344')

        assert preview_of(op)['scope']['property_payload_bytes'] == 4

    def test_several_property_writes_add_up(self):
        scope = preview_of(property_write('1122'), property_write('33', count=1))['scope']

        assert scope['property_payload_bytes'] == 3

    @pytest.mark.parametrize('op', [
        property_write(), property_write('1122', count=0), property_write('112233', count=2),
        property_write('1122', count='1'), property_write('1122', count=True), property_write('1122', count=-1),
        property_write('1122', write_mask_hex='ff')], ids=range(7))
    def test_a_property_payload_that_cannot_be_sized_blocks_the_preview(self, op):
        result = preview_of(op)

        assert result['blockers'] == ['property_payload_unresolved']
        assert result['scope']['property_payload_bytes'] is None
        assert result['offline_preconditions_complete'] is False

    def test_the_blocker_is_listed_once_for_several_unresolved_writes(self):
        result = preview_of(property_write(), property_write(), property_write('1122', count=0))

        assert result['blockers'] == ['property_payload_unresolved']

    def test_an_unresolved_write_hides_the_total_of_the_others(self):
        scope = preview_of(property_write('1122'), property_write())['scope']

        assert scope['property_payload_bytes'] is None

    def test_an_unresolved_write_does_not_stop_the_other_scopes(self):
        scope = preview_of(property_write(), memory_write({'size': 3}))['scope']

        assert scope['absolute_bytes'] == 3

    def test_an_empty_payload_counts_no_bytes(self):
        result = preview_of(property_write('', count=1))

        assert result['scope']['property_payload_bytes'] == 0 and result['blockers'] == []

    def test_the_count_defaults_to_one_element(self):
        assert preview_of(property_write('1122'))['scope']['property_payload_bytes'] == 2

    def test_a_request_without_the_count_defaults_to_one_element(self):
        op = property_write('1122')
        op['property_request'] = {'object_index': 3}

        assert preview_of(op)['scope']['property_payload_bytes'] == 2

    def test_one_element_of_an_odd_width_is_counted_whole(self):
        op = property_write('112233')
        op['property_request'] = {'object_index': 3}

        assert preview_of(op)['scope']['property_payload_bytes'] == 3

    def test_a_write_without_property_request_counts_one_element(self):
        op = property_write('112233')
        del op['property_request']

        result = preview_of(op)

        assert result['scope']['property_payload_bytes'] == 3 and result['blockers'] == []

    def test_the_state_control_operations_are_counted(self):
        ops = [{'operation': 'LdCtrlLoad', 'load_event': {}}, {'operation': 'LdCtrlUnload', 'load_event': {}},
               {'operation': 'LdCtrlTaskPtr', 'prepared_load_event': {}},
               {'operation': 'LdCtrlConnect'}, {'operation': 'LdCtrlDelay'}, {'operation': 'LdCtrlRestart'},
               {'operation': 'LdCtrlLoadCompleted', 'load_event': {}, 'prepared_load_event': {}}]

        assert preview_of(*ops)['scope']['state_control_operations'] == 4

    def test_the_source_plan_is_not_changed(self):
        image = restore_image(bound_load_plan={'operations': [property_write('1122'), memory_write({'size': 2})]})
        before = copy.deepcopy(image)

        execution_preview(image, session=session())

        assert image == before


class TestMcbRecipes:
    recipe = mcb(100) + b'\xaa\xbb'

    def contract(self, owner='device_on_loaded'):
        return {'mcb_crc_owner': owner, 'properties': {(3, 27): {'pdt': 24, 'width': 8}}}

    def image(self):
        op = property_write(self.recipe.hex(), count=1)
        op['property_request']['property_id'] = 27
        op['index'] = 1
        return restore_image(bound_load_plan={'operations': [
            {'operation': 'LdCtrlRelSegment', 'index': 0, 'attributes': {'LsmIdx': '3', 'Size': '100'}}, op]})

    def test_the_device_generates_the_crc_so_the_wire_data_is_the_prefix_of_the_recipe(self):
        scope = execution_preview(self.image(), session=session(), contract=self.contract())['scope']

        assert scope['property_payload_bytes'] == 8

    @pytest.mark.parametrize('contract', [None, {}, {'properties': {}}, {'mcb_crc_owner': 'host'}], ids=repr)
    def test_without_that_owner_the_recipe_is_sized_as_it_is(self, contract):
        scope = execution_preview(self.image(), session=session(), contract=contract)['scope']

        assert scope['property_payload_bytes'] == 10

    def test_the_owner_alone_does_not_prepare_a_contract_that_is_empty(self):
        scope = execution_preview(self.image(), session=session(), contract=self.contract('other'))['scope']

        assert scope['property_payload_bytes'] == 10

    def test_a_recipe_that_cannot_be_prepared_is_an_error(self):
        contract = self.contract() | {'properties': {}}

        with pytest.raises(ValueError):
            execution_preview(self.image(), session=session(), contract=contract)


class TestFixedStatements:
    def test_the_preview_never_grants_authority(self):
        result = execution_preview(restore_image(), session=session())

        assert (result['live_route_verified'], result['hardware_qualified'], result['write_authorized']) == \
            (False, False, False)

    def test_the_completion_rules_are_fixed(self):
        result = execution_preview(restore_image(), session=session())

        assert result['completion'] == {'identity_recheck': True, 'readback': True, 'write_retry': False,
                                        'loaded_state_required': True}

    def test_the_result_names_the_required_initial_state_of_a_restore(self):
        assert execution_preview(restore_image(), session=session())['required_initial_state'] == 'Loaded'

    def test_the_preview_is_complete_only_without_blockers(self):
        assert execution_preview(restore_image(), session={})['offline_preconditions_complete'] is False
