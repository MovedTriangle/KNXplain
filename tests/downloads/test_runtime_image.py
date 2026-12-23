"""Runtime image of a download: values that earlier reads supply to later writes, and the dependency checks."""
import copy

import pytest

from configuration.conftest import refused
from downloads.ids import safe_id
from knxplain.downloads.runtime_image import RuntimeImage, bind_dependencies, location, preflight_dependencies
from knxplain.transport.apdu import APDUError


def memory_op(name='LdCtrlLoadImageMem', index=0, address=100, size=4, **extra):
    return {'operation': name, 'index': index, 'attributes': {'Address': str(address), 'Size': str(size)}} | extra


def relative_op(name='LdCtrlLoadImageRelMem', index=0, obj=3, offset=0, size=4, **extra):
    return {'operation': name, 'index': index,
            'attributes': {'ObjIdx': str(obj), 'Offset': str(offset), 'Size': str(size)}} | extra


def property_op(name='LdCtrlLoadImageProp', index=0, obj=2, pid=60, start=1, count=2, **extra):
    request = {'object_index': obj, 'property_id': pid, 'start_index': start, 'count': count}
    return {'operation': name, 'index': index, 'attributes': {}, 'property_request': request} | extra


class TestLocation:
    def test_a_memory_operation_is_addressed_by_address_space_address_and_size(self):
        assert location(memory_op(address=300, size=8)) == (('memory', 'Standard'), 300, 8)

    def test_the_address_space_of_a_memory_operation_is_kept(self):
        op = memory_op()
        op['attributes']['AddressSpace'] = 'SystemProperty'

        assert location(op)[0] == ('memory', 'SystemProperty')

    def test_a_relative_operation_is_addressed_by_object_offset_and_size(self):
        assert location(relative_op(obj=3, offset=16, size=8)) == (('relative', 3), 16, 8)

    def test_a_relative_operation_without_offset_starts_at_0(self):
        op = relative_op()
        del op['attributes']['Offset']

        assert location(op) == (('relative', 3), 0, 4)

    def test_a_property_operation_is_addressed_by_its_request(self):
        assert location(property_op(obj=2, pid=60, start=3, count=5)) == (('property', 2, 60), 3, 5)

    @pytest.mark.parametrize('name', ['LdCtrlWriteProp', 'LdCtrlCompareProp', 'LdCtrlLoadImageProp'])
    def test_every_operation_that_ends_with_prop_is_a_property_operation(self, name):
        assert location(property_op(name))[0][0] == 'property'

    @pytest.mark.parametrize('name', ['LdCtrlWriteRelMem', 'LdCtrlCompareRelMem', 'LdCtrlLoadImageRelMem'])
    def test_every_operation_that_ends_with_relmem_is_a_relative_operation(self, name):
        assert location(relative_op(name))[0][0] == 'relative'

    @pytest.mark.parametrize('name', ['LdCtrlWriteMem', 'LdCtrlCompareMem', 'LdCtrlLoadImageMem'])
    def test_every_other_operation_is_a_memory_operation(self, name):
        assert location(memory_op(name))[0][0] == 'memory'

    def test_prepared_attributes_win_over_the_source_attributes(self):
        op = memory_op(address=100, size=4, prepared_attributes={'Address': '200', 'Size': '2'})

        assert location(op) == (('memory', 'Standard'), 200, 2)

    def test_a_relative_operation_uses_its_prepared_attributes_too(self):
        op = relative_op(obj=3, prepared_attributes={'ObjIdx': '5', 'Offset': '7', 'Size': '1'})

        assert location(op) == (('relative', 5), 7, 1)

    def test_a_property_operation_ignores_prepared_attributes(self):
        op = property_op(obj=2, pid=60, prepared_attributes={'Size': '9'})

        assert location(op) == (('property', 2, 60), 1, 2)


class TestLoad:
    def test_loaded_bytes_become_values_per_address(self):
        image = RuntimeImage()

        image.load(memory_op(address=10, size=3), b'\x01\x02\x03')

        assert image.values == {(('memory', 'Standard'), 10): b'\x01', (('memory', 'Standard'), 11): b'\x02',
                                (('memory', 'Standard'), 12): b'\x03'}

    def test_elements_of_a_wider_property_are_cut_by_width(self):
        image = RuntimeImage()

        image.load(property_op(start=1, count=2), b'\x01\x02\x03\x04', width=2)

        assert list(image.values.values()) == [b'\x01\x02', b'\x03\x04']

    def test_the_budget_counts_new_bytes_by_width(self):
        image = RuntimeImage()

        image.load(property_op(start=1, count=3), bytes(6), width=2)

        assert image.size == 6

    def test_a_read_of_the_same_address_again_replaces_the_value_without_using_budget(self):
        image = RuntimeImage()
        image.load(memory_op(size=2), b'\x01\x02')

        image.load(memory_op(size=2), b'\x03\x04')

        assert image.size == 2 and image.values[('memory', 'Standard'), 100] == b'\x03'

    def test_an_overlapping_read_counts_only_the_new_addresses(self):
        image = RuntimeImage()
        image.load(memory_op(address=100, size=2), bytes(2))

        image.load(memory_op(address=101, size=2), bytes(2))

        assert image.size == 3

    def test_the_same_address_in_another_space_is_another_value(self):
        image = RuntimeImage()
        image.load(memory_op(address=1, size=1), b'\x01')
        other = memory_op(address=1, size=1)
        other['attributes']['AddressSpace'] = 'SystemProperty'

        image.load(other, b'\x02')

        assert image.size == 2

    @pytest.mark.parametrize('raw', [b'\x01', b'\x01\x02\x03', b'', '0102', bytearray(b'\x01\x02'), [1, 2]],
                             ids=safe_id)
    def test_data_that_is_no_bytes_of_the_right_length_is_refused(self, raw):
        image = RuntimeImage()

        with pytest.raises(APDUError):
            image.load(memory_op(size=2), raw)
        assert image.values == {} and image.size == 0

    def test_a_width_that_does_not_match_the_length_is_refused(self):
        with pytest.raises(APDUError):
            RuntimeImage().load(property_op(count=2), bytes(2), width=2)

    def test_a_read_of_no_element_is_refused(self):
        with pytest.raises(APDUError):
            RuntimeImage().load(memory_op(size=0), b'')

    def test_the_budget_may_be_used_up_exactly(self):
        image = RuntimeImage(limit=4)

        image.load(memory_op(size=4), bytes(4))

        assert image.size == 4

    def test_one_byte_beyond_the_budget_is_refused(self):
        image = RuntimeImage(limit=4)

        with pytest.raises(APDUError):
            image.load(memory_op(size=5), bytes(5))
        assert image.values == {}

    def test_the_budget_is_shared_by_all_reads(self):
        image = RuntimeImage(limit=4)
        image.load(memory_op(address=0, size=3), bytes(3))

        with pytest.raises(APDUError):
            image.load(memory_op(address=10, size=2), bytes(2))

    def test_the_default_budget_is_64_kib(self):
        image = RuntimeImage()

        image.load(memory_op(size=65536), bytes(65536))
        with pytest.raises(APDUError):
            image.load(memory_op(address=70000, size=1), b'\x00')

    def test_a_refused_read_changes_nothing(self):
        image = RuntimeImage(limit=3)
        image.load(memory_op(address=0, size=2), b'\x01\x02')

        with pytest.raises(APDUError):
            image.load(memory_op(address=1, size=3), b'\x09\x09\x09')

        assert image.size == 2 and image.values[('memory', 'Standard'), 1] == b'\x02'

    def test_an_element_that_changes_its_width_is_refused(self):
        image = RuntimeImage()
        image.load(property_op(start=1, count=1), b'\x01\x02', width=2)

        with pytest.raises(APDUError):
            image.load(property_op(start=1, count=2), bytes(2), width=1)

    def test_a_later_element_of_a_read_that_changes_its_width_is_refused(self):
        image = RuntimeImage()
        image.load(property_op(start=2, count=1), b'\x01\x02', width=2)

        with pytest.raises(APDUError):
            image.load(property_op(start=1, count=2), bytes(2), width=1)

    def test_the_same_width_may_be_read_again(self):
        image = RuntimeImage()
        image.load(property_op(start=1, count=1), b'\x01\x02', width=2)

        image.load(property_op(start=1, count=1), b'\x03\x04', width=2)

        assert list(image.values.values()) == [b'\x03\x04']

    def test_a_new_image_is_empty(self):
        image = RuntimeImage()

        assert (image.values, image.size, image.limit) == ({}, 0, 65536)


class TestMaterializeWithoutDependency:
    def test_an_operation_without_source_is_returned_as_a_copy(self):
        op = memory_op('LdCtrlWriteMem', inline_data_hex='01020304')

        result = RuntimeImage().materialize(op)

        assert result == op and result is not op and result['attributes'] is not op['attributes']

    def test_an_empty_source_list_is_no_source(self):
        op = memory_op('LdCtrlWriteMem', runtime_image_source=[], inline_data_hex='01020304')

        assert RuntimeImage().materialize(op) == op


class TestMaterializeProperty:
    def image(self, data=b'\xaa\xbb\xcc\xdd', width=2):
        image = RuntimeImage()
        image.load(property_op(start=1, count=2), data, width=width)
        return image

    def write(self, **extra):
        return property_op('LdCtrlWriteProp', index=1, start=1, count=2, runtime_image_source=[0], **extra)

    def test_the_values_of_the_earlier_read_are_the_data_of_the_write(self):
        result = self.image().materialize(self.write(), width=2)

        assert result['prepared_data_hex'] == 'aabbccdd'

    def test_the_write_gets_neither_bindings_nor_a_target(self):
        result = self.image().materialize(self.write(), width=2)

        assert 'image_bindings' not in result and 'target' not in result

    def test_the_source_operation_is_not_changed(self):
        op = self.write()
        before = copy.deepcopy(op)

        self.image().materialize(op, width=2)

        assert op == before

    def test_a_missing_element_is_taken_from_the_prepared_baseline(self):
        image = RuntimeImage()
        image.load(property_op(start=1, count=1), b'\xaa\xbb', width=2)

        result = image.materialize(self.write(prepared_data_hex='0102' '0304'), width=2)

        assert result['prepared_data_hex'] == 'aabb' '0304'

    def test_a_missing_element_is_taken_from_the_inline_baseline(self):
        image = RuntimeImage()
        image.load(property_op(start=2, count=1), b'\xaa\xbb', width=2)

        result = image.materialize(self.write(inline_data_hex='0102' '0304'), width=2)

        assert result['prepared_data_hex'] == '0102' 'aabb'

    def test_the_prepared_baseline_wins_over_the_inline_baseline(self):
        image = RuntimeImage()

        result = image.materialize(self.write(prepared_data_hex='aaaa' 'bbbb', inline_data_hex='0000' '1111'),
                                   width=2)

        assert result['prepared_data_hex'] == 'aaaa' 'bbbb'

    def test_the_baseline_may_come_from_the_image_bindings_in_offset_order(self):
        bindings = [{'offset': 2, 'size': 2, 'data_hex': '0304'}, {'offset': 1, 'size': 2, 'data_hex': '0102'}]

        result = RuntimeImage().materialize(self.write(image_bindings=bindings), width=2)

        assert result['prepared_data_hex'] == '01020304'

    def test_a_baseline_of_the_wrong_extent_is_refused(self):
        with pytest.raises(APDUError):
            RuntimeImage().materialize(self.write(prepared_data_hex='0102'), width=2)

    def test_without_values_and_baseline_the_dependency_is_missing(self):
        with pytest.raises(APDUError):
            RuntimeImage().materialize(self.write(), width=2)

    def test_a_value_of_another_width_is_refused(self):
        with pytest.raises(APDUError):
            self.image().materialize(self.write(), width=1)

    def test_a_baseline_alone_may_serve_without_any_read(self):
        result = RuntimeImage().materialize(self.write(inline_data_hex='01020304'), width=2)

        assert result['prepared_data_hex'] == '01020304'


class TestMaterializeMemory:
    def image(self):
        image = RuntimeImage()
        image.load(memory_op(address=100, size=4), b'\xaa\xbb\xcc\xdd')
        return image

    def write(self, **extra):
        return memory_op('LdCtrlWriteMem', index=1, address=100, size=4, runtime_image_source=[0], **extra)

    def test_the_read_values_become_one_image_binding(self):
        result = self.image().materialize(self.write())

        assert result['image_bindings'] == [{'offset': 100, 'size': 4, 'data_hex': 'aabbccdd'}]

    def test_the_target_is_absolute_memory(self):
        assert self.image().materialize(self.write())['target'] == {'kind': 'absolute_memory'}

    def test_inline_data_is_replaced_by_the_binding(self):
        result = self.image().materialize(self.write(inline_data_hex='00000000'))

        assert 'inline_data_hex' not in result and result['image_bindings'][0]['data_hex'] == 'aabbccdd'

    def test_a_missing_byte_is_taken_from_the_inline_baseline(self):
        image = RuntimeImage()
        image.load(memory_op(address=101, size=2), b'\xaa\xbb')

        result = image.materialize(self.write(inline_data_hex='01020304'))

        assert result['image_bindings'][0]['data_hex'] == '01aabb04'

    def test_without_values_and_baseline_the_dependency_is_missing(self):
        with pytest.raises(APDUError):
            RuntimeImage().materialize(self.write())

    def test_a_partly_missing_dependency_without_baseline_is_refused(self):
        image = RuntimeImage()
        image.load(memory_op(address=100, size=2), b'\xaa\xbb')

        with pytest.raises(APDUError):
            image.materialize(self.write())

    def test_a_baseline_of_the_wrong_extent_is_refused(self):
        with pytest.raises(APDUError):
            self.image().materialize(self.write(inline_data_hex='0102'))

    def test_bound_bytes_win_over_runtime_reads(self):
        bindings = [{'offset': 100, 'size': 4, 'data_hex': '01020304'}]

        result = self.image().materialize(self.write(image_bindings=bindings))

        assert result['image_bindings'] == [{'offset': 100, 'size': 4, 'data_hex': '01020304'}]

    def test_bindings_in_several_pieces_are_joined_in_offset_order(self):
        bindings = [{'offset': 102, 'size': 2, 'data_hex': '0304'}, {'offset': 100, 'size': 2, 'data_hex': '0102'}]

        result = self.image().materialize(self.write(image_bindings=bindings))

        assert result['image_bindings'][0]['data_hex'] == '01020304'

    def test_a_write_with_empty_bindings_takes_the_runtime_values(self):
        result = self.image().materialize(self.write(image_bindings=[]))

        assert result['image_bindings'][0]['data_hex'] == 'aabbccdd'

    def test_the_inline_baseline_does_not_win_over_runtime_values_in_memory(self):
        result = self.image().materialize(self.write(inline_data_hex='01020304'))

        assert result['image_bindings'][0]['data_hex'] == 'aabbccdd'

    def test_bound_bytes_of_another_extent_are_refused(self):
        bindings = [{'offset': 100, 'size': 2, 'data_hex': '0102'}]

        with pytest.raises(APDUError):
            self.image().materialize(self.write(image_bindings=bindings))

    def test_the_binding_starts_at_the_address_of_the_operation(self):
        image = RuntimeImage()
        image.load(memory_op(address=7, size=2), b'\x01\x02')
        op = memory_op('LdCtrlWriteMem', index=1, address=7, size=2, runtime_image_source=[0])

        assert image.materialize(op)['image_bindings'][0]['offset'] == 7


class TestMaterializeRelativeMemory:
    def image(self):
        image = RuntimeImage()
        image.load(relative_op(obj=3, offset=0, size=4), b'\xaa\xbb\xcc\xdd')
        return image

    def write(self, **extra):
        return relative_op('LdCtrlWriteRelMem', index=1, obj=3, offset=0, size=4, runtime_image_source=[0], **extra)

    def test_the_target_is_the_runtime_table_reference(self):
        assert self.image().materialize(self.write())['target'] == {'kind': 'runtime_table_reference'}

    def test_the_binding_starts_at_the_offset(self):
        image = RuntimeImage()
        image.load(relative_op(offset=8, size=2), b'\x01\x02')
        op = relative_op('LdCtrlWriteRelMem', index=1, offset=8, size=2, runtime_image_source=[0])

        assert image.materialize(op)['image_bindings'] == [{'offset': 8, 'size': 2, 'data_hex': '0102'}]

    def test_runtime_reads_win_over_bound_bytes(self):
        bindings = [{'offset': 0, 'size': 4, 'data_hex': '01020304'}]

        result = self.image().materialize(self.write(image_bindings=bindings))

        assert result['image_bindings'][0]['data_hex'] == 'aabbccdd'

    def test_bound_bytes_fill_what_the_reads_lack(self):
        image = RuntimeImage()
        image.load(relative_op(offset=1, size=2), b'\xaa\xbb')
        bindings = [{'offset': 0, 'size': 4, 'data_hex': '01020304'}]

        result = image.materialize(self.write(image_bindings=bindings))

        assert result['image_bindings'][0]['data_hex'] == '01aabb04'


class TestMaterializeWriteMask:
    def image(self):
        image = RuntimeImage()
        image.load(relative_op(offset=0, size=4), bytes(4))
        return image

    def write(self, bindings):
        return relative_op('LdCtrlWriteRelMem', index=1, offset=0, size=4, runtime_image_source=[0],
                           image_bindings=bindings)

    def test_the_masks_of_the_bindings_are_joined_in_offset_order(self):
        bindings = [{'offset': 2, 'size': 2, 'data_hex': '0000', 'write_mask_hex': '00ff'},
                    {'offset': 0, 'size': 2, 'data_hex': '0000', 'write_mask_hex': 'ff00'}]

        result = self.image().materialize(self.write(bindings))

        assert result['image_bindings'][0]['write_mask_hex'] == 'ff0000ff'

    def test_a_binding_without_mask_writes_all_its_bytes_when_another_has_a_mask(self):
        bindings = [{'offset': 0, 'size': 2, 'data_hex': '0000'},
                    {'offset': 2, 'size': 2, 'data_hex': '0000', 'write_mask_hex': '00ff'}]

        result = self.image().materialize(self.write(bindings))

        assert result['image_bindings'][0]['write_mask_hex'] == 'ffff00ff'

    def test_without_any_mask_the_result_has_none(self):
        bindings = [{'offset': 0, 'size': 4, 'data_hex': '00000000'}]

        assert 'write_mask_hex' not in self.image().materialize(self.write(bindings))['image_bindings'][0]

    def test_masks_that_do_not_cover_the_extent_are_refused(self):
        bindings = [{'offset': 0, 'size': 2, 'data_hex': '0000', 'write_mask_hex': 'ff00'}]

        with pytest.raises(APDUError):
            self.image().materialize(self.write(bindings))

    def test_a_mask_that_does_not_fit_its_binding_is_refused(self):
        bindings = [{'offset': 0, 'size': 4, 'data_hex': '00000000', 'write_mask_hex': 'ff'}]

        with refused():
            self.image().materialize(self.write(bindings))

    def test_a_property_write_keeps_its_bindings_and_gets_no_target(self):
        image = RuntimeImage()
        image.load(property_op(start=1, count=1), b'\x01')
        bindings = [{'offset': 0, 'size': 1, 'data_hex': '00', 'write_mask_hex': '0f'}]
        op = property_op('LdCtrlWriteProp', index=1, start=1, count=1, runtime_image_source=[0],
                         image_bindings=bindings)

        result = image.materialize(op)

        assert result['image_bindings'] == bindings and 'target' not in result
        assert result['prepared_data_hex'] == '01'


def plan(*operations, blockers=()):
    return {'operations': [copy.deepcopy(o) for o in operations], 'blockers': [dict(b) for b in blockers]}


def read_then_write(read, write):
    return plan(read, write)


class TestBindDependencies:
    def test_a_write_without_data_depends_on_the_earlier_read_of_its_address(self):
        result = bind_dependencies(plan(memory_op(index=0), memory_op('LdCtrlWriteMem', index=1)))

        assert result['operations'][1]['runtime_image_source'] == [0]

    def test_the_read_itself_gets_no_source(self):
        result = bind_dependencies(plan(memory_op(index=0), memory_op('LdCtrlWriteMem', index=1)))

        assert 'runtime_image_source' not in result['operations'][0]

    def test_a_write_with_inline_data_needs_no_read(self):
        write = memory_op('LdCtrlWriteMem', index=1, inline_data_hex='00000000')

        result = bind_dependencies(plan(memory_op(index=0), write))

        assert 'runtime_image_source' not in result['operations'][1]

    @pytest.mark.parametrize('name', ['LdCtrlWriteMem', 'LdCtrlCompareMem'])
    def test_writes_and_compares_both_take_runtime_values(self, name):
        result = bind_dependencies(plan(memory_op(index=0), memory_op(name, index=1)))

        assert result['operations'][1]['runtime_image_source'] == [0]

    def test_a_relative_compare_takes_runtime_values(self):
        ops = [relative_op(index=0), relative_op('LdCtrlCompareRelMem', index=1)]

        assert bind_dependencies(plan(*ops))['operations'][1]['runtime_image_source'] == [0]

    def test_a_property_compare_takes_runtime_values(self):
        ops = [property_op(index=0), property_op('LdCtrlCompareProp', index=1)]

        assert bind_dependencies(plan(*ops))['operations'][1]['runtime_image_source'] == [0]

    def test_an_operation_that_is_no_transfer_does_not_stop_the_scan(self):
        other = {'operation': 'LdCtrlConnect', 'index': 0, 'attributes': {}}

        result = bind_dependencies(plan(other, memory_op(index=1), memory_op('LdCtrlWriteMem', index=2)))

        assert result['operations'][2]['runtime_image_source'] == [1]

    def test_a_write_without_a_matching_read_does_not_stop_the_scan(self):
        ops = [memory_op(index=0, address=100, size=4), memory_op('LdCtrlWriteMem', index=1, address=900, size=4),
               memory_op('LdCtrlWriteMem', index=2, address=100, size=4)]

        result = bind_dependencies(plan(*ops))

        assert result['operations'][2]['runtime_image_source'] == [0]

    def test_a_single_element_is_a_valid_extent(self):
        result = bind_dependencies(plan(memory_op(index=0, size=1), memory_op('LdCtrlWriteMem', index=1, size=1)))

        assert result['operations'][1]['runtime_image_source'] == [0]

    def test_a_relative_write_depends_on_the_read_of_the_same_object(self):
        result = bind_dependencies(plan(relative_op(index=0, obj=3), relative_op('LdCtrlWriteRelMem', index=1,
                                                                                   obj=3)))

        assert result['operations'][1]['runtime_image_source'] == [0]

    def test_another_object_does_not_supply_values(self):
        result = bind_dependencies(plan(relative_op(index=0, obj=3), relative_op('LdCtrlWriteRelMem', index=1,
                                                                                   obj=4)))

        assert 'runtime_image_source' not in result['operations'][1]

    def test_a_property_write_depends_on_the_read_of_the_same_property(self):
        result = bind_dependencies(plan(property_op(index=0), property_op('LdCtrlWriteProp', index=1)))

        assert result['operations'][1]['runtime_image_source'] == [0]

    @pytest.mark.parametrize('change', [{'obj': 3}, {'pid': 61}])
    def test_another_property_does_not_supply_values(self, change):
        result = bind_dependencies(plan(property_op(index=0), property_op('LdCtrlWriteProp', index=1, **change)))

        assert 'runtime_image_source' not in result['operations'][1]

    def test_another_address_space_does_not_supply_values(self):
        write = memory_op('LdCtrlWriteMem', index=1)
        write['attributes']['AddressSpace'] = 'SystemProperty'

        assert 'runtime_image_source' not in bind_dependencies(plan(memory_op(index=0), write))['operations'][1]

    def test_only_an_earlier_read_supplies_values(self):
        result = bind_dependencies(plan(memory_op('LdCtrlWriteMem', index=0), memory_op(index=1)))

        assert 'runtime_image_source' not in result['operations'][0]

    def test_a_read_that_only_touches_the_range_supplies_values(self):
        read = memory_op(index=0, address=102, size=4)

        result = bind_dependencies(plan(read, memory_op('LdCtrlWriteMem', index=1, address=100, size=4)))

        assert result['operations'][1]['runtime_image_source'] == [0]

    def test_a_read_that_ends_where_the_write_starts_does_not_overlap(self):
        read = memory_op(index=0, address=96, size=4)

        result = bind_dependencies(plan(read, memory_op('LdCtrlWriteMem', index=1, address=100, size=4)))

        assert 'runtime_image_source' not in result['operations'][1]

    def test_a_read_that_starts_where_the_write_ends_does_not_overlap(self):
        read = memory_op(index=0, address=104, size=4)

        result = bind_dependencies(plan(read, memory_op('LdCtrlWriteMem', index=1, address=100, size=4)))

        assert 'runtime_image_source' not in result['operations'][1]

    def test_a_read_that_shares_one_byte_overlaps(self):
        for address in (97, 103):
            read = memory_op(index=0, address=address, size=4)

            result = bind_dependencies(plan(read, memory_op('LdCtrlWriteMem', index=1, address=100, size=4)))

            assert result['operations'][1]['runtime_image_source'] == [0]

    def test_all_overlapping_reads_are_sources_in_plan_order(self):
        reads = [memory_op(index=0, address=100, size=2), memory_op(index=1, address=102, size=2),
                 memory_op(index=2, address=500, size=2)]

        result = bind_dependencies(plan(*reads, memory_op('LdCtrlWriteMem', index=3)))

        assert result['operations'][3]['runtime_image_source'] == [0, 1]

    def test_a_read_after_the_write_is_no_source(self):
        ops = [memory_op(index=0, address=100, size=2), memory_op('LdCtrlWriteMem', index=1),
               memory_op(index=2, address=102, size=2)]

        assert bind_dependencies(plan(*ops))['operations'][1]['runtime_image_source'] == [0]

    def test_other_operations_are_left_alone(self):
        other = {'operation': 'LdCtrlConnect', 'index': 1, 'attributes': {}}

        result = bind_dependencies(plan(memory_op(index=0), other))

        assert result['operations'][1] == other

    def test_the_input_plan_is_not_changed(self):
        original = plan(memory_op(index=0), memory_op('LdCtrlWriteMem', index=1))
        before = copy.deepcopy(original)

        bind_dependencies(original)

        assert original == before

    def test_a_plan_without_blockers_is_complete(self):
        assert bind_dependencies(plan())['resource_binding_complete'] is True

    def test_open_blockers_keep_the_plan_incomplete(self):
        result = bind_dependencies(plan(blockers=[{'code': 'other', 'index': 5}]))

        assert result['resource_binding_complete'] is False


class TestCoveredTransfers:
    def blockers(self, index=1, code='incomplete_transfer_image'):
        return [{'code': code, 'index': index}]

    def run(self, read_size, *, blockers=None, write_size=4, code='incomplete_transfer_image', index=1):
        read = memory_op(index=0, address=100, size=read_size)
        write = memory_op('LdCtrlWriteMem', index=index, address=100, size=write_size)
        return bind_dependencies(plan(read, write, blockers=self.blockers(index, code) if blockers is None
                                      else blockers))

    @pytest.mark.parametrize('code', ['incomplete_transfer_image', 'profile_image_property_unbound'])
    def test_a_read_that_covers_the_write_removes_the_blocker_of_the_unbound_image(self, code):
        result = self.run(4, code=code)

        assert result['blockers'] == [] and result['resource_binding_complete'] is True

    def test_a_read_that_covers_more_than_the_write_covers_it(self):
        assert self.run(8)['blockers'] == []

    def test_a_read_that_covers_only_a_part_keeps_the_blocker(self):
        result = self.run(3)

        assert len(result['blockers']) == 1 and result['resource_binding_complete'] is False

    def test_two_reads_that_together_cover_the_write_remove_the_blocker(self):
        reads = [memory_op(index=0, address=100, size=2), memory_op(index=1, address=102, size=2)]
        write = memory_op('LdCtrlWriteMem', index=2, address=100, size=4)

        result = bind_dependencies(plan(*reads, write, blockers=self.blockers(2)))

        assert result['blockers'] == []

    def test_a_read_that_starts_inside_does_not_cover_the_start_of_the_write(self):
        read = memory_op(index=0, address=101, size=8)
        write = memory_op('LdCtrlWriteMem', index=1, address=100, size=4)

        assert bind_dependencies(plan(read, write, blockers=self.blockers()))['blockers'] != []

    def test_a_read_that_ends_inside_does_not_cover_the_end_of_the_write(self):
        read = memory_op(index=0, address=96, size=8)
        write = memory_op('LdCtrlWriteMem', index=1, address=100, size=5)

        assert bind_dependencies(plan(read, write, blockers=self.blockers()))['blockers'] != []

    def test_only_the_blockers_of_this_operation_are_removed(self):
        result = self.run(4, blockers=[{'code': 'incomplete_transfer_image', 'index': 1},
                                       {'code': 'incomplete_transfer_image', 'index': 9}])

        assert result['blockers'] == [{'code': 'incomplete_transfer_image', 'index': 9}]

    def test_only_the_two_unbound_image_codes_are_removed(self):
        result = self.run(4, blockers=[{'code': 'other', 'index': 1}, {'code': 'incomplete_transfer_image'}])

        assert result['blockers'] == [{'code': 'other', 'index': 1}, {'code': 'incomplete_transfer_image'}]

    def test_a_blocker_without_index_is_kept(self):
        result = self.run(4, blockers=[{'code': 'incomplete_transfer_image'}])

        assert len(result['blockers']) == 1

    def test_an_operation_that_matches_no_read_keeps_its_blocker(self):
        read = memory_op(index=0, address=500, size=4)
        write = memory_op('LdCtrlWriteMem', index=1, address=100, size=4)

        assert bind_dependencies(plan(read, write, blockers=self.blockers()))['blockers'] != []


class TestExtentLimits:
    def test_the_largest_extent_is_accepted(self):
        assert bind_dependencies(plan(memory_op(size=65536)))

    @pytest.mark.parametrize('size', [65537, 0, -1])
    def test_an_extent_beyond_64_kib_or_empty_is_refused(self, size):
        with pytest.raises(APDUError):
            bind_dependencies(plan(memory_op(size=size)))

    def test_a_write_beyond_the_limit_is_refused_too(self):
        with pytest.raises(APDUError):
            bind_dependencies(plan(memory_op('LdCtrlWriteMem', size=65537)))

    def test_a_property_write_without_elements_that_the_planner_blocked_is_skipped(self):
        write = property_op('LdCtrlWriteProp', index=3, count=0)
        blocked = [{'code': 'property_write_without_elements', 'index': 3}]

        result = bind_dependencies(plan(write, blockers=blocked))

        assert result['blockers'] == blocked

    def test_a_property_write_without_elements_that_nobody_blocked_is_refused(self):
        with pytest.raises(APDUError):
            bind_dependencies(plan(property_op('LdCtrlWriteProp', index=3, count=0)))

    def test_a_block_of_another_operation_does_not_excuse_it(self):
        blocked = [{'code': 'property_write_without_elements', 'index': 4}]

        with pytest.raises(APDUError):
            bind_dependencies(plan(property_op('LdCtrlWriteProp', index=3, count=0), blockers=blocked))

    def test_another_blocker_code_does_not_excuse_it(self):
        blocked = [{'code': 'other', 'index': 3}]

        with pytest.raises(APDUError):
            bind_dependencies(plan(property_op('LdCtrlWriteProp', index=3, count=0), blockers=blocked))

    def test_a_blocked_empty_write_does_not_stop_the_next_operation(self):
        ops = [property_op('LdCtrlWriteProp', index=3, count=0), memory_op(index=4, size=2),
               memory_op('LdCtrlWriteMem', index=5, size=2)]
        blocked = [{'code': 'property_write_without_elements', 'index': 3}]

        result = bind_dependencies(plan(*ops, blockers=blocked))

        assert result['operations'][2]['runtime_image_source'] == [4]


class TestPreflightDependencies:
    def test_an_empty_program_is_fine(self):
        assert preflight_dependencies([]) is None

    def test_an_operation_without_dependency_is_fine(self):
        assert preflight_dependencies([memory_op('LdCtrlWriteMem', index=0)]) is None

    def test_a_dependency_on_an_earlier_read_of_the_same_range_is_fine(self):
        ops = [memory_op(index=0), memory_op('LdCtrlWriteMem', index=1, runtime_image_source=[0])]

        assert preflight_dependencies(ops) is None

    def test_a_dependency_on_a_later_operation_is_refused(self):
        ops = [memory_op('LdCtrlWriteMem', index=0, runtime_image_source=[1]), memory_op(index=1)]

        with pytest.raises(APDUError):
            preflight_dependencies(ops)

    def test_a_dependency_on_itself_is_refused(self):
        with pytest.raises(APDUError):
            preflight_dependencies([memory_op(index=0, runtime_image_source=[0])])

    def test_a_dependency_on_an_unknown_operation_is_refused(self):
        with pytest.raises(APDUError):
            preflight_dependencies([memory_op('LdCtrlWriteMem', index=0, runtime_image_source=[9])])

    def test_a_dependency_on_a_write_is_refused_because_only_reads_supply_values(self):
        ops = [memory_op('LdCtrlWriteMem', index=0), memory_op('LdCtrlWriteMem', index=1, runtime_image_source=[0])]

        with pytest.raises(APDUError):
            preflight_dependencies(ops)

    @pytest.mark.parametrize('source', [0, '0', (0,), {0}, None, True], ids=repr)
    def test_a_source_that_is_no_list_is_refused(self, source):
        ops = [memory_op(index=0), memory_op('LdCtrlWriteMem', index=1, runtime_image_source=source)]

        with pytest.raises(APDUError):
            preflight_dependencies(ops)

    @pytest.mark.parametrize('entry', ['0', 0.0, None, True], ids=repr)
    def test_a_source_entry_that_is_no_integer_is_refused(self, entry):
        ops = [memory_op(index=0), memory_op('LdCtrlWriteMem', index=1, runtime_image_source=[entry])]

        with pytest.raises(APDUError):
            preflight_dependencies(ops)

    def test_one_missing_source_among_valid_ones_is_refused(self):
        ops = [memory_op(index=0), memory_op('LdCtrlWriteMem', index=1, runtime_image_source=[0, 5])]

        with pytest.raises(APDUError):
            preflight_dependencies(ops)

    def test_a_read_of_another_address_space_is_unrelated(self):
        read = memory_op(index=0)
        read['attributes']['AddressSpace'] = 'SystemProperty'
        ops = [read, memory_op('LdCtrlWriteMem', index=1, runtime_image_source=[0])]

        with pytest.raises(APDUError):
            preflight_dependencies(ops)

    def test_a_read_of_another_object_is_unrelated(self):
        ops = [relative_op(index=0, obj=3), relative_op('LdCtrlWriteRelMem', index=1, obj=4, runtime_image_source=[0])]

        with pytest.raises(APDUError):
            preflight_dependencies(ops)

    @pytest.mark.parametrize('address', [96, 104])
    def test_a_read_next_to_the_range_is_unrelated(self, address):
        ops = [memory_op(index=0, address=address, size=4),
               memory_op('LdCtrlWriteMem', index=1, address=100, size=4, runtime_image_source=[0])]

        with pytest.raises(APDUError):
            preflight_dependencies(ops)

    @pytest.mark.parametrize('address', [97, 103])
    def test_a_read_that_shares_one_byte_is_related(self, address):
        ops = [memory_op(index=0, address=address, size=4),
               memory_op('LdCtrlWriteMem', index=1, address=100, size=4, runtime_image_source=[0])]

        assert preflight_dependencies(ops) is None

    def test_every_source_must_be_related(self):
        ops = [memory_op(index=0, address=100, size=4), memory_op(index=1, address=500, size=4),
               memory_op('LdCtrlWriteMem', index=2, address=100, size=4, runtime_image_source=[0, 1])]

        with pytest.raises(APDUError):
            preflight_dependencies(ops)

    def test_several_related_sources_are_fine(self):
        ops = [memory_op(index=0, address=100, size=2), memory_op(index=1, address=102, size=2),
               memory_op('LdCtrlWriteMem', index=2, address=100, size=4, runtime_image_source=[0, 1])]

        assert preflight_dependencies(ops) is None

    def test_the_index_of_an_operation_is_its_key_not_its_position(self):
        ops = [memory_op(index=10), memory_op('LdCtrlWriteMem', index=11, runtime_image_source=[10])]

        assert preflight_dependencies(ops) is None

    def test_a_dependency_of_a_read_is_checked_too(self):
        ops = [memory_op(index=0), memory_op(index=1, runtime_image_source=[5])]

        with pytest.raises(APDUError):
            preflight_dependencies(ops)

    def test_a_property_dependency_needs_the_same_property(self):
        ok = [property_op(index=0), property_op('LdCtrlWriteProp', index=1, runtime_image_source=[0])]
        bad = [property_op(index=0), property_op('LdCtrlWriteProp', index=1, pid=61, runtime_image_source=[0])]

        assert preflight_dependencies(ok) is None
        with pytest.raises(APDUError):
            preflight_dependencies(bad)

    def test_a_read_that_follows_a_write_with_a_dependency_may_supply_later_operations(self):
        ops = [memory_op(index=0), memory_op('LdCtrlWriteMem', index=1, runtime_image_source=[0]),
               memory_op(index=2, address=500, size=2),
               memory_op('LdCtrlWriteMem', index=3, address=500, size=2, runtime_image_source=[2])]

        assert preflight_dependencies(ops) is None

    def test_a_load_image_of_a_property_counts_as_a_read(self):
        ops = [property_op('LdCtrlLoadImageProp', index=0),
               property_op('LdCtrlWriteProp', index=1, runtime_image_source=[0])]

        assert preflight_dependencies(ops) is None

    def test_the_whole_load_image_family_counts_as_reads(self):
        ops = [relative_op('LdCtrlLoadImageRelMem', index=0),
               relative_op('LdCtrlWriteRelMem', index=1, runtime_image_source=[0])]

        assert preflight_dependencies(ops) is None
