"""The System 7 read procedures: program identity, order information and the group tables."""
import asyncio

import pytest
from xknx.exceptions import ManagementConnectionError

from configuration.conftest import refused
from devices.mask_master import Device, isolated_masks, profile, resource_xml  # noqa: F401
from knxplain.devices.masks.errors import DeviceNotLoaded
from knxplain.devices.masks.system7 import reader
from knxplain.devices.masks.system7.schema import APPLICATION_OBJECTS
from knxplain.devices.table_data import RawTables

APPLICATION_ID = bytes.fromhex('0083' '00b0' '32')
APDU = 12


def run(coroutine):
    return asyncio.run(coroutine)


class Access:
    """The 0705 access: answers per (index, pid) and a memory map. Every call is recorded with its arguments."""

    def __init__(self, properties=None, memory=None, apdu=APDU, loaded=None):
        self.properties, self.memory_bytes, self.apdu = dict(properties or {}), dict(memory or {}), apdu
        self.loaded_error, self.calls = loaded, []

    async def program_at(self, indices):
        self.calls.append(('program_at', indices))
        return 3, APPLICATION_ID

    async def max_apdu(self):
        self.calls.append(('max_apdu',))
        return self.apdu

    async def property(self, index, pid, *, max_apdu=None):
        self.calls.append(('property', index, pid, max_apdu))
        return self.properties[index, pid]

    async def loaded(self, index):
        self.calls.append(('loaded', index))
        if self.loaded_error is not None and index == self.loaded_error:
            raise DeviceNotLoaded('not loaded')

    async def memory(self, address, count, max_apdu=None):
        self.calls.append(('memory', address, count, max_apdu))
        return self.memory_bytes[address][:count]


def system_7_access(**options):
    """Objects 1 and 2 of the right types; the tables sit at 0x116 (2 entries) and 0x150 (1 pair)."""
    properties = {(1, 1): b'\x00\x01', (2, 1): b'\x00\x02', (1, 7): (0x116).to_bytes(2, 'big'),
                  (2, 7): (0x150).to_bytes(2, 'big')}
    memory = {0x116: bytes([2, 0x11, 0x01, 0x08, 0x01, 0xff, 0xff]), 0x150: bytes([1, 1, 5, 9, 9])}
    return Access(properties=properties, memory=memory, **options)


def mask_0705(*resources):
    return profile(*resources, mask=0x0705, definition='MV-0705')


class TestReadProgram:
    def test_mask_0705_looks_for_the_application_at_the_default_object_numbers(self):
        access = Access()

        found = run(reader.read_program(access, mask_0705()))

        assert found == (3, APPLICATION_ID)
        assert access.calls == [('program_at', APPLICATION_OBJECTS)]

    def test_mask_0705_looks_for_the_application_at_the_object_that_the_mask_declares(self):
        access = Access()
        resource = resource_xml('ApplicationId', 'SystemProperty', start=0, length=5, pid=13, ref=6)

        run(reader.read_program(access, mask_0705(resource)))

        assert access.calls == [('program_at', (6,))]

    @pytest.mark.parametrize('mask', [0x0700, 0x0701, 0x1900, 0x2705, 0x5705])
    def test_the_other_masks_read_the_application_id_resource_of_the_mask(self, mask):
        device = Device({(3, 13): APPLICATION_ID})
        resource = resource_xml('ApplicationId', 'SystemProperty', start=0, length=5, pid=13, ref=3)

        found = run(reader.read_program(device, profile(resource, mask=mask)))

        assert found == (3, APPLICATION_ID)
        assert ('property', 3, 13, 1, 1) in device.calls


class TestReadOrder:
    def test_the_order_number_is_the_value_of_the_device_order_id_resource(self):
        device = Device({(0, 12): b'\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a'})
        resource = resource_xml('DeviceOrderId', 'SystemProperty', start=0, length=10, pid=12, ref=0)

        assert run(reader.read_order(device, mask_0705(resource))) == bytes(range(1, 11))

    def test_a_constant_order_number_needs_no_device_access(self):
        device = Device()
        resource = resource_xml('DeviceOrderId', 'Constant', start=0x0102, length=3)

        assert run(reader.read_order(device, mask_0705(resource))) == b'\x00\x01\x02'
        assert device.calls == []

    def test_a_mask_without_the_resource_is_refused(self):
        with refused():
            run(reader.read_order(Device(), mask_0705()))


class TestReadTablesOfOtherMasks:
    @staticmethod
    def resources(address_state=1, association_state=1):
        return [resource_xml('GroupAddressTableLoadStatus', 'Constant', start=address_state, length=1),
                resource_xml('GroupAssociationTableLoadStatus', 'Constant', start=association_state, length=1),
                resource_xml('GroupAddressTable', 'StandardMemory', start=0x100, length=2),
                resource_xml('GroupAssociationTable', 'StandardMemory', start=0x200, length=2)]

    @staticmethod
    def device():
        return Device(memory={0x100: bytes([2, 0x11, 0x01, 0x08, 0x01]), 0x200: bytes([1, 1, 5])})

    def test_both_byte_tables_are_read_with_their_locations_when_both_are_loaded(self):
        tables = run(reader.read_tables(self.device(), profile(*self.resources(), mask=0x0701)))

        assert tables.address == bytes([2, 0x11, 0x01, 0x08, 0x01])
        assert tables.association == bytes([1, 1, 5])
        assert (tables.address_location, tables.association_location) == (0x100, 0x200)
        assert tables.pl is False
        assert tables.layout == 'memory'

    @pytest.mark.parametrize(('address_state', 'association_state', 'name'),
                             [(0, 1, 'GroupAddressTableLoadStatus'), (1, 0, 'GroupAssociationTableLoadStatus'),
                              (2, 1, 'GroupAddressTableLoadStatus')])
    def test_a_table_that_is_not_loaded_is_refused_before_any_table_byte_is_read(self, address_state,
                                                                                 association_state, name):
        device = self.device()

        with refused(DeviceNotLoaded) as caught:
            run(reader.read_tables(device, profile(*self.resources(address_state, association_state), mask=0x0701)))

        assert caught.value.args[0].values == {'name': name}
        assert device.calls == []

    @pytest.mark.parametrize('mask', [0x0700, 0x1900, 0x2705, 0x5705])
    def test_every_mask_but_0705_reads_its_tables_through_the_resources(self, mask):
        tables = run(reader.read_tables(self.device(), profile(*self.resources(), mask=mask)))

        assert tables.address_location == 0x100


class TestReadTablesOfMask0705:
    def test_the_tables_are_read_at_the_references_of_the_objects_1_and_2(self):
        access = system_7_access()

        tables = run(reader.read_tables(access, mask_0705()))

        assert tables == RawTables('memory', bytes([2, 0x11, 0x01, 0x08, 0x01]), bytes([1, 1, 5]), 0x116, 0x150)

    def test_the_size_of_each_table_follows_its_count_byte_and_all_reads_use_the_apdu_of_the_device(self):
        access = system_7_access()

        run(reader.read_tables(access, mask_0705()))

        assert access.calls == [
            ('max_apdu',),
            ('property', 1, 1, None), ('loaded', 1), ('property', 2, 1, None), ('loaded', 2),
            ('property', 1, 7, APDU), ('memory', 0x116, 1, APDU), ('memory', 0x116, 5, APDU),
            ('property', 2, 7, APDU), ('memory', 0x150, 1, APDU), ('memory', 0x150, 3, APDU)]

    @pytest.mark.parametrize('index', [1, 2])
    def test_an_object_of_another_type_is_refused(self, index):
        access = system_7_access()
        access.properties[index, 1] = b'\x00\x09'

        with pytest.raises(ManagementConnectionError):
            run(reader.read_tables(access, mask_0705()))

    def test_an_object_that_is_not_loaded_stops_the_reading_before_the_next_object_is_asked(self):
        access = system_7_access(loaded=1)

        with pytest.raises(DeviceNotLoaded):
            run(reader.read_tables(access, mask_0705()))

        assert ('property', 2, 1, None) not in access.calls

    def test_the_second_object_must_be_loaded_too(self):
        access = system_7_access(loaded=2)

        with pytest.raises(DeviceNotLoaded):
            run(reader.read_tables(access, mask_0705()))

        assert not any(call[0] == 'memory' for call in access.calls)

    def test_the_type_check_of_the_second_object_comes_after_the_load_check_of_the_first(self):
        access = system_7_access(loaded=1)
        access.properties[2, 1] = b'\x00\x09'

        with pytest.raises(DeviceNotLoaded):
            run(reader.read_tables(access, mask_0705()))

    def test_a_four_byte_reference_is_read_as_one_address(self):
        access = system_7_access()
        access.properties[1, 7] = (0x116).to_bytes(4, 'big')

        assert run(reader.read_tables(access, mask_0705())).address_location == 0x116

    def test_an_empty_table_is_one_byte_long(self):
        access = system_7_access()
        access.memory_bytes[0x150] = bytes([0])

        tables = run(reader.read_tables(access, mask_0705()))

        assert tables.association == bytes([0])
        assert ('memory', 0x150, 1, APDU) in access.calls
