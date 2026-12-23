"""Captured absolute bytes bound to the load data phase of an offline load program."""
import copy

import pytest

from configuration.conftest import APP, make_app, refused
from downloads.resource_images import MEMORY_MASK, absolute_segment, load_plan, op, relative_app
from knxplain.downloads.absolute import bind_absolute_transfers

ADDRESS_SEGMENT, ASSOCIATION_SEGMENT, APPLICATION_SEGMENT = f'{APP}_AS-A', f'{APP}_AS-B', f'{APP}_AS-C'
# Address table 278..335, association table 336..383, application 384..447
SPLIT_CODE = (f'<AbsoluteSegment Id="{ADDRESS_SEGMENT}" Address="278" Size="58"/>'
              f'<AbsoluteSegment Id="{ASSOCIATION_SEGMENT}" Address="336" Size="48"/>'
              f'<AbsoluteSegment Id="{APPLICATION_SEGMENT}" Address="384" Size="64"/>')
SPLIT_TABLES = (f'<AddressTable CodeSegment="{ADDRESS_SEGMENT}" MaxEntries="8"/>'
                f'<AssociationTable CodeSegment="{ASSOCIATION_SEGMENT}" MaxEntries="8"/>')
CURRENT = 'ets6.4.8718.0'


def split_app(mask=MEMORY_MASK):
    return make_app(mask, code=SPLIT_CODE, tables=SPLIT_TABLES, object_table=f'CodeSegment="{APPLICATION_SEGMENT}"')


def load(lsm, **extra):
    return op('LdCtrlLoad', {'LsmIdx': str(lsm)}, **extra)


def allocate(lsm, address, size, *, memtype='3', **extra):
    return op('LdCtrlAbsSegment', {'LsmIdx': str(lsm), 'Address': str(address), 'Size': str(size),
                                   'MemType': memtype}, **extra)


def complete(lsm):
    return op('LdCtrlLoadCompleted', {'LsmIdx': str(lsm)})


def program(*operations, blockers=(), **fields):
    return load_plan(*operations, blockers=blockers) | fields


def application_image(*segments, **fields):
    return {'segments': [dict(s) for s in segments], **fields}


def bind(plan, *segments, app=None, **fields):
    return bind_absolute_transfers(app or split_app(), application_image(*segments, **fields), plan)


def application_load(address=384, size=4):
    return program(load(3), allocate(3, address, size), complete(3))


def controls_of(*, segment_write=True, auto=None, optimistic=True):
    """The control state of a recipe step: all three controls that the write option reads."""
    return {'EnableSegmentWrite': segment_write, 'EnableMemoryAutoVerify': auto, 'EnableOptimisticWrite': optimistic}


def codes(result):
    return [(b['code'], b['index']) for b in result['blockers']]


class TestApplicability:
    @pytest.mark.parametrize('app', [relative_app, lambda: split_app('MV-0010')])
    def test_a_device_without_memory_tables_or_without_load_state_machines_keeps_its_plan(self, app):
        plan = application_load()

        result = bind_absolute_transfers(app(), application_image(absolute_segment(384, bytes(4))), plan)

        assert result == plan | {'absolute_transfers': []}
        assert 'resource_binding_complete' not in result and 'absolute_transfers' not in plan

    def test_the_plan_of_the_caller_stays_unchanged(self):
        plan = application_load()
        before = copy.deepcopy(plan)

        bind(plan, absolute_segment(384, bytes(4)))

        assert plan == before

    def test_a_plan_without_load_operations_gets_no_transfers_and_is_complete(self):
        result = bind(program(op('LdCtrlDelay', {'MilliSeconds': '5'})))

        assert result['absolute_transfers'] == [] and result['resource_binding_complete'] is True


class TestTransfer:
    def test_the_captured_bytes_are_bound_to_the_allocation_before_load_completed(self):
        segment = absolute_segment(384, bytes([1, 2, 3, 4]), id='app')

        result = bind(application_load(), segment)

        assert result['absolute_transfers'] == [{
            'allocation_index': 1, 'before_operation': 2, 'lsm_index': 3, 'address': 384, 'size': 4,
            'data_hex': '01020304', 'sha256': segment['sha256'], 'source_segment_ids': ['app'],
            'readback_required': True}]
        assert result['bindings'] == [{'index': 1, 'rule': 'captured_absolute_load_data',
                                       'before_operation': 2, 'bytes': 4}]
        assert result['resource_binding_complete'] is True

    def test_the_transfer_sits_before_the_operation_that_completes_this_load(self):
        plan = program(load(3), allocate(3, 384, 2), op('LdCtrlDelay', {'MilliSeconds': '1'}), complete(3))

        result = bind(plan, absolute_segment(384, bytes(2)))

        assert result['absolute_transfers'][0]['before_operation'] == 3

    def test_a_segment_without_kind_counts_as_absolute_and_a_relative_one_does_not(self):
        plain = {k: v for k, v in absolute_segment(384, bytes(4), id='plain').items() if k != 'kind'}
        relative = dict(absolute_segment(384, bytes(4), id='rel'), kind='relative')

        assert bind(application_load(), plain)['absolute_transfers'][0]['source_segment_ids'] == ['plain']
        assert codes(bind(application_load(), relative)) == [('absolute_transfer_source_missing', 1)]

    def test_a_larger_source_gives_only_the_bytes_of_the_allocation(self):
        segment = absolute_segment(380, bytes(range(12)))

        result = bind(application_load(386, 4), segment)

        assert result['absolute_transfers'][0]['data_hex'] == '06070809'
        assert result['absolute_transfers'][0]['address'] == 386

    def test_adjacent_sources_are_joined_in_the_order_of_their_address(self):
        late = absolute_segment(388, b'\x05\x06', id='late')
        early = absolute_segment(384, b'\xf1\xf2\xf3\xf4', id='early')

        result = bind(application_load(size=6), late, early)

        assert result['absolute_transfers'][0]['data_hex'] == 'f1f2f3f40506'
        assert result['absolute_transfers'][0]['source_segment_ids'] == ['early', 'late']

    @pytest.mark.parametrize('segments', [
        lambda: (absolute_segment(385, bytes(3)),),
        lambda: (absolute_segment(384, bytes(1)), absolute_segment(386, bytes(2))),
        lambda: (absolute_segment(384, bytes(3)), absolute_segment(383, bytes(2), id='b')),
    ])
    def test_a_gap_or_an_overlap_between_the_sources_is_a_blocker(self, segments):
        result = bind(application_load(size=4), *segments())

        assert codes(result) == [('absolute_transfer_source_gap_or_overlap', 1)]
        assert result['absolute_transfers'] == [] and result['resource_binding_complete'] is False

    def test_two_sources_that_overlap_each_other_are_a_blocker(self):
        first, second = absolute_segment(384, bytes(3), id='a'), absolute_segment(386, bytes(2), id='b')

        assert codes(bind(application_load(size=4), first, second)) == [
            ('absolute_transfer_source_gap_or_overlap', 1)]

    @pytest.mark.parametrize('segments', [lambda: (), lambda: (absolute_segment(384, bytes(3)),)])
    def test_a_source_that_does_not_cover_the_whole_allocation_is_a_blocker(self, segments):
        result = bind(application_load(size=4), *segments())

        assert codes(result) == [('absolute_transfer_source_missing', 1)]
        assert result['absolute_transfers'] == []

    def test_a_missing_source_is_named_with_address_and_size(self):
        result = bind(application_load(size=4), absolute_segment(384, bytes(3)))

        assert result['blockers'] == [{'code': 'absolute_transfer_source_missing', 'index': 1, 'address': 384,
                                       'size': 4}]

    @pytest.mark.parametrize(('address', 'size'), [(380, 4), (448, 4)])
    def test_a_segment_that_only_touches_the_allocation_is_no_source(self, address, size):
        result = bind(application_load(), absolute_segment(address, bytes(size)))

        assert codes(result) == [('absolute_transfer_source_missing', 1)]

    @pytest.mark.parametrize(('allocation', 'source'), [((384, 1), 381), ((387, 1), 384)])
    def test_a_segment_that_overlaps_by_one_byte_is_a_source(self, allocation, source):
        result = bind(application_load(*allocation), absolute_segment(source, bytes([1, 2, 3, 4])))

        assert result['absolute_transfers'][0]['data_hex'] == '04'

    def test_an_empty_allocation_inside_a_segment_has_no_bytes_and_no_source(self):
        result = bind(application_load(386, 0), absolute_segment(384, bytes(4)))

        assert result['absolute_transfers'][0]['data_hex'] == ''
        assert result['absolute_transfers'][0]['source_segment_ids'] == []

    def test_the_data_of_a_source_must_have_the_size_of_the_source(self):
        segment = dict(absolute_segment(384, bytes(4)), size=5)

        with refused():
            bind(application_load(), segment)

    def test_a_source_outside_the_allocation_is_not_checked(self):
        broken = dict(absolute_segment(0, bytes(2)), size=9)

        assert bind(application_load(), broken, absolute_segment(384, bytes(4)))['absolute_transfers']

    def test_the_segments_of_the_tables_never_supply_another_allocation(self):
        table = absolute_segment(278, bytes(58), id=ADDRESS_SEGMENT)

        result = bind(program(load(3), allocate(3, 278, 58), complete(3)), table)

        assert codes(result) == [('absolute_transfer_source_missing', 1)]


class TestTableAllocations:
    def table_plan(self, lsm=1, address=278, size=58):
        return program(load(lsm), allocate(lsm, address, size), complete(lsm))

    def test_the_table_segment_of_the_product_supplies_the_table(self):
        segment = absolute_segment(278, bytes(58), id=ADDRESS_SEGMENT)

        result = bind(self.table_plan(), segment)

        assert result['absolute_transfers'][0]['source_segment_ids'] == [ADDRESS_SEGMENT]
        assert result['absolute_transfers'][0]['lsm_index'] == 1

    def test_the_association_table_follows_its_own_segment(self):
        segment = absolute_segment(336, bytes(48), id=ASSOCIATION_SEGMENT)

        result = bind(self.table_plan(2, 336, 48), segment)

        assert result['absolute_transfers'][0]['source_segment_ids'] == [ASSOCIATION_SEGMENT]

    def test_a_captured_table_replaces_the_product_segment_and_gets_its_own_name(self):
        product = absolute_segment(278, bytes(58), id=ADDRESS_SEGMENT)
        captured = {'object_index': 1, 'address': 278, 'size': 58, 'data_hex': '07' * 58, 'id': 'ignored'}

        result = bind(self.table_plan(), product, table_segments=[captured])

        assert result['absolute_transfers'][0]['source_segment_ids'] == ['captured-table-1']
        assert result['absolute_transfers'][0]['data_hex'] == '07' * 58

    def test_a_captured_table_of_another_object_is_not_used(self):
        product = absolute_segment(278, bytes(58), id=ADDRESS_SEGMENT)
        other = {'object_index': 2, 'address': 278, 'size': 58, 'data_hex': '07' * 58}

        result = bind(self.table_plan(), product, table_segments=[other])

        assert result['absolute_transfers'][0]['source_segment_ids'] == [ADDRESS_SEGMENT]

    @pytest.mark.parametrize('segments', [
        lambda: (),
        lambda: (absolute_segment(279, bytes(57), id=ADDRESS_SEGMENT),),
        lambda: (absolute_segment(278, bytes(57), id=ADDRESS_SEGMENT),),
        lambda: (absolute_segment(278, bytes(59), id=ADDRESS_SEGMENT),),
        lambda: (absolute_segment(278, bytes(58), id=ADDRESS_SEGMENT),
                 absolute_segment(278, bytes(58), id=ADDRESS_SEGMENT)),
    ])
    def test_a_table_that_does_not_have_the_declared_geometry_is_a_blocker(self, segments):
        result = bind(self.table_plan(), *segments())

        assert result['blockers'][0]['code'] == 'absolute_table_geometry_mismatch'
        assert result['absolute_transfers'] == []

    def test_the_geometry_blocker_names_the_declaration_and_what_was_captured(self):
        result = bind(self.table_plan(), absolute_segment(280, bytes(50), id=ADDRESS_SEGMENT))

        assert result['blockers'] == [{
            'code': 'absolute_table_geometry_mismatch', 'index': 1, 'object_index': 1, 'declared_address': 278,
            'declared_size': 58, 'captured': [{'address': 280, 'size': 50}]}]

    def test_a_missing_table_is_a_blocker_without_captured_segments(self):
        assert bind(self.table_plan())['blockers'][0]['captured'] == []

    def test_the_other_allocations_of_the_load_are_still_bound_after_a_geometry_blocker(self):
        plan = program(load(1), allocate(1, 278, 58), complete(1), load(3), allocate(3, 384, 4), complete(3))

        result = bind(plan, absolute_segment(384, bytes(4)))

        assert [t['address'] for t in result['absolute_transfers']] == [384]
        assert codes(result) == [('absolute_table_geometry_mismatch', 1)]


class TestLoadPhase:
    def test_an_allocation_outside_a_load_is_a_blocker(self):
        result = bind(program(allocate(3, 384, 4)))

        assert codes(result) == [('absolute_allocation_without_loading', 0)]

    def test_only_the_allocations_of_absolute_memory_count(self):
        result = bind(program(allocate(3, 384, 4, memtype='2'), load(3), allocate(3, 384, 4, memtype='1'),
                              complete(3)))

        assert result['blockers'] == [] and result['absolute_transfers'] == []

    def test_an_allocation_for_another_load_state_machine_does_not_belong_to_this_load(self):
        result = bind(program(load(3), allocate(4, 384, 4), complete(3)))

        assert codes(result) == [('absolute_allocation_without_loading', 1)]

    def test_a_load_that_starts_again_before_its_data_was_bound_is_a_blocker(self):
        plan = program(load(3), allocate(3, 384, 4), load(3), complete(3))

        result = bind(plan, absolute_segment(384, bytes(4)))

        assert ('absolute_load_phase_restarted', 2) in codes(result)
        assert result['blockers'][0]['lsm_index'] == 3
        assert result['absolute_transfers'] == []

    def test_a_load_that_starts_again_without_allocations_is_fine(self):
        result = bind(program(load(3), load(3), complete(3)))

        assert result['blockers'] == []

    def test_the_load_of_another_state_machine_does_not_restart_this_one(self):
        plan = program(load(3), allocate(3, 384, 4), load(1), complete(1), complete(3))

        result = bind(plan, absolute_segment(384, bytes(4)))

        assert result['blockers'] == [] and len(result['absolute_transfers']) == 1

    def test_a_load_that_never_completes_is_a_blocker_at_its_first_allocation(self):
        plan = program(load(3), allocate(3, 384, 4), allocate(3, 390, 2))

        result = bind(plan, absolute_segment(384, bytes(8)))

        assert result['blockers'] == [{'code': 'absolute_load_phase_not_completed', 'index': 1, 'lsm_index': 3}]
        assert result['absolute_transfers'] == []

    def test_a_load_without_allocations_that_never_completes_is_no_blocker(self):
        assert bind(program(load(3)))['blockers'] == []

    def test_every_open_load_with_allocations_is_a_blocker(self):
        plan = program(load(3), allocate(3, 384, 4), load(1), allocate(1, 278, 4))

        result = bind(plan)

        assert sorted((b['lsm_index'], b['index']) for b in result['blockers']) == [(1, 3), (3, 1)]

    def test_a_load_completed_without_a_load_binds_nothing(self):
        result = bind(program(complete(3)), absolute_segment(384, bytes(4)))

        assert result['blockers'] == [] and result['absolute_transfers'] == []

    def test_each_load_completed_binds_only_its_own_allocations(self):
        plan = program(load(3), allocate(3, 384, 4), complete(3), load(3), allocate(3, 388, 4), complete(3))

        result = bind(plan, absolute_segment(384, bytes(8)))

        assert [(t['address'], t['before_operation']) for t in result['absolute_transfers']] == [(384, 2), (388, 5)]

    def test_overlapping_allocations_of_one_load_are_a_blocker_and_bind_nothing(self):
        plan = program(load(3), allocate(3, 384, 6), allocate(3, 388, 4), complete(3))

        result = bind(plan, absolute_segment(384, bytes(8)))

        assert result['blockers'] == [{'code': 'overlapping_absolute_allocations', 'index': 3, 'lsm_index': 3}]
        assert result['absolute_transfers'] == []

    def test_allocations_that_touch_are_no_overlap(self):
        plan = program(load(3), allocate(3, 388, 4), allocate(3, 384, 4), complete(3))

        result = bind(plan, absolute_segment(384, bytes(8)))

        assert result['blockers'] == [] and [t['address'] for t in result['absolute_transfers']] == [388, 384]

    def test_the_overlap_of_one_load_does_not_stop_the_following_operations(self):
        plan = program(load(3), allocate(3, 384, 6), allocate(3, 388, 4), complete(3),
                       op('LdCtrlTaskCtrl1', {'LsmIdx': '3', 'Address': '1', 'Count': '2'}))

        assert 'prepared_load_event' in bind(plan)['operations'][4]

    def test_the_overlap_check_uses_the_end_of_the_allocation_with_its_address(self):
        plan = program(load(3), allocate(3, 400, 4), allocate(3, 384, 17), complete(3))

        assert codes(bind(plan)) == [('overlapping_absolute_allocations', 3)]


class TestTaskControl:
    def task(self, address, count, lsm=3):
        return op('LdCtrlTaskCtrl1', {'LsmIdx': str(lsm), 'Address': str(address), 'Count': str(count)})

    def test_the_task_control_becomes_a_load_state_machine_write(self):
        result = bind(program(self.task(0x1234, 7)))

        assert result['operations'][0]['prepared_load_event'] == {
            'procedure': 'DMP_LoadStateMachineWrite_RCo_IO', 'property_id': 5, 'start_index': 1, 'count': 1,
            'target': {'kind': 'runtime_lsm_object', 'lsm_index': 3}, 'data_hex': '03041234070000000000',
            'object_resolved': False, 'response_validation_required': True}

    @pytest.mark.parametrize(('address', 'count'), [(0, 0), (65535, 255)])
    def test_the_limits_of_address_and_count_are_valid(self, address, count):
        result = bind(program(self.task(address, count)))

        assert result['operations'][0]['prepared_load_event']['data_hex'] == (
            f'0304{address:04x}{count:02x}' + '00' * 5)

    @pytest.mark.parametrize(('address', 'count'), [(65536, 0), (-1, 0), (0, 256), (0, -1)])
    def test_an_address_or_count_outside_the_documented_range_is_refused(self, address, count):
        with refused():
            bind(program(self.task(address, count)))

    def test_other_operations_get_no_load_event(self):
        result = bind(program(op('LdCtrlDelay', {'MilliSeconds': '1'})))

        assert 'prepared_load_event' not in result['operations'][0]


class TestCurrentRecipe:
    def current(self, *operations, **fields):
        return program(*operations, recipe_semantics=CURRENT, **fields)

    def controlled(self, controls, size=4):
        return self.current(load(3), allocate(3, 384, size, control_state=controls), complete(3))

    def test_the_transfer_keeps_the_write_mask_and_the_control_state(self):
        mask = bytes([255, 15, 0, 255])
        controls = controls_of(auto=False)

        result = bind(self.controlled(controls), absolute_segment(384, bytes(4), mask=mask))

        transfer = result['absolute_transfers'][0]
        assert transfer['write_mask_hex'] == 'ff0f00ff' and transfer['control_state'] == controls
        assert transfer['control_state'] is not controls

    def test_the_masks_of_joined_sources_follow_their_data(self):
        first = absolute_segment(384, bytes(2), id='a', mask=b'\x0f\xf0')
        second = absolute_segment(386, bytes(2), id='b')

        result = bind(self.controlled({}, size=4), first, second)

        assert result['absolute_transfers'][0]['write_mask_hex'] == '0ff0ffff'

    def test_a_sliced_source_slices_its_mask_too(self):
        segment = absolute_segment(382, bytes(8), mask=bytes([1, 2, 3, 4, 5, 6, 7, 8]))

        result = bind(self.current(load(3), allocate(3, 384, 4), complete(3)), segment)

        assert result['absolute_transfers'][0]['write_mask_hex'] == '03040506'

    def test_a_source_mask_of_another_width_is_refused(self):
        segment = dict(absolute_segment(384, bytes(4)), write_mask_hex='ff')

        with refused():
            bind(self.current(load(3), allocate(3, 384, 4), complete(3)), segment)

    @pytest.mark.parametrize(('controls', 'option'), [
        (lambda: {}, 2),
        (lambda: controls_of(auto=None, optimistic=True), 2),
        (lambda: controls_of(auto=None, optimistic=False), 1),
        (lambda: controls_of(auto=False, optimistic=True), 2),
        (lambda: controls_of(auto=False, optimistic=False), 1),
    ])
    def test_the_write_option_follows_the_control_state(self, controls, option):
        result = bind(self.controlled(controls()), absolute_segment(384, bytes(4)))

        assert result['absolute_transfers'][0]['write_option'] == option and result['blockers'] == []

    def test_a_forced_verify_mode_is_forbidden_but_still_prepared(self):
        controls = controls_of(auto=True)

        result = bind(self.controlled(controls), absolute_segment(384, bytes(4)))

        assert result['absolute_transfers'][0]['write_option'] == 3
        assert codes(result) == [('m112_verify_mode_forbidden', 1)]

    def test_an_older_recipe_adds_no_current_fields(self):
        plan = program(load(3), allocate(3, 384, 4), complete(3), recipe_semantics='older')

        transfer = bind(plan, absolute_segment(384, bytes(4)))['absolute_transfers'][0]

        assert not {'write_mask_hex', 'control_state', 'write_option'} & set(transfer)

    def test_a_disabled_segment_write_is_recorded_and_binds_nothing(self):
        controls = {'EnableSegmentWrite': False}

        result = bind(self.controlled(controls), absolute_segment(384, bytes(4)))

        assert result['absolute_transfers'] == []
        assert result['bindings'] == [{'index': 1, 'rule': 'ets_abs_segment_write_disabled'}]
        assert result['blockers'] == []

    @pytest.mark.parametrize('controls', [lambda: {}, lambda: controls_of(segment_write=True)])
    def test_a_segment_write_is_enabled_by_default(self, controls):
        result = bind(self.controlled(controls()), absolute_segment(384, bytes(4)))

        assert len(result['absolute_transfers']) == 1

    def test_an_older_recipe_ignores_a_disabled_segment_write(self):
        plan = program(load(3), allocate(3, 384, 4, control_state={'EnableSegmentWrite': False}), complete(3))

        assert len(bind(plan, absolute_segment(384, bytes(4)))['absolute_transfers']) == 1

    def test_an_allocation_without_an_image_needs_no_transfer(self):
        result = bind(self.controlled({}))

        assert result['bindings'] == [{'index': 1, 'rule': 'ets_abs_segment_without_image_no_transfer'}]
        assert result['blockers'] == [] and result['absolute_transfers'] == []

    @pytest.mark.parametrize(('start', 'blocked'), [(383, False), (384, True), (387, True), (388, False)])
    def test_an_allocation_that_starts_in_an_unresolved_parameter_segment_is_a_blocker(self, start, blocked):
        unresolved = [{'address': 384, 'size': 4}]
        plan = self.current(load(3), allocate(3, start, 2), complete(3))

        result = bind(plan, parameter_segment_preparation={'unresolved': unresolved})

        assert bool(result['blockers']) is blocked
        if blocked:
            assert result['blockers'] == [{'code': 'native_background_parameter_context_unresolved', 'index': 1,
                                           'address': start, 'size': 2}]
        else:
            assert result['bindings'] == [{'index': 1, 'rule': 'ets_abs_segment_without_image_no_transfer'}]

    @pytest.mark.parametrize('address', [380, 388])
    def test_a_segment_that_only_touches_the_allocation_is_no_image_of_it(self, address):
        result = bind(self.controlled({}), absolute_segment(address, bytes(4)))

        assert result['bindings'] == [{'index': 1, 'rule': 'ets_abs_segment_without_image_no_transfer'}]
        assert result['blockers'] == []

    def test_an_image_without_segments_binds_nothing(self):
        result = bind_absolute_transfers(split_app(), {}, self.controlled({}))

        assert result['absolute_transfers'] == [] and result['blockers'] == []

    def test_without_unresolved_segments_the_missing_image_is_no_blocker(self):
        result = bind(self.controlled({}), parameter_segment_preparation={})

        assert result['blockers'] == []

    def test_an_older_recipe_needs_the_image_of_every_allocation(self):
        plan = program(load(3), allocate(3, 384, 4), complete(3), recipe_semantics='older')

        assert codes(bind(plan)) == [('absolute_transfer_source_missing', 1)]
