"""Bytes of the three communication tables and the contract every mask formatter fulfils.

Rules per formatter: docs/developer/configuration/communication-tables.md, section 2.
"""
from __future__ import annotations

import base64
import binascii
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from knxplain.configuration.communication_tables import CommunicationTables, GroupObject, require_sending_links
from knxplain.configuration.group_objects import FLAG_BITS
from knxplain.configuration.object_size import pack_flags
from knxplain.devices.masks.system7.schema import serialize_tables
from knxplain.devices.table_image import FREE_SLOT, TableError, TableImage
from knxplain.i18n import t
from knxplain.products.application import _child, _children, _local_name


class TableCapacityError(ValueError):
    """The tables do not fit the capacity the application or the entry format allows."""


@dataclass(frozen=True)
class TableBytes:
    """Table memory as the device holds it, each starting with its own header.

    `locations` holds table addresses of memory formats. `acknowledge` is the PL group responder bitfield,
    empty when the mask has no `GroupAcknowledgeTable`.
    """
    address: bytes
    association: bytes
    objects: bytes
    locations: dict[str, int | None] = field(default_factory=dict)
    acknowledge: bytes = b''
    warnings: tuple[str, ...] = ()


class Formatter(Protocol):
    def parse(self, app, raw: TableBytes) -> CommunicationTables: ...

    def format(self, app, tables: CommunicationTables, base: TableBytes) -> TableBytes: ...


def overlay(base: bytes, prefix: bytes) -> bytes:
    """New table bytes over the old memory; bytes behind a shorter table stay as they were."""
    return prefix + base[len(prefix):]


def parse_object(number: int, config: int, size: int, linked: bool, *, read_on_init: bool = True) -> GroupObject:
    """Object from its packed flag byte and size code; active by communication flag or a valid association.

    Priority code 0 is system priority (KNX Resources §4.18.3.1.2.1, decision K2). `read_on_init` is False for masks
    whose bit 5 is the segment selector (Realisation Type 1/2).
    """
    flags = {name: bool(config >> (bit - 8) & 1) for name, bit in FLAG_BITS.items()}
    flags['read_on_init'] = flags['read_on_init'] and read_on_init
    return GroupObject(number, flags['communication'] or linked, flags, config & 3, size)


def has_resource(app, name: str) -> bool:
    definition = app.mask_definition
    return definition is not None and any(
        _local_name(e.tag) == 'Resource' and e.get('Name') == name for e in definition.iter())


def resource_flavour(app, name: str) -> str | None:
    """`ResourceType/@Flavour` of the mask resource `name`; None without mask, resource or flavour."""
    definition = app.mask_definition
    resources = [] if definition is None else [
        e for e in definition.iter() if _local_name(e.tag) == 'Resource' and e.get('Name') == name]
    types = [t for r in resources for t in r if _local_name(t.tag) == 'ResourceType']
    return types[0].get('Flavour') if types else None


def check_capacity(app, tables: CommunicationTables, associations: int | None = None) -> None:
    """`MaxEntries` of the application's address and association tables.

    `associations` is the number of written association entries when it differs from the model's count.
    """
    used_associations = len(tables.associations) if associations is None else associations
    limit, used = app.address_table_max, len(tables.addresses)
    if limit is not None and used > limit:
        raise TableCapacityError(
            t('{count} group addresses exceed the capacity of {limit} entries.', count=used, limit=limit)
        )
    limit = app.association_table_max
    if limit is not None and used_associations > limit:
        raise TableCapacityError(
            t('{count} associations exceed the capacity of {limit} entries.', count=used_associations, limit=limit))


WORD = 2


def split_elements(body: bytes, width: int) -> list[bytes]:
    if len(body) % width:
        raise ValueError(t('The table ends in an incomplete element.'))
    return [body[i:i + width] for i in range(0, len(body), width)]


def address_words(addresses: tuple[int, ...]) -> bytes:
    return b''.join(a.to_bytes(WORD, 'big') for a in addresses)


@dataclass(frozen=True)
class PropertyFormat:
    """Association entries: `GA index + 1` and object number, a byte or a word each
    (`Has4ByteAssociationTableEntries`)."""

    four_byte_associations: bool = False

    @property
    def _entry(self) -> int:
        return 4 if self.four_byte_associations else 2

    def _association(self, element: bytes) -> tuple[int, int, bool]:
        half = self._entry // 2
        return int.from_bytes(element[:half], 'big') - 1, int.from_bytes(element[half:], 'big'), False

    def _entry_bytes(self, index: int, number: int) -> bytes:
        half = self._entry // 2
        if index + 1 >= 1 << 8 * half or number >= 1 << 8 * half:
            raise TableCapacityError(
                t('The association ({index}, {number}) does not fit in {size} bytes.', index=index + 1, number=number,
                  size=self._entry))
        return (index + 1).to_bytes(half, 'big') + number.to_bytes(half, 'big')


_MAX_OBJECTS = 0xFF
ADDRESS_TABLE = 0x116
_CONFIG, _TYPE = 1, 2
_READ_ON_INIT, _KEEP_TYPE, _SIZE = 0x20, 0xC0, 0x3F
_MAX_MEMORY_SIZE_CODE = 14


@dataclass(frozen=True)
class ObjectLayout:
    """Object table with a count byte, `header - 1` pointer bytes and `entry`-byte entries."""
    header: int
    entry: int


MEMORY_OBJECTS = ObjectLayout(header=2, entry=3)


def table_address(app, name: str) -> int:
    """Address of the code segment that `Static/<name>/@CodeSegment` names, plus `@Offset`."""
    static = _child(app.program, 'Static')
    table = _child(static, name)
    segments = [s for s in _children(_child(static, 'Code'), 'AbsoluteSegment')
                if table is not None and s.get('Id') == table.get('CodeSegment')]
    if len(segments) != 1:
        raise ValueError(t('The application does not describe the position of {name} clearly.', name=name))
    return int(segments[0].get('Address')) + int(table.get('Offset', '0'))


def dynamic_management(app) -> bool:
    return app.program.get('DynamicTableManagement') == 'true'


def serialize_memory_tables(old_address: bytes, addresses: tuple[int, ...],
                            pairs: list[tuple[int, int]]) -> tuple[bytes, bytes]:
    """Address and association table; the device's own address stays as the device holds it."""
    if len(old_address) < 3:
        raise ValueError(t('The address table holds no own address.'))
    own = int.from_bytes(old_address[1:3], 'big')
    try:
        return serialize_tables(TableImage('memory', own, addresses, tuple(pairs)))
    except TableError as error:
        raise TableCapacityError(error.args[0]) from error


def relocate_association_table(app, base: TableBytes, address: bytes, association: bytes,
                               start: int) -> tuple[bytes, bytes, int]:
    """It moves the association table directly behind the address table, within the old reservation."""
    if base.locations.get('association') != start + len(base.address):
        raise ValueError(t('The association table does not lie directly behind the address table.'))
    if app.association_table_max is None:
        raise ValueError(t('The application names no capacity of the association table.'))
    location = start + len(address)
    end = table_address(app, 'AssociationTable') + 1 + 2 * app.association_table_max
    if end - location < len(association):
        raise TableCapacityError(
            t(
                'The association table needs {needed} bytes, {free} are free.',
                needed=len(association),
                free=end - location,
            )
        )
    region = address + overlay((base.address + base.association)[len(address):], association)
    return region[:len(address)], region[len(address):], location


def memory_tsap(index: int, addresses: tuple[int, ...]) -> int:
    """Address index + 1; It writes 0xFE for an index without address."""
    return index + 1 if 0 <= index < len(addresses) else FREE_SLOT


def parse_reserved_slots(raw: TableBytes, image) -> tuple[tuple[int, int, bool], ...]:
    """BCU1/BCU2 associations: entry i < object count with object i is the reserved slot of object i.

    A reserved slot is sending if its address index is valid and dropped if it holds 0xFE. A linked object without
    a sending reserved slot breaks the invariant and is refused.
    """
    count = raw.objects[0] if raw.objects else 0
    associations = []
    for position, (tsap, number) in enumerate(image.associations):
        reserved = position < count and number == position
        if reserved and tsap == FREE_SLOT:
            continue
        associations.append((tsap - 1, number, reserved and 0 <= tsap - 1 < len(image.addresses)))
    valid = [(number, sending) for index, number, sending in associations if 0 <= index < len(image.addresses)]
    require_sending_links({number for number, _ in valid}, {number for number, sending in valid if sending})
    return tuple(associations)


def memory_tables(raw: TableBytes, addresses: tuple[int, ...], associations,
                  responders: frozenset[int] = frozenset()) -> CommunicationTables:
    """Model of a memory format with 3-byte object entries (value pointer, configuration byte, type byte)."""
    linked = {number for index, number, _ in associations if 0 <= index < len(addresses)}
    entries = object_entries(raw.objects, MEMORY_OBJECTS)
    objects = tuple(parse_object(n, entry[_CONFIG], entry[_TYPE] & _SIZE, n in linked, read_on_init=False)
                    for n, entry in enumerate(entries))
    return CommunicationTables(objects, addresses, associations, responders)


def memory_table_bytes(app, tables: CommunicationTables, base: TableBytes, data: tuple[bytes, bytes],
                       locations: tuple[int, int], configuration: tuple[int, int] = (0, _READ_ON_INIT)) -> TableBytes:
    """`configuration` holds the configuration bits it sets and those it keeps as the device holds them."""
    start = table_address(app, 'ComObjectTable')
    objects, warnings = object_table(tables.objects, base.objects, MEMORY_OBJECTS,
                                     lambda entry, old: _memory_entry(entry, old, *configuration),
                                     preset_byte(app, start))
    return TableBytes(data[0], data[1], objects, {'address': locations[0], 'association': locations[1],
                                                  'objects': start}, warnings=warnings)


def _memory_entry(entry: GroupObject, old: bytes, set_bits: int, keep_bits: int) -> bytes:
    """It writes the configuration byte of every object and the type byte of active objects only.

    Decision K4: the type octet of Realisation Type 1/2 knows codes 0 to 14 only (KNX Resources §4.18.3.1.2.1);
    knxplain refuses them to write larger codes.
    """
    if entry.active and entry.size_code > _MAX_MEMORY_SIZE_CODE:
        raise ValueError(t('Group object {number}: size code {code} is outside the codes 0 to {maximum} of this mask.',
                           number=entry.number, code=entry.size_code, maximum=_MAX_MEMORY_SIZE_CODE))
    packed = pack_flags(entry.flags, None) | entry.priority
    config = (old[_CONFIG] & keep_bits) | (packed & ~keep_bits) | set_bits
    kind = (old[_TYPE] & _KEEP_TYPE) | entry.size_code if entry.active else old[_TYPE]
    return old[:_CONFIG] + bytes((config, kind))


def object_entries(data: bytes, layout: ObjectLayout) -> list[bytes]:
    count = data[0] if data else 0
    end = layout.header + layout.entry * count
    if len(data) < end:
        raise ValueError(t('The group object table is shorter than its count.'))
    return [data[i:i + layout.entry] for i in range(layout.header, end, layout.entry)]


def object_table(
    objects: tuple[GroupObject, ...],
    old: bytes,
    layout: ObjectLayout,
    write: Callable[[GroupObject, bytes], bytes],
    preset: int | None = None,
) -> tuple[bytes, tuple[str, ...]]:
    """Count byte, the old pointer bytes and entry n at `header + entry * n` for object number n, and warnings.

    `preset` is the product's count byte, None when the product sets none.
    """
    if any(o.number != n for n, o in enumerate(objects)):
        raise ValueError(t('The group object numbers have gaps or do not rise.'))
    if len(objects) > _MAX_OBJECTS:
        raise TableCapacityError(
            t('{count} group objects exceed {limit} entries.', count=len(objects), limit=_MAX_OBJECTS)
        )
    if old and len(objects) > old[0]:
        raise ValueError(t('The captured group object table does not hold all objects of the application.'))
    count, warnings = _count_byte(len(objects), preset)
    padded = old.ljust(layout.header + layout.entry * len(objects), b'\0')
    start = layout.header
    entries = b''.join(write(o, padded[start + layout.entry * o.number:start + layout.entry * (o.number + 1)])
                       for o in objects)
    return overlay(old, bytes((count,)) + padded[1:start] + entries), warnings


def _count_byte(count: int, preset: int | None) -> tuple[int, tuple[str, ...]]:
    """A preset count byte that differs is kept with a warning."""
    if preset is None or preset == count:
        return count, ()
    return preset, (
        t(
            'The group object table keeps the preset count {preset} of the product, the application has {count} '
            'objects.',
            preset=preset,
            count=count,
        ),
    )


def preset_byte(app, address: int) -> int | None:
    """Byte at `address` of the product's absolute code segment data, None without `Data` or with a zero mask."""
    for segment in _children(_child(_child(app.program, 'Static'), 'Code'), 'AbsoluteSegment'):
        offset, size = address - int(segment.get('Address', '-1')), int(segment.get('Size', '0'))
        data, mask = _child(segment, 'Data'), _child(segment, 'Mask')
        if data is None or not 0 <= offset < size:
            continue
        if mask is not None and not _segment_bytes(mask, size)[offset]:
            return None
        return _segment_bytes(data, size)[offset]
    return None


def _segment_bytes(element, size: int) -> bytes:
    """Base64 content of a segment's `Data` or `Mask`; invalid or shorter content is refused, not guessed."""
    try:
        raw = base64.b64decode(''.join((element.text or '').split()), validate=True)
    except binascii.Error:
        raw = b''
    if len(raw) < size:
        raise ValueError(t('The data of a product segment are invalid or shorter than its size.'))
    return raw
