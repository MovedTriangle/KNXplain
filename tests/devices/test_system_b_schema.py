"""System B table layouts: decoding of the property elements, the editable image and its byte exact serialization."""
import pytest

from configuration.conftest import refused
from devices.mask_master import isolated_masks  # noqa: F401
from downloads.ids import safe_id
from knxplain.devices.masks.system_b import schema
from knxplain.devices.masks.system_b.schema import (parse_compact_property_image, parse_compact_property_tables,
                                                    parse_property_image, parse_property_tables, serialize_tables)
from knxplain.devices.table_data import RawTables
from knxplain.devices.table_image import TableError, TableImage
from knxplain.devices.tables import DeviceTables

# 1/2/3, 3/5/42 and 31/7/255 as raw group addresses
ADDRESSES = bytes.fromhex('0a03' '1d2a' 'ffff')


def words(*values):
    return b''.join(value.to_bytes(2, 'big') for value in values)


def pairs(*values):
    return b''.join(bytes(pair) for pair in values)


class TestDeclarations:
    def test_the_family_declares_the_masks_of_its_definitions(self):
        assert schema.DECLARED_MASKS == {0x07B0, 0x17B0, 0x27B0, 0x2920, 0x57B0}
        assert schema.READ_MASKS == schema.DECLARED_MASKS

    def test_the_family_declares_its_model_medium_and_layouts(self):
        assert schema.MANAGEMENT_MODEL == 'SystemB'
        assert schema.MEDIUM == 'MT-0'
        assert schema.APPLICATION_OBJECTS == (4,)
        assert schema.TABLE_LAYOUTS == frozenset({'property', 'property_compact'})


class TestParsePropertyTables:
    def test_addresses_and_links_are_decoded(self):
        tables = parse_property_tables(ADDRESSES, words(1, 5, 3, 6))

        assert tables == DeviceTables(None, ('1/2/3', '3/5/42', '31/7/255'),
                                      frozenset({(5, '1/2/3'), (6, '31/7/255')}))

    def test_an_association_that_points_outside_the_address_list_links_nothing(self):
        tables = parse_property_tables(ADDRESSES, words(0, 1, 4, 2, 2, 3))

        assert tables.links == frozenset({(3, '3/5/42')})

    def test_the_first_address_has_index_1_and_the_last_one_has_the_count(self):
        tables = parse_property_tables(ADDRESSES, words(1, 10, 3, 11))

        assert tables.links == frozenset({(10, '1/2/3'), (11, '31/7/255')})

    def test_a_dangling_association_word_is_dropped(self):
        tables = parse_property_tables(ADDRESSES, words(1, 5, 2))

        assert tables.links == frozenset({(5, '1/2/3')})

    def test_a_dangling_address_byte_is_dropped(self):
        tables = parse_property_tables(ADDRESSES[:5], b'')

        assert tables.group_addresses == ('1/2/3', '3/5/42')

    def test_empty_tables_are_decoded(self):
        assert parse_property_tables(b'', b'') == DeviceTables(None, (), frozenset())

    def test_the_group_address_is_formatted_from_the_bit_fields(self):
        assert parse_property_tables(words(0, 0x0801, 0x0101, 0x00FF), b'').group_addresses == (
            '0/0/0', '1/0/1', '0/1/1', '0/0/255')

    def test_the_raw_tables_decode_through_this_layout(self):
        tables = RawTables('property', ADDRESSES, words(2, 7)).decode()

        assert tables.links == frozenset({(7, '3/5/42')})


class TestParseCompactPropertyTables:
    def test_one_byte_associations_are_decoded(self):
        tables = parse_compact_property_tables(ADDRESSES, pairs((1, 5), (3, 6)))

        assert tables == DeviceTables(None, ('1/2/3', '3/5/42', '31/7/255'),
                                      frozenset({(5, '1/2/3'), (6, '31/7/255')}))

    def test_the_first_byte_is_the_address_index_and_the_second_the_object(self):
        assert parse_compact_property_tables(ADDRESSES, bytes((2, 9))).links == frozenset({(9, '3/5/42')})

    @pytest.mark.parametrize('association', [pairs((0, 5)), pairs((4, 5)), pairs((255, 5))], ids=safe_id)
    def test_an_index_outside_the_address_list_links_nothing(self, association):
        assert parse_compact_property_tables(ADDRESSES, association).links == frozenset()

    @pytest.mark.parametrize('association', [b'', b'\x01'], ids=safe_id)
    def test_less_than_one_pair_gives_no_link(self, association):
        assert parse_compact_property_tables(ADDRESSES, association).links == frozenset()

    def test_a_dangling_association_byte_is_dropped(self):
        tables = parse_compact_property_tables(ADDRESSES, bytes((1, 5, 2)))

        assert tables.links == frozenset({(5, '1/2/3')})

    def test_the_second_pair_starts_at_byte_2(self):
        tables = parse_compact_property_tables(ADDRESSES, bytes((1, 5, 2, 6, 3, 7)))

        assert tables.links == frozenset({(5, '1/2/3'), (6, '3/5/42'), (7, '31/7/255')})

    def test_the_pairs_do_not_overlap(self):
        tables = parse_compact_property_tables(ADDRESSES, bytes((1, 2, 1, 3)))

        assert tables.links == frozenset({(2, '1/2/3'), (3, '1/2/3')})

    def test_the_raw_tables_decode_through_the_compact_layout(self):
        assert RawTables('property_compact', ADDRESSES, bytes((3, 8))).decode().links == frozenset(
            {(8, '31/7/255')})


class TestParseImages:
    def test_the_property_image_keeps_the_raw_words(self):
        image = parse_property_image(ADDRESSES, words(1, 5, 3, 6))

        assert image == TableImage('property', None, (0x0A03, 0x1D2A, 0xFFFF), ((1, 5), (3, 6)))

    def test_the_property_image_drops_a_dangling_association_word(self):
        assert parse_property_image(ADDRESSES, words(1, 5, 2)).associations == ((1, 5),)

    def test_the_property_image_of_empty_tables_is_empty(self):
        assert parse_property_image(b'', b'') == TableImage('property', None, (), ())

    def test_the_compact_image_keeps_the_raw_bytes_as_pairs(self):
        image = parse_compact_property_image(ADDRESSES, bytes((1, 5, 3, 6)))

        assert image == TableImage('property_compact', None, (0x0A03, 0x1D2A, 0xFFFF), ((1, 5), (3, 6)))

    @pytest.mark.parametrize('association, expected', [(b'', ()), (b'\x01', ()), (bytes((1, 2, 3)), ((1, 2),)),
                                                       (bytes((1, 2, 3, 4)), ((1, 2), (3, 4)))], ids=safe_id)
    def test_the_compact_image_pairs_whole_pairs_only(self, association, expected):
        assert parse_compact_property_image(ADDRESSES, association).associations == expected

    def test_the_raw_tables_build_their_image_by_their_layout(self):
        assert RawTables('property', ADDRESSES, words(1, 5)).image().layout == 'property'
        assert RawTables('property_compact', ADDRESSES, bytes((1, 5))).image().layout == 'property_compact'


class TestSerializeTables:
    def test_the_property_layout_writes_two_byte_fields(self):
        image = TableImage('property', None, (0x0A03, 0x1D2A), ((1, 5), (300, 700)))

        assert serialize_tables(image) == (bytes.fromhex('0a03' '1d2a'), words(1, 5, 300, 700))

    def test_the_compact_layout_writes_one_byte_association_fields(self):
        image = TableImage('property_compact', None, (0x0A03, 0x1D2A), ((1, 5), (2, 255)))

        assert serialize_tables(image) == (bytes.fromhex('0a03' '1d2a'), bytes((1, 5, 2, 255)))

    @pytest.mark.parametrize('association', [((256, 1),), ((1, 256),), ((1, 1), (2, 300))], ids=safe_id)
    def test_the_compact_layout_refuses_values_that_need_two_bytes(self, association):
        with refused(TableError):
            serialize_tables(TableImage('property_compact', None, (1,), association))

    def test_the_compact_layout_accepts_the_largest_byte_values(self):
        assert serialize_tables(TableImage('property_compact', None, (), ((255, 255),))) == (b'', b'\xff\xff')

    def test_empty_images_give_empty_bytes(self):
        assert serialize_tables(TableImage('property', None, (), ())) == (b'', b'')
        assert serialize_tables(TableImage('property_compact', None, (), ())) == (b'', b'')

    def test_a_layout_of_another_schema_is_not_serialized_here(self):
        assert serialize_tables(TableImage('memory', None, (), ())) is None

    @pytest.mark.parametrize('layout, address, association', [
        ('property', ADDRESSES, words(1, 5, 3, 6)), ('property_compact', ADDRESSES, bytes((1, 5, 3, 6)))],
        ids=safe_id)
    def test_a_decoded_image_serializes_to_the_same_bytes(self, layout, address, association):
        image = RawTables(layout, address, association).image()

        assert serialize_tables(image) == (address, association)
