"""Capture of the communication table memory: which product segments are read and where the tables must lie."""
import asyncio
import hashlib
from types import SimpleNamespace

import pytest

from configuration.conftest import APP, SEGMENT, make_app, refused, translated
from knxplain.configuration.communication_capture import (DEVICE_POINTER, PROCEDURE_SOURCE, DynamicTableBounds,
                                                          capture_procedure_memory, capture_table_segments,
                                                          device_located, dynamic_extents, memory_format,
                                                          pointer_error, procedure_segment_id, table_extents,
                                                          with_pointer_segment)
from knxplain.configuration.errors import ConfigurationReadError

ADDRESS_SEGMENT, ASSOCIATION_SEGMENT, OBJECT_SEGMENT = f'{APP}_AS-A', f'{APP}_AS-B', f'{APP}_AS-C'
# Address table segment 0x116..0x14F, association table segment 0x150..0x17F, object table segment from 0x180.
SPLIT_CODE = (f'<AbsoluteSegment Id="{ADDRESS_SEGMENT}" Address="278" Size="58"/>'
              f'<AbsoluteSegment Id="{ASSOCIATION_SEGMENT}" Address="336" Size="48"/>'
              f'<AbsoluteSegment Id="{OBJECT_SEGMENT}" Address="384" Size="64"/>')
SPLIT_TABLES = (f'<AddressTable CodeSegment="{ADDRESS_SEGMENT}" MaxEntries="8"/>'
                f'<AssociationTable CodeSegment="{ASSOCIATION_SEGMENT}" MaxEntries="8"/>')
SPLIT_OBJECTS = f'CodeSegment="{OBJECT_SEGMENT}"'
ADDRESS_HEX = '03' '1104' '0801' '0802'
ASSOCIATION_HEX = '02' '0100' '0202'
DYNAMIC = 'DynamicTableManagement="true"'


def split_app(mask='MV-0020', program='', tables=SPLIT_TABLES):
    return make_app(mask, code=SPLIT_CODE, tables=tables, object_table=SPLIT_OBJECTS, program=program)


def plan(*segments):
    return {'segments': [dict(s) for s in segments]}


def located(association=0x116 + 7, association_hex=ASSOCIATION_HEX):
    return {'address_location': 0x116, 'address_hex': ADDRESS_HEX, 'association_location': association,
            'association_hex': association_hex}


class Memory:
    """Device memory for the capture: reads return the stored bytes; `short` cuts each read by one byte."""

    def __init__(self, contents, short=False):
        self.data = bytearray(0x10000)
        for address, raw in contents.items():
            self.data[address:address + len(raw)] = raw
        self.short = short
        self.reads = []
        self.connections = set()

    async def __call__(self, conn, start, size):
        self.reads.append((start, size))
        self.connections.add(conn)
        return bytes(self.data[start:start + size - self.short])


class TestMemoryFormat:
    @pytest.mark.parametrize(('mask', 'memory'), [('MV-0010', True), ('MV-0020', True), ('MV-0701', True),
                                                  ('MV-07B0', False), ('MV-0300-01000001000000000000', False),
                                                  ('MV-0300', False), ('MV-091A', False)])
    def test_only_memory_formatters_keep_tables_in_memory(self, mask, memory):
        assert memory_format(make_app(mask)) is memory


class TestPointerSegment:
    def test_the_product_segment_with_byte_0x111_is_added(self):
        result = with_pointer_segment(make_app('MV-0010'), plan())

        assert result['segments'] == [{'id': SEGMENT, 'kind': 'absolute', 'address': 0x100, 'size': 256}]

    def test_the_plan_stays_when_a_segment_covers_the_pointer_already(self):
        start = plan({'id': 'x', 'kind': 'absolute', 'address': 0x110, 'size': 2})

        assert with_pointer_segment(make_app('MV-0010'), start) == start

    def test_a_relative_segment_does_not_cover_the_pointer(self):
        start = plan({'id': 'x', 'kind': 'relative', 'address': 0x110, 'size': 2})

        assert len(with_pointer_segment(make_app('MV-0010'), start)['segments']) == 2

    @pytest.mark.parametrize('address', [0x111 + 1, 0x111 - 2])
    def test_a_segment_next_to_the_pointer_does_not_cover_it(self, address):
        start = plan({'id': 'x', 'kind': 'absolute', 'address': address, 'size': 2})

        assert len(with_pointer_segment(make_app('MV-0010'), start)['segments']) == 2

    def test_a_segment_that_starts_at_the_pointer_covers_it(self):
        start = plan({'id': 'x', 'kind': 'absolute', 'address': 0x111, 'size': 1})

        assert with_pointer_segment(make_app('MV-0010'), start) == start

    @pytest.mark.parametrize(('address', 'size'), [(0x111, 1), (0, 0x200)])
    def test_a_product_segment_from_or_across_the_pointer_is_added(self, address, size):
        app = make_app('MV-0010', code=f'<AbsoluteSegment Id="{SEGMENT}" Address="{address}" Size="{size}"/>')

        assert with_pointer_segment(app, plan())['segments'][0]['address'] == address

    def test_a_product_segment_that_ends_at_the_pointer_is_not_added(self):
        app = make_app('MV-0010', code=f'<AbsoluteSegment Id="{SEGMENT}" Address="256" Size="17"/>')

        assert with_pointer_segment(app, plan()) == plan()

    def test_a_formatter_without_pointer_keeps_the_plan(self):
        assert with_pointer_segment(make_app('MV-0701'), plan()) == plan()

    def test_an_application_without_association_table_keeps_the_plan(self):
        assert with_pointer_segment(make_app('MV-0010', tables=''), plan()) == plan()

    def test_without_a_product_segment_for_the_pointer_the_plan_stays(self):
        assert with_pointer_segment(split_app('MV-0010'), plan()) == plan()

    def test_an_invalid_product_range_is_refused(self):
        app = make_app('MV-0010', code=f'<AbsoluteSegment Id="{SEGMENT}" Address="65500" Size="100"/>')

        with refused(ConfigurationReadError):
            with_pointer_segment(app, plan())


class TestTableExtents:
    def test_each_table_segment_that_the_plan_lacks_is_read(self):
        extents = table_extents(split_app(), plan())

        assert extents == [{'object_index': 1, 'code_segment': ADDRESS_SEGMENT, 'address': 0x116, 'size': 58},
                           {'object_index': 2, 'code_segment': ASSOCIATION_SEGMENT, 'address': 0x150, 'size': 48}]

    def test_a_segment_that_the_plan_reads_is_not_read_twice(self):
        extents = table_extents(split_app(), plan({'id': ADDRESS_SEGMENT}))

        assert [e['object_index'] for e in extents] == [2]

    def test_a_segment_shared_by_both_tables_is_read_once(self):
        assert [e['object_index'] for e in table_extents(make_app(), plan())] == [1]

    def test_without_declared_tables_nothing_is_read(self):
        assert table_extents(make_app(tables=''), plan()) == []

    def test_a_table_without_an_existing_segment_is_refused(self):
        app = make_app(tables=f'<AddressTable CodeSegment="{APP}_AS-9"/>')

        with refused(ConfigurationReadError):
            table_extents(app, plan())

    def test_an_association_table_alone_is_read(self):
        app = split_app(tables=f'<AssociationTable CodeSegment="{ASSOCIATION_SEGMENT}"/>')

        assert [e['object_index'] for e in table_extents(app, plan())] == [2]

    @pytest.mark.parametrize(('address', 'size'), [(0, 1), (65535, 1), (0, 65536)])
    def test_a_product_range_up_to_the_end_of_memory_is_valid(self, address, size):
        app = make_app(code=f'<AbsoluteSegment Id="{SEGMENT}" Address="{address}" Size="{size}"/>')

        assert table_extents(app, plan())[0]['size'] == size

    @pytest.mark.parametrize('attributes', ['Address="65535" Size="2"', 'Address="256" Size="0"', 'Size="4"',
                                            'Address="256"', 'Address="-1" Size="4"'])
    def test_an_invalid_or_incomplete_product_range_is_refused(self, attributes):
        app = make_app(code=f'<AbsoluteSegment Id="{SEGMENT}" {attributes}/>')

        with refused(ConfigurationReadError):
            table_extents(app, plan())


class TestDynamicExtents:
    def test_an_association_table_behind_the_addresses_is_located(self):
        extents = dynamic_extents(split_app(program=DYNAMIC), located(), [])

        assert extents == [{'object_index': 1, 'code_segment': ADDRESS_SEGMENT, 'address': 0x116, 'size': 7},
                           {'object_index': 2, 'code_segment': ASSOCIATION_SEGMENT, 'address': 0x11D,
                            'size': 0x180 - 0x11D}]

    def test_an_association_table_at_its_product_address_is_located(self):
        extents = dynamic_extents(split_app(program=DYNAMIC), located(0x150), [])

        assert [(e['address'], e['size']) for e in extents] == [(0x116, 0x150 - 0x116), (0x150, 0x30)]

    def test_an_association_table_that_ends_at_the_reservation_fits(self):
        dynamic_extents(split_app(program=DYNAMIC), located(0x150, '08' + '00' * 16), [])

    @pytest.mark.parametrize(('tables', 'association', 'segments'), [
        (f'<AddressTable CodeSegment="{ADDRESS_SEGMENT}" MaxEntries="8"/>', 0x11D, []),
        (f'<AddressTable CodeSegment="{ADDRESS_SEGMENT}"/><AssociationTable CodeSegment="{ASSOCIATION_SEGMENT}"/>',
         0x11D, []),
        (SPLIT_TABLES, 0x140, []),
        (SPLIT_TABLES, 0x11E, []),
        (SPLIT_TABLES, 0x11D, [{'address': 0x17F, 'size': 4}]),
        (SPLIT_TABLES, 0x11D, [{'address': 0x110, 'size': 7}]),
    ])
    def test_a_failed_bound_is_refused(self, tables, association, segments):
        with refused(DynamicTableBounds):
            dynamic_extents(split_app(program=DYNAMIC, tables=tables), located(association), segments)

    def test_a_read_segment_that_only_touches_the_range_is_allowed(self):
        segments = [{'address': 0x110, 'size': 6}, {'address': 0x180, 'size': 4}]

        assert len(dynamic_extents(split_app(program=DYNAMIC), located(), segments)) == 2

    def test_an_empty_address_table_is_refused(self):
        tables = {**located(0x116), 'address_hex': ''}

        with refused(DynamicTableBounds):
            dynamic_extents(split_app(program=DYNAMIC), tables, [])

    def test_the_table_offset_moves_the_product_location(self):
        app = split_app(program=DYNAMIC, tables=f'<AddressTable CodeSegment="{ADDRESS_SEGMENT}" Offset="2" '
                                                f'MaxEntries="8"/>'
                                                f'<AssociationTable CodeSegment="{ASSOCIATION_SEGMENT}" '
                                                f'MaxEntries="8"/>')

        extents = dynamic_extents(app, {**located(0x118 + 7), 'address_location': 0x118}, [])

        assert extents[1]['address'] == 0x118 + 7

    def test_an_address_table_away_from_its_product_address_is_refused(self):
        tables = {**located(), 'address_location': 0x118}

        with refused(DynamicTableBounds):
            dynamic_extents(split_app(program=DYNAMIC), tables, [])

    def test_an_association_table_beyond_the_reservation_is_refused(self):
        with refused(DynamicTableBounds):
            dynamic_extents(split_app(program=DYNAMIC), located(0x150, '08' + '00' * 17), [])

    def test_an_association_table_beyond_its_segment_is_refused(self):
        app = split_app(program=DYNAMIC, tables=f'<AddressTable CodeSegment="{ADDRESS_SEGMENT}" MaxEntries="8"/>'
                                                f'<AssociationTable CodeSegment="{ASSOCIATION_SEGMENT}" '
                                                f'MaxEntries="200"/>')

        with refused(DynamicTableBounds):
            dynamic_extents(app, located(0x150, '00' * 49), [])


class TestDeviceLocated:
    @staticmethod
    def snapshot(source=DEVICE_POINTER, association=0x11D, size=0x180 - 0x11D):
        records = [{'object_index': 1, 'code_segment': ADDRESS_SEGMENT, 'address': 0x116, 'size': 7,
                    'extent_source': source},
                   {'object_index': 2, 'code_segment': ASSOCIATION_SEGMENT, 'address': association, 'size': size,
                    'extent_source': DEVICE_POINTER}]
        return {'table_segments': records, 'tables': located(association), 'segments': []}

    def test_device_located_extents_within_the_bounds_need_no_mcb_evidence(self):
        assert device_located(split_app(program=DYNAMIC), self.snapshot())

    def test_without_dynamic_management_the_tables_are_not_device_located(self):
        assert not device_located(split_app(), self.snapshot())

    def test_an_extent_from_the_product_is_not_device_located(self):
        assert not device_located(split_app(program=DYNAMIC), self.snapshot(source='product_code_segment'))

    def test_extents_that_differ_from_the_bounds_are_not_device_located(self):
        assert not device_located(split_app(program=DYNAMIC), self.snapshot(size=4))

    def test_a_failed_bound_means_not_device_located(self):
        assert not device_located(split_app(program=DYNAMIC), self.snapshot(association=0x140))

    def test_a_snapshot_without_read_segments_can_be_device_located(self):
        snapshot = self.snapshot()
        del snapshot['segments']

        assert device_located(split_app(program=DYNAMIC), snapshot)

    def test_extents_that_overlap_a_read_segment_are_not_device_located(self):
        snapshot = {**self.snapshot(), 'segments': [{'address': 0x170, 'size': 4}]}

        assert not device_located(split_app(program=DYNAMIC), snapshot)

    def test_a_snapshot_without_table_segments_is_not_device_located(self):
        assert not device_located(split_app(program=DYNAMIC), {'tables': located()})


class TestPointerError:
    @staticmethod
    def snapshot(byte, key='segments', association=0x150):
        raw = bytearray(4)
        raw[1] = byte
        segment = {'kind': 'absolute', 'address': 0x110, 'size': 4, 'data_hex': raw.hex()}
        return {'tables': {'association_location': association}, key: [segment]}

    @pytest.mark.parametrize('key', ['segments', 'procedure_segments'])
    def test_a_pointer_byte_that_names_the_association_table_passes(self, key):
        assert pointer_error(make_app('MV-0010', program=DYNAMIC), self.snapshot(0x50, key)) is None

    def test_a_contradicting_pointer_byte_is_reported(self):
        error = pointer_error(make_app('MV-0010', program=DYNAMIC), self.snapshot(0x51))

        assert error is not None and translated(error)

    def test_a_pointer_byte_that_was_not_read_is_reported(self):
        error = pointer_error(make_app('MV-0010', program=DYNAMIC), {'tables': {'association_location': 0x150}})

        assert error is not None and translated(error)

    @pytest.mark.parametrize(('address', 'covers'), [(0x111, True), (0x10E, False)])
    def test_only_a_segment_that_holds_byte_0x111_counts(self, address, covers):
        segment = {'kind': 'absolute', 'address': address, 'size': 3, 'data_hex': '505050'}
        snapshot = {'tables': {'association_location': 0x150}, 'segments': [segment]}

        error = pointer_error(make_app('MV-0010', program=DYNAMIC), snapshot)

        assert (error is None) is covers

    def test_a_relative_segment_does_not_hold_the_pointer(self):
        snapshot = self.snapshot(0x50)
        snapshot['segments'][0]['kind'] = 'relative'

        assert translated(pointer_error(make_app('MV-0010', program=DYNAMIC), snapshot))

    @pytest.mark.parametrize(('mask', 'program'), [('MV-0010', ''), ('MV-0701', DYNAMIC)])
    def test_without_dynamic_management_and_pointer_nothing_is_checked(self, mask, program):
        assert pointer_error(make_app(mask, program=program), {'tables': {}}) is None


class TestProcedureMemory:
    def test_the_mask_procedure_memory_outside_product_segments_is_captured(self):
        app = make_app('MV-0010', code=f'<AbsoluteSegment Id="{SEGMENT}" Address="278" Size="200"/>')
        memory = Memory({0x100: b'\x5a'})
        record = {}

        asyncio.run(capture_procedure_memory('conn', app, record, memory_read=memory))

        first = record['procedure_segments'][0]
        assert memory.reads == [(0x100, 1), (0x104, 9), (0x10E, 8), (0x1DE, 33)]
        assert memory.connections == {'conn'}
        assert first == {'id': procedure_segment_id(0x100), 'kind': 'absolute', 'address': 0x100, 'size': 1,
                         'source': PROCEDURE_SOURCE, 'data_hex': '5a',
                         'sha256': hashlib.sha256(b'\x5a').hexdigest()}

    def test_the_recorded_management_style_selects_the_procedure(self):
        app = make_app('MV-0020', code=f'<AbsoluteSegment Id="{SEGMENT}" Address="278" Size="200"/>')
        record = {'management_style': 'lsm'}

        asyncio.run(capture_procedure_memory(None, app, record, memory_read=Memory({})))

        assert record['procedure_segments']

    def test_a_product_procedure_captures_nothing(self):
        record = {}

        asyncio.run(capture_procedure_memory(None, make_app('MV-0010', program='LoadProcedureStyle="Product"'),
                                             record, memory_read=Memory({})))

        assert record == {'procedure_segments': []}

    def test_an_incomplete_read_is_refused(self):
        app = make_app('MV-0010', code=f'<AbsoluteSegment Id="{SEGMENT}" Address="278" Size="200"/>')

        with refused(ConfigurationReadError):
            asyncio.run(capture_procedure_memory(None, app, {}, memory_read=Memory({}, short=True)))

    def test_the_segment_id_names_the_address_in_hex(self):
        assert procedure_segment_id(0x1DE) == 'mask-procedure-01DE'


class TestCaptureTableSegments:
    @staticmethod
    def record(association_location=0x150, address_location=0x116):
        return {'tables': {**located(association_location), 'address_location': address_location},
                'table_segments': []}

    @staticmethod
    def tables():
        return SimpleNamespace(address=bytes.fromhex(ADDRESS_HEX), association=bytes.fromhex(ASSOCIATION_HEX))

    def memory(self, association=0x150):
        return Memory({0x116: bytes.fromhex(ADDRESS_HEX), association: bytes.fromhex(ASSOCIATION_HEX)})

    def test_product_segments_are_read_and_recorded(self):
        record = self.record()
        memory = self.memory()

        asyncio.run(capture_table_segments('conn', split_app(), record, self.tables(), plan(), memory_read=memory))

        assert memory.connections == {'conn'}

        first, second = record['table_segments']
        assert (first['address'], first['size'], first['extent_source']) == (0x116, 58, 'product_code_segment')
        assert (second['address'], second['size']) == (0x150, 48)
        raw = bytes.fromhex(second['data_hex'])
        assert raw.startswith(bytes.fromhex(ASSOCIATION_HEX)) and second['sha256'] == hashlib.sha256(raw).hexdigest()

    def test_a_missing_location_is_taken_from_the_product(self):
        record = self.record(association_location=None, address_location=None)

        asyncio.run(capture_table_segments(None, split_app(), record, self.tables(), plan(), memory_read=self.memory()))

        assert (record['tables']['address_location'], record['tables']['association_location']) == (0x116, 0x150)

    def test_the_table_offset_gives_the_product_location(self):
        app = split_app(tables=f'<AddressTable CodeSegment="{ADDRESS_SEGMENT}" Offset="2" MaxEntries="8"/>'
                               f'<AssociationTable CodeSegment="{ASSOCIATION_SEGMENT}" MaxEntries="8"/>')
        record = self.record(association_location=None, address_location=None)
        memory = Memory({0x118: bytes.fromhex(ADDRESS_HEX), 0x150: bytes.fromhex(ASSOCIATION_HEX)})

        asyncio.run(capture_table_segments(None, app, record, self.tables(), plan(), memory_read=memory))

        assert record['tables']['address_location'] == 0x118

    def test_memory_that_does_not_hold_the_tables_read_is_refused(self):
        memory = Memory({0x116: bytes.fromhex(ADDRESS_HEX)})

        with refused(ConfigurationReadError):
            asyncio.run(capture_table_segments(None, split_app(), self.record(), self.tables(), plan(),
                                               memory_read=memory))

    def test_an_incomplete_read_is_refused(self):
        memory = self.memory()
        memory.short = True

        with refused(ConfigurationReadError):
            asyncio.run(capture_table_segments(None, split_app(), self.record(), self.tables(), plan(),
                                               memory_read=memory))

    def test_dynamic_management_reads_the_device_located_extents(self):
        record = self.record(association_location=0x11D)

        asyncio.run(capture_table_segments(None, split_app(program=DYNAMIC), record, self.tables(), plan(),
                                           memory_read=self.memory(0x11D)))

        assert [(s['address'], s['size'], s['extent_source']) for s in record['table_segments']] == [
            (0x116, 7, DEVICE_POINTER), (0x11D, 0x180 - 0x11D, DEVICE_POINTER)]

    def test_dynamic_tables_outside_their_bounds_are_refused(self):
        with refused(ConfigurationReadError):
            asyncio.run(capture_table_segments(None, split_app(program=DYNAMIC), self.record(0x140), self.tables(),
                                               plan(), memory_read=self.memory(0x140)))
