"""Source-bound System-B property/compact table reconstruction.

Complete desired links, proven descriptor flags and activation determine new
relative allocations. The older link-addition API retains its capacity bound.
Neither API grants execution permission or modifies the original capture.
"""
import copy
import binascii
import hashlib
from dataclasses import replace

from knxplain.configuration.communication_tables import build_tables, reset_unlinked_communication
from knxplain.configuration.group_objects import FLAGS
from knxplain.configuration.table_formats import (ASSOCIATION_POINTER, TableBytes, TableCapacityError, formatter_for,
                                                  formatter_name, has_association_pointer, pl_group_responders)
from knxplain.configuration.table_formats.base import PropertyFormat, dynamic_management, table_address
from knxplain.devices.table_image import add_links, format_group_address, parse_group_address, serialize
from knxplain.devices.masks.system_b.schema import parse_property_image
from knxplain.devices.table_data import RawTables
from knxplain.devices.security_mode import snapshot_state
from knxplain.i18n import t, t_plural
from knxplain.products.application import is_secure_enabled

_BUDGET = 4095
_ALLOCATION_LIMIT = 65536
_WORD = 2
_TABLES = (1, 2, 3)
_MEMORY_TABLES = ('address', 'association', 'objects')
_ENTRY_WIDTH = {'property': 4, 'property_compact': 2}
_SYSTEM1_ADDRESSES = 0x119


class TableConfigurationError(ValueError):
    """The requested communication tables cannot be built from this capture with the mask's formatter."""


class CommunicationSecurityError(TableConfigurationError):
    """It adds Data Secure, security proxy and RF multi data after the tables (CommunicationTableFormatter.Apply)."""

    code = 'communication_security_not_supported'


_RF_MEDIUM = 'MT-2'


def _security_detail(snapshot) -> str:
    if snapshot_state(snapshot) == 'on':
        return t(
            'Secure active: the device reports a security mode that is switched on, but tool keys, key tables and '
            'security flags are missing.'
        )
    return t(
        'Security state unknown: the reading does not prove that Secure is switched off in the device. Read the '
        'device again.'
    )


def unsupported_communication_features(app, snapshot=None) -> list[str]:
    """Product and mask facts for which knxplain cannot build complete communication tables.

    A secure-capable product is supported only when the capture proves security mode off: The tables
    are the non-secure ones (docs/developer/configuration/communication-tables.md).
    """
    reasons = []
    if is_secure_enabled(app) and snapshot_state(snapshot) != 'off':
        reasons.append('KNX Data Secure')
    if app.rf_multi_device:
        reasons.append('KNX RF Multi')
    elif app.rf_multi_device is None and app.mask_definition is not None \
            and app.mask_definition.get('MediumTypeRefId') == _RF_MEDIUM:
        reasons.append(t('KNX RF without product information on the RF Multi capability'))
    return reasons


def refuse_unsupported_communication(app, snapshot=None) -> None:
    reasons = unsupported_communication_features(app, snapshot)
    if reasons:
        unsupported = t_plural('{first} is not supported.', '{first} and {second} are not supported.', len(reasons),
                               first=reasons[0], second=reasons[-1])
        detail = ' ' + _security_detail(snapshot) if 'KNX Data Secure' in reasons else ''
        raise CommunicationSecurityError(
            t(
                'Communication tables cannot be rebuilt for this device: {unsupported}{detail} Rebuilding requires '
                'keys and security flags for KNX Data Secure or RF Multi data per group address for KNX RF Multi. '
                'Only parameter changes are allowed, and links, flags and group object activation must stay the same.',
                unsupported=unsupported,
                detail=detail,
            )
        )


def secure_group_addresses(group_addresses: dict) -> set[str]:
    """Group addresses of a raw project marked KNX Data Secure (project format `secure` ↔ `data_secure`)."""
    return {group for group, row in group_addresses.items() if row.get('data_secure')}


def refuse_secure_group_links(app, links, secure_groups) -> None:
    """A secure-capable device linked to a project group address marked KNX Data Secure: knxplain cannot judge or
    provide the group key."""
    if not is_secure_enabled(app):
        return
    marked = sorted({group for _, group in links if group in secure_groups})
    if marked:
        raise CommunicationSecurityError(
            t(
                'Communication tables cannot be rebuilt for this device: linked group addresses are marked as KNX '
                'Data Secure in the project ({addresses}). knxplain does not create group keys.',
                addresses=', '.join(marked),
            )
        )


def apply_table_configuration(app, snapshot, segments, configuration, values):
    """Rebuild the communication tables of the application's formatter from a complete desired link set.

    The captured tables give the object flags, the project activation and the requested flags change them,
    and the mask's formatter writes the model (docs/developer/configuration/communication-tables.md). Links and flags
    may target
    every object number of the application, which also bounds the written table.
    Returns segments, table segments, tables, group object table, relative overlays and change records.
    Rejections are TableCapacityError or TableConfigurationError (also for UnsupportedLayout).
    """
    refuse_unsupported_communication(app, snapshot)
    try:
        return _apply_configuration(app, snapshot, segments, configuration, values)
    except (TableCapacityError, TableConfigurationError):
        raise
    except ValueError as error:
        raise TableConfigurationError(*error.args) from error


def _apply_configuration(app, snapshot, segments, configuration, values):
    if type(configuration) is not dict or set(configuration) != {'links', 'flags'}:
        raise ValueError(t("A table configuration with links and flags is required"))
    links, flags = configuration['links'], configuration['flags']
    if type(links) is not list or len(links) > _BUDGET or type(flags) is not dict or len(flags) > _BUDGET:
        raise ValueError(t("Communication table budget exceeded"))
    layout = (snapshot.get('tables') or {}).get('layout')
    formatter = formatter_for(app, four_byte_associations=_ENTRY_WIDTH.get(layout) == 4)
    from knxplain.downloads.mask_features import table_storage
    if table_storage(app) == 'property':
        return _apply_object_properties(app, snapshot, segments, formatter, configuration, values)
    if isinstance(formatter, PropertyFormat):
        return _apply_property(app, snapshot, segments, formatter, configuration, values)
    return _apply_memory(app, snapshot, segments, formatter, configuration, values)


def _captured_base(app, snapshot, formatter) -> TableBytes:
    """The captured table bytes as the apply functions below hand them to the formatter."""
    from knxplain.downloads.mask_features import table_storage
    tables = snapshot['tables']
    if table_storage(app) == 'property':
        group = snapshot['group_object_table']
        return TableBytes(bytes.fromhex(tables['address_hex']), bytes.fromhex(tables['association_hex']),
                          bytes.fromhex(group['data_hex']))
    if isinstance(formatter, PropertyFormat):
        tables, group = _captured_tables(snapshot)
        return _snapshot_bytes(tables, group, _ENTRY_WIDTH[tables['layout']])
    if tables.get('layout') != 'memory':
        raise ValueError(t("Unsupported or missing communication table format"))
    locations = {'address': tables['address_location'], 'association': tables['association_location'],
                 'objects': table_address(app, 'ComObjectTable')}
    places = _places(snapshot.get('table_segments', []) + snapshot['segments'], locations)
    return TableBytes(*(_slice(*places[key]) for key in _MEMORY_TABLES), locations)


def _captured_objects(app, snapshot):
    """The group objects of the table a reading holds, parsed by the formatter of its mask, or None."""
    try:
        layout = (snapshot.get('tables') or {}).get('layout')
        formatter = formatter_for(app, four_byte_associations=_ENTRY_WIDTH.get(layout) == 4)
        return formatter.parse(app, _captured_base(app, snapshot, formatter)).objects
    except (KeyError, ValueError, TypeError, AttributeError):
        return None


def captured_object_flags(app, snapshot) -> dict[int, dict[str, bool]] | None:
    """Flags per object number of the group object table a reading holds, or None without a usable table.

    A reading of a mask without a formatter or without the tables says nothing about flags; callers then leave the
    project flags alone."""
    objects = _captured_objects(app, snapshot)
    return None if objects is None else {entry.number: dict(entry.flags) for entry in objects}


def captured_object_sizes(app, snapshot) -> dict[int, int] | None:
    """Size code per object number of the group object table a reading holds, or None without a usable table."""
    objects = _captured_objects(app, snapshot)
    return None if objects is None else {entry.number: entry.size_code for entry in objects}


def _desired(app, snapshot, captured, configuration, values, first):
    """Model, validated link pairs, active object numbers and activation conflicts of the requested
    configuration.

    `first` is the lowest object number of the format: 1 for property tables, 0 for memory tables.
    """
    requested, before = _activation(app, snapshot, values)
    notes = activation_notes(app, before, requested, values)
    resolved = _without_inferences(app, requested, _contradicted_inferences(app, captured, before))
    active_refs = _active_refs(app, resolved)
    unknown = {n for n, state in resolved.numbers.items() if state is None} | resolved.open_numbers
    active, numbers = set(active_refs), range(first, _object_count(app) + 1)
    unlocked = (_linked_active(snapshot, captured, unknown) | resolved.open_numbers) - resolved.conflicts.keys()
    changes = _flag_changes(configuration['flags'], numbers,
                            unknown - {n for n in unlocked if _captured_active(captured, n)})
    _require_explicit_flags(captured, active, {n for n, s in before.numbers.items() if s is True}, changes)
    previous = {tuple(row) for row in snapshot['tables'].get('links', [])}
    pairs = _link_pairs(configuration['links'], numbers, active, unknown, previous)
    fresh = {number for number, _ in pairs} - {row[0] for row in previous}
    return _model(app, captured, changes, pairs, active_refs, unknown, fresh), pairs, active, notes


def _record(configuration, active, warnings=()) -> dict:
    """Change record; `warnings` are only present when there are some. build_image moves
    them into the image `warnings`."""
    record = {'kind': 'communication_table_rebuild', 'target': ['tables', 1, 2, 3],
              'links': copy.deepcopy(configuration['links']), 'flags': copy.deepcopy(configuration['flags']),
              'active_objects': sorted(active)}
    return {**record, 'warnings': list(warnings)} if warnings else record


def _apply_property(app, snapshot, segments, formatter, configuration, values):
    """System B: relative allocations may grow; no future base address is selected here."""
    tables, group = _captured_tables(snapshot)
    width = _ENTRY_WIDTH[tables['layout']]
    captured = formatter.parse(app, _snapshot_bytes(tables, group, width))
    model, pairs, active, notes = _desired(app, snapshot, captured, configuration, values, 1)
    old = _baseline_segments(app, segments, tables, group, snapshot)
    written = formatter.format(app, model, TableBytes(*(bytes.fromhex(old[obj]['data_hex']) for obj in _TABLES)))
    bodies = (written.address, written.association, written.objects)
    overlays = [_overlay(old[obj], body) for obj, body in zip(_TABLES, bodies)]
    count = max(len(model.objects) - 1, 0)  # object 0 is no group object; an empty model has no entry at all
    address, association, objects = (body[_WORD:_WORD + size] for body, size in
                                     zip(bodies, (2 * len(model.addresses), width * len(model.associations),
                                                  2 * count)))
    tables.update(address_hex=address.hex(), association_hex=association.hex(),
                  links=sorted([obj, format_group_address(ga)] for obj, ga in pairs))
    if 'acknowledge_hex' in tables:
        tables['acknowledge_hex'] = written.acknowledge.hex()
    group.update(count=count, data_hex=objects.hex(), sha256=hashlib.sha256(objects).hexdigest())
    return (_apply_overlays(segments, overlays), copy.deepcopy(snapshot.get('table_segments', [])), tables, group,
            overlays, [_record(configuration, active, [*notes, *captured.warnings, *written.warnings])])


def _apply_object_properties(app, snapshot, segments, formatter, configuration, values):
    """System 300: element data without count of OT 1/2 PID 23 and OT 9 PID 51 (6-byte object entries). The
    rebuilt tables replace the captured ones; build_resources turns them into the WriteProp data and counts."""
    tables, group = copy.deepcopy(snapshot.get('tables')), copy.deepcopy(snapshot.get('group_object_table'))
    if not tables or tables.get('layout') not in _ENTRY_WIDTH or not group or not snapshot.get('table_properties'):
        raise ValueError(t("Unsupported or missing communication table format"))
    base = TableBytes(bytes.fromhex(tables['address_hex']), bytes.fromhex(tables['association_hex']),
                      bytes.fromhex(group['data_hex']))
    captured = formatter.parse(app, base)
    model, pairs, active, notes = _desired(app, snapshot, captured, configuration, values, 1)
    written = formatter.format(app, model, base)
    counts = formatter.element_counts(written)
    tables.update(address_hex=written.address.hex(), association_hex=written.association.hex(),
                  links=sorted([obj, format_group_address(ga)] for obj, ga in pairs))
    group.update(count=counts['objects'], data_hex=written.objects.hex(),
                 sha256=hashlib.sha256(written.objects).hexdigest())
    return (copy.deepcopy(segments), copy.deepcopy(snapshot.get('table_segments', [])), tables, group, [],
            [_record(configuration, active, [*notes, *captured.warnings, *written.warnings])])


def _apply_memory(app, snapshot, segments, formatter, configuration, values):
    """Memory formats: address and association table in captured table or code segments, objects in the
    ComObjectTable code segment. Every table keeps its captured allocation; dynamic table management moves the
    association table within the captured address and association blocks."""
    tables = copy.deepcopy(snapshot.get('tables'))
    if not tables or tables.get('layout') != 'memory':
        raise ValueError(t("Unsupported or missing communication table format"))
    table_segments, segments = copy.deepcopy(snapshot.get('table_segments', [])), copy.deepcopy(segments)
    blocks = table_segments + segments
    locations = {'address': tables['address_location'], 'association': tables['association_location'],
                 'objects': table_address(app, 'ComObjectTable')}
    places = _places(blocks, locations)
    base = TableBytes(*(_slice(*places[key]) for key in _MEMORY_TABLES), locations)
    captured = formatter.parse(app, base)
    model, _, active, notes = _desired(app, snapshot, captured, configuration, values, 0)
    written = formatter.format(app, model, base)
    _check_allocation(app, base, written)
    _check_overlap(written)
    for key in _MEMORY_TABLES:
        _write(*places[key], getattr(written, key), written.locations[key] - locations[key])
    for start, end in _invalidated_ranges(app, written):
        _exclude(blocks, start, end)
    if has_association_pointer(app):
        _write_association_pointer(segments, written.locations['association'])
    _update_memory_tables(tables, written, pl_group_responders(app))
    return (segments, table_segments, tables, copy.deepcopy(snapshot.get('group_object_table')), [],
            [_record(configuration, active, [*notes, *captured.warnings, *written.warnings])])


def _covering(blocks, location) -> tuple[dict, int]:
    found = [b for b in blocks if b['address'] <= location < b['address'] + b['size']]
    if len(found) != 1:
        raise ValueError(t('No unique read memory block at address 0x{address}.', address=f'{location:X}'))
    return found[0], location - found[0]['address']


def memory_table_ranges(app, snapshot, objects=_TABLES) -> list[tuple[int, int]]:
    """Captured absolute range [start, end) of each named table (1 address, 2 association, 3 group objects) of a
    memory format, as the rebuild places it; empty for property formats. The real scope check allows table
    rebuild bytes only there. A table ends where the next table of its block starts, the last one at the block
    end, so the range is coarse there; the byte-identical rebuild remains the main guard."""
    tables = snapshot.get('tables') or {}
    if tables.get('layout') != 'memory':
        return []
    locations = {'address': tables['address_location'], 'association': tables['association_location'],
                 'objects': table_address(app, 'ComObjectTable')}
    places = _places(snapshot.get('table_segments', []) + snapshot['segments'], locations)
    wanted = {key for number, key in zip(_TABLES, _MEMORY_TABLES) if number in objects}
    return [(block['address'] + start, block['address'] + end)
            for key, (block, start, end) in places.items() if key in wanted]


def _places(blocks, locations) -> dict[str, tuple[dict, int, int]]:
    """Block, start and end offset of each table; a table ends where the next table of its block starts."""
    found = {key: _covering(blocks, location) for key, location in locations.items()}
    places = {}
    for key, (block, offset) in found.items():
        later = [o for b, o in found.values() if b is block and o > offset]
        places[key] = block, offset, min(later, default=block['size'])
    return places


def _slice(block, start, end) -> bytes:
    return bytes.fromhex(block['data_hex'])[start:end]


def _check_overlap(written) -> None:
    ranges = sorted((written.locations[key], len(getattr(written, key))) for key in _MEMORY_TABLES)
    for (start, size), (following, _) in zip(ranges, ranges[1:]):
        if start + size > following:
            raise TableCapacityError(t('The rebuilt communication tables overlap in memory.'))


def _check_allocation(app, base, written) -> None:
    """New tables stay within the captured blocks; dynamic management shares one block for both tables."""
    groups = [('address', 'association')] if dynamic_management(app) else [('address',), ('association',)]
    for keys in groups + [('objects',)]:
        if sum(len(getattr(written, k)) for k in keys) > sum(len(getattr(base, k)) for k in keys):
            raise TableCapacityError(t('The communication tables exceed the read memory range.'))


def _write(block, start, end, data, moved) -> None:
    """A table segment that holds only this table may move or resize with it; otherwise the table is written in
    place within its own range."""
    if 'object_index' in block and start == 0 and end == block['size']:
        _store(block, data)
        block['address'] += moved
        return
    if moved or len(data) > end - start:
        raise TableCapacityError(t('The table leaves its read memory range.'))
    raw = bytes.fromhex(block['data_hex'])
    _store(block, raw[:start] + data + raw[start + len(data):])


def _invalidated_ranges(app, written) -> list[tuple[int, int]]:
    """Static path of every memory formatter: The tables
    written afterwards set their mask again, so only the bytes behind the new tables stay invalid."""
    address, association = written.locations['address'], written.locations['association']
    if dynamic_management(app):
        return _dynamic_invalidated_range(app, written)
    ranges = []
    if app.address_table_max is not None:
        ranges.append((address + 3 + 2 * (written.address[0] - 1), address + 3 + 2 * app.address_table_max))
    if app.association_table_max is not None:
        ranges.append((association + 1 + 2 * written.association[0], association + 1 + 2 * app.association_table_max))
    return [(start, end) for start, end in ranges if start < end]


def _dynamic_invalidated_range(app, written) -> list[tuple[int, int]]:
    """System 1 dynamic path: Both nominal association table above 0x119 are rewritten from 0x116 on, so the bytes
    behind the association table stay
    invalid. The other formatters invalidate nothing on the dynamic path."""
    nominal = table_address(app, 'AssociationTable')
    if formatter_name(app) != 'System1' or nominal <= _SYSTEM1_ADDRESSES or app.association_table_max is None:
        return []
    start = written.locations['association'] + 1 + 2 * written.association[0]
    end = nominal + 1 + 2 * app.association_table_max
    return [(start, end)] if start < end else []


def _exclude(blocks, start, end) -> None:
    """Write mask 0 for the bytes of [start, end) in every block."""
    for block in blocks:
        low, high = max(start, block['address']), min(end, block['address'] + block['size'])
        if low >= high:
            continue
        mask = bytearray.fromhex(block.get('write_mask_hex', 'ff' * block['size']))
        mask[low - block['address']:high - block['address']] = bytes(high - low)
        block['write_mask_hex'] = mask.hex()


def _store(block, data) -> None:
    block.update(size=len(data), data_hex=data.hex(), sha256=hashlib.sha256(data).hexdigest())
    if 'candidate_crc16_ccitt_false' in block:
        block['candidate_crc16_ccitt_false'] = f'{binascii.crc_hqx(data, 0xffff):04x}'


def _write_association_pointer(segments, location) -> None:
    segment, offset = _covering(segments, ASSOCIATION_POINTER)
    raw = bytearray.fromhex(segment['data_hex'])
    raw[offset] = location & 0xFF
    _store(segment, bytes(raw))


def _update_memory_tables(tables, written, pl) -> None:
    address = written.address[:1 + 2 * written.address[0]]
    association = written.association[:1 + 2 * written.association[0]]
    locations = written.locations['address'], written.locations['association']
    links = RawTables('memory', address, association, *locations, pl).decode().links
    tables.update(address_hex=address.hex(), association_hex=association.hex(), address_location=locations[0],
                  association_location=locations[1], links=sorted([number, group] for number, group in links))


def _captured_tables(snapshot):
    tables = copy.deepcopy(snapshot.get('tables'))
    group = copy.deepcopy(snapshot.get('group_object_table'))
    if (not tables or tables.get('layout') not in _ENTRY_WIDTH or not group
            or len(bytes.fromhex(group['data_hex'])) != 2 * group['count']):
        raise ValueError(t("Unsupported or missing communication table format"))
    return tables, group


def _snapshot_bytes(tables, group, width) -> TableBytes:
    address, association = bytes.fromhex(tables['address_hex']), bytes.fromhex(tables['association_hex'])
    return TableBytes((len(address) // 2).to_bytes(_WORD, 'big') + address,
                      (len(association) // width).to_bytes(_WORD, 'big') + association,
                      group['count'].to_bytes(_WORD, 'big') + bytes.fromhex(group['data_hex']),
                      acknowledge=bytes.fromhex(tables.get('acknowledge_hex', '')))


def _activation(app, snapshot, values):
    """Requested and device activation, resolved from the device first (configuration/activation_resolution.py):
    the captured links are the evidence of the device state, the requested values apply over it."""
    from knxplain.configuration.activation_resolution import requested_activation, resolve_activation
    from knxplain.configuration.decoding import decode_snapshot
    before_values = decode_snapshot(app, snapshot, address=snapshot['address'],
                                    product_sha256=snapshot['source_sha256'])['values']
    links = {row[0] for row in snapshot['tables'].get('links', [])}
    before = resolve_activation(app, before_values, links)
    return requested_activation(app, before, values), before


def activation_notes(app, before, requested, values) -> list[str]:
    """Image warnings: device conflicts, then requested (de)activations resting on a manufacturer default."""
    from knxplain.configuration.activation_resolution import default_notes
    return [requested.conflicts[n] for n in sorted(requested.conflicts)] + default_notes(app, before, requested, values)


def _contradicted_inferences(app, captured, before) -> set[int]:
    """Numbers that link evidence or a manufacturer default decides against the captured object table: device data
    wins. An inferred active reference must have the captured size and priority, an inferred inactive object must
    not be active in the capture."""
    from knxplain.configuration.activation_resolution import INFERRED
    from knxplain.configuration.object_size import priority_code, size_code
    refs = _active_refs(app, before)
    result = set()
    for number, source in before.sources.items():
        if source not in INFERRED or number >= len(captured.objects):
            continue
        entry = captured.objects[number]
        if before.numbers[number] is False:
            contradicted = entry.active
        else:
            ref = app.object_ref(refs[number]) if number in refs else None
            contradicted = ref is None or (entry.priority, entry.size_code) != (priority_code(ref.priority),
                                                                                size_code(ref.object_size))
        if contradicted:
            result.add(number)
    return result


def _without_inferences(app, resolved, numbers):
    """The requested activation with the contradicted, unchanged inferred decisions left open."""
    from knxplain.configuration.activation_resolution import INFERRED
    open_numbers = {n for n in numbers if resolved.sources.get(n) in INFERRED}
    if not open_numbers:
        return resolved
    refs = {ref: None if app.object_ref(ref).number in open_numbers else state for ref, state in resolved.refs.items()}
    return replace(resolved, refs=refs, numbers={**resolved.numbers, **dict.fromkeys(open_numbers)},
                   sources={n: s for n, s in resolved.sources.items() if n not in open_numbers},
                   open_numbers=resolved.open_numbers - open_numbers)


def _active_refs(app, resolved) -> dict:
    """Active ref id per object number. References without an object number have no table entry."""
    return {app.object_ref(ref).number: ref for ref, state in resolved.refs.items()
            if state is True and app.object_ref(ref).number is not None}


def _object_count(app) -> int:
    """Highest object number of the application; the written object table ends there."""
    return max((ref.number for ref in app.object_refs().values() if ref.number is not None), default=0)


def _linked_active(snapshot, captured, unknown) -> set[int]:
    """Undecided objects with a link in the captured association table take flag changes.

    A captured link proves
    the object active on the device. The object must also be active in the captured object table, because the
    model keeps undecided objects exactly as active as captured (_captured_active).
    """
    linked = {row[0] for row in snapshot['tables'].get('links', [])}
    return {number for number in unknown & linked if _captured_active(captured, number)}


def _flag_changes(flags, numbers, unknown) -> dict[int, dict]:
    changes = {}
    for key, requested in flags.items():
        if (type(key) is not str or not key.isascii() or not key.isdigit() or str(int(key)) != key
                or int(key) not in numbers):
            raise ValueError(t("Flag target is no object of the application"))
        if int(key) in unknown:
            raise ValueError(t("Project object activation context required for flags"))
        if (type(requested) is not dict or set(requested) != set(FLAGS)
                or any(type(v) is not bool for v in requested.values())):
            raise ValueError(t("All six communication flags must be explicit booleans"))
        changes[int(key)] = requested
    return changes


def _require_explicit_flags(captured, active, before_active, changes) -> None:
    """A newly active object without captured communication flag needs explicit flags.

    An explicit false flag is an intentional disabled active object.
    """
    for number in active - before_active - changes.keys():
        if number < len(captured.objects) and not captured.objects[number].flags['communication']:
            raise ValueError(t("Object activation requires explicit communication flags"))


def _link_pairs(links, numbers, active, unknown, previous) -> list[tuple[int, int]]:
    pairs = []
    for row in links:
        if type(row) is not list or len(row) != 2 or type(row[0]) is not int or row[0] not in numbers:
            raise ValueError(t("Link requires an active object with a known descriptor"))
        if row[0] not in active and not (row[0] in unknown and tuple(row) in previous):
            raise ValueError(t("Project object activation context required for new links"))
        if type(row[1]) is not str:
            raise ValueError(t("Noncanonical group address"))
        address = parse_group_address(row[1])
        if address == 0 or format_group_address(address) != row[1]:
            raise ValueError(t("Noncanonical group address"))
        pairs.append((row[0], address))
    if len(pairs) != len(set(pairs)):
        raise ValueError(t("Duplicate group links"))
    return pairs


def _captured_active(captured, number) -> bool:
    """Undecided objects keep the activity the device shows (read rule of
    docs/developer/configuration/communication-tables.md)."""
    return number < len(captured.objects) and captured.objects[number].active


def _model(app, captured, changes, pairs, active_refs, unknown, fresh=frozenset()):
    """Model from the captured flags with the requested changes.

    Active objects take priority and type from their active reference. Undecided objects that the device
    shows active have no known reference, so their priority and type stay as captured. Project format 6
    holds no sending flag per link: a link that the captured tables hold keeps their sending state, a new link
    is sending if its object has no sending link (communication_tables._sending), and removing a sending link
    promotes a kept link of the object (_promoted). Project links carry no acknowledge information
    either: an address that stays in the table keeps its captured PL group responder state, a new address is
    no responder.
    """
    proven = captured.objects
    undecided = {n for n in unknown if _captured_active(captured, n)}
    flags = {o.number: {**o.flags, **changes.get(o.number, {})} for o in proven}
    for number in (fresh - changes.keys()) if reset_unlinked_communication(app) else ():
        _enable_new_link(app, flags, number, active_refs)
    sending = _promoted(_captured_sending(captured), pairs)
    links = [(number, format_group_address(address), sending.get((address, number))) for number, address in pairs]
    model = build_tables(app, flags=flags, links=links, active=set(active_refs) | undecided,
                         reset_unlinked=reset_unlinked_communication(app), active_refs=active_refs)
    objects = tuple(replace(o, priority=proven[o.number].priority, size_code=proven[o.number].size_code)
                    if o.number in undecided else o for o in model.objects)
    return replace(model, objects=objects, responders=captured.responders & frozenset(model.addresses))


def _enable_new_link(app, flags, number, active_refs) -> None:
    """A mask that resets unlinked objects clears their communication flag, so a captured False says
    nothing about the product default. The first link of an object the project does not hold (the project's flags
    come with the table configuration) and without flag change gets the default back."""
    ref = app.object_ref(active_refs[number]) if number in active_refs else None
    if ref is not None and number in flags and not flags[number]['communication']:
        flags[number] = {**flags[number], 'communication': ref.default_flags['communication']}


def _promoted(sending: dict[tuple[int, int], bool], pairs) -> dict[tuple[int, int], bool]:
    """An object that loses its captured sending link sends on its first kept captured link. The captured table order
    stands in for the connector order. Without kept links the first new link sends (communication_tables)."""
    kept = {(address, number) for number, address in pairs}
    removed = {number for (address, number), flag in sending.items() if flag and (address, number) not in kept}
    result = dict(sending)
    for number in removed:
        first = next((key for key in sending if key[1] == number and key in kept), None)
        if first is not None:
            result[first] = True
    return result


def _captured_sending(captured) -> dict[tuple[int, int], bool]:
    """Sending state per (group address, object number) of every valid captured association, in table order."""
    sending = {}
    for index, number, flag in captured.associations:
        if 0 <= index < len(captured.addresses):
            key = (captured.addresses[index], number)
            sending[key] = sending.get(key, False) or flag
    return sending


def _baseline_segments(app, segments, tables, group, snapshot) -> dict[int, dict]:
    """Captured relative allocation of each table object, starting with the captured table."""
    from knxplain.downloads.resources import build_resources
    baseline = build_resources(app, {'segments': segments, 'tables': tables, 'group_object_table': group,
                                     'source_snapshot': snapshot})
    if baseline['blockers']:
        raise ValueError(t("Captured communication resources are inconsistent"))
    found = {}
    for obj in _TABLES:
        old = [s for s in baseline['relative_segments'] if s['object_index'] == obj]
        if len(old) != 1:
            raise ValueError(t("Missing complete table allocation"))
        found[obj] = old[0]
    return found


def _overlay(old: dict, updated: bytes) -> dict:
    if len(updated) > _ALLOCATION_LIMIT:
        raise ValueError(t("Communication allocation limit exceeded"))
    return {**old, 'size': len(updated), 'data_hex': updated.hex(), 'sha256': hashlib.sha256(updated).hexdigest(),
            'source': 'explicit_communication_configuration', 'write_mask_hex': 'ff' * len(updated)}


def _apply_overlays(segments, overlays):
    result = copy.deepcopy(segments)
    by_obj = {s['object_index']: s for s in overlays}
    for s in result:
        if s.get('kind') == 'relative' and s.get('object_index') in by_obj:
            replacement = by_obj[s['object_index']]
            s.update(size=replacement['size'], data_hex=replacement['data_hex'], sha256=replacement['sha256'])
    return result


def apply_link_additions(app, snapshot, segments, additions, values):
    refuse_unsupported_communication(app, snapshot)
    if not isinstance(additions, list) or not additions or len(additions) > 256:
        raise ValueError(t("Invalid bounded link additions"))
    if snapshot.get('tables') is None:
        raise ValueError(t("Only captured System-B property tables supported"))
    active = {number for number, state in _activation(app, snapshot, values)[0].numbers.items() if state is True}
    pairs = []
    for row in additions:
        if (not isinstance(row, list) or len(row) != 2 or type(row[0]) is not int
                or row[0] not in active or not isinstance(row[1], str)):
            raise ValueError(t("Link addition requires a known active object"))
        group = parse_group_address(row[1])
        if group == 0 or format_group_address(group) != row[1]:
            raise ValueError(t("Link requires a canonical nonzero group address"))
        if not 1 <= row[0] <= (snapshot.get('group_object_table') or {}).get('count', 0):
            raise ValueError(t("Link object is not present in the captured object table"))
        pairs.append((row[0], group))
    tables = copy.deepcopy(snapshot.get('tables'))
    if tables is None or tables['layout'] != 'property':
        raise ValueError(t("Only captured System-B property tables supported"))
    baseline = parse_property_image(bytes.fromhex(tables['address_hex']), bytes.fromhex(tables['association_hex']))
    if len(set(pairs)) != len(pairs) or any(pair in baseline.links() for pair in pairs):
        raise ValueError(t("Duplicate or already existing link addition"))
    candidate = add_links(baseline, pairs)
    addresses, associations = serialize(candidate)
    result = copy.deepcopy(segments)
    for obj, raw, count in ((1, addresses, len(candidate.addresses)), (2, associations, len(candidate.associations))):
        matches = [
            s for s in result if s.get('kind') == 'relative' and s.get('object_index') == obj and s.get('offset') == 0
        ]
        if len(matches) != 1:
            raise ValueError(t("Link changes require complete captured table allocations"))
        segment = matches[0]
        old = bytes.fromhex(segment['data_hex'])
        previous = bytes.fromhex(tables['address_hex' if obj == 1 else 'association_hex'])
        previous_count = len(baseline.addresses) if obj == 1 else len(baseline.associations)
        if not old.startswith(previous_count.to_bytes(2, 'big') + previous):
            raise ValueError(t("Captured table memory conflicts with property bytes"))
        prefix = count.to_bytes(2, 'big') + raw
        if len(prefix) > len(old):
            raise ValueError(t("Link addition exceeds captured allocation capacity"))
        updated = prefix + old[len(prefix):]
        segment.update(data_hex=updated.hex(), sha256=hashlib.sha256(updated).hexdigest(),
                       candidate_crc16_ccitt_false=f'{binascii.crc_hqx(updated, 0xffff):04x}')
    tables.update(
        address_hex=addresses.hex(),
        association_hex=associations.hex(),
        links=sorted(
            [number, group] for number, group in RawTables('property', addresses, associations).decode().links
        ),
    )
    changes = [{'kind': 'group_link_addition', 'object_number': obj, 'group_address': group,
                'target': ['tables', 1, 2]} for obj, group in additions]
    return result, tables, changes
