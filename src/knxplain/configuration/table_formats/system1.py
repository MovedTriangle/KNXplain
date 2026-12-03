"""System 1 (BCU1) tables in absolute memory (docs/developer/configuration/communication-tables.md §System1).

The memory format equals System 2. Two rules differ: the configuration byte of an object takes set and kept bits
from the flavour of the mask resource `GroupObjectTable`, and its flavour `GroupObjectTable_Bcu1PL` marks group
responders with address bit 15. Reserved association slots apply always. System 1 changes no load control.
Other flavours write all 16 address bits. On Bcu1PL group addresses of main groups 16 to 31 are rejected
instead of masked to 15 bits.
"""
from __future__ import annotations

from dataclasses import dataclass

from knxplain.configuration.communication_tables import CommunicationTables, reserved_slot_associations
from knxplain.configuration.table_formats.base import (ADDRESS_TABLE, TableBytes, TableCapacityError, check_capacity,
                                                       dynamic_management, memory_table_bytes, memory_tables,
                                                       memory_tsap, overlay, parse_reserved_slots,
                                                       relocate_association_table, resource_flavour,
                                                       serialize_memory_tables, table_address)
from knxplain.devices.masks.system7.schema import parse_memory_image
from knxplain.devices.table_image import format_group_address
from knxplain.i18n import t

_CONFIGURATION = {'GroupObjectTable_Bcu10': (0xC0, 0x20), 'GroupObjectTable_Bcu1PL': (0x00, 0xA0),
                  'GroupObjectTable_Bcu2': (0x00, 0x20)}
_DEFAULT_CONFIGURATION = (0x80, 0x20)
_PL_OBJECT_TABLE = 'GroupObjectTable_Bcu1PL'
_RESPONDER, _ADDRESS = 0x8000, 0x7FFF


@dataclass(frozen=True)
class System1:
    four_byte_associations: bool = False

    def parse(self, app, raw: TableBytes) -> CommunicationTables:
        image = parse_memory_image(raw.address, raw.association)
        addresses, responders = image.addresses, frozenset()
        if pl_group_responders(app):
            responders = frozenset(a & _ADDRESS for a in addresses if a & _RESPONDER)
            addresses = tuple(a & _ADDRESS for a in addresses)
            if len(set(addresses)) != len(addresses):
                raise ValueError(t('The PL address table holds a group address twice.'))
        return memory_tables(raw, addresses, parse_reserved_slots(raw, image), responders)

    def format(self, app, tables: CommunicationTables, base: TableBytes) -> TableBytes:
        if pl_group_responders(app):
            _reject_high_main_groups(tables.addresses)
        pairs = [(memory_tsap(index, tables.addresses), number)
                 for index, number in reserved_slot_associations(tables)]
        address, association = serialize_memory_tables(base.address, _written_addresses(app, tables), pairs)
        if dynamic_management(app):
            _check_dynamic_capacity(app, len(tables.addresses), len(pairs))
            address, association, location = relocate_association_table(app, base, address, association,
                                                                        ADDRESS_TABLE)
        else:
            check_capacity(app, tables, len(pairs))
            address, association = overlay(base.address, address), overlay(base.association, association)
            location = table_address(app, 'AssociationTable')
        configuration = configuration_bits(resource_flavour(app, 'GroupObjectTable'))
        return memory_table_bytes(app, tables, base, (address, association), (ADDRESS_TABLE, location),
                                  configuration)


def configuration_bits(flavour: str | None) -> tuple[int, int]:
    """(Configuration bits it sets, configuration bits it keeps) for the object table flavour of the mask."""
    return _CONFIGURATION.get(flavour, _DEFAULT_CONFIGURATION)


def pl_group_responders(app) -> bool:
    """Bit 15 of an address table entry marks a PL group responder, not a part of the group address."""
    return resource_flavour(app, 'GroupObjectTable') == _PL_OBJECT_TABLE


def _reject_high_main_groups(addresses: tuple[int, ...]) -> None:
    """Bcu1PL only: fail instead of write another address and masks bit 15 away (main groups 16
    to 31). Other flavours write all 16 bits."""
    high = [format_group_address(a) for a in addresses if a & _RESPONDER]
    if high:
        raise ValueError(
            t(
                'System 1 PL knows only group addresses of the main groups 0 to 15: {addresses}.',
                addresses=', '.join(high),
            )
        )


def _written_addresses(app, tables: CommunicationTables) -> tuple[int, ...]:
    """Group addresses as they are; on PL bit 15 marks a group responder."""
    pl = pl_group_responders(app)
    return tuple(a | (_RESPONDER if pl and a in tables.responders else 0) for a in tables.addresses)


def _check_dynamic_capacity(app, addresses: int, entries: int) -> None:
    """With dynamic management both tables together must fit the nominal size of both tables."""
    if app.address_table_max is None or app.association_table_max is None:
        raise ValueError(t('The application names no capacity of the address and association table.'))
    used = 3 + 2 * addresses + 1 + 2 * entries
    available = 3 + 2 * app.address_table_max + 1 + 2 * app.association_table_max
    if used > available:
        raise TableCapacityError(
            t('The address and association table need {needed} bytes, {free} are free.', needed=used, free=available)
        )
