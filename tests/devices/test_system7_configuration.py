"""The System 7 capture of the table allocations: MCB regions and bracketed product EEPROM regions."""
import asyncio
import hashlib

import pytest

from configuration.conftest import refused
from devices.mask_master import isolated_masks  # noqa: F401
from downloads.ids import safe_id
from devices.system7_data import (FIRST, SECOND, absolute_segment, load_segment, mcb_block, procedure,
                                  program_app, table_nodes)
from knxplain.configuration.crc import crc16_ccitt_false
from knxplain.configuration.errors import ConfigurationReadError
from knxplain.devices.masks.system7 import configuration
from knxplain.devices.table_data import RawTables

ADDRESS_TABLE = bytes([2, 0x11, 0x01, 0x08, 0x01])
ASSOCIATION_TABLE = bytes([1, 1, 5])
A_AT, B_AT = 256, 512
CONN = object()


def run(coroutine):
    return asyncio.run(coroutine)


def padded(active, size, fill=0xEE):
    return active + bytes([fill]) * (size - len(active))


class Bus:
    """Memory and reference properties that answer the capture; every call is recorded."""

    def __init__(self, memory=None, references=None):
        self.memory = dict(memory or {})
        self.references = dict(references or {})
        self.calls = []

    async def memory_read(self, conn, address, count):
        self.calls.append(('memory', conn, address, count))
        return self.memory[address][:count]

    async def property_read(self, conn, index, pid, count, start):
        self.calls.append(('property', conn, index, pid, count, start))
        value = self.references[index]
        return value.pop(0) if isinstance(value, list) else value


def eeprom_app(*, a_size=16, b_size=16, mask='MV-0705'):
    """A product whose two table segments are the EEPROM extents of the objects 1 and 2."""
    return program_app(
        [absolute_segment(FIRST, A_AT, a_size), absolute_segment(SECOND, B_AT, b_size)],
        [procedure(load_segment(1, A_AT, a_size, flags=0), load_segment(2, B_AT, b_size, flags=0))],
        table_nodes(), mask=mask)


def tables(address=ADDRESS_TABLE, association=ASSOCIATION_TABLE, address_at=A_AT, association_at=B_AT):
    return RawTables('memory', address, association, address_at, association_at)


def new_record():
    return {'load_properties': [], 'table_segments': [],
            'tables': {'layout': 'memory', 'address_location': A_AT, 'association_location': B_AT}}


def capture(app, active, bus, record, *, segments=(), limit=65536):
    run(configuration.capture_table_segments(
        CONN, app, record, active, {'segments': list(segments)}, memory_read=bus.memory_read,
        property_read=bus.property_read, max_capture_bytes=limit))
    return record


def mcb_properties(*entries, count=1, data_type=24, property_id=27, size=None, control=0, length=8):
    """`load_properties` of the capture: (object index, size, data of the region) per MCB."""
    result = []
    for index, region in entries:
        block = mcb_block(len(region) if size is None else size, crc16_ccitt_false(region), control=control)
        before = {'object_index': index, 'property_id': property_id, 'count': count, 'data_type': data_type,
                  'data_hex': (block + bytes(max(length - 8, 0)))[:length].hex()}
        result.append({'before': before, 'after': dict(before)})
    return result


def reasons(caught):
    return caught.value.args[0].source


class TestAcceptsState:
    def test_only_the_state_loaded_is_accepted(self):
        assert configuration.accepts_state(b'\x01') is True

    @pytest.mark.parametrize('raw', [b'', b'\x00', b'\x02', b'\x00\x01', b'\x01\x00', b'1', b'XX\x01XX'], ids=safe_id)
    def test_every_other_answer_is_not_accepted(self, raw):
        assert configuration.accepts_state(raw) is False

    def test_the_capture_constants_name_the_state_resource_and_the_object_resolution(self):
        assert configuration.STATE_RESOURCE == 'ApplicationLoadStatus'
        assert configuration.MANAGEMENT_STYLE is None
        assert configuration.PARAMETER_KINDS == frozenset({'absolute', 'relative', 'property'})
        assert configuration.OBJECT_RESOLUTION == 'object_type'


class TestMcbRegions:
    @staticmethod
    def scenario(**options):
        """The tables of the objects 1 and 2 are the MCB regions of 16 bytes; the product has no extents."""
        regions = {A_AT: padded(ADDRESS_TABLE, 16), B_AT: padded(ASSOCIATION_TABLE, 16)}
        record = new_record()
        record['load_properties'] = mcb_properties((1, regions[A_AT]), (2, regions[B_AT]), **options)
        return Bus(memory=regions), record, regions

    def test_a_region_of_the_mcb_size_is_read_checked_and_recorded_with_its_hash(self):
        bus, record, regions = self.scenario()

        capture(eeprom_app(mask='MV-0701'), tables(), bus, record)

        assert record['table_segments'] == [
            {'object_index': 1, 'address': A_AT, 'size': 16, 'data_hex': regions[A_AT].hex(),
             'sha256': hashlib.sha256(regions[A_AT]).hexdigest()},
            {'object_index': 2, 'address': B_AT, 'size': 16, 'data_hex': regions[B_AT].hex(),
             'sha256': hashlib.sha256(regions[B_AT]).hexdigest()}]
        assert bus.calls == [('memory', CONN, A_AT, 16), ('memory', CONN, B_AT, 16)]

    def test_only_the_mcb_of_the_object_of_the_table_counts(self):
        bus, record, _ = self.scenario()
        record['load_properties'].insert(0, {'before': dict(record['load_properties'][1]['before'], object_index=3)})

        capture(eeprom_app(mask='MV-0701'), tables(), bus, record)

        assert [s['object_index'] for s in record['table_segments']] == [1, 2]

    def test_a_property_other_than_27_is_no_mcb(self):
        bus, record, _ = self.scenario()
        record['load_properties'].insert(0, {'before': dict(record['load_properties'][0]['before'], property_id=7,
                                                            data_hex='00')})

        capture(eeprom_app(mask='MV-0701'), tables(), bus, record)

        assert len(record['table_segments']) == 2

    @pytest.mark.parametrize(('option', 'value'), [('count', 2), ('count', 0), ('data_type', 23), ('length', 7),
                                                   ('length', 9), ('control', 1)])
    def test_a_property_that_is_no_single_eight_byte_mcb_record_is_skipped(self, option, value):
        bus, record, _ = self.scenario(**{option: value})

        capture(eeprom_app(mask='MV-0701'), tables(), bus, record)

        assert record['table_segments'] == []
        assert bus.calls == []

    @pytest.mark.parametrize(('option', 'value'), [('count', 2), ('data_type', 23), ('length', 7), ('control', 1)])
    def test_an_unusable_mcb_of_the_first_table_does_not_stop_the_capture_of_the_second(self, option, value):
        bus, record, regions = self.scenario()
        record['load_properties'][0] = mcb_properties((1, regions[A_AT]), **{option: value})[0]

        capture(eeprom_app(mask='MV-0701'), tables(), bus, record)

        assert [s['object_index'] for s in record['table_segments']] == [2]

    def test_a_missing_mcb_of_the_first_table_does_not_stop_the_capture_of_the_second(self):
        bus, record, _ = self.scenario()
        del record['load_properties'][0]

        capture(eeprom_app(mask='MV-0701'), tables(), bus, record)

        assert [s['object_index'] for s in record['table_segments']] == [2]

    def test_an_unknown_location_of_the_first_table_does_not_stop_the_capture_of_the_second(self):
        bus, record, _ = self.scenario()

        capture(eeprom_app(mask='MV-0701'), tables(address_at=None), bus, record)

        assert [s['object_index'] for s in record['table_segments']] == [2]

    def test_a_table_without_a_known_location_is_skipped(self):
        bus, record, _ = self.scenario()

        capture(eeprom_app(mask='MV-0701'), tables(address_at=None, association_at=None), bus, record)

        assert record['table_segments'] == []

    def test_a_table_at_address_zero_has_a_location(self):
        regions = {0: padded(ADDRESS_TABLE, 16)}
        record = new_record()
        record['load_properties'] = mcb_properties((1, regions[0]))

        capture(eeprom_app(mask='MV-0701'), tables(address_at=0, association_at=None), Bus(memory=regions), record)

        assert [s['address'] for s in record['table_segments']] == [0]

    def test_an_mcb_that_the_device_did_not_report_leaves_the_object_to_the_product_extents(self):
        record = new_record()

        capture(eeprom_app(mask='MV-0701'), tables(), Bus(), record)

        assert record['table_segments'] == []

    @pytest.mark.parametrize(('size', 'limit', 'location', 'accepted'), [
        (5, 100, 256, True), (4, 100, 256, False), (100, 100, 256, True), (101, 100, 256, False),
        (16, 65536, 65520, True), (17, 65536, 65520, False), (0, 100, 256, False)])
    def test_the_size_of_the_mcb_must_hold_the_active_table_and_stay_within_the_limits(self, size, limit, location,
                                                                                      accepted):
        active = padded(ADDRESS_TABLE, 5)
        region = padded(active, size) if size else b''
        record = new_record()
        record['load_properties'] = mcb_properties((1, region), size=size)
        bus = Bus(memory={location: region})

        def attempt():
            capture(eeprom_app(mask='MV-0701'), tables(active, address_at=location, association_at=None), bus,
                    record, limit=limit)

        if accepted:
            attempt()
            assert record['table_segments'][0]['size'] == size
        else:
            with refused(ConfigurationReadError) as caught:
                attempt()
            assert 'invalid bounds' in reasons(caught)
            assert bus.calls == []

    def test_a_region_whose_checksum_differs_from_the_mcb_is_refused(self):
        bus, record, regions = self.scenario()
        bus.memory[A_AT] = bytes([0]) + regions[A_AT][1:]

        with refused():
            capture(eeprom_app(mask='MV-0701'), tables(), bus, record)

        assert record['table_segments'] == []

    def test_a_region_that_does_not_start_with_the_active_table_is_refused(self):
        regions = {A_AT: padded(bytes([2, 0x11, 0x01, 0x08, 0x09]), 16)}
        record = new_record()
        record['load_properties'] = mcb_properties((1, regions[A_AT]))

        with refused(ConfigurationReadError) as caught:
            capture(eeprom_app(mask='MV-0701'), tables(address_at=A_AT, association_at=None), Bus(memory=regions),
                    record)

        assert 'active table changed' in reasons(caught)


class TestProductExtents:
    @staticmethod
    def bus(**options):
        memory = {A_AT: padded(ADDRESS_TABLE, 16), B_AT: padded(ASSOCIATION_TABLE, 16)}
        return Bus(memory=memory, references={1: A_AT.to_bytes(2, 'big'), 2: B_AT.to_bytes(2, 'big')}, **options)

    def test_each_extent_is_read_between_two_reads_of_its_reference_and_read_back_at_the_active_length(self):
        bus, record = self.bus(), new_record()

        capture(eeprom_app(), tables(), bus, record)

        assert bus.calls == [
            ('property', CONN, 1, 7, 1, 1), ('memory', CONN, A_AT, 16), ('property', CONN, 1, 7, 1, 1),
            ('memory', CONN, A_AT, 5),
            ('property', CONN, 2, 7, 1, 1), ('memory', CONN, B_AT, 16), ('property', CONN, 2, 7, 1, 1),
            ('memory', CONN, B_AT, 3)]

    def test_the_record_names_the_extent_the_references_the_read_back_and_the_hash(self):
        bus, record = self.bus(), new_record()

        capture(eeprom_app(), tables(), bus, record)

        raw = padded(ADDRESS_TABLE, 16)
        assert record['table_segments'][0] == {
            'object_index': 1, 'code_segment': FIRST, 'address': A_AT, 'size': 16, 'extent_source': 'product_eeprom',
            'reference_before_hex': A_AT.to_bytes(2, 'big').hex(), 'reference_after_hex': A_AT.to_bytes(2, 'big').hex(),
            'active_after_hex': ADDRESS_TABLE.hex(), 'data_hex': raw.hex(), 'sha256': hashlib.sha256(raw).hexdigest()}
        assert [s['object_index'] for s in record['table_segments']] == [1, 2]
        assert record['table_segments'][1]['active_after_hex'] == ASSOCIATION_TABLE.hex()

    def test_a_table_that_an_mcb_region_already_holds_is_not_read_again(self):
        bus = self.bus()
        record = new_record()
        record['load_properties'] = mcb_properties((1, bus.memory[A_AT]))

        capture(eeprom_app(), tables(), bus, record)

        assert [s['object_index'] for s in record['table_segments']] == [1, 2]
        assert 'extent_source' not in record['table_segments'][0]
        assert not any(call[0] == 'property' and call[2] == 1 for call in bus.calls)

    def test_the_second_table_is_still_read_when_only_the_first_is_an_mcb_region(self):
        bus, record = self.bus(), new_record()
        record['load_properties'] = mcb_properties((2, bus.memory[B_AT]))

        capture(eeprom_app(), tables(), bus, record)

        assert [(s['object_index'], 'extent_source' in s) for s in record['table_segments']] == [
            (2, False), (1, True)]

    def test_a_four_byte_reference_is_accepted(self):
        bus, record = self.bus(), new_record()
        bus.references[1] = A_AT.to_bytes(4, 'big')

        capture(eeprom_app(), tables(), bus, record)

        assert record['table_segments'][0]['reference_before_hex'] == A_AT.to_bytes(4, 'big').hex()

    @pytest.mark.parametrize('reference', [b'', b'\x01', b'\x01\x00\x00', b'\x00\x00\x01\x00\x00'], ids=safe_id)
    def test_a_reference_of_another_length_is_refused(self, reference):
        bus, record = self.bus(), new_record()
        bus.references[1] = reference

        with refused(ConfigurationReadError) as caught:
            capture(eeprom_app(), tables(), bus, record)

        assert 'reference changed' in reasons(caught)

    def test_a_reference_that_points_elsewhere_is_refused_before_the_memory_is_read(self):
        bus, record = self.bus(), new_record()
        bus.references[1] = (A_AT + 1).to_bytes(2, 'big')

        with refused(ConfigurationReadError) as caught:
            capture(eeprom_app(), tables(), bus, record)

        assert 'reference changed' in reasons(caught)
        assert not any(call[0] == 'memory' for call in bus.calls)

    def test_a_reference_that_changes_between_the_two_reads_is_refused(self):
        bus, record = self.bus(), new_record()
        bus.references[1] = [A_AT.to_bytes(2, 'big'), A_AT.to_bytes(4, 'big')]

        with refused(ConfigurationReadError) as caught:
            capture(eeprom_app(), tables(), bus, record)

        assert 'changed during the region capture' in reasons(caught)

    def test_a_region_that_does_not_start_with_the_active_table_is_refused(self):
        bus, record = self.bus(), new_record()
        bus.memory[A_AT] = padded(bytes([2, 0x11, 0x01, 0x08, 0x02]), 16)

        with refused(ConfigurationReadError) as caught:
            capture(eeprom_app(), tables(), bus, record)

        assert 'changed during the region capture' in reasons(caught)

    def test_a_region_whose_read_back_differs_from_the_active_table_is_refused(self):
        bus, record = self.bus(), new_record()
        memory = {A_AT: [padded(ADDRESS_TABLE, 16), padded(ADDRESS_TABLE[:-1] + b'\x02', 16)]}

        async def memory_read(conn, address, count):
            return memory[address].pop(0)[:count] if address in memory else bus.memory[address][:count]

        bus.memory_read = memory_read

        with refused(ConfigurationReadError) as caught:
            capture(eeprom_app(), tables(), bus, record)

        assert 'changed during the region capture' in reasons(caught)

    def test_an_active_table_that_fills_the_extent_is_accepted(self):
        active = padded(ADDRESS_TABLE, 16)
        bus, record = self.bus(), new_record()
        bus.memory[A_AT] = active

        capture(eeprom_app(), tables(active), bus, record)

        assert record['table_segments'][0]['active_after_hex'] == active.hex()

    def test_an_active_table_that_exceeds_the_extent_is_refused_before_any_read(self):
        bus, record = self.bus(), new_record()

        with refused(ConfigurationReadError) as caught:
            capture(eeprom_app(), tables(padded(ADDRESS_TABLE, 17)), bus, record)

        assert 'exceeds the occupied' in reasons(caught)
        assert bus.calls == []

    def test_the_association_table_is_compared_with_its_own_extent(self):
        bus, record = self.bus(), new_record()

        with refused(ConfigurationReadError) as caught:
            capture(eeprom_app(), tables(association=padded(ASSOCIATION_TABLE, 17)), bus, record)

        assert 'exceeds the occupied' in reasons(caught)

    def test_the_regions_of_the_parameters_are_part_of_the_extent_proof(self):
        bus, record = self.bus(), new_record()

        capture(eeprom_app(), tables(), bus, record,
                segments=[{'id': 'P', 'address': 4096, 'size': 100}])

        assert len(record['table_segments']) == 2

    def test_a_product_that_proves_no_extent_captures_nothing(self):
        bus, record = self.bus(), new_record()

        capture(eeprom_app(), tables(), bus, record, segments=[{'id': 'P', 'address': A_AT, 'size': 4}])

        assert record['table_segments'] == []
        assert bus.calls == []

    def test_the_extents_come_from_the_tables_of_the_record_not_from_the_argument(self):
        bus, record = self.bus(), new_record()
        record['tables'] = {'layout': 'property'}

        capture(eeprom_app(), tables(), bus, record)

        assert record['table_segments'] == []
