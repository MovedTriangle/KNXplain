"""System 7 (BIM M112) tables in absolute memory (docs/developer/configuration/communication-tables.md §System7).

The address table starts at 0x4000 with the device's own address as entry 0. The association table lies at the
application's nominal address or, with dynamic table management, directly behind the address table. The object
table at `GroupObjectTableAddress` has a count byte, two RAM flag pointer bytes and 4-byte entries (value pointer,
configuration byte, type byte).
"""
from __future__ import annotations

from dataclasses import dataclass

from knxplain.configuration.communication_tables import (CommunicationTables, GroupObject, sending_block,
                                                          sort_associations)
from knxplain.configuration.group_objects import FLAG_BITS
from knxplain.configuration.object_size import pack_flags
from knxplain.configuration.table_formats.base import (ObjectLayout, TableBytes, check_capacity, dynamic_management,
                                                       object_entries, object_table, overlay, parse_object,
                                                       preset_byte, relocate_association_table,
                                                       serialize_memory_tables, table_address)
from knxplain.devices.masks.system7.schema import parse_memory_image

ADDRESS_TABLE = 0x4000
_LAYOUT = ObjectLayout(header=3, entry=4)
_CONFIG, _TYPE = 2, 3
_KEEP_CONFIG, _KEEP_TYPE, _SIZE = 0x20, 0xC0, 0x3F
_COMMUNICATION = 1 << (FLAG_BITS['communication'] - 8)


@dataclass(frozen=True)
class System7:
    four_byte_associations: bool = False

    def parse(self, app, raw: TableBytes) -> CommunicationTables:
        image = parse_memory_image(raw.address, raw.association)
        associations = sending_block((tsap - 1, number, False) for tsap, number in image.associations)
        linked = {number for index, number, _ in associations if 0 <= index < len(image.addresses)}
        entries = object_entries(raw.objects, _LAYOUT)
        objects = tuple(parse_object(n, entry[_CONFIG], entry[_TYPE] & _SIZE, n in linked, read_on_init=False)
                        for n, entry in enumerate(entries))
        return CommunicationTables(objects, image.addresses, associations, frozenset())

    def format(self, app, tables: CommunicationTables, base: TableBytes) -> TableBytes:
        pairs = [(index + 1, number) for index, number, _ in sort_associations(tables.associations)]
        address, association = serialize_memory_tables(base.address, tables.addresses, pairs)
        if dynamic_management(app):
            address, association, location = relocate_association_table(app, base, address, association,
                                                                        ADDRESS_TABLE)
        else:
            check_capacity(app, tables)
            address, association = overlay(base.address, address), overlay(base.association, association)
            location = table_address(app, 'AssociationTable')
        start = table_address(app, 'ComObjectTable')
        objects, warnings = object_table(tables.objects, base.objects, _LAYOUT, _entry, preset_byte(app, start))
        locations = {'address': ADDRESS_TABLE, 'association': location, 'objects': start}
        return TableBytes(address, association, objects, locations, warnings=warnings)


def _entry(entry: GroupObject, old: bytes) -> bytes:
    packed = pack_flags(entry.flags, None) | entry.priority
    if entry.active:
        config = (old[_CONFIG] & _KEEP_CONFIG) | (packed & ~_KEEP_CONFIG)
        kind = (old[_TYPE] & _KEEP_TYPE) | entry.size_code
    else:
        config, kind = (old[_CONFIG] & ~_COMMUNICATION) | (packed & _COMMUNICATION), old[_TYPE]
    return old[:_CONFIG] + bytes((config, kind))
