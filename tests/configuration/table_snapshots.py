"""Device readings (snapshots) for the tests of `configuration/tables.py`, built by hand.

A snapshot holds only the keys that the table code reads: the captured tables with their links, the group object table,
the memory blocks and the identity. `activation_of` replaces the decoder of the reading, so the tests of the table
rebuild need no complete parameter reading.

Group addresses used throughout: 0x0801 is 1/0/1, 0x0802 is 1/0/2, 0x0803 is 1/0/3.
"""
import copy
import hashlib

from knxplain.configuration.activation_resolution import requested_activation, resolve_activation
from knxplain.devices.table_image import format_group_address

ADDRESS = '1.1.1'
SOURCE = 'ab' * 32
G1, G2, G3 = '1/0/1', '1/0/2', '1/0/3'


def hexed(*parts) -> bytes:
    return bytes.fromhex(''.join(parts))


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


# ---- System B: tables in the relative memory of the interface objects 1, 2 and 3 --------------------------------

# Object 1 sends on 1/0/1 and listens on 1/0/2, object 3 sends on 1/0/2; object 2 is inactive.
B_ADDRESS = hexed('0801', '0802')
B_ASSOCIATION = hexed('0101', '0203', '0201')
B_DESCRIPTORS = hexed('9c00', '0000', 'dc08')
B_LINKS = ((1, G1), (1, G2), (3, G2))
FREE = b'\xff\xff'


def relative_segment(index: int, body: bytes, count: int, free: bytes = FREE) -> dict:
    """The relative segment of table object `index`: count word, elements, free allocation."""
    raw = count.to_bytes(2, 'big') + body + free
    return {'id': f'rel-{index}', 'kind': 'relative', 'object_index': index, 'offset': 0, 'size': len(raw),
            'data_hex': raw.hex(), 'sha256': digest(raw)}


def system_b_reading(address=B_ADDRESS, association=B_ASSOCIATION, descriptors=B_DESCRIPTORS, links=B_LINKS,
                     layout='property_compact', free=FREE, **extra):
    """(snapshot, segments) of a System B reading; the segments hold the three tables with a free allocation."""
    width = 4 if layout == 'property' else 2
    segments = [relative_segment(1, address, len(address) // 2, free),
                relative_segment(2, association, len(association) // width, free),
                relative_segment(3, descriptors, len(descriptors) // 2, free)]
    snapshot = {'address': ADDRESS, 'source_sha256': SOURCE, 'segments': [],
                'tables': {'layout': layout, 'address_hex': address.hex(), 'association_hex': association.hex(),
                           'links': [list(link) for link in links], **extra},
                'group_object_table': {'object_index': 3, 'property_id': 23, 'count': len(descriptors) // 2,
                                       'data_hex': descriptors.hex()}}
    return snapshot, segments


# ---- System 300: tables as object properties ----------------------------------------------------------------------

P_ADDRESS = hexed('0801', '0802')
P_ASSOCIATION = hexed('0101', '0203', '0201')
# Entry of six bytes: reserved byte, flag byte, DPT main and sub number.
P_OBJECTS = hexed('009c', '0001', '0001') + hexed('0000', '0000', '0000') + hexed('00dc', '0009', '0001')


def property_reading(address=P_ADDRESS, association=P_ASSOCIATION, objects=P_OBJECTS, links=B_LINKS,
                     layout='property_compact', properties=({'resource': 'GroupAddressTable'},)):
    """The snapshot of a System 300 reading; the tables come as element data without count."""
    return {'address': ADDRESS, 'source_sha256': SOURCE, 'segments': [], 'table_properties': list(properties),
            'tables': {'layout': layout, 'address_hex': address.hex(), 'association_hex': association.hex(),
                       'links': [list(link) for link in links]},
            'group_object_table': {'count': len(objects) // 6, 'data_hex': objects.hex()}}


# ---- Memory formats: tables in one absolute block 0x100..0x1FF ----------------------------------------------------

BLOCK_START, BLOCK_SIZE = 0x100, 0x100
ADDRESS_AT, ASSOCIATION_AT, OBJECTS_AT = 0x116, 0x150, 0x180
OWN = '1104'
M_ADDRESS = hexed('03', OWN, '0801', '0802')
# Entry i is the reserved slot of object i: object 0 sends on the first group address, object 2 on the second.
M_ASSOCIATION = hexed('03', '0100', 'fe01', '0202')
# Count, RAM pointer, then (value pointer, configuration, type) per object.
M_OBJECTS = hexed('03', 'aa', '10', '9c', '00', '11', '00', '00', '12', 'dc', '08')
M_LINKS = ((0, G1), (2, G2))


def absolute_block(address: int, size: int, parts: dict, fill: int = 0xFF, **extra) -> dict:
    """A memory block of `size` bytes from `address` with the `parts` ({absolute address: bytes}) in it."""
    raw = bytearray([fill]) * size
    for start, data in parts.items():
        raw[start - address:start - address + len(data)] = data
    return {'id': f'block-{address:x}', 'kind': 'absolute', 'address': address, 'size': size,
            'data_hex': bytes(raw).hex(), 'sha256': digest(bytes(raw)), **extra}


def memory_reading(address=M_ADDRESS, association=M_ASSOCIATION, objects=M_OBJECTS, links=M_LINKS,
                   address_at=ADDRESS_AT, association_at=ASSOCIATION_AT, objects_at=OBJECTS_AT, extra_parts=None):
    """(snapshot, segments) of a memory reading; the block is both the captured and the image segment."""
    parts = {address_at: address, association_at: association, objects_at: objects, **(extra_parts or {})}
    snapshot = {'address': ADDRESS, 'source_sha256': SOURCE, 'table_segments': [],
                'segments': [absolute_block(BLOCK_START, BLOCK_SIZE, parts)],
                'tables': {'layout': 'memory', 'address_location': address_at, 'association_location': association_at,
                           'address_hex': address.hex(), 'association_hex': association.hex(),
                           'links': [list(link) for link in links]},
                'group_object_table': None}
    return snapshot, copy.deepcopy(snapshot['segments'])


def table_segment(index: int, address: int, size: int, parts: dict) -> dict:
    """A captured segment that holds only table `index` (1 address table, 2 association table)."""
    return {**absolute_block(address, size, parts), 'id': f'table-{index}', 'object_index': index}


def split_reading(address=M_ADDRESS, association=M_ASSOCIATION, objects=M_OBJECTS, links=M_LINKS, address_size=58,
                  association_at=ASSOCIATION_AT):
    """(snapshot, segments) of a memory reading with a segment per table: address table 0x116.., association table
    from `association_at`, object table 0x180.., and the block with the association pointer (byte 0x111).
    The image segments are the object table block and the pointer block."""
    association_size = OBJECTS_AT - association_at
    snapshot, _ = memory_reading(address, association, objects, links, association_at=association_at)
    snapshot['table_segments'] = [table_segment(1, ADDRESS_AT, address_size, {ADDRESS_AT: address}),
                                  table_segment(2, association_at, association_size, {association_at: association})]
    snapshot['segments'] = [absolute_block(OBJECTS_AT, 0x40, {OBJECTS_AT: objects}),
                            absolute_block(BLOCK_START, 0x16, {})]
    return snapshot, copy.deepcopy(snapshot['segments'])


def block_bytes(segments, address: int, size: int) -> bytes:
    """The bytes at the absolute `address` in the one segment that holds them."""
    block = next(s for s in segments if s['address'] <= address < s['address'] + s['size'])
    start = address - block['address']
    return bytes.fromhex(block['data_hex'])[start:start + size]


# ---- activation ---------------------------------------------------------------------------------------------------

def activation_of(app, known=None):
    """A replacement of `tables._activation`: device activation from decoded values `known` and the linked
    objects of the captured tables, then the requested values over it (the real activation resolution)."""
    def activation(_app, snapshot, values):
        links = {row[0] for row in snapshot['tables'].get('links', [])}
        before = resolve_activation(app, known or {}, links)
        return requested_activation(app, before, values), before
    return activation


def group(address: int) -> str:
    return format_group_address(address)
