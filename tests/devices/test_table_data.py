"""Raw tables keep their layout and decode or parse with the schema of that layout."""
import dataclasses

import pytest

from configuration.conftest import refused
from knxplain.devices.masks.errors import UnsupportedLayout
from knxplain.devices.table_data import RawTables
from knxplain.devices.table_image import TableImage
from knxplain.devices.tables import DeviceTables

# 1.1.5 as own address, then the group addresses 1/0/1 and 1/0/2
MEMORY_ADDRESSES = bytes.fromhex('03' '1105' '0801' '0802')
MEMORY_ASSOCIATIONS = bytes.fromhex('02' '0100' '0202')
PROPERTY_ADDRESSES = bytes.fromhex('0801' '0802')
PROPERTY_ASSOCIATIONS = bytes.fromhex('0001' '0003' '0002' '0004')
COMPACT_ASSOCIATIONS = bytes.fromhex('01' '03' '02' '04')


class TestLayout:
    @pytest.mark.parametrize('layout', ['memory', 'property', 'property_compact'])
    def test_the_three_known_layouts_are_accepted(self, layout):
        assert RawTables(layout, b'', b'').layout == layout

    @pytest.mark.parametrize('layout', ['', 'Memory', 'tape', None, 'property ', 'compact'])
    def test_another_layout_is_refused_with_a_translated_text_that_names_it(self, layout):
        with refused(UnsupportedLayout) as caught:
            RawTables(layout, b'', b'')
        assert caught.value.args[0].values == {'layout': repr(layout)}

    @pytest.mark.parametrize('layout', ['property', 'property_compact'])
    def test_a_group_responder_bit_exists_only_in_memory_tables(self, layout):
        with refused(UnsupportedLayout):
            RawTables(layout, b'', b'', pl=True)

    def test_memory_tables_may_have_group_responders(self):
        assert RawTables('memory', b'', b'', pl=True).pl is True

    def test_the_locations_and_the_responder_flag_default_to_none_and_false(self):
        tables = RawTables('memory', b'', b'')
        assert (tables.address_location, tables.association_location, tables.pl) == (None, None, False)

    def test_the_tables_cannot_be_changed(self):
        with pytest.raises(dataclasses.FrozenInstanceError):
            RawTables('memory', b'', b'').pl = True


class TestDecode:
    def test_memory_tables_name_the_own_address_and_resolve_the_links(self):
        decoded = RawTables('memory', MEMORY_ADDRESSES, MEMORY_ASSOCIATIONS).decode()
        assert decoded == DeviceTables('1.1.5', ('1/0/1', '1/0/2'), frozenset({(0, '1/0/1'), (2, '1/0/2')}))

    def test_property_tables_have_no_own_address(self):
        decoded = RawTables('property', PROPERTY_ADDRESSES, PROPERTY_ASSOCIATIONS).decode()
        assert decoded == DeviceTables(None, ('1/0/1', '1/0/2'), frozenset({(3, '1/0/1'), (4, '1/0/2')}))

    def test_compact_property_tables_read_one_byte_associations(self):
        decoded = RawTables('property_compact', PROPERTY_ADDRESSES, COMPACT_ASSOCIATIONS).decode()
        assert decoded == DeviceTables(None, ('1/0/1', '1/0/2'), frozenset({(3, '1/0/1'), (4, '1/0/2')}))

    def test_a_responder_bit_does_not_change_the_decoded_addresses_of_pl_memory_tables(self):
        with_bit = bytes.fromhex('03' '1105' '8801' '8802')
        decoded = RawTables('memory', with_bit, MEMORY_ASSOCIATIONS, pl=True).decode()
        assert decoded.group_addresses == ('1/0/1', '1/0/2')
        assert decoded.links == frozenset({(0, '1/0/1'), (2, '1/0/2')})

    def test_without_pl_the_bit_stays_part_of_the_group_address(self):
        with_bit = bytes.fromhex('03' '1105' '8801' '8802')
        decoded = RawTables('memory', with_bit, MEMORY_ASSOCIATIONS).decode()
        assert decoded.group_addresses == ('17/0/1', '17/0/2')

    def test_the_own_address_of_pl_tables_keeps_its_high_bit(self):
        with_bit = bytes.fromhex('03' '9105' '8801' '0802')
        assert RawTables('memory', with_bit, MEMORY_ASSOCIATIONS, pl=True).decode().own_address == '9.1.5'

    def test_every_group_address_entry_of_a_long_pl_table_loses_the_bit(self):
        entries = [0x8800 + n for n in range(1, 6)]
        table = bytes([6]) + (0x1105).to_bytes(2, 'big') + b''.join(e.to_bytes(2, 'big') for e in entries)
        decoded = RawTables('memory', table, bytes([0]), pl=True).decode()
        assert decoded.group_addresses == tuple(f'1/0/{n}' for n in range(1, 6))

    def test_the_low_bytes_of_the_entries_are_not_masked(self):
        table = bytes.fromhex('03' '1105' '88FF' '88FE')
        assert RawTables('memory', table, bytes([0]), pl=True).decode().group_addresses == ('1/0/255', '1/0/254')

    def test_the_stored_bytes_stay_unchanged_when_the_bit_is_removed_for_decoding(self):
        with_bit = bytes.fromhex('03' '1105' '8801' '8802')
        tables = RawTables('memory', with_bit, MEMORY_ASSOCIATIONS, pl=True)
        tables.decode()
        assert tables.address == with_bit

    def test_an_empty_pl_address_table_decodes_like_one_without_the_flag(self):
        only_count = bytes.fromhex('01' '1105')
        assert RawTables('memory', only_count, bytes([0]), pl=True).decode() == \
            RawTables('memory', only_count, bytes([0])).decode()


class TestImage:
    def test_memory_tables_become_a_memory_image_with_own_address_first(self):
        image = RawTables('memory', MEMORY_ADDRESSES, MEMORY_ASSOCIATIONS).image()
        assert image == TableImage('memory', 0x1105, (0x0801, 0x0802), ((1, 0), (2, 2)))

    def test_property_tables_become_a_property_image(self):
        image = RawTables('property', PROPERTY_ADDRESSES, PROPERTY_ASSOCIATIONS).image()
        assert image == TableImage('property', None, (0x0801, 0x0802), ((1, 3), (2, 4)))

    def test_compact_property_tables_become_a_compact_image(self):
        image = RawTables('property_compact', PROPERTY_ADDRESSES, COMPACT_ASSOCIATIONS).image()
        assert image == TableImage('property_compact', None, (0x0801, 0x0802), ((1, 3), (2, 4)))

    def test_the_image_of_pl_tables_keeps_the_responder_bit_for_byte_exact_writing(self):
        with_bit = bytes.fromhex('03' '1105' '8801' '8802')
        image = RawTables('memory', with_bit, MEMORY_ASSOCIATIONS, pl=True).image()
        assert image.addresses == (0x8801, 0x8802)
