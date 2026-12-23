"""Bounded reads of a mask resource at an explicitly selected location (address spaces of the KNX standard)."""
import asyncio
from types import SimpleNamespace
from xml.etree import ElementTree as E

import pytest
from xknx.exceptions import ManagementConnectionError

from configuration.conftest import refused
from devices.mask_master import Device, isolated_masks, negative, profile, resource_xml  # noqa: F401
from downloads.ids import safe_id
from knxplain.devices.masks.errors import DeviceNotLoaded, UnsupportedLayout
from knxplain.devices.masks.resources import (ResourceAccess, child, exact, program, require_loaded,
                                              scan_object_types, select)

IO_LIST = (0, 1, 2, 3, 3, 9)


def run(coroutine):
    return asyncio.run(coroutine)


def location(**attributes):
    return E.fromstring('<Location ' + ' '.join(f'{k}="{v}"' for k, v in attributes.items()) + '/>')


def io_list_device(types=IO_LIST, extra=None):
    """A device with PID_IO_LIST (count at element 0, the types from element 1) and the type (PID 1) per index."""
    def answer(count, start):
        if start == 0:
            return len(types).to_bytes(2, 'big')
        return b''.join(kind.to_bytes(2, 'big') for kind in types[start - 1:start - 1 + count])

    properties = {(0, 71): answer, **{(i, 1): kind.to_bytes(2, 'big') for i, kind in enumerate(types)}, **(extra or {})}
    return Device(properties)


def accessor(device, *resources, family='system7', objects=None, style=None):
    return ResourceAccess(device, profile(*resources, family=family, objects=objects), style=style)


def read(name, resource, device=None, **options):
    return run(accessor(device or Device(), resource, **{k: v for k, v in options.items() if k != 'size'}).read(
        name, options.get('size')))


class TestChild:
    def test_a_child_is_found_by_its_local_name(self):
        parent = E.fromstring('<R xmlns="urn:x"><A v="1"/><B v="2"/></R>')

        assert child(parent, 'B').get('v') == '2'

    def test_the_first_of_several_children_wins(self):
        assert child(E.fromstring('<R><A v="1"/><A v="2"/></R>'), 'A').get('v') == '1'

    def test_a_missing_child_is_none(self):
        assert child(E.fromstring('<R><A/></R>'), 'B') is None


class TestSelect:
    def test_the_unique_remote_resource_of_the_name_is_returned(self):
        found = select(profile(resource_xml('A'), resource_xml('B')), 'B')

        assert found.get('Name') == 'B'

    @pytest.mark.parametrize('resources', [(), (resource_xml('B'),), (resource_xml('A'), resource_xml('A')),
                                           (resource_xml('A', access='local'),), (resource_xml('A', access=None),),
                                           (resource_xml('A', access='nonremote'),)], ids=safe_id)
    def test_a_resource_that_is_missing_doubled_or_not_remote_is_refused(self, resources):
        with refused(UnsupportedLayout) as caught:
            select(profile(*resources), 'A')

        assert caught.value.args[0].source == '{definition}: Resource {name} is not available uniquely ({style}).'
        assert caught.value.args[0].values == {'definition': 'MV-0701', 'name': 'A', 'style': None}

    def test_a_local_twin_does_not_make_a_remote_resource_ambiguous(self):
        found = select(profile(resource_xml('A', access='local', length=3), resource_xml('A', length=2)), 'A')

        assert found.find('ResourceType').get('Length') == '2'

    def test_the_style_is_named_in_the_refusal(self):
        with refused(UnsupportedLayout) as caught:
            select(profile(), 'A', style='S1')

        assert caught.value.args[0].values['style'] == 'S1'

    def test_a_resource_without_a_style_serves_every_style(self):
        assert select(profile(resource_xml('A')), 'A', style='S1').get('Name') == 'A'

    def test_a_resource_of_another_style_is_not_selected(self):
        with refused(UnsupportedLayout):
            select(profile(resource_xml('A', style='S2')), 'A', style='S1')

    def test_a_resource_with_a_style_needs_that_style(self):
        with refused(UnsupportedLayout):
            select(profile(resource_xml('A', style='S1')), 'A')

    def test_the_resource_of_the_requested_style_is_selected(self):
        found = select(profile(resource_xml('A', style='S1', length=3), resource_xml('A', style='S2', length=4)),
                       'A', style='S2')

        assert found.find('ResourceType').get('Length') == '4'

    def test_a_styled_and_an_unstyled_resource_are_ambiguous_for_the_style(self):
        resources = (resource_xml('A', style='S1'), resource_xml('A'))

        with refused(UnsupportedLayout):
            select(profile(*resources), 'A', style='S1')
        assert select(profile(*resources), 'A').get('MgmtStyle') is None

    @pytest.mark.parametrize('rights', ['Runtime', 'Configuration', 'Manufacturer'])
    def test_a_readable_resource_is_returned(self, rights):
        assert select(profile(resource_xml('A', rights=rights)), 'A') is not None

    def test_a_resource_that_cannot_be_read_is_refused(self):
        with refused(UnsupportedLayout) as caught:
            select(profile(resource_xml('A', rights='None')), 'A')

        assert caught.value.args[0].source == '{name} is not a readable resource.'
        assert caught.value.args[0].values == {'name': 'A'}

    def test_a_resource_without_access_rights_is_refused(self):
        with refused(UnsupportedLayout) as caught:
            select(profile(resource_xml('A', rights=None)), 'A')

        assert caught.value.args[0].source == '{name} is not a readable resource.'


class TestExact:
    def test_data_of_the_expected_size_is_returned(self):
        assert exact(b'\x01\x02', 2) == b'\x01\x02'

    @pytest.mark.parametrize('data', [b'', b'\x01', b'\x01\x02\x03', bytearray(2)], ids=safe_id)
    def test_other_data_is_refused(self, data):
        with refused(UnsupportedLayout) as caught:
            exact(data, 2)

        assert caught.value.args[0].source == 'Answer length {length} instead of {size}.'

    def test_the_refusal_names_the_lengths(self):
        with refused(UnsupportedLayout) as caught:
            exact(b'\x01', 2)

        assert caught.value.args[0].values == {'length': 1, 'size': 2}

    def test_empty_data_fits_a_size_of_zero(self):
        assert exact(b'', 0) == b''


class AnyMemory(Device):
    """A device whose memory holds the byte 0x12 everywhere."""

    async def memory(self, address, count, max_apdu=15):
        self.calls.append(('memory', address, count))
        return b'\x12' * count


class Endless:
    """A device whose every object answers with the device object type."""

    def __init__(self):
        self.indices = []

    async def property(self, index, pid, count=1, start=1, max_apdu=15):
        self.indices.append(index)
        return b'\x00\x00'


class TestScanObjectTypes:
    def test_the_types_are_read_until_the_first_negative_answer(self):
        device = Device({(0, 1): b'\x00\x00', (1, 1): b'\x00\x01', (2, 1): b'\x01\x02'})

        assert run(scan_object_types(device)) == [0, 1, 258]
        assert [c[1:3] for c in device.calls] == [(0, 1), (1, 1), (2, 1), (3, 1)]

    def test_a_device_with_only_the_device_object_has_one_type(self):
        assert run(scan_object_types(Device({(0, 1): b'\x00\x00'}))) == [0]

    def test_the_scan_stops_at_the_limit_without_a_negative_answer(self):
        device = Endless()

        assert len(run(scan_object_types(device, limit=3))) == 3
        assert device.indices == [0, 1, 2]

    def test_the_default_limit_is_256_objects(self):
        device = Endless()

        assert len(run(scan_object_types(device))) == 256
        assert len(device.indices) == 256

    @pytest.mark.parametrize('error', [ManagementConnectionError('timeout'), TimeoutError(), ValueError('x'),
                                       type('Sub', (ManagementConnectionError,), {})('returned nr_of_elem=0')],
                             ids=['other-text', 'timeout', 'value-error', 'subclass'])
    def test_any_other_error_is_no_end_of_the_list(self, error):
        device = Device({(0, 1): b'\x00\x00', (1, 1): error})

        with pytest.raises(type(error)):
            run(scan_object_types(device))

    @pytest.mark.parametrize('raw', [b'', b'\x00', b'\x00\x00\x00'], ids=safe_id)
    def test_a_type_that_is_not_two_bytes_is_refused(self, raw):
        device = Device({(0, 1): b'\x00\x00', (1, 1): raw})

        with refused(UnsupportedLayout) as caught:
            run(scan_object_types(device))

        assert caught.value.args[0].source == 'Object {index} reports an invalid object type.'
        assert caught.value.args[0].values == {'index': 1}

    def test_a_device_without_any_object_is_refused(self):
        with refused(UnsupportedLayout) as caught:
            run(scan_object_types(Device()))

        assert caught.value.args[0].source == 'Object 0 is not the device object (type 0).'

    def test_a_first_object_that_is_no_device_object_is_refused(self):
        with refused(UnsupportedLayout) as caught:
            run(scan_object_types(Device({(0, 1): b'\x00\x01'})))

        assert caught.value.args[0].source == 'Object 0 is not the device object (type 0).'


class TestObjectTypes:
    def types(self, device, **options):
        return run(accessor(device, **options).object_types())

    def test_the_io_list_is_read_with_a_count_the_list_and_the_count_again(self):
        device = io_list_device()

        assert self.types(device) == list(IO_LIST)
        assert device.calls == [('property', 0, 71, 1, 0), ('property', 0, 71, 6, 1), ('property', 0, 71, 1, 0)]

    def test_the_source_of_the_list_is_remembered(self):
        resources = accessor(io_list_device())
        assert resources.object_list_source is None

        run(resources.object_types())

        assert resources.object_list_source == 'pid_io_list'

    def test_a_four_byte_count_is_accepted(self):
        device = io_list_device(types=(0, 1), extra={(0, 71): lambda count, start: (
            b'\x00\x00\x00\x02' if start == 0 else b'\x00\x00\x00\x01')})

        assert self.types(device) == [0, 1]

    def test_a_device_that_refuses_the_io_list_gives_the_list_by_object_type(self):
        device = Device({(0, 1): b'\x00\x00', (1, 1): b'\x00\x05'})
        resources = accessor(device)

        assert run(resources.object_types()) == [0, 5]
        assert resources.object_list_source == 'object_type_scan'

    @pytest.mark.parametrize('error', [ManagementConnectionError('timeout'), TimeoutError(),
                                       type('Sub', (ManagementConnectionError,), {})('returned nr_of_elem=0')],
                             ids=['other-text', 'timeout', 'subclass'])
    def test_any_other_error_on_the_io_list_is_not_swallowed(self, error):
        with pytest.raises(type(error)):
            self.types(Device({(0, 71): error, (0, 1): b'\x00\x00'}))

    @pytest.mark.parametrize('count_raw', [b'', b'\x01', b'\x00\x00\x01', b'\x00\x00\x00\x00\x01'], ids=safe_id)
    def test_a_count_of_another_width_is_refused(self, count_raw):
        with refused(UnsupportedLayout) as caught:
            self.types(Device({(0, 71): count_raw}))

        assert caught.value.args[0].source == 'Invalid IO_LIST length.'

    @pytest.mark.parametrize('count', [0, 257, 65535])
    def test_a_count_outside_the_object_index_range_is_refused(self, count):
        with refused(UnsupportedLayout) as caught:
            self.types(Device({(0, 71): count.to_bytes(2, 'big')}))

        assert caught.value.args[0].source == 'IO_LIST exceeds the object index limit.'

    @pytest.mark.parametrize('count', [1, 256])
    def test_the_bounds_of_the_count_are_valid(self, count):
        assert len(self.types(io_list_device(types=(0,) * count))) == count

    @pytest.mark.parametrize('size', [0, 1, 2, 5, 7, 12], ids=str)
    def test_a_list_of_the_wrong_size_is_refused(self, size):
        device = Device({(0, 71): lambda count, start: (b'\x00\x03' if start == 0 else bytes(size))})

        with refused(UnsupportedLayout) as caught:
            self.types(device)

        assert caught.value.args[0].source == 'Answer length {length} instead of {size}.'

    def test_a_list_of_the_right_size_is_accepted_for_the_count(self):
        device = Device({(0, 71): lambda count, start: (b'\x00\x02' if start == 0 else bytes(4))})

        assert self.types(device) == [0, 0]

    def test_a_count_that_changes_while_the_list_is_read_is_refused(self):
        counts = [b'\x00\x02', b'\x00\x03']
        device = Device({(0, 71): lambda count, start: counts.pop(0) if start == 0 else bytes(2 * count)})

        with refused(UnsupportedLayout) as caught:
            self.types(device)

        assert caught.value.args[0].source == 'IO_LIST changed during the object resolution.'

    def test_the_same_list_can_be_read_again(self):
        resources = accessor(io_list_device())

        assert run(resources.object_types()) == run(resources.object_types())

    def test_a_list_that_differs_from_the_remembered_one_is_refused(self):
        types = [list(IO_LIST), [0, 1]]
        device = Device({(0, 71): lambda count, start: (
            len(types[0]).to_bytes(2, 'big') if start == 0 else b''.join(t.to_bytes(2, 'big') for t in types[0]))})
        resources = accessor(device)
        run(resources.object_types())
        types[0] = types[1]

        with refused(UnsupportedLayout) as caught:
            run(resources.object_types())

        assert caught.value.args[0].source == 'The IO_LIST mapping changed during the reading.'

    def test_the_same_types_from_another_source_are_refused(self):
        device = io_list_device(types=(0, 1))
        resources = accessor(device)
        run(resources.object_types())
        device.properties[(0, 71)] = negative()

        with refused(UnsupportedLayout) as caught:
            run(resources.object_types())

        assert caught.value.args[0].source == 'The IO_LIST mapping changed during the reading.'

    def test_the_first_list_is_remembered_without_a_comparison(self):
        resources = accessor(io_list_device())

        run(resources.object_types())

        assert resources._object_types == list(IO_LIST)


class TestObjectIndex:
    def index(self, where, device=None, **options):
        return run(accessor(device or io_list_device(), **options).object_index(where))

    @pytest.mark.parametrize('space', ['Property', 'RelativeMemoryByObjectType'])
    def test_an_object_type_is_resolved_through_the_io_list(self, space):
        assert self.index(location(AddressSpace=space, InterfaceObjectRef=9)) == 5

    def test_the_first_object_of_the_type_is_the_default(self):
        assert self.index(location(AddressSpace='Property', InterfaceObjectRef=3)) == 3

    @pytest.mark.parametrize('occurrence, expected', [(0, 3), (1, 4)])
    def test_the_occurrence_selects_among_objects_of_one_type(self, occurrence, expected):
        where = location(AddressSpace='Property', InterfaceObjectRef=3, Occurrence=occurrence)

        assert self.index(where) == expected

    @pytest.mark.parametrize('occurrence, reference', [(2, 3), (-1, 3), (0, 7), (1, 9)])
    def test_an_occurrence_that_does_not_exist_is_refused(self, occurrence, reference):
        where = location(AddressSpace='Property', InterfaceObjectRef=reference, Occurrence=occurrence)

        with refused(UnsupportedLayout) as caught:
            self.index(where)

        assert caught.value.args[0].source == 'Object type {reference}, occurrence {occurrence} is missing.'
        assert caught.value.args[0].values == {'reference': reference, 'occurrence': occurrence}

    @pytest.mark.parametrize('reference', [0, 7, 255])
    def test_a_fixed_object_index_is_used_as_it_is(self, reference):
        device = Device()

        assert self.index(location(AddressSpace='SystemProperty', InterfaceObjectRef=reference), device) == reference
        assert device.calls == []

    @pytest.mark.parametrize('reference', [-1, 256, 1000])
    def test_a_fixed_object_index_outside_the_byte_range_is_refused(self, reference):
        with refused(UnsupportedLayout) as caught:
            self.index(location(AddressSpace='SystemProperty', InterfaceObjectRef=reference), Device())

        assert caught.value.args[0].source == 'Object index outside the address space.'

    def test_a_fixed_index_is_checked_against_the_declared_object_type(self):
        device = Device({(3, 1): b'\x00\x04'})

        with refused(UnsupportedLayout):
            self.index(location(AddressSpace='SystemProperty', InterfaceObjectRef=3), device, objects={3: 3})

    def test_a_fixed_index_with_the_declared_object_type_is_used(self):
        device = Device({(3, 1): b'\x00\x03'})

        assert self.index(location(AddressSpace='SystemProperty', InterfaceObjectRef=3), device, objects={3: 3}) == 3


class TestCheckObjectType:
    def check(self, resources, index):
        return run(resources.check_object_type(index))

    def test_an_undeclared_index_is_not_read(self):
        device = Device()

        self.check(accessor(device, objects={1: 1}), 2)

        assert device.calls == []

    def test_the_device_object_is_never_read(self):
        device = Device()

        self.check(accessor(device, objects={0: 5}), 0)

        assert device.calls == []

    def test_a_profile_without_declared_types_reads_nothing(self):
        device = Device()

        run(ResourceAccess(device, SimpleNamespace(resources=(), family='system7')).check_object_type(3))

        assert device.calls == []

    def test_the_type_of_a_declared_index_is_read_once_per_access(self):
        device = Device({(3, 1): b'\x00\x03'})
        resources = accessor(device, objects={3: 3})

        self.check(resources, 3)
        self.check(resources, 3)

        assert device.calls == [('property', 3, 1, 1, 1)]

    def test_another_type_is_refused_with_the_index_and_both_types(self):
        device = Device({(3, 1): b'\x00\x04'})

        with refused(UnsupportedLayout) as caught:
            self.check(accessor(device, objects={3: 3}), 3)

        assert caught.value.args[0].values == {'index': 3, 'found': 4, 'expected': 3}

    def test_an_answer_that_is_no_type_is_shown_as_hex(self):
        device = Device({(3, 1): b'\x01'})

        with refused(UnsupportedLayout) as caught:
            self.check(accessor(device, objects={3: 3}), 3)

        assert caught.value.args[0].values['found'] == '01'

    def test_a_refused_index_is_read_again_next_time(self):
        device = Device({(3, 1): b'\x00\x04'})
        resources = accessor(device, objects={3: 3})
        for _ in range(2):
            with refused(UnsupportedLayout):
                self.check(resources, 3)

        assert len(device.calls) == 2

    def test_the_type_zero_can_be_declared_for_another_index(self):
        device = Device({(2, 1): b'\x00\x00'})

        self.check(accessor(device, objects={2: 0}), 2)

        assert device.calls == [('property', 2, 1, 1, 1)]


class TestAddress:
    def address(self, resource, device=None, **options):
        resources = accessor(device or Device(), resource, **options)
        return run(resources.address(resources.resource('R')))

    @pytest.mark.parametrize('space', ['StandardMemory', 'LcFilterMemory'])
    def test_a_memory_resource_starts_at_its_start_address(self, space):
        assert self.address(resource_xml('R', space, start=0x116)) == 0x116

    def test_a_missing_start_address_is_zero(self):
        assert self.address(resource_xml('R', 'StandardMemory')) == 0

    @pytest.mark.parametrize('space', ['Constant', 'SystemProperty', 'Property', 'Other'])
    def test_a_space_that_is_no_memory_is_refused(self, space):
        with refused(UnsupportedLayout) as caught:
            self.address(resource_xml('R', space, start=1, pid=1, ref=0))

        assert caught.value.args[0].source == '{space} is not a memory address.'
        assert caught.value.args[0].values == {'space': space}

    @pytest.mark.parametrize('space', ['RelativeMemory', 'RelativeMemoryByObjectType'])
    def test_a_relative_address_adds_the_start_to_the_base_property(self, space):
        device = io_list_device(extra={(3, 7): b'\x01\x00'})
        resource = resource_xml('R', space, start=0x10, pid=7, ref=3)

        assert self.address(resource, device) == 0x110
        assert ('property', 3, 7, 1, 1) in device.calls

    def test_a_relative_base_of_four_bytes_is_accepted(self):
        device = io_list_device(extra={(3, 7): b'\x00\x01\x00\x00'})

        assert self.address(resource_xml('R', 'RelativeMemory', start=1, pid=7, ref=3), device) == 0x10001

    @pytest.mark.parametrize('base', [b'', b'\x01', b'\x00\x00\x01'], ids=safe_id)
    def test_a_relative_base_of_another_width_is_refused(self, base):
        device = io_list_device(extra={(3, 7): base})

        with refused(UnsupportedLayout) as caught:
            self.address(resource_xml('R', 'RelativeMemory', start=1, pid=7, ref=3), device)

        assert caught.value.args[0].source == 'Invalid memory reference.'

    def pointers(self, *flavours, data=b'\x12', target_start=0x20):
        """A chain R -> P1 -> ... -> Pn of pointers, the last one a memory resource of `data` at 0x20."""
        names = [f'P{n}' for n in range(1, len(flavours) + 1)]
        resources = [resource_xml('R', 'Pointer', ptr=names[0])]
        for number, name in enumerate(names):
            following = names[number + 1] if number + 1 < len(names) else None
            kind = flavours[number]
            if following:
                resources.append(resource_xml(name, 'Pointer', ptr=following, flavour=kind, length=len(data)))
            else:
                resources.append(resource_xml(name, 'StandardMemory', start=target_start, flavour=kind,
                                              length=len(data)))
        return resources, Device(memory={target_start: data})

    def follow(self, resources, device, **options):
        resource = accessor(device, *resources, **options)
        return run(resource.address(resource.resource('R')))

    @pytest.mark.parametrize('data, expected', [(b'\x12', 0x12), (b'\x01\x02', 0x102), (b'\x00\x00\x01\x02', 0x102)],
                             ids=safe_id)
    def test_a_pointer_resource_holds_the_address(self, data, expected):
        resources, device = self.pointers('Ptr_StandardMemory', data=data)

        assert self.follow(resources, device) == expected

    def test_a_pointer_of_the_100_flavour_adds_0x100(self):
        resources, device = self.pointers('Ptr_StandardMemory100', data=b'\x12')

        assert self.follow(resources, device) == 0x112

    @pytest.mark.parametrize('flavour', ['Ptr_Other', 'Ptr_StandardMemory1', 'ptr_standardmemory', ''], ids=safe_id)
    def test_a_pointer_of_another_flavour_is_refused(self, flavour):
        resources, device = self.pointers(flavour)

        with refused(UnsupportedLayout) as caught:
            self.follow(resources, device)

        assert caught.value.args[0].source == 'Unknown pointer format.'

    @pytest.mark.parametrize('data', [b'\x00\x00\x01', b'\x00\x00\x00\x00\x01'], ids=safe_id)
    def test_a_pointer_of_another_width_is_refused(self, data):
        resources, device = self.pointers('Ptr_StandardMemory', data=data)

        with refused(UnsupportedLayout) as caught:
            self.follow(resources, device)

        assert caught.value.args[0].source == 'Unknown pointer format.'

    def test_a_pointer_without_a_flavour_is_refused(self):
        resources, device = self.pointers(None)

        with refused(UnsupportedLayout):
            self.follow(resources, device)

    def test_a_pointer_to_a_missing_resource_is_refused(self):
        with refused(UnsupportedLayout):
            self.follow([resource_xml('R', 'Pointer', ptr='Missing')], Device())

    def test_a_chain_of_eight_pointers_is_followed(self):
        resources, _ = self.pointers(*['Ptr_StandardMemory'] * 8)

        assert self.follow(resources, AnyMemory()) == 0x12

    def test_a_chain_of_nine_pointers_is_refused(self):
        resources, _ = self.pointers(*['Ptr_StandardMemory'] * 9)

        with refused(UnsupportedLayout) as caught:
            self.follow(resources, AnyMemory())

        assert caught.value.args[0].source == 'Cyclic resource pointers.'

    def test_a_pointer_that_points_to_itself_is_refused(self):
        resources = [resource_xml('R', 'Pointer', ptr='P1'),
                     resource_xml('P1', 'Pointer', ptr='P1', flavour='Ptr_StandardMemory')]

        with refused(UnsupportedLayout) as caught:
            self.follow(resources, Device())

        assert caught.value.args[0].source == 'Cyclic resource pointers.'

    def test_a_cycle_over_two_pointers_is_refused(self):
        resources = [resource_xml('R', 'Pointer', ptr='P1'),
                     resource_xml('P1', 'Pointer', ptr='P2', flavour='Ptr_StandardMemory'),
                     resource_xml('P2', 'Pointer', ptr='P1', flavour='Ptr_StandardMemory')]

        with refused(UnsupportedLayout) as caught:
            self.follow(resources, Device())

        assert caught.value.args[0].source == 'Cyclic resource pointers.'

    def test_the_pointer_of_a_table_is_read_from_memory_and_the_table_from_there(self):
        resources = [resource_xml('Table', 'Pointer', ptr='TablePtr', length=3),
                     resource_xml('TablePtr', 'StandardMemory', start=0x20, flavour='Ptr_StandardMemory100')]
        device = Device(memory={0x20: b'\x40', 0x140: b'\x01\x02\x03'})
        resource = accessor(device, *resources)

        assert run(resource.read('Table')) == b'\x01\x02\x03'
        assert device.calls == [('memory', 0x20, 1), ('memory', 0x140, 3)]


class TestRead:
    def test_a_constant_is_the_start_address_as_a_number(self):
        assert read('R', resource_xml('R', 'Constant', start=0x0102, length=2)) == b'\x01\x02'

    def test_a_constant_has_the_length_of_the_resource_type(self):
        assert read('R', resource_xml('R', 'Constant', start=1, length=4)) == b'\x00\x00\x00\x01'

    def test_a_given_size_replaces_the_length_of_the_resource_type(self):
        assert read('R', resource_xml('R', 'Constant', start=1, length=4), size=2) == b'\x00\x01'

    @pytest.mark.parametrize('size', [1, 65536])
    def test_the_bounds_of_the_size_are_valid(self, size):
        assert len(read('R', resource_xml('R', 'Constant', start=0, length=size))) == size

    @pytest.mark.parametrize('size', [0, -1, 65537])
    def test_a_size_outside_the_bounded_range_is_refused(self, size):
        with refused(UnsupportedLayout) as caught:
            read('R', resource_xml('R', 'Constant', start=0, length=size))

        assert caught.value.args[0].source == 'Resource length outside the bounded read range.'

    def test_the_given_size_is_checked_too(self):
        with refused(UnsupportedLayout):
            read('R', resource_xml('R', 'Constant', start=0, length=2), size=0)

    def test_a_resource_without_a_location_is_incomplete(self):
        bare = '<Resource Name="R" Access="remote"><AccessRights Read="Runtime"/><ResourceType Length="1"/></Resource>'

        with refused(UnsupportedLayout) as caught:
            read('R', bare)

        assert caught.value.args[0].source == 'Incomplete resource.'

    def test_a_resource_without_a_type_is_incomplete(self):
        bare = ('<Resource Name="R" Access="remote"><AccessRights Read="Runtime"/>'
                '<Location AddressSpace="Constant" StartAddress="1"/></Resource>')

        with refused(UnsupportedLayout) as caught:
            read('R', bare)

        assert caught.value.args[0].source == 'Incomplete resource.'

    @pytest.mark.parametrize('space', ['SystemProperty', 'Property'])
    def test_a_property_resource_is_read_from_the_object_and_property(self, space):
        device = io_list_device(extra={(3, 11): b'\x01\x02\x03\x04\x05\x06'})
        resource = resource_xml('R', space, start=0, length=6, pid=11, ref=3)

        assert read('R', resource, device) == b'\x01\x02\x03\x04\x05\x06'
        assert ('property', 3, 11, 1, 1) in device.calls

    def test_a_property_without_a_start_address_is_read_from_its_start(self):
        device = Device({(0, 11): b'\x01\x02'})

        assert read('R', resource_xml('R', 'SystemProperty', length=2, pid=11, ref=0), device) == b'\x01\x02'

    @pytest.mark.parametrize('start', [1, 2, 255])
    def test_a_property_byte_offset_is_refused(self, start):
        with refused(UnsupportedLayout) as caught:
            read('R', resource_xml('R', 'SystemProperty', start=start, length=2, pid=11, ref=0), Device())

        assert caught.value.args[0].source == 'Unsupported property byte offset.'

    def test_a_property_answer_of_another_length_is_refused(self):
        with refused(UnsupportedLayout) as caught:
            read('R', resource_xml('R', 'SystemProperty', start=0, length=3, pid=11, ref=0),
                 Device({(0, 11): b'\x01\x02'}))

        assert caught.value.args[0].source == 'Answer length {length} instead of {size}.'

    def test_a_memory_resource_is_read_from_memory(self):
        device = Device(memory={0x116: b'\x01\x02\x03'})

        assert read('R', resource_xml('R', 'StandardMemory', start=0x116, length=3), device) == b'\x01\x02\x03'
        assert device.calls == [('memory', 0x116, 3)]

    def test_a_filter_memory_resource_is_read_from_the_router_memory(self):
        device = Device(router={0x10: b'\x01\x02'})

        assert read('R', resource_xml('R', 'LcFilterMemory', start=0x10, length=2), device) == b'\x01\x02'
        assert device.calls == [('router', 0x10, 2)]

    def test_a_memory_answer_of_another_length_is_refused(self):
        with refused(UnsupportedLayout):
            read('R', resource_xml('R', 'StandardMemory', start=0x10, length=3), Device(memory={0x10: b'\x01'}))

    def test_a_router_memory_answer_of_another_length_is_refused(self):
        with refused(UnsupportedLayout):
            read('R', resource_xml('R', 'LcFilterMemory', start=0x10, length=3), Device(router={0x10: b'\x01'}))

    def test_the_first_address_of_the_memory_can_be_read(self):
        device = Device(memory={0: b'\x01\x02'})

        assert read('R', resource_xml('R', 'StandardMemory', start=0, length=2), device) == b'\x01\x02'

    def test_the_end_of_the_16_bit_memory_can_be_read(self):
        device = Device(memory={0xFFFE: b'\x01\x02'})

        assert read('R', resource_xml('R', 'StandardMemory', start=0xFFFE, length=2), device) == b'\x01\x02'

    @pytest.mark.parametrize('start, length', [(0xFFFF, 2), (0x10000, 1), (0xFFF0, 17)])
    def test_a_region_beyond_the_16_bit_memory_is_refused(self, start, length):
        with refused(UnsupportedLayout) as caught:
            read('R', resource_xml('R', 'StandardMemory', start=start, length=length), Device())

        assert caught.value.args[0].source == 'Memory region outside the KNX address space.'

    def test_the_memory_of_a_system_b_device_has_24_bits(self):
        device = Device(memory={0xFFFFFE: b'\x01\x02', 0x10000: b'\x03'})

        assert read('R', resource_xml('R', 'StandardMemory', start=0xFFFFFE, length=2), device,
                    family='system_b') == b'\x01\x02'
        assert read('R', resource_xml('R', 'StandardMemory', start=0x10000, length=1), device,
                    family='system_b') == b'\x03'

    @pytest.mark.parametrize('start, length', [(0xFFFFFF, 2), (0x1000000, 1)])
    def test_a_region_beyond_the_24_bit_memory_is_refused(self, start, length):
        with refused(UnsupportedLayout):
            read('R', resource_xml('R', 'StandardMemory', start=start, length=length), Device(), family='system_b')

    def test_a_relative_memory_resource_is_read_at_the_base_of_its_object(self):
        device = io_list_device(extra={(3, 7): b'\x01\x00'})
        device.memory_bytes[0x110] = b'\xaa\xbb'
        resource = resource_xml('R', 'RelativeMemory', start=0x10, length=2, pid=7, ref=3)

        assert read('R', resource, device) == b'\xaa\xbb'

    def test_a_resource_that_is_not_declared_is_refused(self):
        with refused(UnsupportedLayout):
            read('Missing', resource_xml('R', 'Constant', start=1))


class TestByteTable:
    TABLE = bytes((2, 0x11, 0x05, 0x08, 0x01))

    def table(self, resource, device, **options):
        return run(accessor(device, resource, **options).byte_table('T'))

    def property_device(self, data=None, count_raw=b'\x00\x05', counts=None):
        """A device whose property holds `data`; the count (element 0) comes from `count_raw`, or one by one."""
        sequence = list(counts or [])
        data = self.TABLE if data is None else data

        def answer(count, start):
            if start == 0:
                return sequence.pop(0) if sequence else count_raw
            return data

        return Device({(0, 30): answer})

    PROPERTY = resource_xml('T', 'SystemProperty', start=0, length=1, pid=30, ref=0)

    @pytest.mark.parametrize('space', ['SystemProperty', 'Property'])
    def test_a_property_table_is_read_with_its_count_and_checked_again(self, space):
        device = io_list_device(extra={(3, 30): lambda count, start: b'\x00\x05' if start == 0 else self.TABLE})

        found = self.table(resource_xml('T', space, start=0, length=1, pid=30, ref=3), device)

        assert found == (None, self.TABLE)
        assert [c for c in device.calls if c[1:3] == (3, 30)] == [('property', 3, 30, 1, 0), ('property', 3, 30, 5, 1),
                                                                  ('property', 3, 30, 1, 0)]

    def test_a_four_byte_count_is_accepted(self):
        assert self.table(self.PROPERTY, self.property_device(count_raw=b'\x00\x00\x00\x05')) == (None, self.TABLE)

    @pytest.mark.parametrize('raw', [b'', b'\x05', b'\x00\x00\x05'], ids=safe_id)
    def test_a_count_of_another_width_is_refused(self, raw):
        with refused(UnsupportedLayout) as caught:
            self.table(self.PROPERTY, self.property_device(count_raw=raw))

        assert caught.value.args[0].source == 'Invalid property count.'

    @pytest.mark.parametrize('count', [0, 512, 65535])
    def test_a_count_outside_the_table_range_is_refused(self, count):
        with refused(UnsupportedLayout) as caught:
            self.table(self.PROPERTY, self.property_device(count_raw=count.to_bytes(2, 'big')))

        assert caught.value.args[0].source == 'Invalid byte table length.'

    @pytest.mark.parametrize('count', [1, 511])
    def test_the_bounds_of_the_count_are_valid(self, count):
        device = self.property_device(data=bytes(count), count_raw=count.to_bytes(2, 'big'))

        assert self.table(self.PROPERTY, device)[1] == bytes(count)

    def test_a_table_of_another_length_is_refused(self):
        with refused(UnsupportedLayout) as caught:
            self.table(self.PROPERTY, self.property_device(data=self.TABLE[:-1]))

        assert caught.value.args[0].source == 'Answer length {length} instead of {size}.'

    def test_a_count_that_changes_while_the_table_is_read_is_refused(self):
        device = self.property_device(counts=[b'\x00\x05', b'\x00\x06'])

        with refused(UnsupportedLayout) as caught:
            self.table(self.PROPERTY, device)

        assert caught.value.args[0].source == 'The property count changed during the reading.'

    def memory_table(self, address=0x100, data=None, start=None):
        data = self.TABLE if data is None else data
        resource = resource_xml('T', 'StandardMemory', start=address if start is None else start, length=1)
        return resource, Device(memory={address: data})

    def test_a_memory_table_is_read_with_its_count_byte_first(self):
        resource, device = self.memory_table()

        assert self.table(resource, device) == (0x100, self.TABLE)
        assert device.calls == [('memory', 0x100, 1), ('memory', 0x100, 5)]

    def test_a_table_at_the_first_address_of_the_memory_is_read(self):
        resource, device = self.memory_table(address=0)

        assert self.table(resource, device) == (0, self.TABLE)

    def test_the_table_at_the_end_of_the_16_bit_memory_fits(self):
        resource, device = self.memory_table(address=0xFFFB, data=self.TABLE)

        assert self.table(resource, device) == (0xFFFB, self.TABLE)

    def test_a_table_that_ends_beyond_the_16_bit_memory_is_refused(self):
        resource, device = self.memory_table(address=0xFFFC, data=self.TABLE)

        with refused(UnsupportedLayout) as caught:
            self.table(resource, device)

        assert caught.value.args[0].source == 'Byte table exceeds the 16-bit memory.'

    def test_an_empty_table_at_the_last_address_fits(self):
        resource, device = self.memory_table(address=0xFFFF, data=b'\x00')

        assert self.table(resource, device) == (0xFFFF, b'\x00')

    def test_a_table_outside_the_16_bit_memory_is_refused(self):
        with refused(UnsupportedLayout) as caught:
            self.table(resource_xml('T', 'StandardMemory', start=0x10000, length=1), Device())

        assert caught.value.args[0].source == 'Byte table outside the 16-bit memory.'

    def test_a_count_that_changes_while_the_table_is_read_is_refused_in_memory(self):
        calls = []

        class Changing(Device):
            async def memory(self, address, count, max_apdu=15):
                calls.append(count)
                return b'\x02' if count == 1 else bytes((3, 0, 0, 0, 0))

        with refused(UnsupportedLayout) as caught:
            self.table(resource_xml('T', 'StandardMemory', start=0x100, length=1), Changing())

        assert caught.value.args[0].source == 'The table length changed during the reading.'

    def test_a_count_answer_of_another_length_is_refused(self):
        with refused(UnsupportedLayout):
            self.table(resource_xml('T', 'StandardMemory', start=0x100, length=1), Device(memory={0x100: b''}))

    def test_a_table_answer_of_another_length_is_refused(self):
        class Short(Device):
            async def memory(self, address, count, max_apdu=15):
                return b'\x02' if count == 1 else b'\x02\x00'

        with refused(UnsupportedLayout):
            self.table(resource_xml('T', 'StandardMemory', start=0x100, length=1), Short())

    def test_a_table_behind_a_pointer_is_read_from_the_pointed_address(self):
        resources = (resource_xml('T', 'Pointer', ptr='TP'),
                     resource_xml('TP', 'StandardMemory', start=0x20, flavour='Ptr_StandardMemory', length=1))
        device = Device(memory={0x20: b'\x80', 0x80: self.TABLE})

        assert run(accessor(device, *resources).byte_table('T')) == (0x80, self.TABLE)


class TestProgram:
    APPLICATION = bytes((0x00, 0x83, 0x00, 0xB0, 0x05))

    def program(self, resource, device, **options):
        style = options.pop('style', None)
        return run(program(device, profile(resource, **options), style=style))

    def test_the_application_id_and_its_object_index_are_returned(self):
        resource = resource_xml('ApplicationId', 'SystemProperty', start=0, length=5, pid=13, ref=3)

        assert self.program(resource, Device({(3, 13): self.APPLICATION})) == (3, self.APPLICATION)

    def test_a_four_byte_application_id_gets_a_leading_zero(self):
        resource = resource_xml('ApplicationId', 'SystemProperty', start=0, length=4, pid=13, ref=3)

        assert self.program(resource, Device({(3, 13): self.APPLICATION[1:]})) == (3, self.APPLICATION)

    @pytest.mark.parametrize('length', [1, 3, 6, 9])
    def test_an_application_id_of_another_length_is_refused(self, length):
        resource = resource_xml('ApplicationId', 'SystemProperty', start=0, length=length, pid=13, ref=3)

        with refused(UnsupportedLayout) as caught:
            self.program(resource, Device({(3, 13): bytes(length)}))

        assert caught.value.args[0].source == 'Unknown ApplicationId format.'

    def test_an_application_id_in_memory_has_no_object_index(self):
        resource = resource_xml('ApplicationId', 'StandardMemory', start=0x100, length=5)

        assert self.program(resource, Device(memory={0x100: self.APPLICATION})) == (None, self.APPLICATION)

    def test_a_property_by_object_type_finds_its_index_through_the_io_list(self):
        resource = resource_xml('ApplicationId', 'Property', start=0, length=5, pid=13, ref=9)

        assert self.program(resource, io_list_device(extra={(5, 13): self.APPLICATION})) == (5, self.APPLICATION)

    def test_the_style_selects_the_resource(self):
        styled = resource_xml('ApplicationId', 'SystemProperty', start=0, length=5, pid=13, ref=3, style='S1')

        assert self.program(styled, Device({(3, 13): self.APPLICATION}), style='S1') == (3, self.APPLICATION)
        with refused(UnsupportedLayout):
            self.program(styled, Device({(3, 13): self.APPLICATION}))

    def test_a_mask_without_an_application_id_is_refused(self):
        with refused(UnsupportedLayout):
            run(program(Device(), profile()))


class TestRequireLoaded:
    def resources(self, **states):
        """Resources that read one byte of the state from property 5 of the object of that name's position."""
        names = list(states)
        declared = [resource_xml(name, 'SystemProperty', start=0, length=1, pid=5, ref=number)
                    for number, name in enumerate(names)]
        device = Device({(number, 5): state for number, state in enumerate(states.values())})
        return accessor(device, *declared), device

    def test_loaded_resources_pass(self):
        resources, device = self.resources(A=b'\x01', B=b'\x01')

        run(require_loaded(resources, ('A', 'B')))

        assert [call[1] for call in device.calls] == [0, 1]

    def test_no_names_pass_without_a_read(self):
        resources, device = self.resources(A=b'\x00')

        run(require_loaded(resources, ()))

        assert device.calls == []

    @pytest.mark.parametrize('state', [b'\x00', b'\x02', b'\x03', b'\x04', b'\x05'], ids=safe_id)
    def test_a_resource_in_another_state_is_refused_with_its_name(self, state):
        resources, _ = self.resources(A=b'\x01', B=state)

        with refused(DeviceNotLoaded) as caught:
            run(require_loaded(resources, ('A', 'B')))

        assert caught.value.args[0].source == '{name}: not loaded.'
        assert caught.value.args[0].values == {'name': 'B'}

    def test_the_check_stops_at_the_first_resource_that_is_not_loaded(self):
        resources, device = self.resources(A=b'\x00', B=b'\x01')

        with refused(DeviceNotLoaded):
            run(require_loaded(resources, ('A', 'B')))

        assert [call[1] for call in device.calls] == [0]
