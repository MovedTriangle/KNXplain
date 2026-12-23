"""The group filter table of a coupler (Resources par. 5): bit `GA % 8` of byte `GA // 8`, address 0 never counts."""
import asyncio

import pytest

from devices.mask_master import Device, isolated_masks, profile, resource_xml  # noqa: F401
from knxplain.devices.masks.errors import DeviceNotLoaded
from knxplain.devices.masks.filter_table import parse_filter, read_filter

TABLE = resource_xml('GroupFilterTable', 'LcFilterMemory', start=0x100, length=2)
USE = resource_xml('GroupFilterTableUse', 'SystemProperty', ref=0, pid=60, length=1)
STATUS = resource_xml('GroupFilterTableLoadStatus', 'SystemProperty', ref=0, pid=5, length=1)
LOADED, UNLOADED = b'\x01', b'\x00'
STATUS_READ = ('property', 0, 5, 1, 1)
TABLE_READ = ('router', 0x100, 2)


def read(device, *resources):
    return asyncio.run(read_filter(device, profile(*resources, family='system1')))


class TestParseFilter:
    def test_bit_address_mod_8_of_byte_address_div_8_is_set(self):
        assert parse_filter(bytes((0b10, 0b110))) == {1, 9, 10}

    def test_address_zero_is_never_part_of_the_filter(self):
        assert parse_filter(b'\x01') == frozenset()

    def test_a_full_first_byte_lists_the_addresses_one_to_seven(self):
        assert parse_filter(b'\xff') == set(range(1, 8))

    def test_the_high_bit_of_a_later_byte_is_the_last_address_of_that_byte(self):
        assert parse_filter(b'\x00\x00\x80') == {23}

    def test_an_empty_field_has_no_address(self):
        assert parse_filter(b'') == frozenset()

    def test_a_zero_field_has_no_address(self):
        assert parse_filter(bytes(8)) == frozenset()


class TestReadFilter:
    def test_the_table_is_read_from_the_router_memory(self):
        device = Device(router={0x100: b'\x06\x00'})

        found = read(device, TABLE)

        assert device.calls == [TABLE_READ]
        assert found['raw'] == '0600' and found['size'] == 2

    def test_the_group_addresses_are_listed_in_order(self):
        found = read(Device(router={0x100: b'\x06\x01'}), TABLE)

        assert found['group_addresses'] == ['0/0/1', '0/0/2', '0/0/8']

    def test_a_table_without_a_use_resource_has_no_use(self):
        assert read(Device(router={0x100: b'\x00\x00'}), TABLE)['use'] is None

    def test_a_table_that_is_in_use_says_so(self):
        device = Device(router={0x100: b'\x00\x00'}, properties={(0, 60): b'\x01'})

        assert read(device, TABLE, USE)['use'] == {'raw': '01', 'in_use': True}

    def test_a_table_that_is_not_in_use_says_so(self):
        device = Device(router={0x100: b'\x00\x00'}, properties={(0, 60): b'\x00'})

        assert read(device, TABLE, USE)['use'] == {'raw': '00', 'in_use': False}

    def test_the_use_resource_is_only_read_when_the_mask_declares_it(self):
        device = Device(router={0x100: b'\x00\x00'})

        read(device, TABLE)

        assert all(call[0] != 'property' for call in device.calls)


class TestLoadStatus:
    def test_the_status_is_checked_before_and_after_the_table_is_read(self):
        device = Device(router={0x100: b'\x02\x00'}, properties={(0, 5): LOADED})

        found = read(device, TABLE, STATUS)

        assert device.calls == [STATUS_READ, TABLE_READ, STATUS_READ]
        assert found['group_addresses'] == ['0/0/1']

    def test_a_table_that_is_not_loaded_is_not_read(self):
        device = Device(router={0x100: b'\x02\x00'}, properties={(0, 5): UNLOADED})

        with pytest.raises(DeviceNotLoaded):
            read(device, TABLE, STATUS)

        assert device.calls == [STATUS_READ]

    def test_a_table_that_is_unloaded_while_it_is_read_is_refused(self):
        device = Device(router={0x100: b'\x02\x00'}, properties={(0, 5): [LOADED, UNLOADED]})

        with pytest.raises(DeviceNotLoaded):
            read(device, TABLE, STATUS)

        assert device.calls == [STATUS_READ, TABLE_READ, STATUS_READ]

    def test_without_a_status_resource_the_status_is_not_read(self):
        device = Device(router={0x100: b'\x02\x00'})

        read(device, TABLE)

        assert device.calls == [TABLE_READ]
