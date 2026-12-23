"""Communication table memory of the full capture (docs/developer/configuration/communication-tables.md §2, "Umsetzung
in knxplain").

Memory formats keep the address and association table in the code segments that the product names in
`Static/AddressTable` and `Static/AssociationTable`; they are captured whole as `table_segments`. The object table
is the `ComObjectTable` code segment, already part of the read plan. System 1 and System 2 also need the product
segment that holds the association table pointer 0x111. Property formats need no memory.
"""
import hashlib

from knxplain.configuration.errors import ConfigurationReadError
from knxplain.configuration.table_formats import ASSOCIATION_POINTER, formatter_for, has_association_pointer
from knxplain.configuration.table_formats.base import PropertyFormat, dynamic_management
from knxplain.devices.masks.errors import UnsupportedLayout
from knxplain.i18n import t
from knxplain.products.application import _child, _children

_TABLES = ((1, 'AddressTable', 'address'), (2, 'AssociationTable', 'association'))


def memory_format(app) -> bool:
    try:
        return not isinstance(formatter_for(app), PropertyFormat)
    except UnsupportedLayout:
        return False


def _code(app) -> list:
    return _children(_child(_child(app.program, 'Static'), 'Code'), 'AbsoluteSegment')


def _bounds(node) -> tuple[int, int]:
    start, size = int(node.get('Address', '-1')), int(node.get('Size', '0'))
    if not 0 <= start < start + size <= 65536:
        raise ConfigurationReadError(t('Invalid table range in the product file.'))
    return start, size


def with_pointer_segment(app, plan) -> dict:
    """Adds the product segment that holds 0x111 when the formatter writes the pointer byte; without such a
    segment the plan stays and the table rebuild later refuses with a clear 0x111 error."""
    static = _child(app.program, 'Static')
    if _child(static, 'AssociationTable') is None or not has_association_pointer(app):
        return plan
    if any(s['kind'] == 'absolute' and s['address'] <= ASSOCIATION_POINTER < s['address'] + s['size']
           for s in plan['segments']):
        return plan
    covering = [n for n in _code(app) if _bounds(n)[0] <= ASSOCIATION_POINTER < sum(_bounds(n))]
    if len(covering) != 1:
        return plan
    start, size = _bounds(covering[0])
    segment = {'id': covering[0].get('Id'), 'kind': 'absolute', 'address': start, 'size': size}
    return {**plan, 'segments': [*plan['segments'], segment]}


def _table_segments(app):
    """(index, key, table element, code segment) of each declared table; a declared table must name an existing
    product code segment."""
    static = _child(app.program, 'Static')
    code = {n.get('Id'): n for n in _code(app)}
    found = []
    for index, name, key in _TABLES:
        table = _child(static, name)
        if table is None:
            continue
        node = code.get(table.get('CodeSegment'))
        if node is None:
            raise ConfigurationReadError(t('The product file names no existing code segment for {name}.', name=name))
        found.append((index, key, table, node))
    return found


def table_extents(app, plan) -> list[dict]:
    """Product code segments of the declared tables that the read plan does not read already, each once."""
    taken = {s['id'] for s in plan['segments']}
    result = []
    for index, _, _, node in _table_segments(app):
        if node.get('Id') in taken:
            continue
        taken.add(node.get('Id'))
        start, size = _bounds(node)
        result.append({'object_index': index, 'code_segment': node.get('Id'), 'address': start, 'size': size})
    return result


def _locations(app) -> dict[str, int]:
    return {key: _bounds(node)[0] + int(table.get('Offset', '0')) for _, key, table, node in _table_segments(app)}


DEVICE_POINTER = 'device_pointer'


class DynamicTableBounds(ValueError):
    """Device table locations outside the dynamic-management bounds; the message names the failed bound."""


def _bound(condition, bound: str) -> None:
    if not condition:
        raise DynamicTableBounds(
            t('The association table lies outside the bounds of the dynamic table management: {bound}.', bound=bound))


def dynamic_extents(app, tables: dict, segments: list[dict]) -> list[dict]:
    """Table extents under dynamic table management, located by the device
    (docs/developer/configuration/communication-tables.md §2,
    dynamic management): the address table at its fixed product location, the association table at its product
    location or directly behind the addresses, ending within the nominal reservation. Extents run from the address
    segment start to the association table and from there to the end of the association segment. Raises
    DynamicTableBounds when a bound fails or the extents overlap a segment the read plan reads anyway."""
    nodes = {key: node for _, key, _, node in _table_segments(app)}
    _bound(set(nodes) == {'address', 'association'}, t('address and association table are not both declared'))
    _bound(app.association_table_max is not None, t('the product file names no capacity of the association table'))
    product = _locations(app)
    address, association = tables.get('address_location'), tables.get('association_location')
    _bound(address == product['address'], t('the address table is not at its product address'))
    address_end = address + len(bytes.fromhex(tables.get('address_hex', '')))
    _bound(association in {product['association'], address_end},
           t('the association table is neither at its product address nor directly behind the address table'))
    start, end = _bounds(nodes['address'])[0], sum(_bounds(nodes['association']))
    _bound(start <= address < address_end <= association < end, t('the tables are not in their code segments'))
    reserved = product['association'] + 1 + 2 * app.association_table_max
    _bound(association + len(bytes.fromhex(tables.get('association_hex', ''))) <= min(end, reserved),
           t('the association table ends behind its code segment or the reservation'))
    _bound(not any(s['address'] < end and start < s['address'] + s['size'] for s in segments),
           t('the table range overlaps a read segment'))
    return [{'object_index': 1, 'code_segment': nodes['address'].get('Id'), 'address': start,
             'size': association - start},
            {'object_index': 2, 'code_segment': nodes['association'].get('Id'), 'address': association,
             'size': end - association}]


def device_located(app, snapshot: dict) -> bool:
    """The table locations of the snapshot are device state within the dynamic-management bounds, so a deviation
    from the product locations needs no MCB evidence."""
    records = snapshot.get('table_segments') or []
    if not (records and dynamic_management(app) and all(s.get('extent_source') == DEVICE_POINTER for s in records)):
        return False
    try:
        expected = dynamic_extents(app, snapshot.get('tables') or {}, snapshot.get('segments', []))
    except DynamicTableBounds:
        return False
    keys = ('object_index', 'code_segment', 'address', 'size')
    return [{k: s.get(k) for k in keys} for s in records] == expected


def pointer_error(app, snapshot: dict) -> str | None:
    """Under dynamic management the captured byte 0x111 must name the association table the reader located (by
    the pointer resource or PID 7). A byte that was not captured is refused too: the location must not rest on
    PID 7 alone."""
    if not (dynamic_management(app) and has_association_pointer(app)):
        return None
    location = snapshot['tables'].get('association_location')
    for s in snapshot.get('segments', []) + snapshot.get('procedure_segments', []):
        if s.get('kind') == 'absolute' and s['address'] <= ASSOCIATION_POINTER < s['address'] + s['size']:
            if bytes.fromhex(s['data_hex'])[ASSOCIATION_POINTER - s['address']] != location & 0xFF:
                return t('Byte 0x111 contradicts the association table that the device reported.')
            return None
    return t('Byte 0x111 was not read.')


PROCEDURE_SOURCE = 'mask_procedure'


def procedure_segment_id(address: int) -> str:
    return f'mask-procedure-{address:04X}'


async def capture_procedure_memory(conn, app, record, *, memory_read):
    """Memory the mask Load procedure writes from the image but no product segment holds, e.g. the BCU system
    area with the association table pointer 0x111 (docs/developer/configuration/communication-tables.md §4)."""
    from knxplain.downloads.mask_features import procedure_image_ranges
    record['procedure_segments'] = []
    for start, size in procedure_image_ranges(app, record):
        raw = await memory_read(conn, start, size)
        if len(raw) != size:
            raise ConfigurationReadError(t('The memory of the mask procedure was not read completely.'))
        record['procedure_segments'].append({'id': procedure_segment_id(start), 'kind': 'absolute',
                                             'address': start, 'size': size, 'source': PROCEDURE_SOURCE,
                                             'data_hex': raw.hex(), 'sha256': hashlib.sha256(raw).hexdigest()})


def _capture_extents(app, record, plan) -> tuple[list[dict], dict, str]:
    """Extents, expected table locations and provenance: device locations under dynamic management, otherwise the
    product locations, which a reader location equals already (table_layout_conflicts)."""
    if not dynamic_management(app):
        return table_extents(app, plan), _locations(app), 'product_code_segment'
    try:
        extents = dynamic_extents(app, record['tables'], plan['segments'])
    except DynamicTableBounds as error:
        raise ConfigurationReadError(error.args[0]) from error
    return extents, {key: record['tables'][f'{key}_location'] for _, _, key in _TABLES}, DEVICE_POINTER


async def capture_table_segments(conn, app, record, tables, plan, *, memory_read):
    """Each extent must hold the tables just read at their locations. A location goes into `tables` only where
    the family reader had none (property-read System 300 tables)."""
    extents, locations, source = _capture_extents(app, record, plan)
    for extent in extents:
        start, size = extent['address'], extent['size']
        raw = await memory_read(conn, start, size)
        if len(raw) != size:
            raise ConfigurationReadError(t('The table memory was not read completely.'))
        for _, _, key in _TABLES:
            location, active = locations.get(key), getattr(tables, key)
            if location is None or not start <= location < start + size:
                continue
            if raw[location - start:location - start + len(active)] != active:
                raise ConfigurationReadError(
                    t('The table memory of the product file does not hold the tables that were read.'))
            if record['tables'][f'{key}_location'] is None:
                record['tables'][f'{key}_location'] = location
        record['table_segments'].append({**extent, 'extent_source': source, 'data_hex': raw.hex(),
                                         'sha256': hashlib.sha256(raw).hexdigest()})
