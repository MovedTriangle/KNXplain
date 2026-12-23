"""The editable table image: group address text, links, byte exact serialization and added links."""
import dataclasses

import pytest

from configuration.conftest import refused
from downloads.ids import safe_id
from knxplain.devices.table_image import (FREE_SLOT, TableError, TableImage, add_links, format_group_address,
                                          is_free_slot, parse_group_address, serialize)


def image(addresses=(0x0801, 0x0805), associations=((1, 3), (2, 4)), layout='property', own=None):
    return TableImage(layout, own, tuple(addresses), tuple(associations))


class TestFreeSlot:
    def test_the_free_slot_index_is_0xfe(self):
        assert FREE_SLOT == 0xFE

    @pytest.mark.parametrize('tsap, count, free', [
        (0xFE, 0, True), (0xFE, 2, True), (0xFE, 0xFD, True),
        (0xFE, 0xFE, False), (0xFE, 0xFF, False), (0xFE, 300, False),
        (1, 0, False), (0, 0, False), (0xFD, 0, False), (0xFF, 0, False),
    ])
    def test_only_index_0xfe_beyond_the_address_count_is_free(self, tsap, count, free):
        assert is_free_slot(tsap, count) is free


class TestParseGroupAddress:
    @pytest.mark.parametrize('text, raw', [
        ('0/0/0', 0), ('0/0/1', 1), ('0/1/0', 0x100), ('1/0/0', 0x800), ('1/2/3', 0x0A03),
        ('0/0/255', 0xFF), ('0/7/0', 0x700), ('31/0/0', 0xF800), ('31/7/255', 0xFFFF),
    ])
    def test_main_middle_and_sub_fill_5_3_and_8_bits(self, text, raw):
        assert parse_group_address(text) == raw

    @pytest.mark.parametrize('text', [
        '32/0/0', '0/8/0', '0/0/256', '-1/0/0', '0/-1/0', '0/0/-1', '1/2', '1', '', '1/2/3/4', 'a/b/c', '1//2',
        '1.2.3', '1/2/x',
    ], ids=safe_id)
    def test_a_text_that_is_no_group_address_is_refused_with_a_translated_text(self, text):
        with refused(TableError):
            parse_group_address(text)

    @pytest.mark.parametrize('text', ['1/2', 'a/b/c', '32/0/0', '0/0/256', '-1/0/0'], ids=safe_id)
    def test_the_refusal_names_the_text(self, text):
        with refused(TableError) as caught:
            parse_group_address(text)
        assert caught.value.args[0].values == {'address': text}

    @pytest.mark.parametrize('raw', [0, 1, 0xFF, 0x100, 0x800, 0x0A03, 0xF800, 0xFFFF])
    def test_formatting_and_parsing_are_inverse(self, raw):
        assert parse_group_address(format_group_address(raw)) == raw

    @pytest.mark.parametrize('raw, text', [(0x0A05, '1/2/5'), (0xFFFF, '31/7/255'), (0x0100, '0/1/0'),
                                            (0x0001, '0/0/1')])
    def test_a_raw_address_is_written_as_main_middle_sub(self, raw, text):
        assert format_group_address(raw) == text


class TestLinks:
    def test_a_link_pairs_the_object_with_the_address_of_its_index(self):
        links = image((0x0801, 0x0802), ((1, 5), (2, 6))).links()
        assert links == frozenset({(5, 0x0801), (6, 0x0802)})

    def test_the_last_index_is_valid(self):
        assert image((0x0801, 0x0802), ((2, 5),)).links() == frozenset({(5, 0x0802)})

    def test_a_reserved_slot_without_address_links_nothing(self):
        assert image((0x0801,), ((FREE_SLOT, 9), (1, 5))).links() == frozenset({(5, 0x0801)})

    def test_index_0xfe_is_a_real_index_when_the_table_holds_that_many_addresses(self):
        full = image(tuple(range(0x800, 0x800 + 0xFE)), ((0xFE, 3),))
        assert full.links() == frozenset({(3, 0x800 + 0xFD)})

    @pytest.mark.parametrize('index', [0, 3, 0xFD, 0xFF, -1])
    def test_an_index_outside_the_table_is_refused_with_a_translated_text(self, index):
        with refused(TableError):
            image((0x0801, 0x0802), ((index, 5),)).links()

    def test_the_refusal_names_the_index_and_the_size_of_the_table(self):
        with refused(TableError) as caught:
            image((0x0801, 0x0802), ((7, 5),)).links()
        assert caught.value.args[0].values == {'index': 7, 'size': 2}

    def test_without_associations_there_are_no_links(self):
        assert image((0x0801,), ()).links() == frozenset()


class TestSerialize:
    def test_a_memory_layout_has_a_count_byte_and_the_own_address_first(self):
        raw = serialize(image((0x0801, 0x0802), ((1, 0), (2, 2)), 'memory', own=0x1105))
        assert raw == (bytes.fromhex('03' '1105' '0801' '0802'), bytes.fromhex('02' '0100' '0202'))

    def test_the_property_layout_has_2_plus_2_byte_associations(self):
        raw = serialize(image((0x0801, 0x0802), ((1, 3), (2, 4)), 'property'))
        assert raw == (bytes.fromhex('0801' '0802'), bytes.fromhex('0001' '0003' '0002' '0004'))

    def test_the_compact_layout_has_1_plus_1_byte_associations(self):
        raw = serialize(image((0x0801, 0x0802), ((1, 3), (2, 4)), 'property_compact'))
        assert raw == (bytes.fromhex('0801' '0802'), bytes.fromhex('01' '03' '02' '04'))

    def test_an_empty_memory_image_holds_only_the_own_address(self):
        assert serialize(image((), (), 'memory', own=0x1105)) == (bytes.fromhex('01' '1105'), bytes.fromhex('00'))

    def test_an_unknown_layout_is_refused_with_a_translated_text_that_names_it(self):
        with refused(TableError) as caught:
            serialize(image(layout='tape'))
        assert caught.value.args[0].values == {'layout': repr('tape')}

    def test_a_memory_image_without_own_address_is_refused(self):
        with refused(TableError):
            serialize(image((0x0801,), ((1, 0),), 'memory', own=None))

    def test_255_addresses_and_the_own_address_do_not_fit_the_count_byte(self):
        with refused(TableError):
            serialize(image(tuple(range(0x800, 0x800 + 255)), (), 'memory', own=0x1105))

    def test_256_associations_do_not_fit_the_count_byte(self):
        with refused(TableError):
            serialize(image((0x0801,), tuple((1, 0) for _ in range(256)), 'memory', own=0x1105))

    def test_a_memory_table_at_the_limit_of_the_count_fields_is_written(self):
        entries = tuple(range(0x800, 0x800 + 254))
        pairs = tuple((1, 0) for _ in range(255))
        address, association = serialize(image(entries, pairs, 'memory', own=0x1105))
        assert address[0] == 255 and len(address) == 1 + 2 * 255
        assert association[0] == 255 and len(association) == 1 + 2 * 255

    def test_the_index_and_the_object_number_255_fit_a_memory_table(self):
        assert serialize(image((0x0801,), ((255, 255),), 'memory', own=0x1105))[1] == bytes([1, 255, 255])

    def test_the_object_number_256_does_not_fit_a_memory_table(self):
        with refused(TableError):
            serialize(image((0x0801,), ((1, 256),), 'memory', own=0x1105))

    def test_the_index_256_does_not_fit_a_memory_table(self):
        with refused(TableError):
            serialize(image((0x0801,), ((256, 1),), 'memory', own=0x1105))

    @pytest.mark.parametrize('pair', [(256, 1), (1, 256)])
    def test_a_compact_table_beyond_one_byte_is_refused(self, pair):
        with refused(TableError):
            serialize(image((0x0801,), (pair,), 'property_compact'))

    def test_a_compact_table_takes_255_in_both_fields(self):
        assert serialize(image((0x0801,), ((255, 255),), 'property_compact'))[1] == b'\xff\xff'

    def test_the_property_layout_takes_values_above_255(self):
        assert serialize(image((0x0801,), ((256, 300),), 'property'))[1] == bytes.fromhex('0100' '012c')


class TestAddLinks:
    def test_a_new_link_on_a_new_address_renumbers_the_indices(self):
        result = add_links(image(), [(5, 0x0803)])
        assert result.addresses == (0x0801, 0x0803, 0x0805)
        assert result.associations == ((1, 3), (3, 4), (2, 5))

    def test_the_result_keeps_the_links_it_had_and_adds_the_new_ones(self):
        before = image()
        result = add_links(before, [(5, 0x0803), (6, 0x0801)])
        assert result.links() == before.links() | {(5, 0x0803), (6, 0x0801)}

    def test_a_link_that_exists_changes_nothing(self):
        assert add_links(image(), [(3, 0x0801)]) == image()

    def test_a_pair_given_twice_is_added_once(self):
        assert add_links(image(), [(5, 0x0803), (5, 0x0803)]).associations == ((1, 3), (3, 4), (2, 5))

    def test_the_same_object_on_another_address_is_a_new_link(self):
        result = add_links(image(), [(3, 0x0805)])
        assert result.associations == ((1, 3), (2, 3), (2, 4))

    def test_without_additions_the_image_is_the_same(self):
        assert add_links(image(), []) == image()

    def test_an_address_that_exists_keeps_its_place_and_is_reused(self):
        result = add_links(image(), [(7, 0x0805)])
        assert result.addresses == (0x0801, 0x0805) and result.associations == ((1, 3), (2, 4), (2, 7))

    def test_an_address_without_a_link_stays_in_the_table(self):
        result = add_links(image((0x0801, 0x0900), ((1, 3),)), [(4, 0x0803)])
        assert result.addresses == (0x0801, 0x0803, 0x0900)
        assert result.associations == ((1, 3), (2, 4))

    def test_associations_are_sorted_by_object_number(self):
        result = add_links(image((0x0801, 0x0802), ((1, 9), (2, 2))), [(5, 0x0801)])
        assert result.associations == ((2, 2), (1, 5), (1, 9))

    def test_links_of_one_object_keep_their_given_order(self):
        result = add_links(image((0x0801,), ((1, 3),)), [(3, 0x0805), (3, 0x0803)])
        assert result.addresses == (0x0801, 0x0803, 0x0805)
        assert result.associations == ((1, 3), (3, 3), (2, 3))

    def test_existing_links_of_one_object_stay_before_the_new_ones(self):
        result = add_links(image((0x0805,), ((1, 3),)), [(3, 0x0801)])
        assert result.associations == ((2, 3), (1, 3))

    def test_a_table_without_addresses_takes_the_first_link(self):
        assert add_links(image((), ()), [(2, 0x0801)]) == image((0x0801,), ((1, 2),))

    def test_layout_and_own_address_stay(self):
        result = add_links(image((0x0801,), ((1, 0),), 'memory', own=0x1105), [(1, 0x0802)])
        assert (result.layout, result.own_address) == ('memory', 0x1105)

    def test_the_addresses_are_a_tuple_and_the_associations_a_tuple_of_pairs(self):
        result = add_links(image(), iter([(5, 0x0803)]))
        assert isinstance(result.addresses, tuple) and isinstance(result.associations, tuple)
        assert all(isinstance(pair, tuple) for pair in result.associations)

    def test_an_association_that_points_outside_the_table_is_refused_with_a_translated_text(self):
        with refused(TableError):
            add_links(image((0x0801,), ((5, 3),)), [(1, 0x0802)])

    def test_the_serialized_result_decodes_to_the_same_links(self):
        from knxplain.devices.table_data import RawTables
        result = add_links(image((0x0801,), ((1, 3),), 'property'), [(4, 0x0802)])
        address, association = serialize(result)
        assert RawTables('property', address, association).image() == result


class TestTableImage:
    def test_the_image_cannot_be_changed(self):
        with pytest.raises(dataclasses.FrozenInstanceError):
            image().layout = 'memory'

    def test_the_table_error_is_a_value_error(self):
        assert issubclass(TableError, ValueError)
