"""The configuration reader: read plan, read-only guard, property and memory reads, and the capture of a device.

The capture runs against `fake_device.FakeDevice`, a device in memory. The planning and the validation functions
are called directly. No bus and no network.
"""
import asyncio
import hashlib
import json
import re
from collections import Counter
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from xknx.exceptions import ManagementConnectionError
from xknx.telegram import apci

from configuration.conftest import APP, SEGMENT, make_app, refused, translated
from configuration.fake_device import FakeDevice, FakeManagement, system1_device, system2_device
from knxplain.configuration import reader
from knxplain.configuration.errors import ConfigurationReadError
from knxplain.configuration.object_resolution import ObjectResolver
from knxplain.devices.masks.catalog import profile_for_application
from knxplain.devices.reader import access_for, read_raw_tables
from knxplain import i18n
from knxplain.i18n import t, using_language
from knxplain.transport.answers import NEGATIVE_VALUE_ANSWER

ERROR = ConfigurationReadError
PROGRAM = 'ApplicationNumber="5" ApplicationVersion="2"'
SECOND = f'{APP}_AS-0200'


def absolute(address, size, identifier=SEGMENT):
    return f'<AbsoluteSegment Id="{identifier}" Address="{address}" Size="{size}"/>'


def relative(index, offset, size, identifier=SEGMENT):
    return (f'<RelativeSegment Id="{identifier}" LoadStateMachine="{index}" Offset="{offset}" '
            f'Size="{size}"/>')


def plan_of(mask='MV-0010', **parts):
    return reader.compile_read_plan(make_app(mask, **parts))


def only_segment(plan):
    (segment,) = plan['segments']
    return segment


class TestPlanStructure:
    def test_an_absolute_segment_becomes_one_planned_range(self):
        plan = plan_of(program=PROGRAM)

        assert plan['segments'] == [{'id': SEGMENT, 'kind': 'absolute', 'address': 256, 'size': 256}]

    def test_the_plan_names_the_mask_and_the_program_to_expect(self):
        plan = plan_of('MV-0020', program=PROGRAM, code=absolute(256, 256))

        assert plan['mask'] == 0x0020
        assert plan['program'] == {'manufacturer': 0x83, 'number': 5, 'version': 2}

    def test_a_program_without_number_and_version_expects_minus_one(self):
        plan = plan_of()

        assert plan['program'] == {'manufacturer': 0x83, 'number': -1, 'version': -1}

    def test_a_product_without_metadata_reads_no_properties(self):
        plan = plan_of()

        assert (plan['properties'], plan['load_properties'], plan['resource_properties'],
                plan['reference_properties']) == ([], [], [], [])
        assert 'write_properties' not in plan

    def test_a_segment_that_only_a_table_names_is_not_read(self):
        tables = (f'<AddressTable CodeSegment="{SECOND}" Offset="0" MaxEntries="8"/>'
                  f'<AssociationTable CodeSegment="{SECOND}" Offset="16" MaxEntries="8"/>')
        code = absolute(256, 256) + absolute(512, 64, SECOND)

        plan = plan_of(code=code, tables=tables)

        assert [s['id'] for s in plan['segments']] == [SEGMENT]

    def test_a_segment_that_nothing_names_is_not_read(self):
        plan = plan_of(code=absolute(256, 256) + absolute(512, 64, SECOND))

        assert [s['id'] for s in plan['segments']] == [SEGMENT]

    def test_a_segment_that_a_memory_parameter_names_is_read(self):
        static = f'<Memory CodeSegment="{SECOND}" Offset="0" BitOffset="0"/>'
        code = absolute(256, 256) + absolute(512, 64, SECOND)

        plan = plan_of(code=code, static=static)

        assert [s['id'] for s in plan['segments']] == [SEGMENT, SECOND]

    def test_a_segment_named_twice_is_planned_once(self):
        static = f'<Memory CodeSegment="{SEGMENT}" Offset="0" BitOffset="0"/>'

        plan = plan_of(static=static)

        assert len(plan['segments']) == 1


class TestAllocatedSegments:
    ALLOCATION = '<LdCtrlAbsSegment MemType="{kind}" Address="{address}" Size="{size}"/>'

    def planned(self, kind=3, address=512, size=64, tables=None):
        static = self.ALLOCATION.format(kind=kind, address=address, size=size)
        parts = {} if tables is None else {'tables': tables}
        plan = plan_of(code=absolute(256, 256) + absolute(512, 64, SECOND), static=static, **parts)
        return [s['id'] for s in plan['segments']]

    def test_an_absolute_segment_that_a_load_procedure_allocates_is_read(self):
        assert self.planned() == [SEGMENT, SECOND]

    @pytest.mark.parametrize(('kind', 'address', 'size'), [(2, 512, 64), (3, 513, 64), (3, 512, 65)])
    def test_an_allocation_of_another_memory_type_or_range_does_not_count(self, kind, address, size):
        assert self.planned(kind, address, size) == [SEGMENT]

    def test_an_allocated_segment_of_a_table_is_not_read_for_that_reason(self):
        tables = (f'<AddressTable CodeSegment="{SECOND}" Offset="0" MaxEntries="8"/>'
                  f'<AssociationTable CodeSegment="{SECOND}" Offset="16" MaxEntries="8"/>')

        assert self.planned(tables=tables) == [SEGMENT]

    def test_a_relative_segment_is_read_without_any_allocation(self):
        plan = plan_of('MV-0020', code=absolute(256, 256) + relative(3, 0, 16, SECOND))

        assert [s['id'] for s in plan['segments']] == [SEGMENT, SECOND]

    def test_a_relative_segment_of_a_table_is_not_read_for_that_reason(self):
        tables = (f'<AddressTable CodeSegment="{SECOND}" Offset="0" MaxEntries="8"/>'
                  f'<AssociationTable CodeSegment="{SECOND}" Offset="16" MaxEntries="8"/>')

        plan = plan_of('MV-0020', code=absolute(256, 256) + relative(3, 0, 16, SECOND), tables=tables)

        assert [s['id'] for s in plan['segments']] == [SEGMENT]


class TestAbsoluteRanges:
    @pytest.mark.parametrize(('address', 'size'), [
        (0, 1), (256, 256), (0, 65536), (0xFFFF00, 256), (0xFFFFFF, 1)])
    def test_a_range_inside_the_address_space_is_planned(self, address, size):
        plan = plan_of(code=absolute(address, size))

        assert only_segment(plan)['address'] == address
        assert only_segment(plan)['size'] == size

    @pytest.mark.parametrize(('address', 'size'), [
        (-1, 16), (0, 0), (0, -1), (0, 65537), (0xFFFF01, 256), (0x1000000, 1)])
    def test_a_range_outside_the_limits_is_refused(self, address, size):
        with refused(ERROR):
            plan_of(code=absolute(address, size))

    @pytest.mark.parametrize('code', [
        f'<AbsoluteSegment Id="{SEGMENT}" Size="16"/>',
        f'<AbsoluteSegment Id="{SEGMENT}" Address="256"/>'])
    def test_a_range_without_address_or_size_is_refused(self, code):
        with refused(ERROR):
            plan_of(code=code)


class TestRelativeRanges:
    @pytest.mark.parametrize(('index', 'offset', 'size'), [(0, 0, 1), (255, 0, 16), (3, 100, 65536)])
    def test_a_range_inside_the_limits_is_planned(self, index, offset, size):
        plan = plan_of('MV-0020', code=relative(index, offset, size))

        assert only_segment(plan) == {'id': SEGMENT, 'kind': 'relative', 'object_index': index,
                                      'offset': offset, 'size': size}

    def test_a_missing_offset_counts_as_zero(self):
        code = f'<RelativeSegment Id="{SEGMENT}" LoadStateMachine="2" Size="8"/>'

        assert only_segment(plan_of('MV-0020', code=code))['offset'] == 0

    @pytest.mark.parametrize(('index', 'offset', 'size'), [
        (-1, 0, 16), (256, 0, 16), (3, -1, 16), (3, 0, 0), (3, 0, 65537)])
    def test_a_range_outside_the_limits_is_refused(self, index, offset, size):
        with refused(ERROR):
            plan_of('MV-0020', code=relative(index, offset, size))

    def test_a_range_without_object_index_is_refused(self):
        code = f'<RelativeSegment Id="{SEGMENT}" Offset="0" Size="16"/>'

        with refused(ERROR):
            plan_of('MV-0020', code=code)


class TestUnresolvableRanges:
    def test_a_segment_of_another_kind_is_refused(self):
        code = f'<AbsoluteSegment Id="{SEGMENT}" Address="256" Size="16"/><Segment Id="{SECOND}" Size="8"/>'
        static = f'<Memory CodeSegment="{SECOND}" Offset="0" BitOffset="0"/>'

        with refused(ERROR):
            plan_of(code=code, static=static)

    def test_a_reference_to_a_missing_segment_is_refused(self):
        static = f'<Memory CodeSegment="{APP}_AS-0999" Offset="0" BitOffset="0"/>'

        with refused(ERROR):
            plan_of(static=static)

    def test_a_product_without_any_readable_range_is_refused(self):
        with refused(ERROR):
            plan_of(code='', tables='', object_table='')

    def test_ranges_beyond_the_read_limit_together_are_refused(self):
        code = absolute(0, 40000) + absolute(0x10000, 25537, SECOND)
        static = f'<Memory CodeSegment="{SECOND}" Offset="0" BitOffset="0"/>'

        with refused(ERROR):
            plan_of(code=code, static=static)

    def test_ranges_that_fill_the_read_limit_exactly_are_planned(self):
        code = absolute(0, 40000) + absolute(0x10000, 25536, SECOND)
        static = f'<Memory CodeSegment="{SECOND}" Offset="0" BitOffset="0"/>'

        assert len(plan_of(code=code, static=static)['segments']) == 2

    @pytest.mark.parametrize('mask', ['MV-0900', 'MV-091A'])
    def test_a_mask_without_configuration_support_is_refused(self, mask):
        with refused(ERROR):
            plan_of(mask)


class TestPropertyParameters:
    def planned(self, *properties, **parts):
        static = ''.join(f'<Property ObjectIndex="{i}" PropertyId="{p}"/>' for i, p in properties)
        return plan_of('MV-0020', static=static, **parts)

    def test_properties_are_listed_sorted_and_once(self):
        plan = self.planned((3, 9), (1, 12), (3, 9), (3, 7))

        assert plan['properties'] == [(1, 12), (3, 7), (3, 9)]

    @pytest.mark.parametrize(('index', 'pid'), [(0, 1), (255, 255), (0, 255)])
    def test_properties_at_the_edges_of_the_ranges_are_planned(self, index, pid):
        assert self.planned((index, pid))['properties'] == [(index, pid)]

    @pytest.mark.parametrize(('index', 'pid'), [(-1, 7), (256, 7), (3, 0), (3, 256)])
    def test_properties_outside_the_ranges_are_refused(self, index, pid):
        with refused(ERROR):
            self.planned((index, pid))

    def test_a_property_without_object_index_is_refused(self):
        with refused(ERROR):
            plan_of('MV-0020', static='<Property PropertyId="7"/>')

    def test_a_property_without_id_is_refused(self):
        with refused(ERROR):
            plan_of('MV-0020', static='<Property ObjectIndex="3"/>')

    def test_a_product_with_properties_only_is_planned(self):
        plan = self.planned((3, 7), code='', tables='', object_table='')

        assert (plan['segments'], plan['properties']) == ([], [(3, 7)])


class TestLoadImageProperties:
    def planned(self, *entries):
        static = ''.join(f'<LdCtrlLoadImageProp {attributes}/>' for attributes in entries)
        return plan_of('MV-0020', static=static)['load_properties']

    def test_load_properties_are_listed_sorted_and_once(self):
        found = self.planned('ObjIdx="3" PropId="27"', 'ObjIdx="1" PropId="27"', 'ObjIdx="3" PropId="27"')

        assert found == [(1, 27), (3, 27)]

    @pytest.mark.parametrize('entry', ['ObjIdx="3"', 'PropId="27"', ''])
    def test_an_entry_without_index_or_id_is_ignored(self, entry):
        assert self.planned(entry) == []

    @pytest.mark.parametrize('entry', ['ObjIdx="0" PropId="1"', 'ObjIdx="255" PropId="255"'])
    def test_entries_at_the_edges_are_accepted(self, entry):
        assert len(self.planned(entry)) == 1

    @pytest.mark.parametrize('entry', [
        'ObjIdx="-1" PropId="27"', 'ObjIdx="256" PropId="27"', 'ObjIdx="3" PropId="0"', 'ObjIdx="3" PropId="256"'])
    def test_entries_outside_the_ranges_are_refused(self, entry):
        with refused(ERROR):
            self.planned(entry)


class TestSystemBTargets:
    WRITES = ('<LoadProcedures><LoadProcedure>{}</LoadProcedure></LoadProcedures>')

    def planned(self, writes='', static=''):
        procedures = self.WRITES.format(writes)
        return plan_of('MV-07B0', static=procedures + static, program=PROGRAM)

    def test_the_program_identities_of_the_mask_are_read_as_resources(self):
        assert self.planned()['resource_properties'] == [(4, 13), (5, 13)]

    def test_a_property_that_a_load_procedure_writes_is_read_before_it_is_written(self):
        plan = self.planned('<LdCtrlWriteProp ObjIdx="6" PropId="9"/><LdCtrlWriteProp ObjIdx="3" PropId="9"/>')

        assert plan['write_properties'] == [(3, 9), (6, 9)]

    def test_a_written_property_that_is_read_for_another_reason_is_not_listed_again(self):
        writes = ('<LdCtrlWriteProp ObjIdx="3" PropId="9"/><LdCtrlWriteProp ObjIdx="3" PropId="12"/>'
                  '<LdCtrlWriteProp ObjIdx="4" PropId="13"/><LdCtrlLoadImageProp ObjIdx="3" PropId="9"/>')
        static = '<Property ObjectIndex="3" PropertyId="12"/>'

        plan = self.planned(writes, static)

        assert 'write_properties' not in plan

    def test_a_write_beyond_the_ranges_is_refused(self):
        with refused(ERROR):
            self.planned('<LdCtrlWriteProp ObjIdx="256" PropId="9"/>')

    def test_a_product_of_another_management_model_has_no_write_targets(self):
        writes = '<LdCtrlWriteProp ObjIdx="6" PropId="9"/>'

        plan = plan_of('MV-0020', static=self.WRITES.format(writes))

        assert 'write_properties' not in plan
        assert plan['resource_properties'] == []


def run(coroutine):
    return asyncio.run(coroutine)


def profile_of(mask):
    return profile_for_application(make_app(mask))


def plan_with(segments=(), properties=()):
    return {'segments': list(segments), 'properties': list(properties)}


def absolute_range(address, size):
    return {'id': 'a', 'kind': 'absolute', 'address': address, 'size': size}


RELATIVE_RANGE = {'id': 'r', 'kind': 'relative', 'object_index': 3, 'offset': 0, 'size': 16}


class TestValidatePlan:
    @pytest.mark.parametrize('mask', ['MV-0010', 'MV-0020', 'MV-0701'])
    def test_a_sixteen_bit_family_accepts_a_range_that_ends_at_the_16_bit_limit(self, mask):
        reader._validate_plan(profile_of(mask), plan_with([absolute_range(0xFFF0, 16)]))

    @pytest.mark.parametrize('mask', ['MV-0010', 'MV-0020', 'MV-0701'])
    def test_a_sixteen_bit_family_refuses_a_range_beyond_the_16_bit_limit(self, mask):
        with refused(ERROR):
            reader._validate_plan(profile_of(mask), plan_with([absolute_range(0xFFF0, 17)]))

    def test_a_second_range_beyond_the_limit_is_found_too(self):
        segments = [absolute_range(0x100, 16), absolute_range(0xFFFF, 2)]

        with refused(ERROR):
            reader._validate_plan(profile_of('MV-0020'), plan_with(segments))

    def test_system_b_reads_beyond_the_16_bit_limit(self):
        reader._validate_plan(profile_of('MV-07B0'), plan_with([absolute_range(0x20000, 256)]))

    def test_a_relative_range_has_no_address_to_check(self):
        reader._validate_plan(profile_of('MV-0020'), plan_with([RELATIVE_RANGE, absolute_range(0x100, 16)]))

    @pytest.mark.parametrize(('mask', 'plan'), [
        ('MV-0010', lambda: plan_with([RELATIVE_RANGE])),
        ('MV-0010', lambda: plan_with([absolute_range(0x100, 16)], [(3, 7)]))])
    def test_a_kind_that_the_family_does_not_read_is_refused(self, mask, plan):
        with refused(ERROR):
            reader._validate_plan(profile_of(mask), plan())

    def test_a_family_that_reads_properties_accepts_them(self):
        reader._validate_plan(profile_of('MV-0020'), plan_with([absolute_range(0x100, 16)], [(3, 7)]))


class Recorder:
    """A connection that only records what reaches it."""

    def __init__(self):
        self.calls = []

    async def request(self, **kwargs):
        self.calls.append(kwargs)
        return 'answer'


FREE_KEY = 0xFFFFFFFF
READS = [
    ('DeviceDescriptorRead', lambda: apci.DeviceDescriptorRead(descriptor=0), ()),
    ('PropertyValueRead', lambda: apci.PropertyValueRead(object_index=3, property_id=7, count=2, start_index=1),
     (('object_index', 3), ('property_id', 7), ('count', 2), ('start_index', 1))),
    ('PropertyDescriptionRead', lambda: apci.PropertyDescriptionRead(object_index=3, property_id=7, property_index=0),
     (('object_index', 3), ('property_id', 7))),
    ('MemoryRead', lambda: apci.MemoryRead(address=0x116, count=4), (('address', 0x116), ('count', 4))),
    ('MemoryExtendedRead', lambda: apci.MemoryExtendedRead(count=4, address=0x20116),
     (('address', 0x20116), ('count', 4)))]
WRITES = [
    lambda: apci.MemoryWrite(address=0x116, data=b'\1'),
    lambda: apci.PropertyValueWrite(object_index=3, property_id=7, count=1, start_index=1, data=b'\1'),
    lambda: apci.Restart(),
    lambda: apci.AuthorizeRequest(key=0x12345678),
    lambda: apci.FunctionPropertyExtCommand(17, 1, 51, bytes(2)),
    lambda: apci.FunctionPropertyExtStateRead(17, 1, 52, bytes(2)),
    lambda: apci.FunctionPropertyExtStateRead(17, 2, 51, bytes(2)),
    lambda: apci.FunctionPropertyExtStateRead(16, 1, 51, bytes(2)),
    lambda: apci.FunctionPropertyExtStateRead(17, 1, 51, b'\0\1')]


class TestReadOnlyConnection:
    @pytest.mark.parametrize(('name', 'payload', 'fields'), READS)
    def test_a_read_request_reaches_the_device_and_is_logged(self, name, payload, fields):
        inner = Recorder()
        guard = reader.ReadOnlyConnection(inner)

        answer = run(guard.request(payload()))

        assert answer == 'answer'
        assert len(inner.calls) == 1
        assert guard.audit == [{'type': name, **dict(fields)}]

    def test_the_request_reaches_the_device_with_its_arguments(self):
        inner = Recorder()
        payload = apci.MemoryRead(address=0x100, count=1)

        run(reader.ReadOnlyConnection(inner).request(payload, timeout=7))

        assert inner.calls == [{'payload': payload, 'timeout': 7}]

    @pytest.mark.parametrize('payload', WRITES)
    def test_a_request_that_does_not_read_is_blocked_before_the_device(self, payload):
        inner = Recorder()
        guard = reader.ReadOnlyConnection(inner)

        with refused(ERROR):
            run(guard.request(payload()))

        assert (inner.calls, guard.audit) == ([], [])

    def test_the_security_state_query_is_the_only_function_property_that_passes(self):
        inner = Recorder()
        guard = reader.ReadOnlyConnection(inner)

        run(guard.request(apci.FunctionPropertyExtStateRead(17, 1, 51, bytes(2))))

        assert guard.audit == [{'type': 'FunctionPropertyExtStateRead', 'interface_object_type': 17,
                                'object_instance': 1, 'property_id': 51, 'data_hex': '0000'}]

    def test_the_free_key_is_blocked_unless_the_caller_allows_it(self):
        guard = reader.ReadOnlyConnection(Recorder())

        with refused(ERROR):
            run(guard.request(apci.AuthorizeRequest(key=FREE_KEY)))

    def test_the_free_key_passes_when_the_caller_allows_it(self):
        guard = reader.ReadOnlyConnection(Recorder(), allow_free_authorize=True)

        run(guard.request(apci.AuthorizeRequest(key=FREE_KEY)))

        assert guard.audit == [{'type': 'AuthorizeRequest', 'key': FREE_KEY}]

    def test_another_key_is_blocked_even_when_the_free_key_is_allowed(self):
        guard = reader.ReadOnlyConnection(Recorder(), allow_free_authorize=True)

        with refused(ERROR):
            run(guard.request(apci.AuthorizeRequest(key=0)))

    def test_a_subclass_of_a_read_request_is_not_taken_for_a_read(self):
        class Sneaky(apci.MemoryRead):
            pass

        with refused(ERROR):
            run(reader.ReadOnlyConnection(Recorder()).request(Sneaky(address=1, count=1)))

    def test_the_audit_is_kept_in_the_order_of_the_requests(self):
        guard = reader.ReadOnlyConnection(Recorder())

        run(guard.request(apci.MemoryRead(address=1, count=1)))
        run(guard.request(apci.DeviceDescriptorRead(descriptor=0)))

        assert [row['type'] for row in guard.audit] == ['MemoryRead', 'DeviceDescriptorRead']


def read_only(device, **options):
    return reader.ReadOnlyConnection(device, **options)


class TestReadMatchingProgram:
    EXPECTED = {'manufacturer': 0x83, 'number': 5, 'version': 2}

    def read(self, expected=None, **identity):
        device = system1_device(number=5, version=2, **identity)
        return run(reader.read_matching_program(read_only(device), profile_of('MV-0010'),
                                                self.EXPECTED if expected is None else expected))

    def test_a_device_with_the_expected_program_returns_it(self):
        index, program = self.read()

        assert index is None
        assert program == self.EXPECTED

    @pytest.mark.parametrize('expected', [
        (('manufacturer', 0x84), ('number', 5), ('version', 2)),
        (('manufacturer', 0x83), ('number', 6), ('version', 2)),
        (('manufacturer', 0x83), ('number', 5), ('version', 3)),
        (('manufacturer', 0x83), ('number', 5))])
    def test_another_program_is_refused(self, expected):
        with refused(ERROR):
            self.read(dict(expected))

    def test_a_device_without_a_program_is_refused(self):
        device = FakeDevice(mask=0x0705)
        device.set_property(3, 1, b'\0\2')

        with refused(ERROR):
            run(reader.read_matching_program(read_only(device), profile_of('MV-0705'), self.EXPECTED))


class TestMemoryRead:
    def device(self):
        device = FakeDevice()
        device.poke(0x20000, bytes(range(40)))
        return device

    def test_a_range_inside_the_16_bit_space_uses_plain_memory_reads(self):
        device = self.device()
        device.poke(0xFFF0, b'0123456789abcdef')

        data = run(reader._memory(device, 0xFFF0, 16))

        assert data == b'0123456789abcdef'
        assert device.count(apci.MemoryExtendedRead) == 0

    def test_a_range_that_ends_above_the_16_bit_space_uses_extended_reads_of_eight_bytes(self):
        device = self.device()

        data = run(reader._memory(device, 0x20000, 20))

        assert data == bytes(range(20))
        assert [(p.address, p.count) for p in device.requests] == [(0x20000, 8), (0x20008, 8), (0x20010, 4)]

    def test_a_range_that_crosses_the_16_bit_limit_uses_extended_reads(self):
        device = self.device()

        run(reader._memory(device, 0xFFF0, 17))

        assert device.count(apci.MemoryExtendedRead) == 3
        assert device.count(apci.MemoryRead) == 0

    @pytest.mark.parametrize(('address', 'size'), [(0, 1), (0xFFFFFF, 1), (0xFFFFF0, 16), (0x20000, 8)])
    def test_a_range_inside_the_address_space_is_read(self, address, size):
        assert len(run(reader._memory(FakeDevice(), address, size))) == size

    @pytest.mark.parametrize(('address', 'size'), [
        (-1, 1), (0, 0), (0, -1), (0x1000000, 1), (0xFFFFFF, 2), (0xFFFFF0, 17)])
    def test_a_range_outside_the_address_space_is_refused_without_a_request(self, address, size):
        device = FakeDevice()

        with refused(ERROR):
            run(reader._memory(device, address, size))

        assert device.requests == []

    @pytest.mark.parametrize('answer', [
        lambda p: SimpleNamespace(return_code=1, address=p.address, data=bytes(p.count)),
        lambda p: SimpleNamespace(return_code=0, address=p.address + 1, data=bytes(p.count)),
        lambda p: SimpleNamespace(return_code=0, address=p.address, data=bytes(p.count - 1)),
        lambda p: SimpleNamespace(return_code=0, address=p.address, data=bytes(p.count + 1))])
    def test_a_faulty_extended_answer_is_refused(self, answer):
        device = FakeDevice()
        device.override(apci.MemoryExtendedRead, answer)

        with refused(ERROR):
            run(reader._memory(device, 0x20000, 8))

    def test_the_second_chunk_is_checked_as_well(self):
        device = FakeDevice()
        device.override(apci.MemoryExtendedRead, lambda p: SimpleNamespace(
            return_code=0, address=p.address if p.address == 0x20000 else 0, data=bytes(p.count)))

        with refused(ERROR):
            run(reader._memory(device, 0x20000, 16))


def device_with(index=3, pid=9, *elements, **options):
    device = FakeDevice()
    device.set_property(index, pid, *elements, **options)
    return device


def read_property(device, index=3, pid=9, **options):
    return run(reader._property(read_only(device), index, pid, **options))


class TestPropertyRecord:
    def test_a_single_element_is_recorded_with_its_type_and_checksum(self):
        device = device_with(3, 9, b'\x12\x34', type_=0x04)

        record = read_property(device)

        assert record == {'object_index': 3, 'property_id': 9, 'count': 1, 'data_hex': '1234', 'data_type': 4,
                          'sha256': hashlib.sha256(b'\x12\x34').hexdigest()}

    def test_several_elements_are_concatenated(self):
        device = device_with(3, 9, b'\0\1', b'\0\2', b'\0\3', type_=0x04)

        record = read_property(device)

        assert (record['count'], record['data_hex']) == (3, '000100020003')

    def test_a_property_without_elements_has_an_empty_value(self):
        device = device_with(3, 9, max_count=4)

        record = read_property(device)

        assert (record['count'], record['data_hex']) == (0, '')
        assert record['sha256'] == hashlib.sha256(b'').hexdigest()
        assert device.count(apci.PropertyValueRead, lambda p: p.start_index == 1) == 0

    def test_the_write_enable_bit_does_not_change_the_data_type(self):
        record = read_property(device_with(3, 9, b'\0\1', type_=0x84))

        assert record['data_type'] == 4

    def test_the_description_is_read_when_the_caller_has_none(self):
        device = device_with(3, 9, b'\0\1')

        read_property(device)

        assert device.count(apci.PropertyDescriptionRead) == 1

    def test_a_description_that_the_caller_has_read_is_not_read_again(self):
        device = device_with(3, 9, b'\0\1')
        description = SimpleNamespace(property_id=9, type_=0x04, max_count=1)

        record = read_property(device, description=description)

        assert device.count(apci.PropertyDescriptionRead) == 0
        assert record['count'] == 1

    def test_the_description_decides_the_data_type(self):
        device = device_with(3, 9, b'\0\1')
        description = SimpleNamespace(property_id=9, type_=0x02, max_count=1)

        assert read_property(device, description=description)['data_type'] == 2


class TestPropertyDescriptionLimits:
    @pytest.mark.parametrize(('pid', 'description_pid', 'maximum'), [(9, 10, 1), (9, 9, 4096), (9, 9, 5000)])
    def test_a_description_outside_the_supported_range_is_refused(self, pid, description_pid, maximum):
        device = device_with(3, pid, b'\0\1', description_pid=description_pid, max_count=maximum)

        with refused(ERROR):
            read_property(device)

    def test_a_description_at_the_largest_supported_count_is_read(self):
        device = device_with(3, 9, b'\0\1', max_count=4095)

        assert read_property(device)['count'] == 1

    def test_a_refused_description_reads_no_value(self):
        device = device_with(3, 9, b'\0\1', max_count=4096)

        with refused(ERROR):
            read_property(device)

        assert device.count(apci.PropertyValueRead) == 0


class TestPropertyElementCount:
    def test_a_count_up_to_the_maximum_of_the_description_is_read(self):
        device = device_with(3, 9, b'\0\1', b'\0\2', max_count=2)

        assert read_property(device)['count'] == 2

    def test_a_count_above_the_maximum_is_refused_with_the_evidence(self):
        device = device_with(3, 9, b'\0\1', b'\0\2', b'\0\3', max_count=2, type_=0x04)

        with refused(ERROR) as caught:
            read_property(device)

        assert caught.value.details == {
            'code': 'property_element_count_invalid', 'object_index': 3, 'property_id': 9,
            'count_hex': '0003', 'count': 3, 'max_count': 2, 'data_type': 4}

    @pytest.mark.parametrize('answer', [b'\x01', b'\0\0\1', b'\0\0\0\1'])
    def test_an_element_count_of_another_length_is_refused(self, answer):
        device = device_with(3, 9, b'\0\1', count_answer=answer, max_count=4)

        with refused(ERROR) as caught:
            read_property(device)

        assert caught.value.details['count_hex'] == answer.hex()

    def test_a_refused_count_reads_no_value(self):
        device = device_with(3, 9, b'\0\1', b'\0\2', max_count=1)

        with refused(ERROR):
            read_property(device)

        assert device.count(apci.PropertyValueRead, lambda p: p.start_index == 1) == 0

    def test_the_value_is_read_after_the_count(self):
        device = device_with(3, 9, b'\0\1')

        read_property(device)

        starts = [p.start_index for p in device.requests if type(p) is apci.PropertyValueRead]
        assert starts[0] == 0
        assert starts[1:] == [1]


class TestPropertySizeLimits:
    def test_several_elements_of_a_type_without_a_size_are_refused(self):
        device = device_with(3, 9, b'\1', b'\2', type_=0x10)

        with refused(ERROR):
            read_property(device)

    def test_one_element_of_a_type_without_a_size_is_read(self):
        record = read_property(device_with(3, 9, b'\1\2\3', type_=0x10))

        assert record['data_hex'] == '010203'

    def test_several_elements_of_an_unknown_type_are_refused(self):
        device = device_with(3, 9, b'\1', b'\2', type_=0x26)

        with refused(ERROR):
            read_property(device)

    def test_many_elements_that_exceed_the_read_limit_are_refused_before_the_values_are_read(self):
        device = device_with(3, 9, *[bytes(20)] * 3277, type_=0x24)

        with refused(ERROR):
            read_property(device)

        assert device.count(apci.PropertyValueRead, lambda p: p.start_index == 1) == 0

    def test_a_single_element_of_the_read_limit_is_read(self):
        device = device_with(3, 9, bytes(65536), type_=0x10)

        assert len(read_property(device)['data_hex']) == 2 * 65536

    def test_a_single_element_beyond_the_read_limit_is_refused(self):
        device = device_with(3, 9, bytes(65537), type_=0x10)

        with refused(ERROR):
            read_property(device)


class TestPropertyCountByteOrder:
    LITTLE = {'count_answer': b'\x02\x00', 'max_count': 2}

    def elements(self):
        return (b'\0\1', b'\0\2')

    def test_the_observed_group_object_table_of_system_b_may_count_little_endian(self):
        device = device_with(3, 23, *self.elements(), **self.LITTLE)

        record = read_property(device, 3, 23, profile=profile_of('MV-07B0'))

        assert (record['count'], record['count_byte_order']) == (2, 'little')

    def test_a_big_endian_count_carries_no_byte_order(self):
        device = device_with(3, 23, *self.elements(), max_count=2)

        record = read_property(device, 3, 23, profile=profile_of('MV-07B0'))

        assert record['count'] == 2
        assert 'count_byte_order' not in record

    @pytest.mark.parametrize(('index', 'pid'), [(3, 24), (4, 23)])
    def test_any_other_property_of_system_b_is_not_reinterpreted(self, index, pid):
        device = device_with(index, pid, *self.elements(), **self.LITTLE)

        with refused(ERROR):
            read_property(device, index, pid, profile=profile_of('MV-07B0'))

    @pytest.mark.parametrize('mask', ['MV-17B0', 'MV-0020'])
    def test_a_mask_without_the_rule_is_not_reinterpreted(self, mask):
        device = device_with(3, 23, *self.elements(), **self.LITTLE)

        with refused(ERROR):
            read_property(device, 3, 23, profile=profile_of(mask))

    def test_system_7_reads_the_count_big_endian(self):
        device = device_with(3, 23, *self.elements(), **self.LITTLE)

        with refused(ERROR):
            read_property(device, 3, 23, profile=profile_of('MV-0705'))

    def test_without_a_profile_the_count_is_big_endian(self):
        device = device_with(3, 23, *self.elements(), **self.LITTLE)

        with refused(ERROR):
            read_property(device, 3, 23)

    def test_a_little_endian_count_that_exceeds_the_maximum_stays_refused(self):
        device = device_with(3, 23, *self.elements(), count_answer=b'\x05\x00', max_count=2)

        with refused(ERROR):
            read_property(device, 3, 23, profile=profile_of('MV-07B0'))

    def test_a_count_of_the_wrong_length_stays_refused_under_the_rule(self):
        device = device_with(3, 23, *self.elements(), count_answer=b'\x02\x00\x00', max_count=2)

        with refused(ERROR):
            read_property(device, 3, 23, profile=profile_of('MV-07B0'))


def negative(text=NEGATIVE_VALUE_ANSWER):
    return ManagementConnectionError(f'Property read failed: {text}')


def second_read(answer):
    """The read of element 1 answers by `answer(payload)`; the element count read keeps the device model."""
    def build(device):
        model = device._value
        device.override(apci.PropertyValueRead,
                        lambda payload: model(payload) if payload.start_index == 0 else answer(payload))
    return build


class TestElementOneFallback:
    def refusing(self, *elements, **options):
        options.setdefault('type_', 0x04)
        return device_with(3, 9, *elements, refuse_count=True, **options)

    def test_a_refused_element_count_of_a_single_element_property_is_read_from_element_one(self):
        device = self.refusing(b'\x12\x34', max_count=1)

        record = read_property(device, element_one=True)

        assert record == {'object_index': 3, 'property_id': 9, 'count': 1, 'data_hex': '1234', 'data_type': 4,
                          'sha256': hashlib.sha256(b'\x12\x34').hexdigest(), 'count_source': 'element_1'}

    def test_the_refusal_stays_without_the_flag(self):
        device = self.refusing(b'\x12\x34', max_count=1)

        with pytest.raises(ManagementConnectionError):
            read_property(device)

    def test_the_refusal_stays_for_a_property_of_several_elements(self):
        device = self.refusing(b'\x12\x34', b'\x12\x35', max_count=2)

        with pytest.raises(ManagementConnectionError):
            read_property(device, element_one=True)

    def test_a_failure_that_is_no_refusal_is_not_read_around(self):
        device = device_with(3, 9, b'\0\1', max_count=1)
        device.override(apci.PropertyValueRead, self.timeout)

        with pytest.raises(ManagementConnectionError) as caught:
            read_property(device, element_one=True)

        assert NEGATIVE_VALUE_ANSWER not in str(caught.value)

    @staticmethod
    def timeout(payload):
        raise ManagementConnectionError('Timeout while waiting for the answer')

    @pytest.mark.parametrize('type_', [0x10, 0x26])
    def test_a_data_type_without_a_size_keeps_the_refusal(self, type_):
        device = self.refusing(b'\x12\x34', max_count=1, type_=type_)

        with pytest.raises(ManagementConnectionError) as caught:
            read_property(device, element_one=True)

        assert NEGATIVE_VALUE_ANSWER in str(caught.value)

    def test_a_second_refusal_stays_the_refusal(self):
        device = self.refusing(max_count=1)

        with pytest.raises(ManagementConnectionError) as caught:
            read_property(device, element_one=True)

        assert NEGATIVE_VALUE_ANSWER in str(caught.value)

    def test_another_failure_of_the_second_read_becomes_a_read_problem(self):
        device = self.refusing(b'\x12\x34', max_count=1)
        second_read(self.timeout)(device)

        with pytest.raises(ERROR) as caught:
            read_property(device, element_one=True)

        assert NEGATIVE_VALUE_ANSWER in str(caught.value)

    def test_an_answer_of_the_wrong_size_becomes_a_read_problem(self):
        device = self.refusing(b'\x12\x34\x56', max_count=1, type_=0x04)

        with pytest.raises(ERROR) as caught:
            read_property(device, element_one=True)

        assert NEGATIVE_VALUE_ANSWER in str(caught.value)

    def test_an_answer_of_the_right_size_for_another_type_is_taken(self):
        device = self.refusing(b'\x12', max_count=1, type_=0x02)

        assert read_property(device, element_one=True)['data_hex'] == '12'


class TestIdentityProperty:
    def identity(self, index=4, pid=13, kind=3, elements=(b'\0\x83\0\5\2',), type_=0x15):
        device = FakeDevice(mask=0x07B0)
        device.set_property(index, 1, kind.to_bytes(2, 'big'))
        device.set_property(index, pid, *elements, type_=type_)
        return device

    def read(self, device, index=4):
        return run(reader._identity_property(read_only(device), index, 13, profile=profile_of('MV-07B0')))

    @pytest.mark.parametrize(('index', 'kind'), [(4, 3), (5, 4)])
    def test_a_program_resource_of_the_expected_object_type_is_recorded(self, index, kind):
        record = self.read(self.identity(index=index, kind=kind), index)

        assert record['object_reference'] == index
        assert record['object_type'] == kind
        assert (record['count'], record['data_type'], record['data_hex']) == (1, 21, '00830005' + '02')

    @pytest.mark.parametrize(('index', 'kind'), [(4, 4), (5, 3), (4, 0)])
    def test_another_object_type_is_refused(self, index, kind):
        with refused(ERROR):
            self.read(self.identity(index=index, kind=kind), index)

    def test_an_object_without_an_expected_type_is_refused(self):
        with refused(ERROR):
            self.read(self.identity(index=6, kind=3), 6)

    @pytest.mark.parametrize('options', [
        (('type_', 0x04), ('elements', (b'\0\x83',))),
        (('elements', (b'\0\x83\0\5\2', b'\0\x83\0\5\2')),),
        (('elements', (b'\0\x83\0\5',)),)])
    def test_a_value_that_is_not_one_five_byte_identity_is_refused(self, options):
        with refused(ERROR):
            self.read(self.identity(**dict(options)))

    def test_the_object_type_is_read_before_the_value(self):
        device = self.identity(kind=4)

        with refused(ERROR):
            self.read(device)

        assert device.count(apci.PropertyDescriptionRead) == 0


def app_of(mask, **parts):
    return make_app(mask, [1], program=PROGRAM, **parts)


def capture(device, app, address='1.1.1'):
    return run(reader.read_configuration(FakeManagement(device), address, app, 'abc123'))


def failed_capture(device, app, address='1.1.1'):
    """The error of a capture that must fail. Its `snapshot` is what the reading kept up to the failure."""
    with pytest.raises(ERROR) as caught:
        capture(device, app, address)
    return caught.value


def memory_read_at(address, count=None):
    return lambda p: type(p) is apci.MemoryRead and p.address == address and count in (None, p.count)


def property_read_of(index, pid, start=None):
    return lambda p: (type(p) is apci.PropertyValueRead and (p.object_index, p.property_id) == (index, pid)
                      and start in (None, p.start_index))


class TestCaptureOfABcu1:
    """Mask 0010: memory only, the run status byte as the state, no object resolution."""

    def test_a_complete_reading_carries_the_identity_of_the_request(self):
        snapshot = capture(system1_device(), app_of('MV-0010'))

        assert snapshot['complete'] is True
        assert snapshot['written'] is False
        assert snapshot['address'] == '1.1.1'
        assert snapshot['application'] == APP
        assert snapshot['source_sha256'] == 'abc123'
        assert 'error' not in snapshot

    def test_the_device_is_reached_by_its_individual_address(self):
        management = FakeManagement(system1_device())

        run(reader.read_configuration(management, '1.2.3', app_of('MV-0010'), 'abc123'))

        assert management.opened == ['1.2.3']

    def test_the_reading_names_the_mask_family_and_the_program(self):
        snapshot = capture(system1_device(), app_of('MV-0010'))

        assert snapshot['mask'] == '0x0010'
        assert snapshot['mask_family'] == 'system1'
        assert snapshot['program'] == {'manufacturer': 0x83, 'number': 5, 'version': 2}
        assert snapshot['application_object'] is None
        assert 'management_style' not in snapshot

    def test_the_reading_keeps_the_plan_that_it_followed(self):
        app = app_of('MV-0010')

        snapshot = capture(system1_device(), app)

        assert snapshot['read_plan'] == reader.compile_read_plan(app)

    def test_the_planned_segment_is_stored_with_its_bytes_and_checksum(self):
        device = system1_device()
        device.poke(0x1F0, b'configuration')

        (segment,) = capture(device, app_of('MV-0010'))['segments']

        assert segment['id'] == SEGMENT
        assert (segment['kind'], segment['address'], segment['size']) == ('absolute', 256, 256)
        assert bytes.fromhex(segment['data_hex']) == device.peek(0x100, 256)
        assert segment['sha256'] == hashlib.sha256(device.peek(0x100, 256)).hexdigest()

    def test_the_tables_are_stored_raw_with_their_decoded_links(self):
        device = system1_device(own=0x1101, groups=(0x0801, 0x0802), links=((1, 3), (2, 4)))

        tables = capture(device, app_of('MV-0010'))['tables']

        assert tables == {'layout': 'memory', 'address_hex': '03110108010802', 'association_hex': '020103' + '0204',
                          'address_location': 0x116, 'association_location': 0x150,
                          'links': [[3, '1/0/1'], [4, '1/0/2']]}

    def test_the_run_status_is_stored_as_the_state_evidence_of_both_phases(self):
        snapshot = capture(system1_device(run_status=0x10), app_of('MV-0010'))

        assert snapshot['application_state_evidence'] == {'resource': 'ApplicationRunStatus', 'before': '10',
                                                          'after': '10'}

    def test_a_reading_without_metadata_has_empty_lists(self):
        snapshot = capture(system1_device(), app_of('MV-0010'))

        for key in ('properties', 'load_properties', 'resource_properties', 'metadata_read_errors',
                    'reference_properties', 'reference_read_errors'):
            assert snapshot[key] == []
        assert snapshot['coverage_complete'] is True
        for key in ('write_properties', 'session_level', 'security_mode', 'object_resolution'):
            assert key not in snapshot

    def test_the_times_are_utc_timestamps_in_order(self):
        snapshot = capture(system1_device(), app_of('MV-0010'))

        started, finished = (datetime.fromisoformat(snapshot[key]) for key in ('started', 'finished'))

        assert started.utcoffset().total_seconds() == 0
        assert started <= finished

    def test_the_audit_lists_every_request_and_the_counts_follow_from_it(self):
        device = system1_device()

        snapshot = capture(device, app_of('MV-0010'))

        assert len(snapshot['audit']) == len(device.requests)
        assert snapshot['audit'][0] == {'type': 'DeviceDescriptorRead'}
        assert snapshot['request_counts'] == dict(Counter(row['type'] for row in snapshot['audit']))
        assert set(snapshot['request_counts']) == {'DeviceDescriptorRead', 'MemoryRead'}

    def test_the_device_is_only_read(self):
        device = system1_device()

        capture(device, app_of('MV-0010'))

        assert {type(payload) for payload in device.requests} <= set(reader.READ_APCI)

    def test_the_device_descriptor_is_read_first_and_the_segment_is_read_in_chunks_of_the_apdu(self):
        device = system1_device()

        capture(device, app_of('MV-0010'))

        assert type(device.requests[0]) is apci.DeviceDescriptorRead
        chunks = [p for p in device.requests if type(p) is apci.MemoryRead and 0x100 <= p.address < 0x200
                  and p.count == 12]
        assert len(chunks) >= 21


class TestFailedCapture:
    def test_a_failure_raises_with_the_snapshot_and_names_the_error_in_it(self):
        error = failed_capture(system1_device(version=9), app_of('MV-0010'))

        assert error.snapshot['complete'] is False
        assert error.snapshot['error'] == str(error)

    def test_a_refusal_with_a_text_passes_on_unchanged_and_is_stored_as_plain_text(self):
        with refused(ERROR) as caught:
            capture(system1_device(version=9), app_of('MV-0010'))

        error = caught.value
        assert type(error.snapshot['error']) is str
        assert error.snapshot['error'] == str(error.args[0])
        assert 'ConfigurationReadError' not in error.snapshot['error']
        assert 'error_details' not in error.snapshot

    def test_the_stored_text_of_a_refusal_is_in_the_language_of_the_reading(self):
        with using_language('de'):
            error = failed_capture(system1_device(version=9), app_of('MV-0010'))

        assert error.snapshot['error'] == str(error.args[0])
        assert error.snapshot['error'] == i18n.catalog('de')[error.args[0].source]

    def test_the_details_of_a_refusal_are_kept(self, monkeypatch):
        async def refuse(c, plan):
            raise ERROR(t('Reading aborted.'), details={'code': 'x'})
        monkeypatch.setattr(reader, '_capture', refuse)

        with refused(ERROR) as caught:
            capture(system1_device(), app_of('MV-0010'))

        assert caught.value.snapshot['error_details'] == {'code': 'x'}

    def test_a_failure_without_a_text_of_its_own_shows_the_general_text(self, monkeypatch):
        async def break_down(c, plan):
            raise RuntimeError('socket 7 closed')
        monkeypatch.setattr(reader, '_capture', break_down)

        with refused(ERROR) as caught:
            capture(system1_device(), app_of('MV-0010'))

        error = caught.value
        assert error.args[0].source == 'The device could not be read.'
        assert error.snapshot['error'] == str(error.args[0])
        assert error.snapshot['error_details'] == {'technical': 'RuntimeError: socket 7 closed'}

    def test_a_plain_message_of_a_read_error_is_no_text_for_the_user(self, monkeypatch):
        async def break_down(c, plan):
            raise ERROR('plain English', details={'code': 'x'})
        monkeypatch.setattr(reader, '_capture', break_down)

        with refused(ERROR) as caught:
            capture(system1_device(), app_of('MV-0010'))

        snapshot = caught.value.snapshot
        assert 'plain English' not in snapshot['error']
        assert snapshot['error_details'] == {'code': 'x', 'technical': 'ConfigurationReadError: plain English'}

    def test_a_failed_reading_still_closes_the_log(self):
        error = failed_capture(system1_device(version=9), app_of('MV-0010'))

        snapshot = error.snapshot
        assert datetime.fromisoformat(snapshot['finished']) >= datetime.fromisoformat(snapshot['started'])
        assert snapshot['request_counts'] == dict(Counter(row['type'] for row in snapshot['audit']))
        assert snapshot['audit'][0]['type'] == 'DeviceDescriptorRead'

    def test_a_failure_before_the_tables_keeps_the_plan_that_it_followed(self):
        app = app_of('MV-0010')

        error = failed_capture(system1_device(version=9), app)

        assert error.snapshot['read_plan'] == reader.compile_read_plan(app)

    def test_a_failure_before_the_reading_has_no_error_details(self):
        error = failed_capture(system1_device(version=9), app_of('MV-0010'))

        assert 'error_details' not in error.snapshot
        assert error.details is None

    def test_a_device_with_another_mask_is_refused_and_its_mask_recorded(self):
        error = failed_capture(FakeDevice(mask=0x0020), app_of('MV-0010'))

        assert error.snapshot['mask'] == '0x0020'
        assert error.snapshot['segments'] == []

    @pytest.mark.parametrize('identity', [(('version', 3),), (('number', 6),), (('manufacturer', 0x84),)])
    def test_a_device_with_another_program_is_refused_before_any_segment_is_read(self, identity):
        error = failed_capture(system1_device(**dict(identity)), app_of('MV-0010'))

        assert error.snapshot['segments'] == []
        assert 'tables' not in error.snapshot

    @pytest.mark.parametrize('status', [0x00, 0x0F, 0x40])
    def test_a_run_status_that_does_not_allow_the_reading_is_refused(self, status):
        error = failed_capture(system1_device(run_status=status), app_of('MV-0010'))

        assert error.snapshot['application_state_evidence']['before'] == f'{status:02x}'
        assert error.snapshot['segments'] == []

    def test_a_run_status_that_became_unusable_during_the_reading_is_refused(self):
        device = system1_device()
        device.change_on(memory_read_at(0x60), 2, lambda: device.poke(0x60, b'\x00'))

        error = failed_capture(device, app_of('MV-0010'))

        assert error.snapshot['application_state_evidence'] == {
            'resource': 'ApplicationRunStatus', 'before': '20', 'after': '00'}
        assert error.snapshot['segments'] != []

    def test_a_run_status_that_changed_to_another_usable_value_is_refused(self):
        device = system1_device()
        device.change_on(memory_read_at(0x60), 2, lambda: device.poke(0x60, b'\x10'))

        error = failed_capture(device, app_of('MV-0010'))

        assert error.snapshot['application_state_evidence']['after'] == '10'

    def test_tables_that_changed_during_the_reading_are_refused(self):
        device = system1_device()
        device.change_on(memory_read_at(0x116, 1), 2, lambda: device.poke(0x117, b'\x99'))

        error = failed_capture(device, app_of('MV-0010'))

        assert error.snapshot['tables']['address_hex'] == '0211010801'
        assert 'application_state_evidence' in error.snapshot
        assert 'after' not in error.snapshot['application_state_evidence']

    def test_a_program_that_changed_during_the_reading_is_refused(self):
        device = system1_device()
        device.change_on(memory_read_at(0x104, 4), 2, lambda: device.poke(0x107, b'\x09'))

        error = failed_capture(device, app_of('MV-0010'))

        assert 'after' not in error.snapshot['application_state_evidence']
        assert error.snapshot['program']['version'] == 2

    def test_tables_that_contradict_the_product_are_refused(self):
        device = system1_device()
        device.poke(0x111, b'\x60')

        error = failed_capture(device, app_of('MV-0010'))

        assert error.snapshot['tables']['association_location'] == 0x160
        assert error.snapshot['segments'] == []

    def test_a_device_that_does_not_answer_in_time_ends_the_reading(self, monkeypatch):
        class Silent(FakeDevice):
            async def request(self, payload, **kwargs):
                await asyncio.sleep(5)
        monkeypatch.setattr(reader, 'READ_TIMEOUT', 0.05)

        error = failed_capture(Silent(), app_of('MV-0010'))

        assert error.snapshot['error'] == str(t('The device could not be read.'))
        assert error.snapshot['error_details'] == {'technical': 'TimeoutError: '}
        assert translated(error.args[0])
        assert error.snapshot['complete'] is False
        assert 'finished' in error.snapshot

    def test_an_error_of_the_connection_is_kept_as_the_error_of_the_reading(self):
        device = system1_device()
        device.override(apci.MemoryRead, self.refuse)

        error = failed_capture(device, app_of('MV-0010'))

        assert error.snapshot['error'] == str(t('The device could not be read.'))
        assert error.snapshot['error_details']['technical'].startswith('ManagementConnectionError: ')
        assert 'the device is gone' in error.snapshot['error_details']['technical']
        assert 'the device is gone' not in error.snapshot['error']

    @staticmethod
    def refuse(payload):
        raise ManagementConnectionError('the device is gone')

    def test_an_address_that_is_no_individual_address_is_refused_with_a_snapshot(self):
        error = failed_capture(system1_device(), app_of('MV-0010'), address='not an address')

        assert error.snapshot['complete'] is False
        assert error.snapshot['audit'] == []
        assert error.snapshot['request_counts'] == {}

    def test_a_product_that_the_reader_cannot_plan_is_refused_without_a_snapshot(self):
        with refused(ERROR):
            capture(system1_device(), make_app('MV-0010', code='', tables='', object_table=''))


class TestWriteAuthorization:
    """The free key may pass the read-only guard only when the plan has properties that a download writes."""

    def run_with(self, monkeypatch, plan):
        seen = []

        async def capture_stub(c, plan):
            seen.append(c.conn.allow_free_authorize)
            c.record['complete'] = True
        monkeypatch.setattr(reader, 'compile_read_plan', lambda app: plan)
        monkeypatch.setattr(reader, '_capture', capture_stub)
        capture(system1_device(), app_of('MV-0010'))
        return seen

    def test_a_plan_with_written_properties_allows_the_free_key(self, monkeypatch):
        assert self.run_with(monkeypatch, {'write_properties': [(3, 9)]}) == [True]

    @pytest.mark.parametrize('plan', [lambda: {}, lambda: {'write_properties': []}])
    def test_a_plan_without_written_properties_does_not(self, monkeypatch, plan):
        assert self.run_with(monkeypatch, plan()) == [False]

    def test_the_audit_of_the_record_is_the_audit_of_the_guard(self, monkeypatch):
        async def capture_stub(c, plan):
            await c.conn.request(apci.DeviceDescriptorRead(descriptor=0))
            c.record['complete'] = True
        monkeypatch.setattr(reader, '_capture', capture_stub)

        snapshot = capture(system1_device(), app_of('MV-0010'))

        assert snapshot['audit'] == [{'type': 'DeviceDescriptorRead'}]
        assert snapshot['request_counts'] == {'DeviceDescriptorRead': 1}


def bcu2_app(static='', code=None, program=PROGRAM):
    parts = {} if code is None else {'code': code}
    return make_app('MV-0020', [1], program=program, static=static, **parts)


def bcu2_device(**options):
    device = system2_device(**options)
    device.poke(0x111, b'\x50')
    return device


def security_answer(**options):
    return SimpleNamespace(**{'interface_object_type': 17, 'object_instance': 1, 'property_id': 51,
                              'return_code': 0, 'data': b'\0\0', **options})


class TestCaptureOfABcu2:
    """Mask 0020: the load state of the application object (PID 5), LSM management, runtime object indices."""

    def test_the_reading_names_the_management_style_and_the_application_object(self):
        snapshot = capture(bcu2_device(), bcu2_app())

        assert snapshot['complete'] is True
        assert snapshot['mask_family'] == 'system2'
        assert snapshot['management_style'] == 'lsm'
        assert snapshot['application_object'] == 3

    def test_the_load_state_of_both_phases_is_stored_instead_of_a_state_resource(self):
        snapshot = capture(bcu2_device(), bcu2_app())

        assert snapshot['application_load_state_before'] == '01'
        assert snapshot['application_load_state_after'] == '01'
        assert 'application_state_evidence' not in snapshot

    def test_the_tables_are_read_through_the_interface_objects(self):
        snapshot = capture(bcu2_device(), bcu2_app())

        assert snapshot['tables']['address_location'] == 0x116
        assert snapshot['tables']['association_location'] == 0x150
        assert snapshot['tables']['links'] == [[1, '1/0/1']]

    def test_a_reading_without_profile_targets_needs_no_object_resolution(self):
        snapshot = capture(bcu2_device(), bcu2_app())

        assert 'object_resolution' not in snapshot
        assert 'object_types' not in snapshot

    def test_the_mask_procedure_memory_is_stored_apart_from_the_product_segments(self):
        snapshot = capture(bcu2_device(), bcu2_app())

        (procedure,) = snapshot['procedure_segments']
        assert procedure['source'] == 'mask_procedure'
        assert procedure['kind'] == 'absolute'
        assert len(bytes.fromhex(procedure['data_hex'])) == procedure['size']
        assert [s['id'] for s in snapshot['segments']] == [SEGMENT]

    def test_an_application_that_is_not_loaded_is_refused_with_its_evidence(self):
        error = failed_capture(bcu2_device(load_state=b'\0'), bcu2_app())

        assert error.snapshot['application_load_state_before'] == '00'
        assert error.snapshot['error_details'] == {'code': 'application_not_loaded', 'object_index': 3,
                                                   'state_hex': '00'}
        assert error.snapshot['segments'] == []

    def test_an_application_that_was_unloaded_during_the_reading_is_refused(self):
        device = bcu2_device()
        device.change_on(property_read_of(3, 5, start=1), 2, lambda: device.set_property(3, 5, b'\0', type_=0x02))

        error = failed_capture(device, bcu2_app())

        assert error.snapshot['application_load_state_after'] == '00'
        assert 'error_details' not in error.snapshot

    def test_simple_table_management_is_refused_before_anything_is_read(self):
        error = failed_capture(bcu2_device(style=b'\1'), bcu2_app())

        assert 'program' not in error.snapshot
        assert error.snapshot['segments'] == []

    def test_a_management_style_that_changed_during_the_reading_is_refused(self):
        device = bcu2_device()
        device.change_on(memory_read_at(0x115), 2, lambda: device.poke(0x115, b'\1'))

        error = failed_capture(device, bcu2_app())

        assert 'application_load_state_after' not in error.snapshot

    def test_the_mask_that_the_product_names_must_be_the_mask_of_the_device(self):
        error = failed_capture(system1_device(), bcu2_app())

        assert error.snapshot['mask'] == '0x0010'

    def test_the_byte_of_the_association_pointer_must_agree_with_the_located_table(self, monkeypatch):
        monkeypatch.setattr(reader, 'pointer_error', lambda app, record: 'pointer problem')

        error = failed_capture(bcu2_device(), bcu2_app())

        assert error.snapshot['error_details']['technical'].endswith('pointer problem')
        assert error.snapshot['properties'] == []
        assert 'application_load_state_after' not in error.snapshot

    def test_the_pointer_check_runs_after_the_memory_of_the_mask_procedure_is_read(self, monkeypatch):
        seen = []
        monkeypatch.setattr(reader, 'pointer_error', lambda app, record: seen.append(record['procedure_segments']))

        capture(bcu2_device(), bcu2_app())

        assert len(seen) == 1 and len(seen[0]) == 1


class TestCaptureOfPropertyParameters:
    STATIC = '<Property ObjectIndex="3" PropertyId="9"/>'

    def device(self):
        device = bcu2_device()
        device.set_property(3, 9, b'\x12\x34', type_=0x04)
        return device

    def test_a_property_parameter_is_stored_under_its_reference_and_runtime_index(self):
        snapshot = capture(self.device(), bcu2_app(self.STATIC))

        (record,) = snapshot['properties']
        assert record == {'object_index': 3, 'object_reference': 3, 'property_id': 9, 'count': 1,
                          'data_hex': '1234', 'data_type': 4, 'sha256': hashlib.sha256(b'\x12\x34').hexdigest()}

    def test_the_properties_are_stored_in_the_order_of_the_plan(self):
        device = self.device()
        device.set_property(3, 7, b'\x02\x00', type_=0x04)
        static = '<Property ObjectIndex="3" PropertyId="9"/><Property ObjectIndex="3" PropertyId="7"/>'

        snapshot = capture(device, bcu2_app(static))

        assert [r['property_id'] for r in snapshot['properties']] == [7, 9]

    def test_the_resolution_of_the_targets_is_stored_as_evidence(self):
        snapshot = capture(self.device(), bcu2_app(self.STATIC))

        assert snapshot['object_resolution'] == 'object_type'
        assert snapshot['object_types'] == [[3, 3]]

    def test_an_object_beyond_the_profile_keeps_the_type_that_it_reports(self):
        device = self.device()
        device.set_property(4, 1, b'\0\7')
        device.set_property(4, 9, b'\x12\x34', type_=0x04)
        static = self.STATIC + '<Property ObjectIndex="4" PropertyId="9"/>'

        snapshot = capture(device, bcu2_app(static))

        assert snapshot['object_types'] == [[3, 3], [4, 7]]
        assert [r['object_index'] for r in snapshot['properties']] == [3, 4]

    def test_an_object_that_changed_its_type_during_the_reading_is_refused(self):
        device = self.device()
        device.set_property(4, 1, b'\0\7')
        device.set_property(4, 9, b'\x12\x34', type_=0x04)
        device.change_on(property_read_of(4, 9, start=0), 1, lambda: device.set_property(4, 1, b'\0\x08'))
        static = '<Property ObjectIndex="4" PropertyId="9"/>'

        error = failed_capture(device, bcu2_app(static))

        assert error.snapshot['properties'][0]['object_index'] == 4
        assert 'application_load_state_after' not in error.snapshot

    def test_a_property_that_the_device_does_not_have_ends_the_reading(self):
        error = failed_capture(bcu2_device(), bcu2_app(self.STATIC))

        assert error.snapshot['error'] == str(t('The device could not be read.'))
        assert error.snapshot['error_details']['technical'].startswith('ManagementConnectionError')
        assert error.snapshot['properties'] == []


class TestCaptureOfRelativeSegments:
    CODE = (f'<AbsoluteSegment Id="{SEGMENT}" Address="256" Size="256"/>'
            f'<RelativeSegment Id="{SECOND}" LoadStateMachine="3" Offset="16" Size="8"/>')

    def device(self, reference=b'\x02\x00'):
        device = bcu2_device()
        device.set_property(3, 7, reference, type_=0x04)
        device.poke(0x210, b'relative')
        return device

    def segments(self, device):
        return capture(device, bcu2_app(code=self.CODE))['segments']

    def test_a_relative_segment_is_read_at_the_base_that_the_device_reports(self):
        device = self.device()

        absolute_segment, entry = self.segments(device)

        assert absolute_segment['id'] == SEGMENT
        assert entry == {'id': SECOND, 'kind': 'relative', 'object_index': 3, 'offset': 16, 'size': 8,
                         'base_address': 0x200, 'reference_hex': '0200', 'address': 0x210,
                         'object_reference': 3, 'data_hex': b'relative'.hex(),
                         'sha256': hashlib.sha256(b'relative').hexdigest()}

    def test_a_four_byte_base_is_taken_as_it_is(self):
        device = self.device(reference=b'\0\0\x02\x00')

        entry = self.segments(device)[1]

        assert (entry['base_address'], entry['reference_hex']) == (0x200, '00000200')

    def test_the_smallest_base_is_valid(self):
        device = self.device(reference=b'\0\1')

        assert self.segments(device)[1]['address'] == 17

    def test_a_two_byte_base_of_all_ones_is_valid(self):
        device = self.device(reference=b'\xff\xff')

        assert self.segments(device)[1]['address'] == 0xFFFF + 16

    @pytest.mark.parametrize('reference', [b'\0\0', b'\0\0\0\0', b'\xff\xff\xff\xff', b'\0\0\1', b'\1'])
    def test_a_base_that_is_no_valid_address_is_refused(self, reference):
        error = failed_capture(self.device(reference), bcu2_app(code=self.CODE))

        assert [s['id'] for s in error.snapshot['segments']] == [SEGMENT]

    def test_the_segments_are_stored_in_the_order_of_the_plan(self):
        segments = self.segments(self.device())

        assert [s['id'] for s in segments] == [SEGMENT, SECOND]


class TestCaptureOfLoadProperties:
    STATIC = '<LdCtrlLoadImageProp ObjIdx="3" PropId="6"/>'

    def device(self):
        device = bcu2_device()
        device.set_property(3, 6, b'\1', type_=0x02)
        return device

    def test_a_load_property_is_stored_before_and_after(self):
        snapshot = capture(self.device(), bcu2_app(self.STATIC))

        (entry,) = snapshot['load_properties']
        assert entry['before'] == entry['after']
        assert entry['before']['object_reference'] == 3
        assert entry['before']['data_hex'] == '01'
        assert snapshot['metadata_read_errors'] == []

    def test_an_unreadable_load_property_is_recorded_and_the_reading_goes_on(self):
        snapshot = capture(bcu2_device(), bcu2_app(self.STATIC))

        assert snapshot['complete'] is True
        assert snapshot['load_properties'] == []
        (problem,) = snapshot['metadata_read_errors']
        assert (problem['object_index'], problem['object_reference'], problem['property_id']) == (3, 3, 6)
        assert 'nr_of_elem=0' in problem['error']

    def test_a_load_property_that_changed_during_the_reading_is_refused(self):
        device = self.device()
        device.change_on(property_read_of(3, 6, start=0), 2, lambda: device.set_property(3, 6, b'\2', type_=0x02))

        error = failed_capture(device, bcu2_app(self.STATIC))

        (entry,) = error.snapshot['load_properties']
        assert entry['before']['data_hex'] == '01'
        assert entry['after']['data_hex'] == '02'
        assert 'application_load_state_after' not in error.snapshot

    def test_a_load_property_that_the_device_refuses_to_describe_is_recorded(self):
        device = self.device()
        device.set_property(3, 6, b'\1', type_=0x02, description_pid=7)

        snapshot = capture(device, bcu2_app(self.STATIC))

        (problem,) = snapshot['metadata_read_errors']
        assert problem['error'] not in ('', 'None')
        assert snapshot['load_properties'] == []

    def test_another_failure_than_a_refused_read_ends_the_reading(self):
        device = self.device()
        device.override(apci.PropertyDescriptionRead, self.fail)

        error = failed_capture(device, bcu2_app(self.STATIC))

        assert error.snapshot['error_details']['technical'].startswith('KeyError')

    @staticmethod
    def fail(payload):
        raise KeyError('internal problem')


class TestCaptureOfTheSecurityMode:
    SECURE = f'{PROGRAM} IsSecureEnabled="true"'

    def read(self, answer):
        device = bcu2_device()
        device.security = answer
        return device, capture(device, bcu2_app(program=self.SECURE))

    def test_a_secure_capable_product_asks_the_security_state_last(self):
        device, snapshot = self.read(security_answer())

        assert type(device.requests[-1]) is apci.FunctionPropertyExtStateRead
        assert snapshot['audit'][-1] == {'type': 'FunctionPropertyExtStateRead', 'interface_object_type': 17,
                                         'object_instance': 1, 'property_id': 51, 'data_hex': '0000'}
        assert snapshot['request_counts']['FunctionPropertyExtStateRead'] == 1

    @pytest.mark.parametrize(('options', 'state'), [
        ((('data', b'\0\0'),), 'off'),
        ((('data', b'\0\1'),), 'on'),
        ((('return_code', 1),), 'unknown'),
        ((('data', b'\0'),), 'unknown')])
    def test_the_answer_is_stored_with_its_state(self, options, state):
        answer = security_answer(**dict(options))
        _, snapshot = self.read(answer)

        assert snapshot['security_mode']['state'] == state
        assert snapshot['security_mode']['return_code'] == answer.return_code
        assert snapshot['security_mode']['data_hex'] == answer.data.hex()
        assert 'reason' not in snapshot['security_mode']

    def test_a_return_code_with_a_value_is_stored_by_its_value(self):
        _, snapshot = self.read(security_answer(return_code=SimpleNamespace(value=0)))

        assert snapshot['security_mode']['return_code'] == 0
        assert snapshot['security_mode']['state'] == 'off'

    @pytest.mark.parametrize('other', [
        (('interface_object_type', 16),), (('object_instance', 2),), (('property_id', 52),)])
    def test_an_answer_to_another_query_is_stored_as_unknown_with_a_reason(self, other):
        _, snapshot = self.read(security_answer(**dict(other)))

        record = snapshot['security_mode']
        assert (record['return_code'], record['data_hex'], record['state']) == (None, None, 'unknown')
        assert record['reason'] == str(t('The answer does not belong to the security state query.'))
        assert type(record['reason']) is str
        assert 'technical' not in record
        assert snapshot['complete'] is True

    def test_a_device_without_the_service_costs_no_reading(self):
        device = bcu2_device()

        snapshot = capture(device, bcu2_app(program=self.SECURE))

        assert snapshot['complete'] is True
        assert snapshot['security_mode']['state'] == 'unknown'
        record = snapshot['security_mode']
        assert record['reason'] == str(t('The device could not be read.'))
        assert record['technical'].startswith('ManagementConnectionError')
        assert 'no answer to the function property read' in record['technical']

    @pytest.mark.parametrize('flag', ['true', '1'])
    def test_a_product_that_supports_security_is_asked(self, flag):
        device = bcu2_device()

        capture(device, bcu2_app(program=f'{PROGRAM} IsSecureEnabled="{flag}"'))

        assert device.count(apci.FunctionPropertyExtStateRead) == 1

    @pytest.mark.parametrize('flag', ['false', '0', 'True'])
    def test_a_product_that_does_not_support_security_is_not_asked(self, flag):
        device = bcu2_device()

        snapshot = capture(device, bcu2_app(program=f'{PROGRAM} IsSecureEnabled="{flag}"'))

        assert device.count(apci.FunctionPropertyExtStateRead) == 0
        assert 'security_mode' not in snapshot


THIRD = f'{APP}_AS-0300'
MCB_CODE = (f'<AbsoluteSegment Id="{SEGMENT}" Address="256" Size="64"/>'
            f'<AbsoluteSegment Id="{THIRD}" Address="320" Size="16"/>'
            f'<AbsoluteSegment Id="{SECOND}" Address="336" Size="32"/>')
MCB_TABLES = (f'<AddressTable CodeSegment="{SEGMENT}" Offset="0" MaxEntries="8"/>'
              f'<AssociationTable CodeSegment="{SECOND}" Offset="0" MaxEntries="8"/>')
MCB_MEMORY = f'<Memory CodeSegment="{SECOND}" Offset="0" BitOffset="0"/>'
MCB_ENTRIES = ('<LdCtrlAbsSegment LsmIdx="3" SegType="0" MemType="3" SegFlags="128" Address="256" Size="64" '
               'Access="51"/>'
               '<LdCtrlAbsSegment LsmIdx="3" SegType="0" MemType="3" SegFlags="0" Address="320" Size="16"/>'
               '<LdCtrlAbsSegment LsmIdx="3" SegType="0" MemType="3" SegFlags="128" Address="336" Size="32" '
               'Access="51"/>')
MCB_PROCEDURE = ('<LoadProcedures><LoadProcedure><LdCtrlLoadImageProp ObjIdx="3" PropId="27" Count="2"/>'
                 f'{MCB_ENTRIES}</LoadProcedure></LoadProcedures>')
MCB_SEGMENTS = ((256, 64), (336, 32))


def mcb_app(procedure=MCB_PROCEDURE):
    return make_app('MV-0705', [1], program=PROGRAM, code=MCB_CODE, tables=MCB_TABLES,
                    static=MCB_MEMORY + procedure, object_table=f'CodeSegment="{SEGMENT}" Offset="32"')


def refresh_mcb(device):
    """Property 27 of the application object: size, access and CRC-16 of each protected segment."""
    from knxplain.configuration.crc import crc16_ccitt_false
    blocks = [size.to_bytes(4, 'big') + bytes([0, 51]) + crc16_ccitt_false(device.peek(start, size)).to_bytes(2, 'big')
              for start, size in MCB_SEGMENTS]
    device.set_property(3, 27, *blocks, type_=24)


def mcb_device(address_table=0x110):
    """A System 7 device (mask 0705) whose address table lies elsewhere than the product says (0x100). That
    difference is why the reading needs the MCB."""
    device = FakeDevice(mask=0x0705)
    device.set_property(3, 1, b'\0\3')
    device.set_property(3, 13, b'\0\x83\0\5\2', type_=0x15)
    for index in (1, 2):
        device.set_property(index, 1, bytes([0, index]))
    for index in (1, 2, 3):
        device.set_property(index, 5, b'\1', type_=0x02)
    device.set_property(1, 7, address_table.to_bytes(2, 'big'), type_=0x04)
    device.set_property(2, 7, (336).to_bytes(2, 'big'), type_=0x04)
    device.poke(address_table, bytes([2, 0x11, 1, 8, 1]))
    device.poke(336, bytes([1, 1, 1]))
    device.poke(320, b'gap-gap-gap-gap-')
    refresh_mcb(device)
    return device


class TestCaptureWithAnMcb:
    """Mask 0705 with tables that the product does not expect where the device has them: only the segments that the
    memory control blocks prove are read, each against its CRC-16."""

    def test_the_segments_that_the_mcb_proves_are_read_and_the_others_are_named_as_excluded(self):
        snapshot = capture(mcb_device(), mcb_app())

        assert [s['id'] for s in snapshot['segments']] == [SEGMENT, SECOND]
        assert snapshot['read_plan']['excluded_segments'] == [{'id': THIRD, 'reason': snapshot['read_plan'][
            'excluded_segments'][0]['reason']}]
        assert translated(snapshot['read_plan']['excluded_segments'][0]['reason'])
        assert [s['id'] for s in snapshot['read_plan']['segments']] == [SEGMENT, SECOND]

    def test_a_reading_with_excluded_segments_does_not_cover_the_product(self):
        assert capture(mcb_device(), mcb_app())['coverage_complete'] is False

    def test_the_mcb_is_stored_before_and_after_as_the_layout_proof(self):
        snapshot = capture(mcb_device(), mcb_app())

        proof = snapshot['layout_validation']
        assert proof['mode'] == 'mcb_crc16'
        assert proof['mcb_before'] == proof['mcb_after'] == snapshot['load_properties'][0]['before']
        assert proof['mcb_before']['count'] == 2

    def test_the_gap_between_two_protected_segments_is_stored_twice_as_unverified_raw_bytes(self):
        snapshot = capture(mcb_device(), mcb_app())

        (gap,) = snapshot['supplemental_segments']
        assert (gap['id'], gap['address'], gap['size']) == (THIRD, 320, 16)
        assert (gap['left_anchor'], gap['right_anchor']) == (SEGMENT, SECOND)
        assert bytes.fromhex(gap['data_hex']) == b'gap-gap-gap-gap-'
        assert gap['repeat_hex'] == gap['data_hex']
        assert gap['sha256'] == hashlib.sha256(b'gap-gap-gap-gap-').hexdigest()
        assert gap['mapping_verified'] is False

    def test_the_gap_is_read_twice_and_after_the_segments(self):
        device = mcb_device()

        capture(device, mcb_app())

        gap_reads = [i for i, p in enumerate(device.requests) if memory_read_at(320, 12)(p)]
        segment_reads = [i for i, p in enumerate(device.requests) if memory_read_at(336, 12)(p)]
        assert len(gap_reads) == 2
        assert segment_reads[0] < gap_reads[0]

    def test_a_segment_with_a_wrong_checksum_is_refused(self):
        device = mcb_device()
        device.poke(0x130, b'\xAA')

        error = failed_capture(device, mcb_app())

        assert error.snapshot['segments'][0]['id'] == SEGMENT
        assert 'supplemental_segments' not in error.snapshot or error.snapshot['supplemental_segments'] == []
        assert error.snapshot['complete'] is False

    def test_a_gap_that_changed_between_the_two_reads_is_refused(self):
        device = mcb_device()
        device.change_on(memory_read_at(320, 12), 2, lambda: device.poke(321, b'X'))

        error = failed_capture(device, mcb_app())

        (gap,) = error.snapshot['supplemental_segments']
        assert gap['repeat_hex'] != gap['data_hex']

    @staticmethod
    def rewrite(device):
        device.poke(0x130, b'\xAA')
        refresh_mcb(device)

    def test_a_load_property_that_changed_during_the_reading_is_refused(self):
        device = mcb_device()
        device.change_on(property_read_of(3, 27, start=0), 2, lambda: self.rewrite(device))

        error = failed_capture(device, mcb_app())

        assert error.snapshot['load_properties'][0]['after'] != error.snapshot['load_properties'][0]['before']

    def test_a_product_without_an_mcb_order_cannot_explain_the_other_layout(self):
        error = failed_capture(mcb_device(), mcb_app(procedure=''))

        assert error.args[0].source in i18n.catalog('de')
        assert 'technical' not in error.snapshot.get('error_details', {})
        assert error.snapshot['segments'] == []

    def test_a_device_that_reports_another_segment_length_is_refused(self):
        device = mcb_device()
        device.set_property(3, 27, (65).to_bytes(4, 'big') + bytes([0, 51, 0, 0]),
                            (32).to_bytes(4, 'big') + bytes([0, 51, 0, 0]), type_=24)

        error = failed_capture(device, mcb_app())

        assert error.snapshot['segments'] == []

    def test_tables_where_the_product_expects_them_need_no_mcb(self):
        device = mcb_device(address_table=0x100)

        snapshot = capture(device, mcb_app())

        assert 'layout_validation' not in snapshot
        assert 'supplemental_segments' not in snapshot
        assert [s['id'] for s in snapshot['segments']] == [SEGMENT, THIRD, SECOND]
        assert snapshot['coverage_complete'] is True
        assert 'excluded_segments' not in snapshot['read_plan']
        assert device.count(apci.PropertyValueRead, lambda p: p.property_id == 27 and p.start_index == 1) == 2

    def test_a_load_property_that_the_device_cannot_give_leaves_the_mcb_to_be_read_again(self):
        device = mcb_device()
        reads = []

        def answer(payload):
            reads.append(payload)
            if len(reads) == 1:
                raise ManagementConnectionError('Timeout while waiting for the answer')
            return model(payload)
        model = device._value
        device.override(apci.PropertyValueRead, lambda p: answer(p) if p.property_id == 27 else model(p))

        snapshot = capture(device, mcb_app())

        assert snapshot['metadata_read_errors'][0]['property_id'] == 27
        assert snapshot['load_properties'] == []
        assert snapshot['layout_validation']['mcb_before'] == snapshot['layout_validation']['mcb_after']
        assert snapshot['complete'] is True


def capture_of(device, mask='MV-07B0', strategy='fixed', app=None, record=None, allow_free=True, objects=None):
    """The state of one acquisition, built by hand: a guarded connection, the product, and a resolver."""
    conn = reader.ReadOnlyConnection(device, allow_free_authorize=allow_free)
    app = make_app(mask) if app is None else app
    profile = profile_for_application(app)
    resolver = ObjectResolver(access_for(conn), {} if objects is None else objects, strategy)
    return reader._Capture(conn, app, profile, {'segments': [], 'properties': [], 'load_properties': [],
                                                 'resource_properties': [], 'metadata_read_errors': [],
                                                 'reference_properties': [], 'reference_read_errors': [],
                                                 **(record or {})}, resolver)


class TestCaptureProperties:
    def test_the_property_is_read_at_the_runtime_index_of_its_target(self):
        device = device_with(6, 9, b'\0\1')
        c = capture_of(device)

        record = run(c.property(reader.ObjectTarget(6, 'profile'), 9))

        assert record['object_reference'] == 6
        assert record['object_index'] == 6

    def test_a_fixed_index_needs_no_resolution(self):
        device = device_with(6, 9, b'\0\1')
        c = capture_of(device, strategy=None)

        record = run(c.fixed_property(6, 9))

        assert record['object_reference'] == 6

    def test_a_profile_reference_without_resolution_is_refused(self):
        c = capture_of(device_with(6, 9, b'\0\1'), strategy=None)

        with refused(ERROR):
            run(c.property(reader.ObjectTarget(6, 'profile'), 9))

    def test_the_element_flag_reaches_the_read(self):
        device = device_with(6, 9, b'\0\1', refuse_count=True, max_count=1)
        c = capture_of(device)

        record = run(c.fixed_property(6, 9, element_one=True))

        assert record['count_source'] == 'element_1'

    def test_a_reread_uses_the_index_of_the_first_read_and_keeps_the_reference(self):
        device = device_with(6, 9, b'\0\1')
        c = capture_of(device, strategy='object_type')
        before = {'object_index': 6, 'object_reference': 2, 'property_id': 9}

        record = run(c.reread(before))

        assert (record['object_index'], record['object_reference']) == (6, 2)

    def test_a_reread_may_read_the_element_instead(self):
        device = device_with(6, 9, b'\0\1', refuse_count=True, max_count=1)
        c = capture_of(device)

        record = run(c.reread({'object_index': 6, 'object_reference': 6, 'property_id': 9}, element_one=True))

        assert record['count_source'] == 'element_1'

    def test_a_reread_passes_the_profile_to_the_count_rule(self):
        device = device_with(3, 23, b'\0\1', b'\0\2', count_answer=b'\x02\x00', max_count=2)
        c = capture_of(device)

        record = run(c.reread({'object_index': 3, 'object_reference': 3, 'property_id': 23}))

        assert record['count_byte_order'] == 'little'

    def test_the_property_passes_the_profile_to_the_count_rule(self):
        device = device_with(3, 23, b'\0\1', b'\0\2', count_answer=b'\x02\x00', max_count=2)
        c = capture_of(device)

        record = run(c.property(reader.ObjectTarget(3, 'fixed'), 23))

        assert record['count_byte_order'] == 'little'

    def test_the_rules_follow_the_mask_of_the_profile(self):
        c = capture_of(FakeDevice(), mask='MV-0020')

        assert c.rules.STATE_RESOURCE == 'ApplicationLoadStatus'


def metadata_plan(resource=(), reference=(), load=(), write=None):
    plan = {'resource_properties': list(resource), 'reference_properties': list(reference),
            'load_properties': list(load)}
    if write is not None:
        plan['write_properties'] = list(write)
    return plan


def identity_device(index=4, kind=3):
    device = FakeDevice(mask=0x07B0)
    device.set_property(index, 1, kind.to_bytes(2, 'big'))
    device.set_property(index, 13, b'\0\x83\0\5\2', type_=0x15)
    return device


class TestCaptureMetadata:
    def test_every_list_starts_empty_even_when_nothing_is_planned(self):
        c = capture_of(FakeDevice(), record={'load_properties': ['old'], 'resource_properties': ['old']})

        run(reader._capture_metadata(c, metadata_plan()))

        for key in ('load_properties', 'resource_properties', 'metadata_read_errors', 'reference_properties',
                    'reference_read_errors'):
            assert c.record[key] == []
        assert 'write_properties' not in c.record
        assert 'session_level' not in c.record

    def test_a_program_resource_is_stored_before_its_recheck(self):
        c = capture_of(identity_device())

        run(reader._capture_metadata(c, metadata_plan(resource=[(4, 13)])))

        (entry,) = c.record['resource_properties']
        assert set(entry) == {'before'}
        assert entry['before']['object_type'] == 3
        assert c.record['metadata_read_errors'] == []

    def test_a_program_resource_of_the_wrong_type_is_recorded_as_a_problem(self):
        c = capture_of(identity_device(kind=4))

        run(reader._capture_metadata(c, metadata_plan(resource=[(4, 13)])))

        assert c.record['resource_properties'] == []
        (problem,) = c.record['metadata_read_errors']
        assert (problem['object_index'], problem['object_reference'], problem['property_id']) == (4, 4, 13)
        assert problem['error'] not in ('', 'None')

    def test_a_program_resource_that_the_device_does_not_have_is_recorded_as_a_problem(self):
        c = capture_of(FakeDevice(mask=0x07B0))

        run(reader._capture_metadata(c, metadata_plan(resource=[(4, 13)])))

        (problem,) = c.record['metadata_read_errors']
        assert problem['error'] not in ('', 'None')

    def test_a_table_reference_is_read_by_element_one_when_the_device_refuses_the_count(self):
        device = device_with(5, 7, (0x200).to_bytes(4, 'big'), type_=0x09, refuse_count=True, max_count=1)
        c = capture_of(device)

        run(reader._capture_metadata(c, metadata_plan(reference=[(5, 7)])))

        (entry,) = c.record['reference_properties']
        assert entry['before']['count_source'] == 'element_1'
        assert entry['before']['object_reference'] == 5
        assert c.record['reference_read_errors'] == []

    def test_an_unreadable_table_reference_goes_to_its_own_list(self):
        c = capture_of(FakeDevice())

        run(reader._capture_metadata(c, metadata_plan(reference=[(5, 7)])))

        assert c.record['reference_properties'] == []
        assert c.record['metadata_read_errors'] == []
        (problem,) = c.record['reference_read_errors']
        assert (problem['object_index'], problem['property_id']) == (5, 7)
        assert problem['error'] not in ('', 'None')

    def test_a_load_property_is_stored_before_its_recheck(self):
        c = capture_of(device_with(3, 9, b'\0\1'))

        run(reader._capture_metadata(c, metadata_plan(load=[(3, 9)])))

        (entry,) = c.record['load_properties']
        assert set(entry) == {'before'}
        assert entry['before']['object_reference'] == 3

    def test_an_unreadable_load_property_goes_to_the_metadata_problems(self):
        c = capture_of(FakeDevice())

        run(reader._capture_metadata(c, metadata_plan(load=[(3, 9)])))

        assert c.record['load_properties'] == []
        assert c.record['reference_read_errors'] == []
        (problem,) = c.record['metadata_read_errors']
        assert problem['error'] not in ('', 'None')

    def test_a_load_property_without_a_resolvable_object_is_recorded_as_a_problem(self):
        c = capture_of(device_with(3, 9, b'\0\1'), strategy=None)

        run(reader._capture_metadata(c, metadata_plan(load=[(3, 9)])))

        (problem,) = c.record['metadata_read_errors']
        assert problem['error'] not in ('', 'None')

    def test_any_other_failure_is_not_taken_for_a_missing_property(self):
        device = device_with(3, 9, b'\0\1')
        device.override(apci.PropertyDescriptionRead, lambda payload: (_ for _ in ()).throw(KeyError('x')))
        c = capture_of(device)

        with pytest.raises(KeyError):
            run(reader._capture_metadata(c, metadata_plan(load=[(3, 9)])))

    def test_the_order_is_resources_references_load_properties_write_properties(self):
        device = identity_device()
        device.set_property(5, 7, (0x200).to_bytes(4, 'big'), type_=0x09)
        device.set_property(3, 9, b'\0\1')
        device.set_property(6, 9, b'\0\1')
        c = capture_of(device)

        run(reader._capture_metadata(c, metadata_plan(resource=[(4, 13)], reference=[(5, 7)], load=[(3, 9)],
                                                      write=[(6, 9)])))

        pids = [(p.object_index, p.property_id) for p in device.requests if type(p) is apci.PropertyValueRead]
        order = [pids.index(key) for key in [(4, 1), (5, 7), (3, 9), (6, 9)]]
        assert order == sorted(order)

    def test_a_read_problem_names_the_reference_the_pid_and_the_error(self):
        problem = reader._read_error(7, 13, ManagementConnectionError('the device is gone'))

        assert problem == {'object_index': 7, 'object_reference': 7, 'property_id': 13,
                           'error': 'the device is gone'}


class TestSessionLevel:
    def level(self, **options):
        device = FakeDevice(**options)
        return run(reader._session_level(read_only(device, allow_free_authorize=True))), device

    @pytest.mark.parametrize('level', [0, 1, 3, 15])
    def test_a_level_in_range_is_taken(self, level):
        assert self.level(session_level=level)[0] == level

    @pytest.mark.parametrize('level', [-1, 16, 255, True, '3', 3.0, None])
    def test_a_level_out_of_range_or_of_another_type_is_not_guessed(self, level):
        device = FakeDevice()
        device.override(apci.AuthorizeRequest, lambda payload: SimpleNamespace(level=level))

        assert run(reader._session_level(read_only(device, allow_free_authorize=True))) is None

    def test_an_answer_without_a_level_is_not_guessed(self):
        device = FakeDevice()
        device.override(apci.AuthorizeRequest, lambda payload: SimpleNamespace())

        assert run(reader._session_level(read_only(device, allow_free_authorize=True))) is None

    def test_a_device_that_does_not_answer_has_no_level(self):
        assert self.level(session_level=None)[0] is None

    def test_only_the_public_free_key_is_sent(self):
        _, device = self.level(session_level=3)

        (request,) = device.requests
        assert type(request) is apci.AuthorizeRequest
        assert request.key == 0xFFFFFFFF

    def test_the_guard_decides_whether_the_free_key_may_pass(self):
        device = FakeDevice()

        with refused(ERROR):
            run(reader._session_level(read_only(device)))


class TestDescriptionFields:
    @staticmethod
    def description(type_, maximum, **extra):
        return SimpleNamespace(type_=type_, max_count=maximum, **extra)

    def test_the_fields_hold_the_type_the_maximum_and_the_write_enable_bit(self):
        fields = reader._description_fields(self.description(0x84, 7))

        assert fields == {'data_type': 4, 'max_count': 7, 'write_enable': True}

    def test_a_description_without_the_write_enable_bit_is_not_write_enabled(self):
        assert reader._description_fields(self.description(0x04, 1))['write_enable'] is False

    def test_the_access_byte_gives_the_read_and_write_level(self):
        fields = reader._description_fields(self.description(0x04, 1, access=0x2A))

        assert (fields['read_level'], fields['write_level']) == (2, 10)

    def test_an_access_byte_of_zero_is_a_level_of_zero(self):
        fields = reader._description_fields(self.description(0x04, 1, access=0))

        assert (fields['read_level'], fields['write_level']) == (0, 0)

    def test_a_description_without_an_access_byte_has_no_levels(self):
        fields = reader._description_fields(self.description(0x04, 1))

        assert 'read_level' not in fields and 'write_level' not in fields


class TestRefusalReason:
    @pytest.mark.parametrize(('read_level', 'session', 'reason'), [
        (1, 3, 'no_read_access'),
        (0, 1, 'no_read_access'),
        (3, 3, 'read_refused'),
        (4, 3, 'read_refused'),
        (None, 3, 'read_refused'),
        (1, None, 'read_refused')])
    def test_a_negative_answer_means_missing_access_only_below_the_session_level(self, read_level, session, reason):
        fields = {} if read_level is None else {'read_level': read_level}

        assert reader._refusal_reason(negative(), fields, session) == reason

    def test_a_refusal_that_is_no_negative_answer_claims_nothing(self):
        error = ManagementConnectionError('Timeout while waiting for the answer')

        assert reader._refusal_reason(error, {'read_level': 0}, 3) == 'read_refused'

    def test_another_error_type_claims_nothing(self):
        assert reader._refusal_reason(ERROR('x'), {'read_level': 0}, 3) == 'read_refused'


class TestUnreadableRow:
    def test_a_row_names_the_reference_the_state_and_the_reason(self):
        row = reader._unreadable(7, 9, ManagementConnectionError('boom'), 'read_refused', None)

        assert row == {'object_index': 7, 'object_reference': 7, 'property_id': 9, 'error': 'boom',
                       'state': 'unreadable', 'reason': 'read_refused'}

    def test_a_row_carries_the_description_when_there_is_one(self):
        fields = {'data_type': 4, 'max_count': 1, 'write_enable': False}

        row = reader._unreadable(7, 9, ManagementConnectionError('boom'), 'absent', fields)

        assert row['description'] == fields
        assert row['reason'] == 'absent'


def write_target(device, reference=6, pid=9, session=3, strategy='fixed'):
    c = capture_of(device, strategy=strategy, record={'session_level': session})
    return run(reader._read_write_target(c, reference, pid))


def assert_problem(problem, reference, pid, reason):
    """An unreadable target is named by its reference, its pid, a state, a reason and the text of the problem."""
    assert problem['object_index'] == reference
    assert problem['object_reference'] == reference
    assert problem['property_id'] == pid
    assert problem['state'] == 'unreadable'
    assert problem['reason'] == reason
    assert isinstance(problem['error'], str)
    assert problem['error'] not in ('', 'None')


class TestWriteTarget:
    def test_a_readable_property_is_captured_with_its_description_and_the_reference(self):
        device = device_with(6, 9, b'\0\1', type_=0x84, access=0x23)

        record, problem = write_target(device)

        assert problem is None
        assert record['state'] == 'captured'
        assert record['description'] == {'data_type': 4, 'max_count': 1, 'write_enable': True,
                                         'read_level': 2, 'write_level': 3}
        assert record['before']['object_reference'] == 6
        assert record['before']['data_hex'] == '0001'
        assert set(record) == {'before', 'description', 'state'}

    def test_a_property_with_zero_elements_is_empty(self):
        record, problem = write_target(device_with(6, 9, max_count=4))

        assert problem is None
        assert record['state'] == 'empty'
        assert record['before']['count'] == 0

    def test_a_property_that_the_description_says_does_not_exist_is_absent_and_not_read(self):
        device = FakeDevice()

        record, problem = write_target(device)

        assert record is None
        assert_problem(problem, 6, 9, 'absent')
        assert problem['description']['max_count'] == 0
        assert device.count(apci.PropertyValueRead) == 0

    def test_a_target_without_a_resolvable_object_is_refused_without_a_description(self):
        record, problem = write_target(device_with(6, 9, b'\0\1'), strategy=None)

        assert record is None
        assert_problem(problem, 6, 9, 'read_refused')
        assert 'description' not in problem

    def test_a_description_that_cannot_be_read_is_refused_without_a_description(self):
        device = device_with(6, 9, b'\0\1')
        device.override(apci.PropertyDescriptionRead, self.fail)

        record, problem = write_target(device)

        assert record is None
        assert_problem(problem, 6, 9, 'read_refused')
        assert 'description' not in problem

    @staticmethod
    def fail(payload):
        raise ManagementConnectionError('no description')

    def test_a_value_that_the_device_refuses_below_the_session_level_means_no_read_access(self):
        device = device_with(6, 9, b'\0\1', b'\0\2', refuse_count=True, max_count=2, access=0x13)

        record, problem = write_target(device, session=3)

        assert record is None
        assert_problem(problem, 6, 9, 'no_read_access')
        assert problem['description']['read_level'] == 1

    @pytest.mark.parametrize(('access', 'session'), [(0x33, 3), (0x53, 3), (0x13, None)])
    def test_any_other_refusal_of_the_value_is_only_refused(self, access, session):
        device = device_with(6, 9, b'\0\1', b'\0\2', refuse_count=True, max_count=2, access=access)

        record, problem = write_target(device, session=session)

        assert record is None
        assert_problem(problem, 6, 9, 'read_refused')

    def test_a_value_that_the_device_refuses_to_give_without_an_answer_is_only_refused(self):
        device = device_with(6, 9, b'\0\1', access=0x13)

        def timeout(payload):
            raise ManagementConnectionError('Timeout while waiting for the answer')
        device.override(apci.PropertyValueRead, timeout)

        record, problem = write_target(device, session=3)

        assert_problem(problem, 6, 9, 'read_refused')

    def test_a_property_of_one_element_is_read_by_element_one_when_the_count_is_refused(self):
        device = device_with(6, 9, b'\0\1', refuse_count=True, max_count=1)

        record, problem = write_target(device)

        assert problem is None
        assert record['before']['count_source'] == 'element_1'
        assert record['state'] == 'captured'

    def test_a_description_beyond_the_supported_range_is_only_refused(self):
        device = device_with(6, 9, b'\0\1', max_count=5000)

        record, problem = write_target(device)

        assert record is None
        assert_problem(problem, 6, 9, 'read_refused')
        assert problem['description']['max_count'] == 5000

    def test_the_description_is_read_once_and_used_for_the_value(self):
        device = device_with(6, 9, b'\0\1')

        write_target(device)

        assert device.count(apci.PropertyDescriptionRead) == 1

    def test_the_count_rule_of_the_profile_applies_to_a_written_property(self):
        device = device_with(3, 23, b'\0\1', b'\0\2', count_answer=b'\x02\x00', max_count=2)

        record, problem = write_target(device, reference=3, pid=23)

        assert problem is None
        assert record['before']['count_byte_order'] == 'little'

    def test_the_reference_of_the_problem_is_the_reference_and_not_the_index(self):
        device = device_with(6, 9, b'\0\1')
        c = capture_of(device, strategy='io_list', objects={7: 0x2A}, record={'session_level': 3})
        device.set_property(0, 71, b'\0\0', (0x2A).to_bytes(2, 'big'), type_=0x04)

        record, problem = run(reader._read_write_target(c, 7, 9))

        assert record is None
        assert_problem(problem, 7, 9, 'absent')


class TestCaptureWriteProperties:
    def capture_for(self, device, targets, **options):
        c = capture_of(device, **options)
        run(reader._capture_write_properties(c, metadata_plan(write=targets)))
        return c

    def test_a_plan_without_write_targets_adds_no_keys_and_asks_nothing(self):
        device = FakeDevice()
        c = capture_of(device)

        run(reader._capture_write_properties(c, metadata_plan(write=[])))
        run(reader._capture_write_properties(c, metadata_plan()))

        assert device.requests == []
        for key in ('session_level', 'write_properties', 'write_read_errors'):
            assert key not in c.record

    def test_the_session_level_is_asked_once_and_every_target_is_sorted_to_its_list(self):
        device = device_with(6, 9, b'\0\1')
        device.set_property(7, 9, b'\0\2')

        c = self.capture_for(device, [(6, 9), (8, 9), (7, 9)])

        assert c.record['session_level'] == 3
        assert [w['before']['object_index'] for w in c.record['write_properties']] == [6, 7]
        assert [p['object_index'] for p in c.record['write_read_errors']] == [8]
        assert device.count(apci.AuthorizeRequest) == 1

    def test_an_unknown_session_level_is_stored_as_none(self):
        device = device_with(6, 9, b'\0\1', b'\0\2', refuse_count=True, max_count=2, access=0x13)
        device.session_level = None

        c = self.capture_for(device, [(6, 9)])

        assert c.record['session_level'] is None
        assert c.record['write_read_errors'][0]['reason'] == 'read_refused'

    def test_the_level_decides_how_a_refusal_is_named(self):
        device = device_with(6, 9, b'\0\1', b'\0\2', refuse_count=True, max_count=2, access=0x13)

        c = self.capture_for(device, [(6, 9)])

        assert c.record['write_read_errors'][0]['reason'] == 'no_read_access'
        assert c.record['write_properties'] == []


def mcb_capture(device=None, app=None, record=None):
    device = mcb_device() if device is None else device
    app = mcb_app() if app is None else app
    return capture_of(device, mask='MV-0705', app=app, strategy='object_type', record=record), device, app


def mcb_plan_of(c, app, index=3):
    return run(reader._mcb_plan(c, reader.compile_read_plan(app), index))


class TestMcbPlan:
    def test_the_mcb_is_read_from_the_device_when_no_load_property_holds_it(self):
        c, device, app = mcb_capture()

        plan, bindings = mcb_plan_of(c, app)

        assert device.count(apci.PropertyValueRead, lambda p: (p.object_index, p.property_id) == (3, 27)) > 0
        assert c.record['layout_validation']['mode'] == 'mcb_crc16'
        assert c.record['layout_validation']['mcb_before']['object_reference'] == 3
        assert set(c.record['layout_validation']) == {'mode', 'mcb_before'}
        assert set(bindings) == {SEGMENT, SECOND}

    def test_the_mcb_of_the_load_properties_is_used_without_a_new_read(self):
        c, device, app = mcb_capture()
        stored = run(c.fixed_property(3, 27))
        c.record['load_properties'] = [{'before': stored}]
        reads_before = len(device.requests)

        mcb_plan_of(c, app)

        assert len(device.requests) == reads_before
        assert c.record['layout_validation']['mcb_before'] is stored

    @pytest.mark.parametrize('other', [(('object_index', 4), ('property_id', 27)),
                                       (('object_index', 3), ('property_id', 26))])
    def test_a_load_property_of_another_object_or_property_is_not_the_mcb(self, other):
        c, device, app = mcb_capture()
        stored = run(c.fixed_property(3, 27))
        c.record['load_properties'] = [{'before': {**stored, **dict(other)}}, {'before': stored}]
        reads_before = len(device.requests)

        mcb_plan_of(c, app)

        assert len(device.requests) == reads_before
        assert c.record['layout_validation']['mcb_before'] is stored

    def test_only_the_segments_that_the_mcb_proves_stay_in_the_plan(self):
        c, _, app = mcb_capture()

        plan, _ = mcb_plan_of(c, app)

        assert [s['id'] for s in plan['segments']] == [SEGMENT, SECOND]
        assert plan['excluded_segments'][0]['id'] == THIRD
        assert len(plan['excluded_segments']) == 1
        assert translated(plan['excluded_segments'][0]['reason'])

    def test_the_other_parts_of_the_plan_stay_as_they_are(self):
        c, _, app = mcb_capture()

        plan, _ = mcb_plan_of(c, app)

        assert plan['mask'] == 0x0705
        assert plan['program'] == {'manufacturer': 0x83, 'number': 5, 'version': 2}

    @pytest.mark.parametrize('change', [(('address', 257),), (('size', 63),), (('kind', 'relative'),)])
    def test_a_segment_that_differs_from_its_mcb_entry_is_excluded(self, change):
        c, _, app = mcb_capture()
        plan = reader.compile_read_plan(app)
        plan['segments'][0].update(dict(change))

        result, _ = run(reader._mcb_plan(c, plan, 3))

        assert SEGMENT not in [s['id'] for s in result['segments']]
        assert SEGMENT in [s['id'] for s in result['excluded_segments']]
        assert [s['id'] for s in result['segments']] == [SECOND]

    def test_a_plan_without_any_provable_segment_is_refused(self):
        c, _, app = mcb_capture()
        plan = {**reader.compile_read_plan(app), 'segments': [
            {'id': 'other', 'kind': 'absolute', 'address': 0x900, 'size': 16}]}

        with refused(ERROR):
            run(reader._mcb_plan(c, plan, 3))

    def test_a_product_without_a_unique_mcb_order_is_refused_before_the_device_is_asked(self):
        c, device, app = mcb_capture(app=mcb_app(procedure=''))

        with pytest.raises(ValueError):
            mcb_plan_of(c, app)

        assert device.requests == []

    def test_a_property_that_is_no_mcb_of_the_product_is_refused(self):
        c, device, app = mcb_capture()
        device.set_property(3, 27, bytes(8), type_=24)

        with pytest.raises(ValueError):
            mcb_plan_of(c, app)


def mcb_state(device=None, app=None):
    """A capture after `_mcb_plan`: the proof is stored, the segments are not read yet."""
    c, device, app = mcb_capture(device, app)
    plan, bindings = mcb_plan_of(c, app)
    return c, device, app, plan, bindings


class TestVerifyMcb:
    def test_an_mcb_that_stayed_the_same_is_stored_as_the_second_proof(self):
        c, device, *_ = mcb_state()

        run(reader._verify_mcb(c, 3))

        proof = c.record['layout_validation']
        assert proof['mcb_after'] == proof['mcb_before']
        assert proof['mcb_after'] is not proof['mcb_before']

    def test_the_second_mcb_is_read_from_the_load_properties_when_they_hold_it(self):
        c, device, *_ = mcb_state()
        stored = run(c.fixed_property(3, 27))
        c.record['load_properties'] = [{'before': stored, 'after': stored}]
        reads_before = len(device.requests)

        run(reader._verify_mcb(c, 3))

        assert len(device.requests) == reads_before
        assert c.record['layout_validation']['mcb_after'] is stored

    @pytest.mark.parametrize('other', [(('object_index', 4), ('property_id', 27)),
                                       (('object_index', 3), ('property_id', 26))])
    def test_a_load_property_of_another_object_or_property_is_not_the_second_mcb(self, other):
        c, device, *_ = mcb_state()
        stored = run(c.fixed_property(3, 27))
        c.record['load_properties'] = [{'after': {**stored, **dict(other)}}, {'after': stored}]
        reads_before = len(device.requests)

        run(reader._verify_mcb(c, 3))

        assert len(device.requests) == reads_before
        assert c.record['layout_validation']['mcb_after'] is stored

    def test_an_mcb_that_changed_its_checksum_is_refused(self):
        c, device, *_ = mcb_state()
        device.poke(0x130, b'\xAA')
        refresh_mcb(device)

        with refused(ERROR):
            run(reader._verify_mcb(c, 3))

        assert c.record['layout_validation']['mcb_after'] != c.record['layout_validation']['mcb_before']

    def test_an_mcb_that_no_longer_fits_the_product_is_refused(self):
        c, device, *_ = mcb_state()
        device.set_property(3, 27, bytes(8), bytes(8), type_=24)

        with pytest.raises(ValueError):
            run(reader._verify_mcb(c, 3))


class TestSupplementalSegments:
    def state(self, captured=(SEGMENT, SECOND), device=None):
        c, device, app, plan, bindings = mcb_state(device)
        c.record['segments'] = [{'id': identifier} for identifier in captured]
        return c, device, bindings

    def test_a_gap_between_two_captured_anchors_is_read_and_stored(self):
        c, device, bindings = self.state()

        run(reader._capture_supplemental(c, 3, bindings))

        (entry,) = c.record['supplemental_segments']
        assert entry['id'] == THIRD
        assert entry['data_hex'] == b'gap-gap-gap-gap-'.hex()
        assert entry['sha256'] == hashlib.sha256(b'gap-gap-gap-gap-').hexdigest()
        assert entry['mapping_verified'] is False
        assert 'repeat_hex' not in entry

    @pytest.mark.parametrize('captured', [(SEGMENT,), (SECOND,), ()])
    def test_a_gap_next_to_an_anchor_that_was_not_captured_is_skipped(self, captured):
        c, device, bindings = self.state(captured)
        reads_before = len(device.requests)

        run(reader._capture_supplemental(c, 3, bindings))

        assert c.record['supplemental_segments'] == []
        assert len(device.requests) == reads_before

    def test_the_gap_is_read_again_and_compared(self):
        c, device, bindings = self.state()
        run(reader._capture_supplemental(c, 3, bindings))

        run(reader._repeat_supplemental(c))

        (entry,) = c.record['supplemental_segments']
        assert entry['repeat_hex'] == entry['data_hex']

    def test_a_gap_that_changed_is_refused_and_keeps_both_reads(self):
        c, device, bindings = self.state()
        run(reader._capture_supplemental(c, 3, bindings))
        device.poke(320, b'X')

        with refused(ERROR):
            run(reader._repeat_supplemental(c))

        (entry,) = c.record['supplemental_segments']
        assert entry['repeat_hex'].startswith(b'X'.hex())
        assert entry['data_hex'].startswith(b'g'.hex())

    def test_a_reading_without_gaps_has_nothing_to_repeat(self):
        c, device, _ = self.state()
        c.record['supplemental_segments'] = []

        run(reader._repeat_supplemental(c))

        assert device.requests[-1] is not None

    def test_every_gap_is_repeated_before_the_next_is_compared(self):
        c, device, _ = self.state()
        c.record['supplemental_segments'] = [
            {'address': 320, 'size': 16, 'data_hex': b'gap-gap-gap-gap-'.hex()},
            {'address': 336, 'size': 3, 'data_hex': bytes(3).hex()}]
        device.poke(336, b'\1\1\1')

        with refused(ERROR):
            run(reader._repeat_supplemental(c))

        first, second = c.record['supplemental_segments']
        assert first['repeat_hex'] == first['data_hex']
        assert second['repeat_hex'] == '010101'


class TestVerifyMetadata:
    def reread_state(self, **entries):
        device = FakeDevice(mask=0x07B0)
        device.set_property(3, 9, b'\0\1')
        device.set_property(5, 7, (0x200).to_bytes(4, 'big'), type_=0x09, refuse_count=True, max_count=1)
        device.set_property(6, 9, (7).to_bytes(2, 'big'), type_=0x04, refuse_count=True, max_count=1)
        c = capture_of(device, record=entries)
        return c, device

    def before_of(self, c, index, pid, **options):
        return run(c.fixed_property(index, pid, **options))

    def test_a_load_property_that_stayed_the_same_gets_its_second_read(self):
        c, device = self.reread_state()
        before = self.before_of(c, 3, 9)
        c.record['load_properties'] = [{'before': before}]

        run(reader._verify_metadata(c))

        assert c.record['load_properties'][0]['after'] == before

    def test_a_load_property_that_changed_is_refused_and_keeps_the_second_read(self):
        c, device = self.reread_state()
        c.record['load_properties'] = [{'before': self.before_of(c, 3, 9)}]
        device.set_property(3, 9, b'\0\2')

        with refused(ERROR):
            run(reader._verify_metadata(c))

        assert c.record['load_properties'][0]['after']['data_hex'] == '0002'

    def test_a_program_resource_that_stayed_the_same_gets_its_second_read(self):
        device = identity_device()
        c = capture_of(device)
        before = run(reader._identity_property(c.conn, 4, 13, profile=c.profile))
        c.record['resource_properties'] = [{'before': before}]

        run(reader._verify_metadata(c))

        assert c.record['resource_properties'][0]['after'] == before

    def test_a_program_resource_that_changed_is_refused(self):
        device = identity_device()
        c = capture_of(device)
        before = run(reader._identity_property(c.conn, 4, 13, profile=c.profile))
        c.record['resource_properties'] = [{'before': before}]
        device.set_property(4, 13, b'\0\x83\0\6\2', type_=0x15)

        with refused(ERROR):
            run(reader._verify_metadata(c))

        assert c.record['resource_properties'][0]['after']['data_hex'] == '0083000602'

    def test_a_table_reference_is_read_again_by_its_element_when_the_count_is_refused(self):
        c, device = self.reread_state()
        before = self.before_of(c, 5, 7, element_one=True)
        c.record['reference_properties'] = [{'before': before}]

        run(reader._verify_metadata(c))

        assert c.record['reference_properties'][0]['after'] == before

    def test_a_table_reference_that_changed_is_refused(self):
        c, device = self.reread_state()
        c.record['reference_properties'] = [{'before': self.before_of(c, 5, 7, element_one=True)}]
        device.set_property(5, 7, (0x300).to_bytes(4, 'big'), type_=0x09, refuse_count=True, max_count=1)

        with refused(ERROR):
            run(reader._verify_metadata(c))

    def test_a_written_property_is_read_again_by_its_element_when_the_count_is_refused(self):
        c, device = self.reread_state()
        before = self.before_of(c, 6, 9, element_one=True)
        c.record['write_properties'] = [{'before': before}]

        run(reader._verify_metadata(c))

        assert c.record['write_properties'][0]['after'] == before

    def test_a_written_property_that_changed_is_refused(self):
        c, device = self.reread_state()
        c.record['write_properties'] = [{'before': self.before_of(c, 6, 9, element_one=True)}]
        device.set_property(6, 9, (8).to_bytes(2, 'big'), type_=0x04, refuse_count=True, max_count=1)

        with refused(ERROR):
            run(reader._verify_metadata(c))

    def test_the_lists_are_checked_in_order_and_the_first_change_stops_the_check(self):
        c, device = self.reread_state()
        c.record['load_properties'] = [{'before': self.before_of(c, 3, 9)}]
        c.record['write_properties'] = [{'before': self.before_of(c, 6, 9, element_one=True)}]
        device.set_property(3, 9, b'\0\2')

        with refused(ERROR):
            run(reader._verify_metadata(c))

        assert 'after' not in c.record['write_properties'][0]

    def test_a_record_without_write_properties_has_nothing_more_to_check(self):
        c, device = self.reread_state(load_properties=[], resource_properties=[], reference_properties=[])

        run(reader._verify_metadata(c))

        assert device.requests == []

    def test_a_missing_second_read_of_a_resource_is_not_swallowed(self):
        device = identity_device()
        c = capture_of(device)
        before = run(reader._identity_property(c.conn, 4, 13, profile=c.profile))
        c.record['resource_properties'] = [{'before': before}]
        device.properties.pop((4, 1))

        with pytest.raises(ManagementConnectionError):
            run(reader._verify_metadata(c))


class TestVerifyLive:
    def test_a_family_without_a_live_precondition_asks_nothing(self):
        device = system1_device()
        c = capture_of(device, mask='MV-0010')

        run(reader._verify_live(c))

        assert device.requests == []

    def test_lsm_management_passes(self):
        c = capture_of(bcu2_device(), mask='MV-0020')

        run(reader._verify_live(c))

    def test_simple_management_is_refused(self):
        c = capture_of(bcu2_device(style=b'\1'), mask='MV-0020')

        with refused(ERROR):
            run(reader._verify_live(c))


class TestSaveReading:
    DEVICE = {'device_id': 'a' * 32, 'profile_name': 'dimmer_' + 'a' * 32, 'individual_address': '1.1.1'}

    @pytest.fixture
    def snapshot(self):
        return capture(system1_device(), app_of('MV-0010'))

    @pytest.fixture
    def decoded(self, monkeypatch):
        calls = []

        def decode(app, snapshot, *, address, product_sha256):
            calls.append({'address': address, 'product_sha256': product_sha256})
            return {'values': {}}
        monkeypatch.setattr(reader, 'decode_snapshot', decode)
        return calls

    def save(self, folder, snapshot, **options):
        return reader.save_reading(folder / 'profiles', snapshot, app_of('MV-0010'), device=dict(self.DEVICE),
                                   **options)

    def test_an_activated_reading_is_decoded_logged_and_promoted(self, tmp_path, snapshot, decoded):
        result = self.save(tmp_path, snapshot)

        assert result['saved'] is True
        assert result['decoded'] == {'values': {}}
        assert decoded == [{'address': '1.1.1', 'product_sha256': 'abc123'}]
        stored = json.loads((tmp_path / 'profiles' / (self.DEVICE['profile_name'] + '.json')).read_text())
        assert stored['reading']['snapshot']['address'] == '1.1.1'

    def test_the_log_keeps_the_reading_under_a_unique_name(self, tmp_path, snapshot, decoded):
        result = self.save(tmp_path, snapshot)

        logged = tmp_path / 'device-readings' / 'history' / result['snapshot']
        assert logged.is_file()
        assert result['snapshot'].startswith(self.DEVICE['profile_name'] + '-')
        assert result['snapshot'].endswith('.json')
        record = json.loads(logged.read_text())
        assert (record['format'], record['version']) == ('knxplain-device-reading', 2)
        assert record['device_id'] == self.DEVICE['device_id']
        assert record['profile_name'] == self.DEVICE['profile_name']
        assert record['snapshot']['source_sha256'] == 'abc123'

    def test_two_savings_never_share_a_log_name(self, tmp_path, snapshot, decoded):
        first = self.save(tmp_path, snapshot)
        second = self.save(tmp_path, snapshot)

        assert first['snapshot'] != second['snapshot']

    def test_a_reading_that_is_not_activated_is_only_logged(self, tmp_path, snapshot, decoded):
        result = self.save(tmp_path, snapshot, activate=False)

        assert result['saved'] is False
        assert result['decoded'] is None
        assert decoded == []
        assert (tmp_path / 'device-readings' / 'history' / result['snapshot']).is_file()
        assert not (tmp_path / 'profiles').exists()

    def test_a_reading_of_another_device_is_refused_and_nothing_is_written(self, tmp_path, snapshot, decoded):
        device = {**self.DEVICE, 'individual_address': '1.1.2'}

        with refused(ERROR):
            reader.save_reading(tmp_path / 'profiles', snapshot, app_of('MV-0010'), device=device)

        assert list(tmp_path.iterdir()) == []

    @pytest.mark.parametrize('address', ['1.1.01', '01.1.1'])
    def test_an_address_that_is_not_written_in_its_standard_form_is_refused(self, tmp_path, snapshot, decoded,
                                                                         address):
        snapshot = {**snapshot, 'address': address}
        device = {**self.DEVICE, 'individual_address': address}

        with refused(ERROR):
            reader.save_reading(tmp_path / 'profiles', snapshot, app_of('MV-0010'), device=device)

        assert list(tmp_path.iterdir()) == []

    @pytest.mark.parametrize('address', [' 1.1.1', '1.1.1 ', 'abc'])
    def test_an_address_that_cannot_be_parsed_is_refused_before_anything_is_written(self, tmp_path, snapshot, decoded,
                                                                                  address):
        snapshot = {**snapshot, 'address': address}
        device = {**self.DEVICE, 'individual_address': address}

        with refused(ERROR) as caught:
            reader.save_reading(tmp_path / 'profiles', snapshot, app_of('MV-0010'), device=device)

        assert caught.value.args[0].source == 'Invalid device address.'
        assert list(tmp_path.iterdir()) == []

    def test_a_device_without_a_valid_profile_name_is_refused(self, tmp_path, snapshot, decoded):
        device = {**self.DEVICE, 'profile_name': 'dimmer_' + 'b' * 32}

        with pytest.raises(ValueError):
            reader.save_reading(tmp_path / 'profiles', snapshot, app_of('MV-0010'), device=device)

    def test_a_reading_that_does_not_decode_is_not_logged(self, tmp_path, snapshot, monkeypatch):
        def refuse(*args, **kwargs):
            raise ValueError('does not decode')
        monkeypatch.setattr(reader, 'decode_snapshot', refuse)

        with pytest.raises(ValueError):
            self.save(tmp_path, snapshot)

        assert not (tmp_path / 'device-readings').exists()


IO_LIST = (0, 1, 2, 9, 3, 4)
WRITE_PLAN = ('<LoadProcedures><LoadProcedure><LdCtrlLoadImageProp ObjIdx="4" PropId="6"/>'
              '<LdCtrlWriteProp ObjIdx="4" PropId="8"/></LoadProcedure></LoadProcedures>')


def system_b_app(static=''):
    return make_app('MV-07B0', [1], program=PROGRAM, static=static)


def system_b_device(io_list=True):
    """A System B device (mask 07B0): the object list gives the runtime index of each profile object."""
    device = FakeDevice(mask=0x07B0)
    if io_list:
        device.set_property(0, 71, *[kind.to_bytes(2, 'big') for kind in IO_LIST], type_=0x04)
    else:
        device.set_property(0, 1, b'\0\0')
    for index, kind in enumerate(IO_LIST):
        if index:
            device.set_property(index, 1, kind.to_bytes(2, 'big'))
    device.set_property(4, 13, b'\0\x83\0\5\2', type_=0x15)
    device.set_property(5, 13, b'\0\x83\0\6\2', type_=0x15)
    for index in (1, 2, 4):
        device.set_property(index, 5, b'\1', type_=0x02)
    device.set_property(1, 23, (0x1101).to_bytes(2, 'big'), (0x0801).to_bytes(2, 'big'), type_=0x04, max_count=8)
    device.set_property(2, 23, bytes([0, 1, 0, 1]), type_=0x14, max_count=8)
    device.set_property(3, 23, b'\0\1\2\3', type_=0x14, max_count=8)
    return device


class TestCaptureOfASystemB:
    """Mask 07B0: property tables, the object list (PID 71), program resources of two objects, group object table."""

    def test_the_reading_names_the_family_and_the_application_object(self):
        snapshot = capture(system_b_device(), system_b_app())

        assert snapshot['mask'] == '0x07B0'
        assert snapshot['mask_family'] == 'system_b'
        assert snapshot['application_object'] == 4
        assert 'management_style' not in snapshot

    def test_the_tables_are_read_as_properties(self):
        snapshot = capture(system_b_device(), system_b_app())

        assert snapshot['tables'] == {'layout': 'property', 'address_hex': '11010801', 'association_hex': '00010001',
                                      'address_location': None, 'association_location': None,
                                      'links': [[1, '2/1/1']]}
        assert snapshot['table_segments'] == []

    def test_both_program_resources_are_stored_before_and_after(self):
        snapshot = capture(system_b_device(), system_b_app())

        first, second = snapshot['resource_properties']
        assert first['before'] == first['after']
        assert (first['before']['object_index'], first['before']['object_type']) == (4, 3)
        assert (second['before']['object_index'], second['before']['object_type']) == (5, 4)
        assert snapshot['read_plan']['resource_properties'] == [(4, 13), (5, 13)]

    def test_the_group_object_table_is_stored_as_a_property(self):
        snapshot = capture(system_b_device(), system_b_app())

        table = snapshot['group_object_table']
        assert (table['object_index'], table['property_id'], table['data_hex']) == (3, 23, '00010203')
        assert table['object_reference'] == 3

    def test_a_group_object_table_of_another_object_type_is_refused(self):
        device = system_b_device()
        device.set_property(3, 1, b'\0\x08')

        error = failed_capture(device, system_b_app())

        assert 'group_object_table' not in error.snapshot

    def test_a_product_without_profile_targets_leaves_the_object_list_unread(self):
        device = system_b_device()

        snapshot = capture(device, system_b_app())

        assert 'object_resolution' not in snapshot
        assert device.count(apci.PropertyValueRead, lambda p: p.property_id == 71) == 0

    def test_a_program_resource_that_changed_during_the_reading_is_refused(self):
        device = system_b_device()
        device.change_on(property_read_of(4, 13, start=0), 2,
                         lambda: device.set_property(4, 13, b'\0\x83\0\7\2', type_=0x15))

        error = failed_capture(device, system_b_app())

        first = error.snapshot['resource_properties'][0]
        assert first['after']['data_hex'] != first['before']['data_hex']

    def test_a_program_resource_of_the_wrong_object_type_is_recorded_and_the_reading_goes_on(self):
        device = system_b_device()
        device.set_property(5, 1, b'\0\x07')

        snapshot = capture(device, system_b_app())

        assert len(snapshot['resource_properties']) == 1
        (problem,) = snapshot['metadata_read_errors']
        assert (problem['object_index'], problem['property_id']) == (5, 13)

    def test_the_table_reference_of_a_second_program_is_read_by_its_element(self):
        device = system_b_device()
        device.set_property(5, 7, (0x200).to_bytes(4, 'big'), type_=0x09, refuse_count=True, max_count=1)
        app = system_b_app()
        app.download_program_context = {'expected_ap2': True}

        snapshot = capture(device, app)

        (entry,) = snapshot['reference_properties']
        assert entry['before']['count_source'] == 'element_1'
        assert entry['before'] == entry['after']
        assert snapshot['reference_read_errors'] == []


class TestCaptureOfSystemBTargets:
    STATIC = '<Property ObjectIndex="4" PropertyId="9"/>' + WRITE_PLAN

    def device(self, io_list=True):
        device = system_b_device(io_list)
        device.set_property(4, 9, b'\x12\x34', type_=0x04)
        device.set_property(4, 6, b'\1', type_=0x02)
        device.set_property(4, 8, b'\1', b'\2', type_=0x02, max_count=2, access=0x13, refuse_count=True)
        return device

    def test_the_profile_reference_is_resolved_through_the_object_list(self):
        snapshot = capture(self.device(), system_b_app(self.STATIC))

        assert snapshot['object_resolution'] == 'io_list'
        assert snapshot['io_list'] == list(IO_LIST)
        assert 'io_list_source' not in snapshot
        assert [r['object_index'] for r in snapshot['properties']] == [4]

    def test_a_device_without_an_object_list_gives_the_list_through_the_object_types(self):
        snapshot = capture(self.device(io_list=False), system_b_app(self.STATIC))

        assert snapshot['io_list'] == list(IO_LIST)
        assert snapshot['io_list_source'] == 'object_type_scan'

    def test_an_object_list_that_changed_during_the_reading_is_refused(self):
        device = self.device()
        device.change_on(property_read_of(0, 71, start=0), 3,
                         lambda: device.set_property(0, 71, *[k.to_bytes(2, 'big') for k in (0, 1, 2, 9, 4, 3)],
                                                     type_=0x04))

        error = failed_capture(device, system_b_app(self.STATIC))

        assert error.args[0].source in i18n.catalog('de')
        assert 'technical' not in error.snapshot.get('error_details', {})
        assert 'application_load_state_after' not in error.snapshot

    def test_a_reference_beyond_the_profile_is_refused_with_its_evidence(self):
        static = '<Property ObjectIndex="9" PropertyId="9"/>'

        error = failed_capture(self.device(), system_b_app(static))

        assert error.snapshot['error_details']['code'] == 'object_resolution_failed'
        assert error.snapshot['error_details']['object_reference'] == 9

    def test_written_properties_are_read_with_the_free_key_once(self):
        device = self.device()

        snapshot = capture(device, system_b_app(self.STATIC))

        assert snapshot['session_level'] == 3
        assert device.count(apci.AuthorizeRequest) == 1
        assert snapshot['request_counts']['AuthorizeRequest'] == 1
        (problem,) = snapshot['write_read_errors']
        assert problem['reason'] == 'no_read_access'
        assert snapshot['write_properties'] == []

    def test_a_product_that_writes_nothing_never_sends_the_authorization(self):
        device = self.device()

        snapshot = capture(device, system_b_app('<Property ObjectIndex="4" PropertyId="9"/>'))

        assert device.count(apci.AuthorizeRequest) == 0
        assert 'session_level' not in snapshot

    def test_a_written_property_that_changed_during_the_reading_is_refused(self):
        device = self.device()
        device.set_property(4, 8, b'\1', type_=0x02, max_count=1, access=0x33)
        device.change_on(property_read_of(4, 8, start=1), 2, lambda: device.set_property(4, 8, b'\2', type_=0x02))

        error = failed_capture(device, system_b_app(self.STATIC))

        (entry,) = error.snapshot['write_properties']
        assert entry['after']['data_hex'] != entry['before']['data_hex']


class TestPlanDetails:
    def test_a_mask_without_configuration_support_names_the_mask_of_the_refusal(self):
        with pytest.raises(ERROR) as caught:
            plan_of('MV-0900')

        assert '0x0900' in str(caught.value)

    def test_the_table_reference_of_a_second_program_is_a_read_target(self):
        app = make_app('MV-07B0', [1], program=PROGRAM)
        app.download_program_context = {'expected_ap2': True}

        assert reader.compile_read_plan(app)['reference_properties'] == [(5, 7)]

    def test_a_product_without_a_second_program_has_no_reference_target(self):
        assert plan_of('MV-07B0', program=PROGRAM)['reference_properties'] == []


class TestSegmentsOfTables:
    ALLOCATION = '<LdCtrlAbsSegment MemType="3" Address="512" Size="64"/>'

    @staticmethod
    def tables(address_segment, association_segment):
        return (f'<AddressTable CodeSegment="{address_segment}" Offset="0" MaxEntries="8"/>'
                f'<AssociationTable CodeSegment="{association_segment}" Offset="16" MaxEntries="8"/>')

    @pytest.mark.parametrize(('address_segment', 'association_segment'), [(SECOND, SEGMENT), (SEGMENT, SECOND)])
    def test_the_segment_of_either_table_is_not_read_for_its_allocation(self, address_segment, association_segment):
        plan = plan_of(code=absolute(256, 256) + absolute(512, 64, SECOND), static=self.ALLOCATION,
                       tables=self.tables(address_segment, association_segment))

        assert [s['id'] for s in plan['segments']] == [SEGMENT]

    @pytest.mark.parametrize(('address_segment', 'association_segment'), [(SECOND, SEGMENT), (SEGMENT, SECOND)])
    def test_the_relative_segment_of_either_table_is_not_read_for_that_reason(self, address_segment,
                                                                              association_segment):
        plan = plan_of('MV-0020', code=absolute(256, 256) + relative(3, 0, 16, SECOND),
                       tables=self.tables(address_segment, association_segment))

        assert [s['id'] for s in plan['segments']] == [SEGMENT]


class TestReaderDefaults:
    @staticmethod
    def refusing():
        return device_with(6, 9, b'\0\1', refuse_count=True, max_count=1)

    def test_a_refused_count_is_not_read_around_unless_the_caller_asks(self):
        c = capture_of(self.refusing())

        with pytest.raises(ManagementConnectionError):
            run(c.property(reader.ObjectTarget(6, 'fixed'), 9))

    def test_a_refused_count_of_a_fixed_index_is_not_read_around_unless_the_caller_asks(self):
        c = capture_of(self.refusing())

        with pytest.raises(ManagementConnectionError):
            run(c.fixed_property(6, 9))

    def test_a_refused_count_is_not_read_again_around_unless_the_caller_asks(self):
        c = capture_of(self.refusing())

        with pytest.raises(ManagementConnectionError):
            run(c.reread({'object_index': 6, 'object_reference': 6, 'property_id': 9}))

    def test_the_description_is_asked_by_the_property_id(self):
        device = device_with(6, 9, b'\0\1')

        read_property(device, 6, 9)

        request = device.requests[0]
        assert type(request) is apci.PropertyDescriptionRead
        assert (request.object_index, request.property_id, request.property_index) == (6, 9, 0)

    def test_only_the_write_enable_bit_of_the_type_enables_a_write(self):
        description = SimpleNamespace(type_=0x01, max_count=1)

        assert reader._description_fields(description)['write_enable'] is False


class TestIdentityTypeAndSize:
    def test_a_value_of_five_bytes_with_another_data_type_is_refused(self):
        device = FakeDevice(mask=0x07B0)
        device.set_property(4, 1, b'\0\3')
        device.set_property(4, 13, b'\0\x83\0\5\2', type_=0x04)

        with refused(ERROR):
            run(reader._identity_property(read_only(device), 4, 13, profile=profile_of('MV-07B0')))


class TestCaptureOfSegments:
    OBJECTS = {7: 0x2A}

    def device(self, reference=b'\x02\x00'):
        device = FakeDevice(mask=0x07B0)
        device.set_property(0, 71, b'\0\0', (0x2A).to_bytes(2, 'big'), type_=0x04)
        device.set_property(1, 7, reference, type_=0x04)
        device.poke(0x210, b'relative')
        return device

    def capture(self, device):
        c = capture_of(device, strategy='io_list', objects=self.OBJECTS)
        plan = {'segments': [{'id': 'rel', 'kind': 'relative', 'object_index': 7, 'offset': 16, 'size': 8}]}
        run(reader._capture_segments(c, plan, None))
        return c.record['segments']

    def test_a_relative_segment_keeps_its_reference_and_the_runtime_index_apart(self):
        (entry,) = self.capture(self.device())

        assert entry['object_reference'] == 7
        assert entry['object_index'] == 1
        assert entry['base_address'] == 0x200
        assert entry['address'] == 0x210
        assert entry['data_hex'] == b'relative'.hex()

    @pytest.mark.parametrize('reference', [b'\0\0', b'\xff\xff\xff\xff', b'\0\0\1'])
    def test_a_base_that_is_no_valid_address_is_refused_with_a_translated_text(self, reference):
        with refused(ERROR):
            self.capture(self.device(reference))


class TestSupplementalSkip:
    def test_a_gap_without_both_anchors_does_not_stop_the_next_gap(self, monkeypatch):
        entries = [{'id': 'gap1', 'left_anchor': 'missing', 'right_anchor': 'R', 'address': 0x100, 'size': 4},
                   {'id': 'gap2', 'left_anchor': 'L', 'right_anchor': 'R', 'address': 320, 'size': 16}]
        monkeypatch.setattr(reader, 'bounded_unchecked_segments', lambda app, index, bindings: entries)
        c = capture_of(mcb_device(), mask='MV-0705', app=mcb_app(), strategy='object_type',
                       record={'segments': [{'id': 'L'}, {'id': 'R'}]})

        run(reader._capture_supplemental(c, 3, {}))

        assert [e['id'] for e in c.record['supplemental_segments']] == ['gap2']


class TestVerifyUnchanged:
    IDENTITY = {'manufacturer': 0x83, 'number': 5, 'version': 2}

    def state(self):
        device = system1_device()
        c = capture_of(device, mask='MV-0010', app=app_of('MV-0010'), strategy=None)
        return c, device, run(read_raw_tables(c.conn, c.profile))

    def test_a_device_that_stayed_the_same_passes(self):
        c, _, tables = self.state()

        run(reader._verify_unchanged(c, tables, None, self.IDENTITY))

    def test_tables_that_changed_are_refused(self):
        c, device, tables = self.state()
        device.poke(0x117, b'\x99')

        with refused(ERROR):
            run(reader._verify_unchanged(c, tables, None, self.IDENTITY))

    @pytest.mark.parametrize('change', [(('version', 3),), (('number', 6),), (('manufacturer', 0x84),)])
    def test_a_program_that_changed_is_refused(self, change):
        c, _, tables = self.state()

        with refused(ERROR):
            run(reader._verify_unchanged(c, tables, None, {**self.IDENTITY, **dict(change)}))

    def test_a_program_at_another_object_is_refused(self):
        c, _, tables = self.state()

        with refused(ERROR):
            run(reader._verify_unchanged(c, tables, 7, self.IDENTITY))

    def test_a_program_that_is_gone_is_refused(self):
        device = mcb_device(address_table=0x100)
        c = capture_of(device, mask='MV-0705', app=mcb_app(), strategy='object_type')
        tables = run(read_raw_tables(c.conn, c.profile))
        device.properties.pop((3, 1))

        with refused(ERROR):
            run(reader._verify_unchanged(c, tables, 3, self.IDENTITY))


class TestCaptureRefusals:
    """The refusals of the capture itself, called without the wrapper that turns the text into a plain string."""

    def test_a_device_with_another_mask_is_refused_and_its_mask_recorded(self):
        app = app_of('MV-0010')
        c = capture_of(FakeDevice(mask=0x0020), mask='MV-0010', app=app, strategy=None)

        with refused(ERROR):
            run(reader._capture(c, reader.compile_read_plan(app)))

        assert c.record['mask'] == '0x0020'

    def test_a_pointer_byte_that_contradicts_the_tables_is_refused(self, monkeypatch):
        monkeypatch.setattr(reader, 'pointer_error', lambda app, record: t('Byte 0x111 was not read.'))
        app = bcu2_app()
        c = capture_of(bcu2_device(), mask='MV-0020', app=app, strategy='object_type')

        with refused(ERROR):
            run(reader._capture(c, reader.compile_read_plan(app)))

        assert 'application_load_state_after' not in c.record

    def test_tables_that_contradict_the_product_are_refused(self):
        device = system1_device()
        device.poke(0x111, b'\x60')
        app = app_of('MV-0010')
        c = capture_of(device, mask='MV-0010', app=app, strategy=None)

        with refused(ERROR):
            run(reader._capture_tables(c, reader.compile_read_plan(app), None))


TABLE_CODE = absolute(256, 256) + absolute(0x110, 0x50, SECOND)
TABLE_SEGMENT = (f'<AddressTable CodeSegment="{SECOND}" Offset="6" MaxEntries="8"/>'
                 f'<AssociationTable CodeSegment="{SECOND}" Offset="64" MaxEntries="8"/>')


class TestTableSegments:
    """Product code segments that hold the tables are captured next to the tables, where the family reads them."""

    def app(self, mask):
        return make_app(mask, [1], program=PROGRAM, code=TABLE_CODE, tables=TABLE_SEGMENT)

    def test_a_bcu2_stores_the_code_segment_of_its_tables_as_a_table_segment(self):
        device = bcu2_device()

        snapshot = capture(device, self.app('MV-0020'))

        (entry,) = snapshot['table_segments']
        assert entry == {'object_index': 1, 'code_segment': SECOND, 'address': 0x110, 'size': 0x50,
                         'extent_source': 'product_code_segment', 'data_hex': device.peek(0x110, 0x50).hex(),
                         'sha256': hashlib.sha256(device.peek(0x110, 0x50)).hexdigest()}
        assert [s['id'] for s in snapshot['segments']] == [SEGMENT]

    def test_a_bcu1_stores_the_code_segment_of_its_tables_too(self):
        snapshot = capture(system1_device(), self.app('MV-0010'))

        (entry,) = snapshot['table_segments']
        assert (entry['object_index'], entry['code_segment'], entry['extent_source']) == (
            1, SECOND, 'product_code_segment')

    def test_tables_that_the_device_keeps_as_properties_have_no_code_segment_to_read(self):
        device = system_b_device()

        snapshot = capture(device, self.app('MV-07B0'))

        assert snapshot['table_segments'] == []
        assert [s['id'] for s in snapshot['segments']] == [SEGMENT]
        assert device.count(apci.MemoryRead, lambda p: p.address == 0x110) == 0

    def test_a_table_segment_that_does_not_hold_the_tables_is_refused(self):
        device = bcu2_device()
        device.change_on(memory_read_at(0x110, 12), 1, lambda: device.poke(0x116, b'\x7f'))

        error = failed_capture(device, self.app('MV-0020'))

        assert error.snapshot['table_segments'] == []


EXTENT_ALLOCATIONS = ('<LdCtrlAbsSegment LsmIdx="1" MemType="3" Address="256" Size="64"/>'
                      '<LdCtrlAbsSegment LsmIdx="2" MemType="3" Address="336" Size="32"/>')


def extent_procedure(extra=''):
    return ('<LoadProcedures><LoadProcedure><LdCtrlLoadImageProp ObjIdx="3" PropId="27" Count="2"/>'
            f'{MCB_ENTRIES}{extra}</LoadProcedure></LoadProcedures>')


class TestSystem7TableSegments:
    """Mask 0705: tables inside a memory control block of their own, or inside the product EEPROM extents."""

    def test_the_tables_are_read_with_their_extents_and_the_bracketing_references(self):
        device = mcb_device(address_table=0x100)

        snapshot = capture(device, mcb_app(extent_procedure(EXTENT_ALLOCATIONS)))

        first, second = snapshot['table_segments']
        assert (first['object_index'], first['address'], first['size']) == (1, 256, 64)
        assert (second['object_index'], second['address'], second['size']) == (2, 336, 32)
        for entry, location in ((first, 256), (second, 336)):
            assert entry['extent_source'] == 'product_eeprom'
            assert entry['reference_before_hex'] == entry['reference_after_hex'] == location.to_bytes(2, 'big').hex()
            assert bytes.fromhex(entry['data_hex']) == device.peek(location, entry['size'])
        assert first['active_after_hex'] == '0211010801'
        assert second['active_after_hex'] == '010101'

    def test_a_table_reference_that_changed_before_the_region_read_is_refused(self):
        device = mcb_device(address_table=0x100)
        device.change_on(property_read_of(1, 7, start=1), 2, lambda: device.set_property(1, 7, b'\1\x20', type_=0x04))

        error = failed_capture(device, mcb_app(extent_procedure(EXTENT_ALLOCATIONS)))

        assert error.snapshot['table_segments'] == []

    def test_a_table_reference_that_changed_after_the_region_read_is_refused(self):
        device = mcb_device(address_table=0x100)
        device.change_on(property_read_of(1, 7, start=1), 3, lambda: device.set_property(1, 7, b'\1\x20', type_=0x04))

        error = failed_capture(device, mcb_app(extent_procedure(EXTENT_ALLOCATIONS)))

        assert error.snapshot['table_segments'] == []

    def test_a_table_that_changed_during_the_region_read_is_refused(self):
        device = mcb_device(address_table=0x100)
        device.change_on(memory_read_at(0x100, 5), 2, lambda: device.poke(0x101, b'\x99'))

        error = failed_capture(device, mcb_app(extent_procedure(EXTENT_ALLOCATIONS)))

        assert error.snapshot['table_segments'] == []

    def mcb_of_the_table(self, device, size=16):
        from knxplain.configuration.crc import crc16_ccitt_false
        checksum = crc16_ccitt_false(device.peek(0x100, size)).to_bytes(2, 'big')
        block = size.to_bytes(4, 'big') + bytes([0, 51]) + checksum
        device.set_property(1, 27, block, type_=24)

    TABLE_MCB = '<LdCtrlLoadImageProp ObjIdx="1" PropId="27"/>'

    def test_a_table_with_a_memory_control_block_is_read_against_its_checksum(self):
        device = mcb_device(address_table=0x100)
        self.mcb_of_the_table(device)

        snapshot = capture(device, mcb_app(extent_procedure(self.TABLE_MCB)))

        (entry,) = snapshot['table_segments']
        assert (entry['object_index'], entry['address'], entry['size']) == (1, 0x100, 16)
        assert bytes.fromhex(entry['data_hex']) == device.peek(0x100, 16)
        assert entry['sha256'] == hashlib.sha256(device.peek(0x100, 16)).hexdigest()
        assert snapshot['load_properties'][0]['before']['object_index'] == 1

    def test_a_table_whose_checksum_does_not_match_is_refused(self):
        device = mcb_device(address_table=0x100)
        self.mcb_of_the_table(device)
        device.poke(0x105, b'\xaa')

        error = failed_capture(device, mcb_app(extent_procedure(self.TABLE_MCB)))

        assert error.snapshot['table_segments'] == []

    def test_a_table_allocation_smaller_than_the_table_is_refused(self):
        device = mcb_device(address_table=0x100)
        self.mcb_of_the_table(device, size=4)

        error = failed_capture(device, mcb_app(extent_procedure(self.TABLE_MCB)))

        assert error.snapshot['table_segments'] == []


class TestSaveReadingDetails:
    DEVICE = {'device_id': 'a' * 32, 'profile_name': 'dimmer_' + 'a' * 32, 'individual_address': '1.1.1'}

    @pytest.fixture
    def decoded(self, monkeypatch):
        calls = []

        def decode(app, snapshot, *, address, product_sha256):
            calls.append((app, snapshot, address, product_sha256))
            return {'values': {}}
        monkeypatch.setattr(reader, 'decode_snapshot', decode)
        return calls

    @pytest.fixture
    def snapshot(self):
        return capture(system1_device(), app_of('MV-0010'))

    def test_the_decoding_gets_the_product_and_the_snapshot_itself(self, tmp_path, snapshot, decoded):
        app = app_of('MV-0010')

        reader.save_reading(tmp_path / 'profiles', snapshot, app, device=dict(self.DEVICE))

        ((got_app, got_snapshot, address, sha),) = decoded
        assert got_app is app
        assert got_snapshot is snapshot
        assert (address, sha) == ('1.1.1', 'abc123')

    def test_the_log_name_carries_the_utc_time_and_a_random_part(self, tmp_path, snapshot, decoded):
        result = reader.save_reading(tmp_path / 'profiles', snapshot, app_of('MV-0010'), device=dict(self.DEVICE))

        found = re.fullmatch(self.DEVICE['profile_name'] + r'-(\d{8}T\d{12}Z)-([0-9a-f]{8})\.json',
                             result['snapshot'])
        assert found is not None
        stamped = datetime.strptime(found.group(1), '%Y%m%dT%H%M%S%fZ').replace(tzinfo=timezone.utc)
        assert abs((datetime.now(timezone.utc) - stamped).total_seconds()) < 300
