"""Strict byte-count tables of the BCU formats: a count byte, then that many 2-byte words (addresses) or pairs."""
import asyncio

import pytest

from configuration.conftest import refused
from devices.mask_master import isolated_masks  # noqa: F401
from downloads.ids import safe_id
from knxplain.devices.masks.errors import UnsupportedLayout
from knxplain.devices.masks.memory_tables import ByteTables, read_byte_tables
from knxplain.devices.table_image import TableImage
from knxplain.devices.tables import DeviceTables

# Own address 1.1.5, group addresses 1/0/1 and 1/0/2.
ADDRESSES = bytes((3, 0x11, 0x05, 0x08, 0x01, 0x08, 0x02))
FIRST, SECOND = '1/0/1', '1/0/2'


def associations(*pairs):
    """An association table: pairs of (index into the address table, object number)."""
    return bytes([len(pairs)]) + bytes(value for pair in pairs for value in pair)


def decode(address=ADDRESSES, association=None, **options):
    return ByteTables(address, association if association is not None else associations((1, 7)), **options).decode()


class TestDecode:
    def test_the_own_address_and_the_group_addresses_are_read(self):
        found = decode()

        assert isinstance(found, DeviceTables)
        assert found.own_address == '1.1.5'
        assert found.group_addresses == (FIRST, SECOND)

    def test_a_link_pairs_the_object_with_the_indexed_address(self):
        assert decode(association=associations((1, 7), (2, 9))).links == {(7, FIRST), (9, SECOND)}

    def test_an_equal_link_is_counted_once(self):
        assert decode(association=associations((2, 7), (2, 7))).links == {(7, SECOND)}

    def test_an_empty_association_table_has_no_link(self):
        assert decode(association=b'\x00').links == frozenset()

    def test_the_last_address_of_the_table_can_be_linked(self):
        assert decode(association=associations((2, 1))).links == {(1, SECOND)}

    def test_an_index_behind_the_last_address_is_refused(self):
        with refused(UnsupportedLayout):
            decode(association=associations((3, 1)))

    def test_the_index_zero_is_refused(self):
        with refused(UnsupportedLayout):
            decode(association=associations((0, 1)))

    def test_a_reserved_slot_links_nothing(self):
        assert decode(association=associations((0xFE, 3), (1, 7))).links == {(7, FIRST)}

    def test_the_index_0xfe_is_a_valid_link_when_the_table_has_254_addresses(self):
        words = b''.join((0x0800 + n).to_bytes(2, 'big') for n in range(255))

        found = decode(address=bytes([255]) + words, association=associations((0xFE, 1)))

        assert found.links == {(1, '1/0/254')}

    @pytest.mark.parametrize('address', [b'', b'\x01', bytes((1, 0x11)), bytes((2, 0x11, 0x05)),
                                         bytes((1, 0x11, 0x05, 0x08))], ids=safe_id)
    def test_an_address_table_with_a_wrong_length_is_refused(self, address):
        with refused(UnsupportedLayout):
            decode(address=address)

    @pytest.mark.parametrize('association', [b'', b'\x01', bytes((1, 1)), bytes((1, 1, 2, 3)), bytes((0, 1, 2))],
                             ids=safe_id)
    def test_an_association_table_with_a_wrong_length_is_refused(self, association):
        with refused(UnsupportedLayout):
            decode(association=association)

    def test_a_table_without_an_own_address_is_refused(self):
        with refused(UnsupportedLayout) as caught:
            decode(address=b'\x00')

        assert caught.value.args[0].source == 'Own address is missing in the address table.'

    def test_a_table_with_only_the_own_address_has_no_group_address(self):
        assert decode(address=bytes((1, 0x11, 0x05)), association=b'\x00').group_addresses == ()

    def test_the_responder_bit_of_a_powerline_address_is_dropped(self):
        address = bytes((2, 0x11, 0x05, 0x88, 0x01))

        assert decode(address=address, association=b'\x00', pl=True).group_addresses == (FIRST,)

    def test_the_responder_bit_stays_without_the_powerline_flag(self):
        address = bytes((2, 0x11, 0x05, 0x88, 0x01))

        assert decode(address=address, association=b'\x00').group_addresses == ('17/0/1',)

    def test_the_own_address_keeps_its_high_bit_on_powerline(self):
        address = bytes((1, 0x91, 0x05))

        assert decode(address=address, association=b'\x00', pl=True).own_address == '9.1.5'


class TestImage:
    def test_the_image_keeps_the_raw_words(self):
        tables = ByteTables(bytes((3, 0x11, 0x05, 0x88, 0x01, 0x08, 0x02)), associations((1, 7), (2, 9)), pl=True)

        assert tables.image() == TableImage('memory', 0x1105, (0x8801, 0x0802), ((1, 7), (2, 9)))

    def test_the_tables_default_to_the_memory_layout_without_locations(self):
        tables = ByteTables(ADDRESSES, associations())

        assert (tables.layout, tables.pl, tables.address_location, tables.association_location) == (
            'memory', False, None, None)


class FakeResources:
    """The resource reader of a family: a byte table per name, as (location, data)."""

    def __init__(self, tables):
        self.tables, self.asked = tables, []

    async def byte_table(self, name):
        self.asked.append(name)
        return self.tables[name]


def read(resources, **options):
    return asyncio.run(read_byte_tables(resources, **options))


class TestReadByteTables:
    def tables(self, address=ADDRESSES, association=None):
        return {'GroupAddressTable': (0x116, address),
                'GroupAssociationTable': (0x150, association or associations((1, 7)))}

    def test_both_tables_are_read_in_order_with_their_locations(self):
        resources = FakeResources(self.tables())

        result = read(resources)

        assert resources.asked == ['GroupAddressTable', 'GroupAssociationTable']
        assert (result.address, result.address_location, result.association_location) == (ADDRESSES, 0x116, 0x150)
        assert result.association == associations((1, 7))

    def test_the_powerline_flag_is_passed_on(self):
        assert read(FakeResources(self.tables()), pl=True).pl is True
        assert read(FakeResources(self.tables())).pl is False

    def test_a_table_that_cannot_be_decoded_is_refused(self):
        with refused(UnsupportedLayout):
            read(FakeResources(self.tables(address=b'\x02\x11')))
