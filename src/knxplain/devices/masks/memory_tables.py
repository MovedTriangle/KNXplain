"""Strict byte-count table decoding shared by the specified BCU formats."""
from dataclasses import dataclass

from knxplain.devices.masks.errors import UnsupportedLayout
from knxplain.devices.table_image import is_free_slot
from knxplain.devices.tables import DeviceTables, format_group_address, format_individual_address
from knxplain.i18n import t


@dataclass(frozen=True)
class ByteTables:
    address: bytes
    association: bytes
    address_location: int | None = None
    association_location: int | None = None
    pl: bool = False
    layout: str = 'memory'

    def decode(self):
        for data in (self.address, self.association):
            if not data or len(data) != 1 + 2 * data[0]:
                raise UnsupportedLayout(t('Truncated or contradictory byte table.'))
        words = [int.from_bytes(self.address[i:i+2], 'big') for i in range(1, len(self.address), 2)]
        if not words:
            raise UnsupportedLayout(t('Own address is missing in the address table.'))
        addresses = tuple(format_group_address(w & 0x7fff if self.pl else w) for w in words[1:])
        links = set()
        for index, obj in zip(self.association[1::2], self.association[2::2]):
            if is_free_slot(index, len(addresses)):
                continue
            if not 1 <= index <= len(addresses):
                raise UnsupportedLayout(t('An association points to a missing group address.'))
            links.add((obj, addresses[index-1]))
        return DeviceTables(format_individual_address(words[0]), addresses, frozenset(links))

    def image(self):
        """Raw words as stored, PL responder bits included."""
        from knxplain.devices.masks.system7.schema import parse_memory_image
        return parse_memory_image(self.address, self.association)

    def details(self):
        return {'pl_responders': [bool(int.from_bytes(self.address[i:i+2], 'big') & 0x8000)
                                  for i in range(3, len(self.address), 2)] if self.pl else None}


async def read_byte_tables(resources, *, pl=False):
    address_location, addresses = await resources.byte_table('GroupAddressTable')
    association_location, associations = await resources.byte_table('GroupAssociationTable')
    result = ByteTables(addresses, associations, address_location, association_location, pl)
    result.decode()
    return result
