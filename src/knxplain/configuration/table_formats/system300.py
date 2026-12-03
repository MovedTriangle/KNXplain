"""System 300 tables as interface object properties (docs/developer/configuration/communication-tables.md §System300).

Addresses are OT 1 PID 23, associations OT 2 PID 23, objects OT 9 PID 51. `TableBytes` hold the element data
without the count, as `devices/masks/system300/reader.py` captures property tables; the count is the element
number, `element_counts` gives it for the `WriteProp` load controls. The locations come from the mask resources,
so `locations` passes through unchanged. Element k is object k + 1, list index 0 is skipped.

Each 6-byte object entry is KNX Resources §4.18.5.2.4 (Realisation Type 6): a configuration word (byte 0 holds the
reserved bits 8 to 15, byte 1 the flags; bit 5 is the device's memory segment selector, not ReadOnInit), then the
DPT main and sub number (U16 each). There is no size code; the DPT implies the length. knxplain keeps bit 5 from the
device (decision K3). Bytes 0 and 2 to 5 stay as the captured base holds them. An object beyond the base raises a
ValueError (fail closed).
"""
from __future__ import annotations

from dataclasses import dataclass

from knxplain.configuration.communication_tables import (CommunicationTables, GroupObject, sending_block,
                                                          sort_associations)
from knxplain.configuration.group_objects import FLAG_BITS, FLAGS
from knxplain.i18n import t
from knxplain.configuration.object_size import pack_flags
from knxplain.configuration.table_formats.base import (WORD, PropertyFormat, TableBytes, address_words, check_capacity,
                                                       parse_object, split_elements)

_OBJECT = 6
_FLAGS = 1
_SEGMENT = 1 << (FLAG_BITS['read_on_init'] - 8)


@dataclass(frozen=True)
class System300(PropertyFormat):
    def parse(self, app, raw: TableBytes) -> CommunicationTables:
        """The entry has no size code (bytes 2 to 5 are the DPT), so the size code is read as 0."""
        addresses = tuple(int.from_bytes(e, 'big') for e in split_elements(raw.address, WORD))
        associations = sending_block(self._association(e) for e in split_elements(raw.association, self._entry))
        linked = {number for index, number, _ in associations if 0 <= index < len(addresses)}
        objects = [GroupObject(0, False, dict.fromkeys(FLAGS, False), 0, 0)]
        entries = split_elements(raw.objects, _OBJECT)
        for number, entry in enumerate(entries, start=1):
            objects.append(parse_object(number, entry[_FLAGS], 0, number in linked, read_on_init=False))
        return CommunicationTables(tuple(objects), addresses, associations, frozenset())

    def format(self, app, tables: CommunicationTables, base: TableBytes) -> TableBytes:
        check_capacity(app, tables)
        association = b''.join(self._entry_bytes(i, n) for i, n, _ in sort_associations(tables.associations))
        return TableBytes(address_words(tables.addresses), association, _objects(tables.objects, base.objects),
                          dict(base.locations))

    def element_counts(self, raw: TableBytes) -> dict[str, int]:
        return {'address': len(split_elements(raw.address, WORD)),
                'association': len(split_elements(raw.association, self._entry)),
                'objects': len(split_elements(raw.objects, _OBJECT))}


def _objects(objects: tuple[GroupObject, ...], old: bytes) -> bytes:
    """All objects from number 1 on, active or not."""
    if any(o.number != n for n, o in enumerate(objects)):
        raise ValueError(t('The group object numbers have gaps or do not rise.'))
    if len(old) < _OBJECT * (len(objects) - 1):
        raise ValueError(t('The captured group object table does not hold all objects of the application.'))
    return b''.join(_object_entry(o, old[_OBJECT * (o.number - 1):_OBJECT * o.number]) for o in objects[1:])


def _object_entry(entry: GroupObject, old: bytes) -> bytes:
    """Decision K3: bit 5 (memory segment selector) stays as the device holds it."""
    packed = (pack_flags(entry.flags, None) | entry.priority) & ~_SEGMENT
    return old[:_FLAGS] + bytes((packed | old[_FLAGS] & _SEGMENT,)) + old[_FLAGS + 1:]
