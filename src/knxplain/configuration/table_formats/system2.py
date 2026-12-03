"""System 2 (BCU2) and System 300 Legacy tables in absolute memory (docs/developer/configuration/communication-tables.md
§System2,
§System300Legacy).

The address table holds a count byte, the device's own address and the group addresses. The association table
holds a count byte and (address index + 1 or 0xFE, object number) pairs. The object table at
`GroupObjectTableAddress` has a count byte, a RAM flag pointer byte and 3-byte entries (value pointer,
configuration byte, type byte). System 2 reserves association entry i for the sending association of object i.
System 300 Legacy uses the same memory format without reserved entries, at the addresses of its load controls.
"""
from __future__ import annotations

from dataclasses import dataclass

from knxplain.configuration.communication_tables import (CommunicationTables, eib_easy_style,
                                                          reserved_slot_associations, sending_block, sort_associations)
from knxplain.configuration.table_formats.base import (ADDRESS_TABLE, TableBytes, check_capacity, dynamic_management,
                                                       memory_table_bytes, memory_tables, memory_tsap, overlay,
                                                       parse_reserved_slots, relocate_association_table,
                                                       serialize_memory_tables, table_address)
from knxplain.devices.masks.system7.schema import parse_memory_image
from knxplain.i18n import t
from knxplain.products.application import _local_name

_INLINE_CRC = 0x80


@dataclass(frozen=True)
class System2:
    four_byte_associations: bool = False

    def parse(self, app, raw: TableBytes) -> CommunicationTables:
        image = parse_memory_image(raw.address, raw.association)
        return memory_tables(raw, image.addresses, parse_reserved_slots(raw, image))

    def format(self, app, tables: CommunicationTables, base: TableBytes) -> TableBytes:
        if eib_easy_style(app, tables.objects):
            entries = [(index, number) for index, number, _ in tables.associations]
        else:
            entries = reserved_slot_associations(tables)
        pairs = [(memory_tsap(index, tables.addresses), number) for index, number in entries]
        address, association = serialize_memory_tables(base.address, tables.addresses, pairs)
        if dynamic_management(app):
            _reject_inline_crc(app)
            address, association, location = relocate_association_table(app, base, address, association,
                                                                        ADDRESS_TABLE)
        else:
            check_capacity(app, tables, len(pairs))
            address, association = overlay(base.address, address), overlay(base.association, association)
            location = table_address(app, 'AssociationTable')
        return memory_table_bytes(app, tables, base, (address, association), (ADDRESS_TABLE, location))


@dataclass(frozen=True)
class System300Legacy:
    four_byte_associations: bool = False

    def parse(self, app, raw: TableBytes) -> CommunicationTables:
        image = parse_memory_image(raw.address, raw.association)
        associations = sending_block((tsap - 1, number, False) for tsap, number in image.associations)
        return memory_tables(raw, image.addresses, associations)

    def format(self, app, tables: CommunicationTables, base: TableBytes) -> TableBytes:
        check_capacity(app, tables)
        pairs = [(memory_tsap(index, tables.addresses), number)
                 for index, number, _ in sort_associations(tables.associations)]
        address, association = serialize_memory_tables(base.address, tables.addresses, pairs)
        address_location, association_location = _segment_address(app, 1), _segment_address(app, 2)
        locations = (ADDRESS_TABLE if address_location is None else address_location,
                     table_address(app, 'AssociationTable') if association_location is None else association_location)
        return memory_table_bytes(app, tables, base,
                                  (overlay(base.address, address), overlay(base.association, association)), locations)


def _absolute_segments(app, lsm: int) -> list:
    return [e for e in app.program.iter()
            if _local_name(e.tag) == 'LdCtrlAbsSegment' and e.get('LsmIdx') == str(lsm)]


def _segment_address(app, lsm: int) -> int | None:
    addresses = {int(e.get('Address')) for e in _absolute_segments(app, lsm)}
    if len(addresses) > 1:
        raise ValueError(t('The application names several addresses for the segment of LSM {lsm}.', lsm=lsm))
    return next(iter(addresses), None)


def _reject_inline_crc(app) -> None:
    """Adds a CRC byte behind the address table if the mask has `SegmentsHaveInlineCRC`; the masks lack it."""
    if any(int(e.get('SegFlags', '0')) & _INLINE_CRC for e in _absolute_segments(app, 1)):
        raise ValueError(t('Dynamic tables with a CRC segment of the address table are not supported.'))
