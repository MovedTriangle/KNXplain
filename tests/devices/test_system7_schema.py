"""The memory table schema of System 7: constants, table sizes, decoding and serializing."""
import pytest

from configuration.conftest import refused
from downloads.ids import safe_id
from knxplain.devices.masks.system7 import schema
from knxplain.devices.table_image import TableError, TableImage
from knxplain.devices.tables import DeviceTables

OWN = 0x1101  # 1.1.1
GROUP_1, GROUP_2 = 0x0801, 0x1002  # 1/0/1 and 2/0/2


def table(*words):
    return bytes([len(words)]) + b''.join(word.to_bytes(2, 'big') for word in words)


def associations(*pairs):
    return bytes([len(pairs)]) + bytes(byte for pair in pairs for byte in pair)


class TestConstants:
    def test_the_schema_declares_the_management_model_medium_and_object_types_of_system_7(self):
        assert schema.MANAGEMENT_MODEL == 'BimM112'
        assert schema.MEDIUM == 'MT-0'
        assert schema.APPLICATION_OBJECTS == (3,)
        assert schema.TABLE_LAYOUTS == frozenset({'memory'})

    def test_the_declared_masks_are_the_masks_of_the_definition_inventory(self):
        assert schema.DECLARED_MASKS == {0x0700, 0x0701, 0x0705, 0x1900, 0x2705, 0x5705}
        assert schema.READ_MASKS == schema.DECLARED_MASKS


class TestTableSizes:
    @pytest.mark.parametrize(('count', 'size'), [(0, 1), (1, 3), (2, 5), (255, 511)])
    def test_an_address_table_holds_its_count_byte_and_two_bytes_per_entry(self, count, size):
        assert schema.address_table_size(count) == size

    @pytest.mark.parametrize(('count', 'size'), [(0, 1), (1, 3), (7, 15), (255, 511)])
    def test_an_association_table_holds_its_count_byte_and_two_bytes_per_pair(self, count, size):
        assert schema.association_table_size(count) == size


class TestParseMemoryTables:
    def test_the_first_address_is_the_device_and_the_others_are_group_addresses(self):
        result = schema.parse_memory_tables(table(OWN, GROUP_1, GROUP_2), associations((1, 5), (2, 6)))

        assert result == DeviceTables('1.1.1', ('1/0/1', '2/0/2'), frozenset({(5, '1/0/1'), (6, '2/0/2')}))

    def test_an_association_with_an_unknown_address_index_links_nothing(self):
        result = schema.parse_memory_tables(table(OWN, GROUP_1), associations((0, 5), (1, 6), (2, 7)))

        assert result.links == frozenset({(6, '1/0/1')})

    def test_the_first_address_index_is_one(self):
        result = schema.parse_memory_tables(table(OWN, GROUP_1, GROUP_2), associations((2, 9)))

        assert result.links == frozenset({(9, '2/0/2')})

    def test_a_table_without_entries_has_no_own_address(self):
        result = schema.parse_memory_tables(bytes([0]), associations())

        assert result == DeviceTables(None, (), frozenset())

    def test_bytes_after_the_counted_entries_are_ignored(self):
        result = schema.parse_memory_tables(table(OWN, GROUP_1) + b'\xff\xff\xff\xff',
                                            associations((1, 5)) + b'\x01\x01')

        assert result == DeviceTables('1.1.1', ('1/0/1',), frozenset({(5, '1/0/1')}))

    def test_the_pairs_of_the_association_table_do_not_overlap(self):
        result = schema.parse_memory_tables(table(OWN, GROUP_1, GROUP_2), associations((1, 2), (1, 3)))

        assert result.links == frozenset({(2, '1/0/1'), (3, '1/0/1')})

    def test_a_table_shorter_than_its_count_decodes_the_entries_that_exist(self):
        result = schema.parse_memory_tables(bytes([5]) + OWN.to_bytes(2, 'big') + GROUP_1.to_bytes(2, 'big'),
                                            bytes([3, 1, 5, 1, 6]))

        assert result == DeviceTables('1.1.1', ('1/0/1',), frozenset({(5, '1/0/1'), (6, '1/0/1')}))

    def test_a_dangling_last_byte_of_the_association_table_is_dropped(self):
        result = schema.parse_memory_tables(table(OWN, GROUP_1), bytes([2, 1, 5, 1]))

        assert result.links == frozenset({(5, '1/0/1')})

    def test_a_dangling_last_byte_of_the_address_table_is_dropped(self):
        result = schema.parse_memory_tables(bytes([2]) + OWN.to_bytes(2, 'big') + b'\x08', associations())

        assert result == DeviceTables('1.1.1', (), frozenset())


class TestParseMemoryImage:
    def test_the_image_keeps_the_raw_words_and_pairs(self):
        image = schema.parse_memory_image(table(OWN, GROUP_1, GROUP_2), associations((1, 5), (2, 6)))

        assert image == TableImage('memory', OWN, (GROUP_1, GROUP_2), ((1, 5), (2, 6)))

    def test_a_table_without_entries_has_no_own_address(self):
        assert schema.parse_memory_image(bytes([0]), associations()) == TableImage('memory', None, (), ())

    def test_bytes_after_the_counted_entries_are_ignored(self):
        image = schema.parse_memory_image(table(OWN, GROUP_1) + b'\xff\xff\xff\xff',
                                          associations((1, 5), (2, 6)) + b'\x09\x09\x08\x08')

        assert image == TableImage('memory', OWN, (GROUP_1,), ((1, 5), (2, 6)))

    def test_a_dangling_last_byte_of_the_association_table_is_dropped(self):
        image = schema.parse_memory_image(table(OWN), bytes([2, 1, 5, 7]))

        assert image.associations == ((1, 5),)

    def test_an_association_table_shorter_than_its_count_keeps_the_pairs_that_exist(self):
        image = schema.parse_memory_image(table(OWN), bytes([9, 1, 5, 2, 6]))

        assert image.associations == ((1, 5), (2, 6))

    def test_a_dangling_last_byte_of_the_address_table_is_dropped(self):
        image = schema.parse_memory_image(bytes([3]) + OWN.to_bytes(2, 'big') + b'\x08', associations())

        assert image.own_address == OWN
        assert image.addresses == ()


class TestSerializeTables:
    def test_the_device_address_comes_first_and_both_tables_start_with_their_count(self):
        image = TableImage('memory', OWN, (GROUP_1, GROUP_2), ((1, 5), (2, 6)))

        assert schema.serialize_tables(image) == (table(OWN, GROUP_1, GROUP_2), associations((1, 5), (2, 6)))

    def test_a_serialized_image_decodes_to_the_same_image(self):
        image = TableImage('memory', OWN, (GROUP_1,), ((1, 255),))

        assert schema.parse_memory_image(*schema.serialize_tables(image)) == image

    def test_an_empty_image_holds_only_the_own_address(self):
        assert schema.serialize_tables(TableImage('memory', OWN, (), ())) == (table(OWN), associations())

    def test_a_table_without_an_own_address_is_refused(self):
        with refused(TableError):
            schema.serialize_tables(TableImage('memory', None, (GROUP_1,), ()))

    def test_the_own_address_zero_is_a_valid_address(self):
        assert schema.serialize_tables(TableImage('memory', 0, (), ()))[0] == b'\x01\x00\x00'

    def test_254_group_addresses_with_the_own_address_fit_the_count_byte(self):
        addresses, _ = schema.serialize_tables(TableImage('memory', OWN, (GROUP_1,) * 254, ()))

        assert addresses[0] == 255
        assert len(addresses) == 511

    def test_255_group_addresses_with_the_own_address_do_not_fit_the_count_byte(self):
        with refused(TableError):
            schema.serialize_tables(TableImage('memory', OWN, (GROUP_1,) * 255, ()))

    def test_255_associations_fit_the_count_byte(self):
        _, serialized = schema.serialize_tables(TableImage('memory', OWN, (GROUP_1,), ((1, 5),) * 255))

        assert serialized[0] == 255
        assert len(serialized) == 511

    def test_256_associations_do_not_fit_the_count_byte(self):
        with refused(TableError):
            schema.serialize_tables(TableImage('memory', OWN, (GROUP_1,), ((1, 5),) * 256))

    @pytest.mark.parametrize('pair', [(256, 5), (1, 256), (300, 300)], ids=safe_id)
    def test_an_association_field_above_255_is_refused(self, pair):
        with refused(TableError):
            schema.serialize_tables(TableImage('memory', OWN, (GROUP_1,), (pair,)))

    def test_the_largest_association_fields_are_accepted(self):
        _, serialized = schema.serialize_tables(TableImage('memory', OWN, (GROUP_1,), ((255, 255),)))

        assert serialized == bytes([1, 255, 255])

    def test_the_largest_object_number_constant_is_255(self):
        assert schema.MAX_MEMORY_OBJECT_NUMBER == 255
