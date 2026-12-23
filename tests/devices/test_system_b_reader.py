"""Reading of the System B identity and of the group address and association tables, with the observed variants."""
import asyncio

import pytest
from xknx.exceptions import ManagementConnectionError

from configuration.conftest import refused
from devices.mask_master import Device, isolated_masks, resource_xml  # noqa: F401
from devices.system_b_data import (TableDevice, count_of, description, system_b_profile, table_device,
                                   table_resource)
from downloads.ids import safe_id
from knxplain.devices.masks.errors import DeviceNotLoaded, UnsupportedLayout, UnsupportedMask
from knxplain.devices.masks.system_b.reader import _check_type, _table, read_order, read_program, read_tables
from knxplain.devices.table_data import RawTables

APPLICATION = b'\x00\x83\x01\x02\x03'
ADDRESS = bytes.fromhex('0a03' '1d2a' 'ffff')
ASSOCIATION = bytes.fromhex('0001' '0005' '0003' '0006')
COMPACT = bytes.fromhex('0105' '0306')
MEDIA_MASKS = (0x17B0, 0x27B0, 0x57B0)
COUNTER = 'The table counter exceeds the described capacity.'


def run(coroutine):
    return asyncio.run(coroutine)


def tables(device, mask=0x07B0, *resources):
    return run(read_tables(device, system_b_profile(*resources, mask=mask)))


def refusal(device, mask=0x07B0, *resources):
    with refused(UnsupportedLayout) as caught:
        tables(device, mask, *resources)
    return caught.value.args[0].source


def error():
    return ManagementConnectionError('no answer')


class TestReadProgram:
    def test_the_application_object_is_the_default_index_4(self):
        device = TableDevice({(4, 1): b'\x00\x03', (4, 13): APPLICATION})

        assert run(read_program(device, system_b_profile())) == (4, APPLICATION)
        assert device.calls == [('property', 4, 1, 1, 1), ('property', 4, 13, 1, 1)]

    def test_the_application_id_resource_moves_the_application_object(self):
        resource = resource_xml('ApplicationId', 'SystemProperty', start=0, ref=7, pid=13, length=5)
        device = TableDevice({(7, 1): b'\x00\x03', (7, 13): APPLICATION})

        assert run(read_program(device, system_b_profile(resource))) == (7, APPLICATION)
        assert device.calls[0] == ('property', 7, 1, 1, 1)

    def test_a_device_without_an_application_object_gives_no_program(self):
        device = TableDevice({(4, 1): b'\x00\x02'})

        assert run(read_program(device, system_b_profile())) is None

    def test_an_unsupported_application_id_resource_is_refused(self):
        resource = resource_xml('ApplicationId', 'SystemProperty', start=0, ref=7, pid=13, length=4)

        with refused(UnsupportedMask):
            run(read_program(TableDevice(), system_b_profile(resource)))


class TestReadOrder:
    def test_the_order_number_is_read_from_the_resource(self):
        resource = resource_xml('DeviceOrderId', 'SystemProperty', start=0, ref=0, pid=15, length=4)
        device = Device({(0, 15): b'ABCD'})

        assert run(read_order(device, system_b_profile(resource))) == b'ABCD'
        assert device.calls == [('property', 0, 15, 1, 1)]

    def test_a_mask_without_the_resource_is_refused(self):
        with refused(UnsupportedLayout):
            run(read_order(Device(), system_b_profile()))

    def test_an_answer_of_the_wrong_length_is_refused(self):
        resource = resource_xml('DeviceOrderId', 'SystemProperty', start=0, ref=0, pid=15, length=4)

        with refused(UnsupportedLayout):
            run(read_order(Device({(0, 15): b'ABC'}), system_b_profile(resource)))


class TestCheckType:
    def test_a_matching_type_passes(self):
        device = Device({(5, 1): b'\x00\x01'})

        assert run(_check_type(device, 5, 1)) is None
        assert device.calls == [('property', 5, 1, 1, 1)]

    @pytest.mark.parametrize('answer, expected',
                             [(b'\x00\x02', 1), (b'\x00\x01', 2), (b'\x01\x00', 1), (b'\x00\x00', 1)], ids=safe_id)
    @pytest.mark.parametrize('observed', [True, False])
    def test_another_type_is_refused(self, answer, expected, observed):
        with pytest.raises(ManagementConnectionError):
            run(_check_type(Device({(5, 1): answer}), 5, expected, allow_observed_exception=observed))

    def test_a_silent_object_is_refused_when_no_exception_is_allowed(self):
        failure = error()

        with pytest.raises(ManagementConnectionError) as caught:
            run(_check_type(Device({(5, 1): failure}), 5, 1, allow_observed_exception=False))

        assert caught.value is failure

    @pytest.mark.parametrize('expected, type_', [(1, 4), (2, 20), (1, 0x44), (1, 0x84), (2, 0xD4)])
    def test_a_matching_description_stands_in_for_the_missing_type(self, expected, type_):
        device = Device({(5, 1): error()})
        device.descriptions = {(5, 23): description(23, type_)}
        device.description = lambda index, pid: _described(device, index, pid)

        assert run(_check_type(device, 5, expected)) is None
        assert ('description', 5, 23) in device.calls

    @pytest.mark.parametrize('expected, found', [(1, description(22, 4)), (1, description(23, 20)),
                                                 (2, description(23, 4)), (1, description(23, 5)),
                                                 (2, description(23, 21)), (1, description(23, 0x43)),
                                                 (2, description(24, 20)), (1, description(0, 4))], ids=safe_id)
    def test_a_description_that_does_not_match_refuses_the_object(self, expected, found):
        device = Device({(5, 1): error()})
        device.descriptions = {(5, 23): found}
        device.description = lambda index, pid: _described(device, index, pid)

        with pytest.raises(ManagementConnectionError):
            run(_check_type(device, 5, expected))

    def test_an_error_that_is_no_connection_error_is_not_caught(self):
        with pytest.raises(RuntimeError):
            run(_check_type(Device({(5, 1): RuntimeError('boom')}), 5, 1))


async def _described(device, index, pid):
    device.calls.append(('description', index, pid))
    return device.descriptions[(index, pid)]


class TestTable:
    def test_an_empty_table_reads_no_elements(self):
        device = Device({(1, 23, 0): count_of(0), (1, 23): lambda count, start: b'\xee'})

        assert run(_table(device, 1, 2, 10, 15)) == b''
        assert device.calls == [('property', 1, 23, 1, 0)]

    def test_the_counted_elements_are_read(self):
        device = Device({(1, 23, 0): count_of(3), (1, 23): lambda count, start: ADDRESS[:count * 2]})

        assert run(_table(device, 1, 2, 10, 15)) == ADDRESS
        assert device.calls == [('property', 1, 23, 1, 0), ('property', 1, 23, 3, 1)]

    def test_a_count_at_the_capacity_is_read_as_counted(self):
        device = Device({(1, 23, 0): count_of(3), (1, 23): lambda count, start: ADDRESS[:count * 2]})

        assert run(_table(device, 1, 2, 3, 15)) == ADDRESS

    def test_a_count_at_the_capacity_keeps_trailing_zero_elements(self):
        data = bytes.fromhex('0a03' '0000')
        device = Device({(1, 23, 0): count_of(2), (1, 23): lambda count, start: data})

        assert run(_table(device, 1, 2, 2, 15)) == data

    def test_the_answer_is_cut_to_the_counted_length(self):
        device = Device({(1, 23, 0): count_of(2), (1, 23): lambda count, start: ADDRESS})

        assert run(_table(device, 1, 2, 10, 15)) == ADDRESS[:4]

    def test_the_element_width_decides_the_cut(self):
        device = Device({(1, 23, 0): count_of(2), (1, 23): lambda count, start: ASSOCIATION})

        assert run(_table(device, 1, 4, 10, 15)) == ASSOCIATION[:8]

    def test_the_count_is_read_big_endian(self):
        device = Device({(1, 23, 0): b'\x01\x00', (1, 23): lambda count, start: bytes(count * 2)})

        assert run(_table(device, 1, 2, 1000, 15)) == bytes(512)

    def test_the_apdu_size_is_passed_to_both_reads(self):
        device = table_device(ADDRESS, ASSOCIATION)

        run(_table(device, 1, 2, 10, 40))

        assert device.reads == [(1, 23, 1, 0, 40), (1, 23, 3, 1, 40)]

    def test_an_implausible_count_reads_the_capacity_and_drops_trailing_zero_elements(self):
        data = bytes.fromhex('0a03' '0000' '1d2a' '0000' '0000')
        device = Device({(1, 23, 0): count_of(0xFFFF), (1, 23): lambda count, start: data[:count * 2]})

        assert run(_table(device, 1, 2, 5, 15)) == bytes.fromhex('0a03' '0000' '1d2a')
        assert device.calls == [('property', 1, 23, 1, 0), ('property', 1, 23, 5, 1)]

    def test_a_count_one_above_the_capacity_is_implausible(self):
        data = bytes.fromhex('0a03' '1d2a' '0000')
        device = Device({(1, 23, 0): count_of(4), (1, 23): lambda count, start: data[:count * 2]})

        assert run(_table(device, 1, 2, 3, 15)) == data[:4]
        assert device.calls[-1] == ('property', 1, 23, 3, 1)

    def test_a_trailing_element_with_one_set_byte_is_kept(self):
        data = bytes.fromhex('0a03' '0001' '0000')
        device = Device({(1, 23, 0): count_of(0xFFFF), (1, 23): lambda count, start: data})

        assert run(_table(device, 1, 2, 3, 15)) == data[:4]

    def test_an_implausible_table_of_zero_elements_is_empty(self):
        device = Device({(1, 23, 0): count_of(0xFFFF), (1, 23): lambda count, start: bytes(count * 4)})

        assert run(_table(device, 1, 4, 3, 15)) == b''

    def test_the_implausible_count_uses_the_element_width_of_the_table(self):
        data = bytes.fromhex('00000001' '00000000' '00000000')
        device = Device({(1, 23, 0): count_of(0xFFFF), (1, 23): lambda count, start: data})

        assert run(_table(device, 1, 4, 3, 15)) == data[:4]

    def test_the_implausible_count_passes_the_apdu_size(self):
        device = table_device(ADDRESS, b'')
        device.properties[(1, 23, 0)] = count_of(0xFFFF)

        run(_table(device, 1, 2, 3, 33))

        assert device.reads == [(1, 23, 1, 0, 33), (1, 23, 3, 1, 33)]


class TestReadTablesOfTheMasterMask:
    def test_the_property_layout_returns_the_raw_elements(self):
        device = table_device(ADDRESS, ASSOCIATION)

        result = tables(device)

        assert result == RawTables('property', ADDRESS, ASSOCIATION)

    def test_the_compact_association_layout_is_selected_by_its_element_type(self):
        device = table_device(ADDRESS, COMPACT, association_type=18)

        assert tables(device) == RawTables('property_compact', ADDRESS, COMPACT)

    def test_the_description_of_both_tables_is_read(self):
        device = table_device(ADDRESS, ASSOCIATION)

        tables(device)

        assert ('description', 1, 23) in device.calls and ('description', 2, 23) in device.calls

    def test_the_element_types_are_read_without_their_high_bits(self):
        device = table_device(ADDRESS, ASSOCIATION, address_type=0x44, association_type=20)
        device.descriptions[(2, 23)] = description(23, 0x94, 10)

        assert tables(device).layout == 'property'

    def test_the_checks_run_in_the_order_of_the_objects(self):
        device = table_device(ADDRESS, ASSOCIATION, apdu=15)

        tables(device)

        assert device.calls[:7] == [('max_apdu',), ('property', 1, 1, 1, 1), ('loaded', 1), ('property', 2, 1, 1, 1),
                                    ('loaded', 2), ('description', 1, 23), ('description', 2, 23)]

    def test_the_table_objects_come_from_the_mask_resources(self):
        device = table_device(ADDRESS, ASSOCIATION)
        device.properties.update({(8, 1): b'\x00\x01', (9, 1): b'\x00\x02', (8, 23, 0): count_of(3),
                                  (9, 23, 0): count_of(4), (8, 23): device.properties[(1, 23)],
                                  (9, 23): device.properties[(2, 23)]})
        device.descriptions.update({(8, 23): description(23, 4, 10), (9, 23): description(23, 20, 10)})
        resources = (table_resource('GroupAddressTable', 8), table_resource('GroupAssociationTable', 9))

        assert tables(device, 0x07B0, *resources) == RawTables('property', ADDRESS, ASSOCIATION)
        assert ('loaded', 8) in device.calls and ('loaded', 9) in device.calls

    def test_the_address_table_must_report_the_object_type_1(self):
        device = table_device(ADDRESS, ASSOCIATION, properties={(1, 1): b'\x00\x02'})

        with pytest.raises(ManagementConnectionError):
            tables(device)

    def test_the_association_table_must_report_the_object_type_2(self):
        device = table_device(ADDRESS, ASSOCIATION, properties={(2, 1): b'\x00\x01'})

        with pytest.raises(ManagementConnectionError):
            tables(device)

    @pytest.mark.parametrize('index', [1, 2])
    def test_a_table_object_that_is_not_loaded_is_refused(self, index):
        device = table_device(ADDRESS, ASSOCIATION, unloaded=(index,))

        with pytest.raises(DeviceNotLoaded):
            tables(device)

    def test_a_missing_type_answer_is_replaced_by_the_matching_description(self):
        device = table_device(ADDRESS, ASSOCIATION, properties={(1, 1): error(), (2, 1): error()})

        assert tables(device) == RawTables('property', ADDRESS, ASSOCIATION)

    def test_a_missing_type_answer_with_a_wrong_description_is_refused(self):
        device = table_device(ADDRESS, ASSOCIATION, address_type=20, properties={(1, 1): error()})

        with pytest.raises(ManagementConnectionError):
            tables(device)

    @pytest.mark.parametrize('key', [(1, 23), (2, 23)])
    def test_a_description_of_another_property_is_refused(self, key):
        device = table_device(ADDRESS, ASSOCIATION)
        device.descriptions[key] = description(22, 4 if key[0] == 1 else 20)

        with pytest.raises(ManagementConnectionError):
            tables(device)

    @pytest.mark.parametrize('address_type, association_type', [(5, 20), (20, 20), (0x45, 20), (4, 21), (4, 4),
                                                               (4, 0), (4, 19)])
    def test_unknown_element_types_are_refused(self, address_type, association_type):
        device = table_device(ADDRESS, ASSOCIATION, address_type=address_type, association_type=association_type)

        with refused(UnsupportedLayout) as caught:
            tables(device)

        assert caught.value.args[0].source == 'Unknown table element types {address_type} and {association_type}.'
        assert caught.value.args[0].values == {'address_type': address_type & 63,
                                               'association_type': association_type & 63}

    def test_the_apdu_size_of_the_device_is_used_for_the_counters_and_the_elements(self):
        device = table_device(ADDRESS, ASSOCIATION, apdu=40)

        tables(device)

        counters = [read for read in device.reads if read[1] == 23]
        assert counters and {read[4] for read in counters} == {40}

    def test_the_apdu_size_is_not_limited_to_15_for_the_master_mask(self):
        device = table_device(ADDRESS, ASSOCIATION, apdu=15)

        tables(device)

        assert {read[4] for read in device.reads if read[1] == 23} == {15}

    def test_the_type_reads_use_the_default_apdu_size(self):
        device = table_device(ADDRESS, ASSOCIATION, apdu=40)

        tables(device)

        assert {read[4] for read in device.reads if read[1] == 1} == {15}

    def test_the_address_table_is_counted_against_its_own_capacity(self):
        device = table_device(ADDRESS, ASSOCIATION, address_max=3, association_max=2)

        assert tables(device) == RawTables('property', ADDRESS, ASSOCIATION)
        assert [read[2] for read in device.reads if read[1] == 23 and read[3] == 1] == [3, 2]

    def test_the_association_table_is_counted_against_its_own_capacity(self):
        device = table_device(ADDRESS[:2], ASSOCIATION, address_max=1, association_max=2)

        assert tables(device) == RawTables('property', ADDRESS[:2], ASSOCIATION)
        assert [read[2] for read in device.reads if read[1] == 23 and read[3] == 1] == [1, 2]

    def test_an_implausible_count_of_the_address_table_reads_the_address_capacity(self):
        device = table_device(ADDRESS + bytes(4), ASSOCIATION, address_max=5,
                              properties={(1, 23, 0): count_of(0xFFFF)})

        assert tables(device) == RawTables('property', ADDRESS, ASSOCIATION)
        assert [read[2] for read in device.reads if read[1] == 23 and read[3] == 1] == [5, 2]

    def test_an_implausible_count_of_the_association_table_reads_the_association_capacity(self):
        device = table_device(ADDRESS, ASSOCIATION + bytes(4), association_max=5,
                              properties={(2, 23, 0): count_of(0xFFFF)})

        assert tables(device) == RawTables('property', ADDRESS, ASSOCIATION)
        assert [read[2] for read in device.reads if read[1] == 23 and read[3] == 1] == [3, 5]

    def test_the_address_answer_is_cut_to_two_bytes_per_counted_element(self):
        device = table_device(ADDRESS, ASSOCIATION,
                              properties={(1, 23): lambda count, start: ADDRESS + b'\x99\x99\x99'})

        assert tables(device).address == ADDRESS

    def test_the_compact_association_elements_are_two_bytes_wide(self):
        device = table_device(ADDRESS, COMPACT + bytes(2), association_type=18, association_max=3,
                              properties={(2, 23, 0): count_of(0xFFFF)})

        assert tables(device) == RawTables('property_compact', ADDRESS, COMPACT)


class TestReadTablesOfTheMediaMasks:
    @pytest.mark.parametrize('mask', MEDIA_MASKS, ids=hex)
    def test_the_counted_elements_are_read_with_a_cross_check_of_the_counter(self, mask):
        device = table_device(ADDRESS, ASSOCIATION)

        result = tables(device, mask)

        assert result == RawTables('property', ADDRESS, ASSOCIATION)
        assert [read for read in device.reads if read[1] == 23] == [
            (1, 23, 1, 0, 15), (1, 23, 3, 1, 15), (1, 23, 1, 0, 15),
            (2, 23, 1, 0, 15), (2, 23, 2, 1, 15), (2, 23, 1, 0, 15)]

    @pytest.mark.parametrize('apdu, used', [(50, 15), (15, 15), (10, 10), (1, 1)])
    def test_the_apdu_size_is_limited_to_15(self, apdu, used):
        device = table_device(ADDRESS, ASSOCIATION, apdu=apdu)

        tables(device, 0x17B0)

        assert {read[4] for read in device.reads if read[1] == 23} == {used}

    @pytest.mark.parametrize('apdu, used', [(50, 50), (10, 10)])
    def test_the_master_mask_keeps_the_apdu_size_of_the_device(self, apdu, used):
        device = table_device(ADDRESS, ASSOCIATION, apdu=apdu)

        tables(device, 0x07B0)

        assert {read[4] for read in device.reads if read[1] == 23} == {used}

    def test_a_missing_type_answer_is_not_replaced_by_a_description(self):
        device = table_device(ADDRESS, ASSOCIATION, properties={(1, 1): error()})

        with pytest.raises(ManagementConnectionError):
            tables(device, 0x17B0)

        assert ('description', 1, 23) not in device.calls

    def test_the_compact_association_layout_is_refused(self):
        device = table_device(ADDRESS, COMPACT, association_type=18)

        assert refusal(device, 0x17B0) == 'Compact tables are allowed only for the assigned 07B0 devices.'

    def test_unknown_element_types_are_refused_before_the_compact_layout_check(self):
        device = table_device(ADDRESS, ASSOCIATION, association_type=21)

        assert refusal(device, 0x17B0) == 'Unknown table element types {address_type} and {association_type}.'

    @pytest.mark.parametrize('mask', MEDIA_MASKS, ids=hex)
    def test_the_type_checks_and_load_states_apply_too(self, mask):
        assert tables(table_device(ADDRESS, ASSOCIATION), mask)
        with pytest.raises(DeviceNotLoaded):
            tables(table_device(ADDRESS, ASSOCIATION, unloaded=(2,)), mask)
        with pytest.raises(ManagementConnectionError):
            tables(table_device(ADDRESS, ASSOCIATION, properties={(2, 1): b'\x00\x01'}), mask)

    def test_empty_tables_read_no_elements(self):
        device = table_device(b'', b'')

        assert tables(device, 0x17B0) == RawTables('property', b'', b'')
        assert [read[3] for read in device.reads if read[1] == 23] == [0, 0, 0, 0]

    def test_one_table_may_be_empty_while_the_other_is_not(self):
        assert tables(table_device(b'', ASSOCIATION), 0x17B0) == RawTables('property', b'', ASSOCIATION)
        assert tables(table_device(ADDRESS, b''), 0x17B0) == RawTables('property', ADDRESS, b'')

    @pytest.mark.parametrize('width', [2, 4])
    def test_a_counter_of_two_or_four_bytes_is_accepted(self, width):
        device = table_device(ADDRESS, ASSOCIATION, count_width=width)

        assert tables(device, 0x17B0) == RawTables('property', ADDRESS, ASSOCIATION)

    @pytest.mark.parametrize('width', [1, 3, 5])
    def test_a_counter_of_another_length_is_refused(self, width):
        device = table_device(ADDRESS, ASSOCIATION, properties={(1, 23, 0): bytes(width)})

        assert refusal(device, 0x17B0) == COUNTER

    @pytest.mark.parametrize('key, count, limit', [(1, 4, 3), (2, 3, 2), (1, 11, 10)])
    def test_a_counter_above_the_described_capacity_is_refused(self, key, count, limit):
        device = table_device(ADDRESS, ASSOCIATION, address_max=3, association_max=2,
                              properties={(key, 23, 0): count_of(count)})
        device.descriptions[(key, 23)] = description(23, 4 if key == 1 else 20, limit)

        assert refusal(device, 0x17B0) == COUNTER

    def test_a_counter_at_the_described_capacity_is_accepted(self):
        device = table_device(ADDRESS, ASSOCIATION, address_max=3, association_max=2)

        assert tables(device, 0x17B0) == RawTables('property', ADDRESS, ASSOCIATION)

    def test_the_capacity_of_the_second_table_is_its_own(self):
        device = table_device(ADDRESS, ASSOCIATION, address_max=3, association_max=1)

        assert refusal(device, 0x17B0) == COUNTER

    def test_the_counter_is_limited_to_4095(self):
        big = count_of(4096)
        device = table_device(ADDRESS, ASSOCIATION, address_max=60000, properties={(1, 23, 0): big})

        assert refusal(device, 0x17B0) == COUNTER

    def test_a_counter_of_4095_is_accepted(self):
        data = bytes(4095 * 2)
        device = table_device(data, ASSOCIATION, address_max=60000)

        assert tables(device, 0x17B0).address == data

    def test_the_counter_is_read_big_endian(self):
        device = table_device(ADDRESS, ASSOCIATION, address_max=10, properties={(1, 23, 0): b'\x03\x00'})

        assert refusal(device, 0x17B0) == COUNTER

    def test_an_answer_of_the_wrong_length_is_refused(self):
        device = table_device(ADDRESS, ASSOCIATION, properties={(1, 23): lambda count, start: ADDRESS[:4]})

        with refused(UnsupportedLayout) as caught:
            tables(device, 0x17B0)

        assert caught.value.args[0].source == 'Answer length {length} instead of {size}.'

    def test_the_second_table_is_checked_against_its_own_element_width(self):
        device = table_device(ADDRESS, ASSOCIATION, properties={(2, 23): lambda count, start: ASSOCIATION[:6]})

        with refused(UnsupportedLayout) as caught:
            tables(device, 0x17B0)

        assert caught.value.args[0].source == 'Answer length {length} instead of {size}.'

    @pytest.mark.parametrize('key', [1, 2])
    def test_a_counter_that_changes_while_reading_is_refused(self, key):
        device = table_device(ADDRESS, ASSOCIATION,
                              properties={(key, 23, 0): [count_of(3 if key == 1 else 2), count_of(1)]})

        assert refusal(device, 0x17B0) == 'The table counter changed during reading.'

    def test_the_counter_check_of_an_empty_table_is_not_skipped(self):
        device = table_device(b'', ASSOCIATION, properties={(1, 23, 0): [count_of(0), count_of(1)]})

        assert refusal(device, 0x17B0) == 'The table counter changed during reading.'
