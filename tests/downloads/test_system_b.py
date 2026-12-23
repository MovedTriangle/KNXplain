"""System B memory control blocks (MCB): recipes, allocation ranges, loaded descriptors and the PID 7 cache."""
import copy

import pytest

from configuration.conftest import refused
from downloads.ids import safe_id
from knxplain.downloads.system_b import (RelativeBaseCache, mcb_ranges, prepare_mcb_plan, prepare_mcb_recipe,
                                         validate_loaded_mcb, validate_mcb_stamp)

AUTHORITY = 'ETS6.4.8718.0 GetSizeAsync/Splice; build-specific'


def mcb(size, control=0, levels=0x15, crc=0):
    """One eight-byte descriptor: size, CRC control, access levels, CRC16."""
    return size.to_bytes(4, 'big') + bytes([control, levels]) + crc.to_bytes(2, 'big')


class TestPrepareRecipe:
    @pytest.mark.parametrize('count', [1, 2, 3])
    def test_a_buffer_of_exactly_eight_bytes_per_element_is_unchanged(self, count):
        raw = bytes(range(8 * count))

        assert prepare_mcb_recipe(raw, count=count) == raw

    def test_the_audited_ten_byte_buffer_of_one_element_is_cut_to_its_eight_byte_prefix(self):
        raw = bytes(range(10))

        assert prepare_mcb_recipe(raw, count=1) == raw[:8]

    @pytest.mark.parametrize(('size', 'count'), [(10, 2), (18, 2), (9, 1), (11, 1), (7, 1), (0, 1), (16, 1), (8, 2)])
    def test_any_other_length_is_refused(self, size, count):
        with refused():
            prepare_mcb_recipe(bytes(size), count=count)

    @pytest.mark.parametrize('raw', [bytearray(8), '00' * 8, [0] * 8, None], ids=safe_id)
    def test_data_that_is_no_immutable_bytes_is_refused(self, raw):
        with refused():
            prepare_mcb_recipe(raw, count=1)

    @pytest.mark.parametrize('count', [0, -1, True, 1.0, '1', None], ids=repr)
    def test_a_count_that_is_no_positive_integer_is_refused(self, count):
        with refused():
            prepare_mcb_recipe(bytes(8), count=count)


def refusal_source(call):
    with refused() as caught:
        call()
    return caught.value.args[0].source


# The three refusals of mcb_ranges, named by the check that answers
INVALID_ALLOCATION = refusal_source(lambda: mcb_ranges(mcb(10), count=1, base=0, allocated_size=10))
UNSUPPORTED = refusal_source(lambda: mcb_ranges(mcb(0), count=1, base=1, allocated_size=10))
NOT_COVERED = refusal_source(lambda: mcb_ranges(mcb(9), count=1, base=1, allocated_size=10))


class TestRanges:
    def test_the_descriptors_are_bound_to_the_allocation(self):
        raw = mcb(60, crc=0x1234) + mcb(40, control=1, crc=0xABCD)

        result = mcb_ranges(raw, count=2, base=1000, allocated_size=100)

        assert result == [
            {'element': 1, 'offset': 0, 'address': 1000, 'size': 60, 'crc16_hex': '1234',
             'mutable_after_load': False, 'usable_for_differential_stamp': True},
            {'element': 2, 'offset': 60, 'address': 1060, 'size': 40, 'crc16_hex': 'abcd',
             'mutable_after_load': True, 'usable_for_differential_stamp': False}]

    def test_the_crc_is_written_with_four_hex_digits(self):
        assert mcb_ranges(mcb(4, crc=0x0A), count=1, base=1, allocated_size=4)[0]['crc16_hex'] == '000a'

    def test_a_segment_that_exceeds_the_allocation_is_refused_by_the_segment_check(self):
        with refused() as caught:
            mcb_ranges(mcb(60) + mcb(41), count=2, base=1, allocated_size=100)

        assert caught.value.args[0].source == UNSUPPORTED

    def test_segments_that_do_not_fill_the_allocation_are_refused_by_the_cover_check(self):
        with refused() as caught:
            mcb_ranges(mcb(60) + mcb(39), count=2, base=1, allocated_size=100)

        assert caught.value.args[0].source == NOT_COVERED

    def test_a_segment_that_exactly_fills_the_rest_is_accepted(self):
        assert len(mcb_ranges(mcb(1) + mcb(99), count=2, base=1, allocated_size=100)) == 2

    def test_a_zero_sized_segment_is_refused(self):
        with refused():
            mcb_ranges(mcb(0) + mcb(100), count=2, base=1, allocated_size=100)

    @pytest.mark.parametrize('control', [2, 0x80, 0x03, 0xFE])
    def test_reserved_control_bits_are_refused(self, control):
        with refused():
            mcb_ranges(mcb(10, control=control), count=1, base=1, allocated_size=10)

    def test_the_mutable_bit_is_no_reserved_bit(self):
        assert mcb_ranges(mcb(10, control=1), count=1, base=1, allocated_size=10)

    @pytest.mark.parametrize(('base', 'size'), [(0, 10), (-1, 10), (0x100000, 10), (1, 0), (1, -1),
                                                (1, 0x100000), (2, 0x100000 - 1)])
    def test_an_allocation_outside_the_address_space_is_refused_by_the_allocation_check(self, base, size):
        with refused() as caught:
            mcb_ranges(mcb(10), count=1, base=base, allocated_size=size)

        assert caught.value.args[0].source == INVALID_ALLOCATION

    @pytest.mark.parametrize(('base', 'size'), [(1, 0x100000 - 1), (0x100000 - 1, 1), (1, 1)])
    def test_the_limits_of_the_address_space_are_valid(self, base, size):
        mcb_ranges(mcb(size), count=1, base=base, allocated_size=size)

    @pytest.mark.parametrize(('base', 'size'), [(True, 10), (1, True), (1.0, 10), (1, 10.0), ('1', 10), (None, 10)],
                             ids=repr)
    def test_a_base_or_size_that_is_no_integer_is_refused(self, base, size):
        with refused():
            mcb_ranges(mcb(10), count=1, base=base, allocated_size=size)

    def test_the_count_must_match_the_data(self):
        with refused():
            mcb_ranges(mcb(10), count=2, base=1, allocated_size=10)

    def test_a_size_of_four_bytes_is_read_big_endian(self):
        raw = (0x00000100).to_bytes(4, 'big') + bytes(4)

        assert mcb_ranges(raw, count=1, base=1, allocated_size=256)[0]['size'] == 256


class TestValidateLoaded:
    def test_descriptors_without_an_expectation_are_returned(self):
        records = validate_loaded_mcb(mcb(10) + mcb(20), None, count=2)

        assert [r.size for r in records] == [10, 20]

    def test_the_crc_belongs_to_the_device_and_is_not_compared(self):
        actual, expected = mcb(10, crc=0x1111), mcb(10, crc=0x2222)

        assert validate_loaded_mcb(actual, expected, count=1)[0].crc16 == 0x1111

    @pytest.mark.parametrize('offset', range(6))
    def test_every_other_byte_of_the_descriptor_must_equal_the_expectation(self, offset):
        expected = bytearray(mcb(10))
        actual = bytearray(expected)
        actual[offset] ^= 0x10

        with refused():
            validate_loaded_mcb(bytes(actual), bytes(expected), count=1)

    def test_the_second_descriptor_is_compared_too(self):
        with refused():
            validate_loaded_mcb(mcb(10) + mcb(21), mcb(10) + mcb(20), count=2)

    def test_the_expectation_is_checked_before_the_support(self):
        with refused() as caught:
            validate_loaded_mcb(mcb(0), mcb(10), count=1)

        other = refusal_source(lambda: validate_loaded_mcb(mcb(0), None, count=1))
        assert caught.value.args[0].source != other

    def test_a_zero_size_is_not_supported(self):
        with refused():
            validate_loaded_mcb(mcb(0), None, count=1)

    @pytest.mark.parametrize('size', [1, 2])
    def test_the_smallest_sizes_are_supported(self, size):
        assert validate_loaded_mcb(mcb(size), None, count=1)[0].size == size

    def test_a_zero_size_is_not_supported_even_when_it_is_the_expectation(self):
        with refused():
            validate_loaded_mcb(mcb(0), mcb(0), count=1)

    def test_reserved_control_bits_are_not_supported(self):
        with refused():
            validate_loaded_mcb(mcb(10, control=4), None, count=1)

    def test_one_unsupported_descriptor_among_valid_ones_is_refused(self):
        with refused():
            validate_loaded_mcb(mcb(10) + mcb(0), None, count=2)

    @pytest.mark.parametrize('actual', [bytes(7), bytes(9), bytearray(8), '00'], ids=safe_id)
    def test_data_of_the_wrong_shape_is_refused(self, actual):
        with pytest.raises((ValueError, TypeError)):
            validate_loaded_mcb(actual, None, count=1)

    def test_the_count_must_be_positive(self):
        with refused():
            validate_loaded_mcb(b'', None, count=0)


class TestValidateStamp:
    def test_an_unchanged_stamp_is_accepted(self):
        stamp = mcb(10, crc=0x1111) + mcb(20, control=1, crc=0x2222)

        assert len(validate_mcb_stamp(stamp, stamp, count=2)) == 2

    def test_a_changed_crc_of_an_immutable_segment_is_refused(self):
        with refused():
            validate_mcb_stamp(mcb(10, crc=0x1112), mcb(10, crc=0x1111), count=1)

    def test_a_changed_crc_of_a_mutable_segment_is_accepted(self):
        records = validate_mcb_stamp(mcb(10, control=1, crc=0x1112), mcb(10, control=1, crc=0x1111), count=1)

        assert records[0].crc16 == 0x1112

    def test_the_second_segment_is_compared_too(self):
        actual = mcb(10, crc=1) + mcb(20, crc=3)
        previous = mcb(10, crc=1) + mcb(20, crc=2)

        with refused():
            validate_mcb_stamp(actual, previous, count=2)

    def test_the_mutable_flag_of_the_device_decides(self):
        actual = mcb(10, control=1, crc=0x1112)

        assert validate_mcb_stamp(actual, mcb(10, control=1, crc=0x1111), count=1)

    def test_a_changed_descriptor_is_refused_before_the_crc_is_looked_at(self):
        with refused():
            validate_mcb_stamp(mcb(11, crc=0x1111), mcb(10, crc=0x1111), count=1)

    def test_a_previous_stamp_is_required(self):
        with pytest.raises(TypeError):
            validate_mcb_stamp(mcb(10), None, count=1)


def contract(*objects):
    return {'properties': {(o, 27): {'pdt': 24, 'width': 8} for o in objects}}


def relative_segment(index, obj, size):
    return {'operation': 'LdCtrlRelSegment', 'index': index, 'attributes': {'LsmIdx': str(obj), 'Size': str(size)}}


def completed(index, obj):
    return {'operation': 'LdCtrlLoadCompleted', 'index': index, 'attributes': {'LsmIdx': str(obj)}}


def unload(index, obj):
    return {'operation': 'LdCtrlUnload', 'index': index, 'attributes': {'LsmIdx': str(obj)}}


def write(index, obj, start, count, data, pid=27, name='LdCtrlWriteProp', **extra):
    request = {'object_index': obj, 'property_id': pid, 'start_index': start, 'count': count}
    return {'operation': name, 'index': index, 'attributes': {'ObjIdx': str(obj)}, 'property_request': request,
            'inline_data_hex': data.hex()} | extra


def plan_of(*operations):
    return {'operations': [copy.deepcopy(o) for o in operations], 'blockers': []}


DESCRIPTORS = mcb(60, crc=0x1234) + mcb(40, control=1, crc=0xABCD)


class TestPrepareMcbPlan:
    def standard(self, **write_extra):
        return plan_of(relative_segment(0, 3, 100), write(1, 3, 1, 2, DESCRIPTORS, **write_extra), completed(2, 3))

    def test_a_complete_recipe_is_prepared_with_its_wire_data(self):
        prepared, records = prepare_mcb_plan(self.standard(), contract(3))

        assert prepared['operations'][1]['prepared_data_hex'] == DESCRIPTORS.hex()
        assert records == [{'operation_index': 1, 'recipe_data_hex': DESCRIPTORS.hex(),
                            'wire_data_hex': DESCRIPTORS.hex(), 'count': 2, 'authority': AUTHORITY}]

    def test_the_audited_overlong_recipe_is_cut_and_recorded_in_both_forms(self):
        recipe = mcb(100) + b'\xaa\xbb'
        plan = plan_of(relative_segment(0, 3, 100), write(1, 3, 1, 1, recipe), completed(2, 3))

        prepared, records = prepare_mcb_plan(plan, contract(3))

        assert prepared['operations'][1]['prepared_data_hex'] == mcb(100).hex()
        assert (records[0]['recipe_data_hex'], records[0]['wire_data_hex']) == (recipe.hex(), mcb(100).hex())

    def test_the_input_plan_is_not_changed_and_the_source_attributes_stay(self):
        plan = self.standard()
        before = copy.deepcopy(plan)

        prepared, _ = prepare_mcb_plan(plan, contract(3))

        assert plan == before and prepared['operations'][1]['inline_data_hex'] == DESCRIPTORS.hex()

    def test_the_other_operations_are_returned_unchanged(self):
        prepared, _ = prepare_mcb_plan(self.standard(), contract(3))

        assert prepared['operations'][0] == relative_segment(0, 3, 100) and prepared['blockers'] == []

    def test_a_plan_without_mcb_writes_gives_no_records(self):
        plan = plan_of(relative_segment(0, 3, 100), write(1, 3, 1, 1, b'ab', pid=28))

        prepared, records = prepare_mcb_plan(plan, contract(3))

        assert records == [] and 'prepared_data_hex' not in prepared['operations'][1]

    def test_the_elements_may_come_in_separate_writes(self):
        plan = plan_of(relative_segment(0, 3, 100), write(1, 3, 2, 1, mcb(40)), write(2, 3, 1, 1, mcb(60)),
                       completed(3, 3))

        _, records = prepare_mcb_plan(plan, contract(3))

        assert [r['operation_index'] for r in records] == [1, 2]

    def test_the_start_index_of_a_write_numbers_its_elements(self):
        plan = plan_of(relative_segment(0, 3, 100), write(1, 3, 2, 2, DESCRIPTORS), completed(2, 3))

        with refused():
            prepare_mcb_plan(plan, contract(3))

    def test_two_writes_of_the_same_element_overlap(self):
        plan = plan_of(relative_segment(0, 3, 100), write(1, 3, 1, 2, DESCRIPTORS), write(2, 3, 2, 1, mcb(40)))

        with refused():
            prepare_mcb_plan(plan, contract(3))

    def test_a_gap_between_the_elements_is_refused_at_the_end_of_the_load(self):
        plan = plan_of(relative_segment(0, 3, 100), write(1, 3, 1, 1, mcb(60)), write(2, 3, 3, 1, mcb(40)),
                       completed(3, 3))

        with refused():
            prepare_mcb_plan(plan, contract(3))

    def test_the_load_may_end_before_the_write_without_the_elements_being_checked(self):
        plan = plan_of(relative_segment(0, 3, 100), completed(1, 3), write(2, 3, 2, 1, mcb(40)))

        _, records = prepare_mcb_plan(plan, contract(3))

        assert len(records) == 1

    def test_elements_without_an_allocation_are_refused_at_the_end_of_the_load(self):
        plan = plan_of(write(0, 3, 1, 2, DESCRIPTORS), completed(1, 3))

        with refused():
            prepare_mcb_plan(plan, contract(3))

    def test_elements_that_do_not_fill_the_allocation_are_refused(self):
        plan = plan_of(relative_segment(0, 3, 101), write(1, 3, 1, 2, DESCRIPTORS), completed(2, 3))

        with refused():
            prepare_mcb_plan(plan, contract(3))

    def test_the_allocation_of_another_object_does_not_count(self):
        plan = plan_of(relative_segment(0, 4, 100), write(1, 3, 1, 2, DESCRIPTORS), completed(2, 3))

        with refused():
            prepare_mcb_plan(plan, contract(3))

    def test_the_load_of_another_object_does_not_check_these_elements(self):
        plan = plan_of(write(0, 3, 1, 2, DESCRIPTORS), completed(1, 4))

        _, records = prepare_mcb_plan(plan, contract(3))

        assert len(records) == 1

    def test_two_objects_keep_their_elements_apart(self):
        plan = plan_of(relative_segment(0, 3, 100), relative_segment(1, 4, 40), write(2, 3, 1, 2, DESCRIPTORS),
                       write(3, 4, 1, 1, mcb(40)), completed(4, 3), completed(5, 4))

        _, records = prepare_mcb_plan(plan, contract(3, 4))

        assert [r['operation_index'] for r in records] == [2, 3]

    def test_an_unload_drops_the_allocation(self):
        plan = plan_of(relative_segment(0, 3, 100), unload(1, 3), write(2, 3, 1, 2, DESCRIPTORS), completed(3, 3))

        with refused():
            prepare_mcb_plan(plan, contract(3))

    def test_an_unload_drops_the_elements_that_were_written_before(self):
        plan = plan_of(write(0, 3, 1, 1, mcb(10)), unload(1, 3), completed(2, 3))

        prepare_mcb_plan(plan, contract(3))

    def test_an_unload_of_an_unknown_object_is_harmless(self):
        plan = plan_of(unload(0, 9), relative_segment(1, 3, 100), write(2, 3, 1, 2, DESCRIPTORS), completed(3, 3))

        prepare_mcb_plan(plan, contract(3))

    def test_an_unload_of_another_object_keeps_the_elements(self):
        plan = plan_of(relative_segment(0, 3, 100), write(1, 3, 1, 2, DESCRIPTORS), unload(2, 4), completed(3, 3))

        prepare_mcb_plan(plan, contract(3))

    def test_a_later_allocation_replaces_the_earlier_one(self):
        plan = plan_of(relative_segment(0, 3, 50), relative_segment(1, 3, 100), write(2, 3, 1, 2, DESCRIPTORS),
                       completed(3, 3))

        prepare_mcb_plan(plan, contract(3))

    def test_the_prepared_attributes_name_the_object_of_a_control(self):
        segment = {'operation': 'LdCtrlRelSegment', 'index': 0, 'attributes': {'LsmIdx': '9', 'Size': '1'},
                   'prepared_attributes': {'LsmIdx': '3', 'Size': '100'}}
        plan = plan_of(segment, write(1, 3, 1, 2, DESCRIPTORS), completed(2, 3))

        prepare_mcb_plan(plan, contract(3))

    @pytest.mark.parametrize('props', [{}, {(3, 27): {'pdt': 24, 'width': 4}}, {(3, 27): {'pdt': 25, 'width': 8}},
                                       {(3, 27): {'pdt': 24}}, {(4, 27): {'pdt': 24, 'width': 8}},
                                       {(3, 27): {'pdt': 24, 'width': 8, 'extra': 1}}], ids=repr)
    def test_a_property_that_the_contract_does_not_type_as_generic_08_is_refused(self, props):
        with refused():
            prepare_mcb_plan(self.standard(), {'properties': props})

    def test_a_write_from_element_0_is_refused(self):
        plan = plan_of(write(1, 3, 0, 2, DESCRIPTORS))

        with refused():
            prepare_mcb_plan(plan, contract(3))

    def test_a_recipe_of_the_wrong_length_is_refused(self):
        plan = plan_of(write(1, 3, 1, 2, DESCRIPTORS + b'\x00'))

        with refused():
            prepare_mcb_plan(plan, contract(3))

    def test_a_recipe_with_reserved_control_bits_is_refused(self):
        plan = plan_of(write(1, 3, 1, 1, mcb(10, control=2)))

        with refused():
            prepare_mcb_plan(plan, contract(3))

    def test_a_recipe_with_a_zero_size_is_refused(self):
        plan = plan_of(write(1, 3, 1, 1, mcb(0)))

        with refused():
            prepare_mcb_plan(plan, contract(3))

    def test_an_allocation_of_the_whole_address_space_below_the_first_byte_is_valid(self):
        size = 0x100000 - 1
        plan = plan_of(relative_segment(0, 3, size), write(1, 3, 1, 1, mcb(size)), completed(2, 3))

        _, records = prepare_mcb_plan(plan, contract(3))

        assert len(records) == 1

    def test_a_prepared_value_that_equals_the_wire_data_is_accepted(self):
        plan = self.standard(prepared_data_hex=DESCRIPTORS.hex())

        prepared, _ = prepare_mcb_plan(plan, contract(3))

        assert prepared['operations'][1]['prepared_data_hex'] == DESCRIPTORS.hex()

    def test_a_prepared_value_that_differs_from_the_wire_data_is_refused(self):
        with refused():
            prepare_mcb_plan(self.standard(prepared_data_hex='00' * 16), contract(3))

    def test_a_write_with_another_property_id_needs_no_contract_entry(self):
        plan = plan_of(write(1, 3, 1, 1, b'ab', pid=28))

        assert prepare_mcb_plan(plan, {'properties': {}})[1] == []

    @pytest.mark.parametrize('name', ['LdCtrlCompareProp', 'LdCtrlLoadImageProp', 'LdCtrlWriteMem'])
    def test_only_a_property_write_is_an_mcb_write(self, name):
        plan = plan_of(write(1, 3, 1, 1, b'ab', name=name))

        assert prepare_mcb_plan(plan, {'properties': {}})[1] == []

    def test_a_write_without_a_property_request_is_no_mcb_write(self):
        op = write(1, 3, 1, 1, b'ab')
        del op['property_request']

        assert prepare_mcb_plan(plan_of(op), {'properties': {}})[1] == []

    def test_a_write_with_an_empty_property_request_is_no_mcb_write(self):
        op = write(1, 3, 1, 1, b'ab')
        op['property_request'] = {}

        assert prepare_mcb_plan(plan_of(op), {'properties': {}})[1] == []

    def test_the_prepared_attributes_are_used_for_a_load_completed_too(self):
        done = {'operation': 'LdCtrlLoadCompleted', 'index': 2, 'attributes': {'LsmIdx': '9'},
                'prepared_attributes': {'LsmIdx': '3'}}
        plan = plan_of(relative_segment(0, 3, 101), write(1, 3, 1, 2, DESCRIPTORS), done)

        with refused():
            prepare_mcb_plan(plan, contract(3))

    def test_the_prepared_attributes_are_used_for_an_unload_too(self):
        gone = {'operation': 'LdCtrlUnload', 'index': 1, 'attributes': {'LsmIdx': '9'},
                'prepared_attributes': {'LsmIdx': '3'}}
        plan = plan_of(relative_segment(0, 3, 100), gone, write(2, 3, 1, 2, DESCRIPTORS), completed(3, 3))

        with refused():
            prepare_mcb_plan(plan, contract(3))

    def test_the_last_load_completed_checks_the_elements_written_so_far(self):
        plan = plan_of(relative_segment(0, 3, 100), write(1, 3, 1, 1, mcb(60)), completed(2, 3))

        with refused():
            prepare_mcb_plan(plan, contract(3))


class TestRelativeBaseCache:
    def test_an_observed_value_is_returned(self):
        cache = RelativeBaseCache()

        cache.observe(3, b'\x00\x01\x02\x03')

        assert cache.get(3) == b'\x00\x01\x02\x03'

    def test_a_new_observation_replaces_the_old_one(self):
        cache = RelativeBaseCache()
        cache.observe(3, bytes(4))

        cache.observe(3, b'\x01\x01\x01\x01')

        assert cache.get(3) == b'\x01\x01\x01\x01'

    @pytest.mark.parametrize('raw', [bytes(3), bytes(5), b'', bytearray(4), '0000', None], ids=safe_id)
    def test_a_value_that_is_no_four_bytes_is_refused_and_not_stored(self, raw):
        cache = RelativeBaseCache()

        with refused():
            cache.observe(3, raw)

        with pytest.raises(KeyError):
            cache.get(3)

    def test_an_unknown_object_is_a_key_error(self):
        with pytest.raises(KeyError):
            RelativeBaseCache().get(3)

    def test_invalidating_one_object_keeps_the_others(self):
        cache = RelativeBaseCache()
        cache.observe(3, bytes(4))
        cache.observe(4, b'\x01\x01\x01\x01')

        cache.invalidate(3)

        assert cache.get(4) == b'\x01\x01\x01\x01'
        with pytest.raises(KeyError):
            cache.get(3)

    def test_invalidating_an_unknown_object_is_harmless(self):
        RelativeBaseCache().invalidate(9)

    def test_invalidating_without_an_object_drops_everything(self):
        cache = RelativeBaseCache()
        cache.observe(3, bytes(4))
        cache.observe(4, bytes(4))

        cache.invalidate()

        for obj in (3, 4):
            with pytest.raises(KeyError):
                cache.get(obj)

    def test_object_0_is_an_object_not_everything(self):
        cache = RelativeBaseCache()
        cache.observe(0, bytes(4))
        cache.observe(1, bytes(4))

        cache.invalidate(0)

        assert cache.get(1) == bytes(4)

    def test_two_caches_do_not_share_values(self):
        first, second = RelativeBaseCache(), RelativeBaseCache()
        first.observe(3, bytes(4))

        with pytest.raises(KeyError):
            second.get(3)
