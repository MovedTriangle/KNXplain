"""System B tables in the relative memory of interface objects 1, 2 and 3
(docs/developer/configuration/communication-tables.md §SystemB).

Each table starts with a count word. Object n >= 1 is descriptor n - 1 after the count word, so the count is
the list length minus one. knxplain has no source for the association width of the device descriptor and the caller
passes
the width seen in the captured table.
"""
from __future__ import annotations

from dataclasses import dataclass

from knxplain.configuration.communication_tables import (CommunicationTables, GroupObject, sending_block,
                                                          sort_associations)
from knxplain.configuration.group_objects import FLAG_BITS, FLAGS
from knxplain.i18n import t
from knxplain.configuration.object_size import pack_flags
from knxplain.configuration.table_formats.base import (WORD, PropertyFormat, TableBytes, address_words, check_capacity,
                                                       has_resource, overlay, parse_object, split_elements)

_COMMUNICATION = 1 << (FLAG_BITS['communication'] - 8)
_ACKNOWLEDGE = 'GroupAcknowledgeTable'
_ETS_ZERO_CODES = range(21, 56)


def _counted(data: bytes, width: int) -> list[bytes]:
    """Elements behind the count word; bytes after the counted elements belong to the free allocation."""
    count = int.from_bytes(data[:WORD], 'big') if len(data) >= WORD else 0
    body = data[WORD:WORD + count * width]
    if len(body) != count * width:
        raise ValueError(t('The table is shorter than its count word.'))
    return split_elements(body, width)


@dataclass(frozen=True)
class SystemB(PropertyFormat):
    def parse(self, app, raw: TableBytes) -> CommunicationTables:
        addresses = tuple(int.from_bytes(e, 'big') for e in _counted(raw.address, WORD))
        associations = sending_block(self._association(e) for e in _counted(raw.association, self._entry))
        linked = {number for index, number, _ in associations if 0 <= index < len(addresses)}
        objects = [GroupObject(0, False, dict.fromkeys(FLAGS, False), 0, 0)]
        elements = _counted(raw.objects, WORD)
        for number, element in enumerate(elements, start=1):
            objects.append(parse_object(number, element[0], element[1], number in linked))
        return CommunicationTables(tuple(objects), addresses, associations, _responders(app, raw, addresses))

    def format(self, app, tables: CommunicationTables, base: TableBytes) -> TableBytes:
        check_capacity(app, tables)
        address = _count(tables.addresses) + address_words(tables.addresses)
        association = _count(tables.associations) + b''.join(self._entry_bytes(i, n) for i, n, _ in
                                                             sort_associations(tables.associations))
        old = _allocated_descriptors(base.objects)
        descriptors = b''.join(_descriptor(o, old[o.number - 1] if o.number <= len(old) else b'\0\0')
                               for o in tables.objects[1:])
        return TableBytes(overlay(base.address, address), overlay(base.association, association),
                          overlay(base.objects, _count(tables.objects[1:]) + descriptors), dict(base.locations),
                          _acknowledge(app, tables), _size_warnings(tables.objects[1:], base.objects))


def _count(items) -> bytes:
    return len(items).to_bytes(WORD, 'big')


def _allocated_descriptors(data: bytes) -> list[bytes]:
    """Old descriptors including those behind the count word."""
    body = data[WORD:]
    return [body[i:i + WORD] for i in range(0, len(body) - 1, WORD)]


def _descriptor(entry: GroupObject, old: bytes) -> bytes:
    packed = pack_flags(entry.flags, None) | entry.priority
    if entry.active:
        return bytes((packed, entry.size_code))
    return bytes(((old[0] & ~_COMMUNICATION) | (packed & _COMMUNICATION), old[1]))


def _size_warnings(objects, data: bytes) -> tuple[str, ...]:
    """Decision K1: an object of 15 to 49 bytes gets its KNX code."""
    held = _counted(data, WORD) if len(data) >= WORD else []
    return tuple(
        t(
            'Group object {number}: value field type {code} by KNX instead of the code 0 (15 to 49 bytes); the device '
            'still holds 0.',
            number=o.number,
            code=o.size_code,
        )
        for o in objects
        if o.active and o.size_code in _ETS_ZERO_CODES and o.number <= len(held) and held[o.number - 1][1] == 0
    )


def _responders(app, raw: TableBytes, addresses: tuple[int, ...]) -> frozenset[int]:
    if not has_resource(app, _ACKNOWLEDGE):
        return frozenset()
    bits = raw.acknowledge
    return frozenset(a for j, a in enumerate(addresses) if j // 8 < len(bits) and bits[j // 8] >> (j % 8) & 1)


def _acknowledge(app, tables: CommunicationTables) -> bytes:
    """Bit j of byte i is the PL group responder state of address 8i + j."""
    if not has_resource(app, _ACKNOWLEDGE):
        return b''
    field = bytearray((len(tables.addresses) + 7) // 8)
    for j, address in enumerate(tables.addresses):
        if address in tables.responders:
            field[j // 8] |= 1 << (j % 8)
    return bytes(field)
