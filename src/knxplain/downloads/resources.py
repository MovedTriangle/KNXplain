"""Prepare typed image resources and bind them to an OFFLINE load program.

The source recipe remains unchanged. Profile table templates are specialized
using their declared System-B resources, never using old absolute table bases.
This module has no transport and grants no execution permission.
"""
from __future__ import annotations

import copy
import hashlib

from knxplain.products.application import Application, _child, _children
from knxplain.downloads.mask_features import table_storage
from knxplain.downloads.plan import MAX_IMAGE_BYTES, encode_load_event
from knxplain.i18n import t

TABLES = {
    1: ("GroupAddressTable", "AddressTable_SystemB"),
    2: ("GroupAssociationTable", "AssociationTable_SystemB"),
    3: ("GroupObjectTable", "GroupObjectTable_SystemB"),
}


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _raw(record):
    raw = bytes.fromhex(record['data_hex'])
    _require(len(raw) == record['size'] and len(raw) <= MAX_IMAGE_BYTES,
             t("Invalid segment size in the resource binding."))
    return raw


def write_mask(record, size):
    """One means replace, zero means preserve. Missing masks mean full writes."""
    mask = bytes.fromhex(record.get('write_mask_hex', 'ff' * size))
    _require(len(mask) == size, t("The write mask does not match the data size."))
    return mask


def merge_masked_data(data, mask, baseline=None):
    """Merge against a fresh, complete read; never synthesize preserved bits."""
    _require(type(data) is bytes and type(mask) is bytes and len(data) == len(mask),
             t("Invalid masked write data."))
    if all(m == 255 for m in mask):
        return data
    _require(type(baseline) is bytes and len(baseline) == len(data),
             t("The values to preserve are missing for a partial mask."))
    return bytes((d & m) | (b & (255 ^ m)) for d, m, b in zip(data, mask, baseline))


def masked_memory_requests(request):
    """Split an already budgeted block into nonzero mask runs, without I/O."""
    raw = bytes.fromhex(request['data_hex'])
    _require(len(raw) == request['count'] and bool(raw), t("Invalid memory block."))
    mask = write_mask(request, len(raw))
    offset = 0
    while offset < len(raw):
        if mask[offset] == 0:
            offset += 1
            continue
        end = offset + 1
        while end < len(raw) and mask[end] != 0:
            end += 1
        yield {**request, 'address': request['address'] + offset, 'count': end - offset,
               'data_hex': raw[offset:end].hex(), 'write_mask_hex': mask[offset:end].hex()}
        offset = end


def _table_resource(app, index):
    configs = [n for n in _children(app.mask_definition, 'HawkConfigurationData') if n.get('LegacyVersion') is None]
    if len(configs) != 1:
        return None
    name, flavour = TABLES[index]
    matches = [n for n in _children(_child(configs[0], 'Resources'), 'Resource') if n.get('Name') == name
               and 'remote' in n.get('Access', '').split()]
    if len(matches) != 1:
        return None
    node = matches[0]
    location, kind = _child(node, 'Location'), _child(node, 'ResourceType')
    if (location is None or kind is None or kind.get('Flavour') != flavour
            or kind.get('Length') != '2' or location.get('AddressSpace') != 'RelativeMemory'
            or location.get('InterfaceObjectRef') != str(index) or location.get('PropertyID') != '7'
            or location.get('StartAddress') != '0'):
        return None
    return name


# Mask resource address space of the router filter table -> AddressSpace of the procedure's WriteMem
FILTER_SPACES = {'LcFilterMemory': 'LcFilter'}
FILTER_SEGMENT = 'group-filter-table'


def filter_resource(app: Application) -> tuple[str, int, int]:
    """(procedure address space, start, length) of the remote `GroupFilterTable` resource of the mask file."""
    configs = [n for n in _children(app.mask_definition, 'HawkConfigurationData') if n.get('LegacyVersion') is None]
    matches = [n for c in configs for n in _children(_child(c, 'Resources'), 'Resource')
               if n.get('Name') == 'GroupFilterTable' and 'remote' in n.get('Access', '').split()]
    _require(len(matches) == 1, t("The mask file does not describe one unique filter table (GroupFilterTable)."))
    location, kind = _child(matches[0], 'Location'), _child(matches[0], 'ResourceType')
    space = FILTER_SPACES.get(location.get('AddressSpace') if location is not None else None)
    _require(space is not None and kind is not None,
             t("The filter table of this mask is in an address space that knxplain does not write offline."))
    start, length = location.get('StartAddress', ''), kind.get('Length', '')
    _require(start.isdigit() and length.isdigit() and int(length) > 0,
             t("The filter table of the mask file has no valid start address or length."))
    return space, int(start), int(length)


def filter_segment(app: Application, data: bytes) -> dict:
    """Image segment of the filter table at its mask resource; `data` has exactly the resource length."""
    space, start, length = filter_resource(app)
    _require(len(data) == length, t("The filter table does not have the length of the mask resource."))
    return {'id': FILTER_SEGMENT, 'kind': 'absolute', 'address_space': space, 'address': start, 'size': length,
            'data_hex': data.hex(), 'sha256': hashlib.sha256(data).hexdigest()}


def _mask_filter_writes(plan):
    """Filter table writes behind a `ClearLCFilterTable` of the same procedure skip their zero runs."""
    cleared = False
    for op in plan['operations']:
        cleared |= op['operation'] == 'LdCtrlClearLCFilterTable'
        space = op['attributes'].get('AddressSpace')
        if cleared and op['operation'] == 'LdCtrlWriteMem' and space in FILTER_SPACES.values():
            _mask_cleared_zero_runs(op, plan)


def _mask_cleared_zero_runs(op, plan):
    """After `ClearLCFilterTable` the device holds zeros, so ETS writes only the nonzero bytes (`:312`, `:247`)."""
    written = 0
    for binding in op.get('image_bindings', []):
        data = bytes.fromhex(binding['data_hex'])
        mask = bytes(0xFF if byte else 0 for byte in data)
        binding['write_mask_hex'] = bytes(a & b for a, b in zip(mask, write_mask(binding, len(data)))).hex()
        written += sum(1 for m in bytes.fromhex(binding['write_mask_hex']) if m)
    plan['bindings'].append({'index': op['index'], 'rule': 'clear_lc_filter_zero_runs', 'written_bytes': written})


def build_resources(app: Application, image: dict, *, captured_identities: bool = False) -> dict:
    """Make bounded resources from a validated candidate, without new defaults.

    Resources v01.10.01 §§4.16.8, 4.17.5 and 4.18 specify PID_TABLE array
    element zero as a two-byte count. System-B Hawk resource flavours describe
    their relative-memory mapping. Existing complete raw segments take priority;
    property reconstruction must agree with their prefix, including count.
    """
    relative = copy.deepcopy([s for s in image.get('segments', []) if s.get('kind') == 'relative'])
    overlays = image.get('table_resource_segments', [])
    if overlays:
        _require(
            len({s['object_index'] for s in overlays}) == len(overlays)
            and all(s['object_index'] in TABLES for s in overlays),
            'Invalid table resource overlays',
        )
        relative = [
            s for s in relative if s['object_index'] not in {p['object_index'] for p in overlays}
        ] + copy.deepcopy(overlays)
    properties = copy.deepcopy(image.get('properties', []))
    blockers, table_records = [], []
    if captured_identities:
        from knxplain.downloads.evidence import validated_identity_properties
        for record in validated_identity_properties(app,image.get('source_snapshot') or {}):
            key = (record['object_index'],record['property_id'])
            matches = [p for p in properties if (p['object_index'],p['property_id']) == key]
            if matches and (len(matches) != 1 or matches[0]['data_hex'] != record['data_hex']):
                blockers.append({'code':'identity_property_source_conflict','object_index':key[0]})
            elif not matches:
                properties.append(record)
    for segment in relative:
        _raw(segment)
    if table_storage(app) == 'relative':
        tables = image.get('tables') or {}
        layout = tables.get('layout')
        for index in TABLES:
            name = _table_resource(app, index)
            if name is None:
                blockers.append({'code':'table_resource_mapping_unverified', 'object_index':index})
                continue
            if index in {1,2}:
                if layout not in {'property','property_compact'}:
                    blockers.append({'code':'table_property_source_missing', 'object_index':index})
                    continue
                key = 'address_hex' if index == 1 else 'association_hex'
                width = 2 if index == 1 or layout == 'property_compact' else 4
                raw = bytes.fromhex(tables[key])
                _require(len(raw) % width == 0, t("Incomplete table values."))
                count = len(raw) // width
            else:
                record = image.get('group_object_table')
                if record is None:
                    blockers.append({'code':'table_property_source_missing', 'object_index':index})
                    continue
                raw, count = bytes.fromhex(record['data_hex']), record['count']
                _require(record.get('object_index') == 3 and record.get('property_id') == 23
                         and type(count) is int and (count == 0 and not raw or count > 0 and len(raw) == 2 * count),
                         t("Unsupported System B group object table."))
            _require(
                0 <= count <= 4095 and len(raw) + 2 <= MAX_IMAGE_BYTES, t("The table exceeds the supported limit.")
            )
            serialized = count.to_bytes(2,'big') + raw
            existing = [s for s in relative if s.get('object_index') == index]
            if existing:
                if len(existing) != 1 or existing[0].get('offset') != 0 or not _raw(existing[0]).startswith(serialized):
                    blockers.append({'code':'table_memory_property_conflict', 'object_index':index})
                    continue
                segment = existing[0]
                source = 'captured_memory_and_property'
            else:
                segment = {'id':f'knxplain-resource-{index}', 'kind':'relative', 'object_index':index,
                           'offset':0, 'size':len(serialized), 'data_hex':serialized.hex(),
                           'sha256':hashlib.sha256(serialized).hexdigest()}
                relative.append(segment)
                source = 'captured_property_serialization'
            table_records.append({'resource':name, 'object_index':index, 'count':count,
                                  'segment_id':segment['id'], 'size':segment['size'], 'source':source})
    property_tables = None
    if table_storage(app) == 'property':
        property_tables, missing = _property_tables(app, image)
        blockers.extend(missing)
    snapshot = image.get('source_snapshot') or {}
    identity, index = snapshot.get('program'), snapshot.get('application_object')
    if identity and type(index) is int:
        _require(all(type(identity.get(k)) is int and 0 <= identity[k] <= limit
                     for k,limit in [('manufacturer',65535),('number',65535),('version',255)]),
                 t("Invalid recorded application id."))
        raw = (
            identity['manufacturer'].to_bytes(2, 'big')
            + identity['number'].to_bytes(2, 'big')
            + bytes([identity['version']])
        )
        existing = [p for p in properties if p['object_index'] == index and p['property_id'] == 13]
        if existing and (len(existing) != 1 or existing[0]['data_hex'] != raw.hex()):
            blockers.append({'code':'identity_property_source_conflict', 'object_index':index})
        elif not existing:
            properties.append({'object_index':index, 'property_id':13, 'start_index':1, 'count':1,
                               'data_hex':raw.hex(), 'source':'validated_snapshot_program_identity'})
    _require(
        sum(s['size'] for s in relative) <= MAX_IMAGE_BYTES, t("The relative resources exceed the supported limit.")
    )
    # A downstream consumer must use symbolic object/offset coordinates only.
    for s in relative:
        for key in ('address','base_address','reference_hex'):
            s.pop(key, None)
    result = {'version':1, 'relative_segments':relative, 'properties':properties,
              'tables':table_records, 'blockers':blockers, 'written':False}
    if property_tables is not None:
        result['table_properties'] = property_tables
    return result


_PROPERTY_TABLES = (('GroupAddressTable', 'address'), ('GroupAssociationTable', 'association'),
                    ('GroupObjectTable', 'objects'))


def _property_tables(app, image):
    """System 300: WriteProp data of OT 1/2 PID 23 and OT 9 PID 51, addressed by object type like the mask
    resources, with the element counts ETS writes into the load controls (System300.element_counts)."""
    from knxplain.configuration.table_formats import TableBytes, formatter_for
    from knxplain.downloads.mask_features import property_table_location
    tables, group = image.get('tables') or {}, image.get('group_object_table')
    if tables.get('layout') not in {'property', 'property_compact'} or group is None:
        return [], [{'code': 'table_property_source_missing'}]
    formatter = formatter_for(app, four_byte_associations=tables['layout'] == 'property')
    raw = TableBytes(bytes.fromhex(tables['address_hex']), bytes.fromhex(tables['association_hex']),
                     bytes.fromhex(group['data_hex']))
    counts = formatter.element_counts(raw)
    records = []
    for name, key in _PROPERTY_TABLES:
        target = property_table_location(app, name)
        if target is None:
            return [], [{'code': 'table_resource_mapping_unverified', 'resource': name}]
        records.append({'resource': name, 'object_type': target[0], 'property_id': target[1], 'start_index': 1,
                        'count': counts[key], 'data_hex': getattr(raw, key).hex(),
                        'source': 'captured_table_property'})
    return records, []


def _bind_table_property(op, records, plan):
    """ETS sets `Count` of the table WriteProp controls to the element number. The WriteProp of an empty table is
    already removed (load_rules._system300_removal)."""
    request = op.get('property_request') or {}
    record = records.get((request.get('object_type'), request.get('property_id')))
    if record is None or request.get('occurrence') != 0 or request.get('start_index') != 1 or not record['count']:
        return
    op['prepared_attributes'] = dict(op['attributes'], Count=str(record['count']))
    op['property_request'] = dict(request, count=record['count'])
    op['prepared_data_hex'] = record['data_hex']
    plan['blockers'] = [b for b in plan['blockers']
                        if not (b.get('index') == op['index'] and b['code'] == 'profile_image_property_unbound')]
    plan['bindings'].append({'index': op['index'], 'rule': 'ets_system300_table_count', 'resource': record['resource'],
                             'declared_count': request.get('count'), 'prepared_count': record['count']})


def bind_load_plan(app: Application, image: dict, resources: dict) -> dict:
    """Specialize verified profile templates; preserve literal product controls.

    Profile Size=2 allocations for mapped tables are headers to be expanded to
    the concrete resource extent. Profile memory windows are bounded by that
    image extent. These rewrites are recorded beside the original attributes.
    Explicit product sizes/inline data are never corrected by inference.
    """
    plan = copy.deepcopy(image['load_plan'])
    plan['format'] = 'knxplain-offline-bound-load-program'
    plan['version'] = 1
    plan['blockers'] = list(plan['blockers']) + copy.deepcopy(resources['blockers'])
    plan['bindings'] = []
    binding = _PlanBinding(app, plan, resources)
    for op in plan['operations']:
        binding.bind(op)
    _mask_filter_writes(plan)
    plan['resource_binding_complete'] = not plan['blockers']
    # Offline binding is not a permission to execute a load program.
    plan['executable'] = False
    plan['written'] = False
    return plan


class _PlanBinding:
    """Binds the operations of one plan to the download resources and records every rewrite in plan['bindings']."""

    def __init__(self, app, plan, resources):
        self.plan, self.resources = plan, resources
        self.tables = {r['object_index']:r for r in resources['tables']}
        self.segments = resources['relative_segments']
        self.unresolved_tables = {b.get('object_index') for b in resources['blockers']}
        self.relative_tables = table_storage(app) == 'relative'
        self.property_tables = {(r['object_type'], r['property_id']): r for r in resources.get('table_properties', [])}

    def resolve(self, pos, code):
        self.plan['blockers'] = [b for b in self.plan['blockers'] if not (b.get('index') == pos and b['code'] == code)]

    def bind(self, op):
        name, attrs = op['operation'], op['attributes']
        if op['source'] == 'profile' and name == 'LdCtrlRelSegment':
            self.table_extent(op, name, attrs)
        if name == 'LdCtrlWriteRelMem' and 'inline_data_hex' not in op:
            self.relative_transfer(op, attrs)
        if name == 'LdCtrlWriteProp' and 'inline_data_hex' not in op and self.property_tables:
            _bind_table_property(op, self.property_tables, self.plan)
        if (
            'prepared_data_hex' not in op
            and op['source'] == 'profile'
            and name == 'LdCtrlWriteProp'
            and attrs.get('PropId') == '13'
            and op.get('inline_data_hex') == '0000000000'
        ):
            self.program_identity(op)
        if (
            name in {'LdCtrlWriteProp', 'LdCtrlCompareProp'}
            and 'inline_data_hex' not in op
            and 'prepared_data_hex' not in op
        ):
            self.captured_property(op)

    def table_extent(self, op, name, attrs):
        """A profile Size=2 allocation of a mapped table gets the concrete table extent."""
        index = int(attrs['LsmIdx'])
        if index in self.tables and index not in self.unresolved_tables and attrs.get('Size') == '2':
            attrs = dict(attrs, Size=str(self.tables[index]['size']))
            op['prepared_attributes'] = attrs
            op['load_event'] = encode_load_event(name,attrs)
            self.plan['bindings'].append(
                {
                    'index': op['index'],
                    'rule': 'system_b_table_extent',
                    'resource': self.tables[index]['resource'],
                    'declared_size': 2,
                    'prepared_size': self.tables[index]['size'],
                }
            )

    def relative_transfer(self, op, attrs):
        """Bind a relative memory write to the contiguous relative segments of its object from its start offset."""
        pos = op['index']
        index = int(attrs['ObjIdx']) if 'ObjIdx' in attrs else None
        start, size = int(attrs.get('Offset','0')), int(attrs['Size'])
        candidates = [s for s in self.segments if s['object_index'] == index]
        spans = sorted(
            ((s.get('offset', 0), s.get('offset', 0) + s['size'], s) for s in candidates),
            key=lambda item: (item[0], item[1]),
        )
        cursor = start
        chosen = []
        for low,high,s in spans:
            if low < start or high > start + size or low != cursor:
                break
            chosen.append(s)
            cursor = high
        coverage = cursor - start
        window = op['source'] == 'profile' and self.relative_tables and size == 1048576
        if (not chosen or len(chosen) != len(spans) or index in self.unresolved_tables
                or not window and coverage != size):
            return
        op['image_bindings'] = [
            {
                'source_segment': s['id'],
                'offset': s.get('offset', 0),
                'size': s['size'],
                'data_hex': s['data_hex'],
                **({'write_mask_hex': write_mask(s, s['size']).hex()} if 'write_mask_hex' in s else {}),
            }
            for s in chosen
        ]
        op['prepared_attributes'] = dict(attrs, Size=str(coverage))
        op['target'] = {'kind':'runtime_table_reference', 'object_index':index, 'property_id':7,
                        'require_nonzero':True, 'address_bits':20}
        self.resolve(pos,'incomplete_transfer_image')
        self.plan['bindings'].append(
            {
                'index': pos,
                'rule': 'relative_image_extent' if window else 'explicit_transfer_extent',
                'declared_size': size,
                'prepared_size': coverage,
            }
        )

    def program_identity(self, op):
        """The profile's zero PID 13 write takes the program identity the reading holds."""
        request = op['property_request']
        matches = [p for p in self.resources['properties'] if p['object_index'] == request['object_index']
                   and p['property_id'] == 13 and p.get('start_index',1) == request['start_index']
                   and p.get('count') == request['count'] and len(bytes.fromhex(p['data_hex'])) == 5]
        if len(matches) == 1 and request['object_index'] not in self.unresolved_tables:
            op['prepared_data_hex'] = matches[0]['data_hex']
            self.resolve(op['index'],'profile_image_property_unbound')
            self.plan['bindings'].append(
                {'index': op['index'], 'rule': 'snapshot_program_identity', 'object_index': request['object_index']}
            )

    def captured_property(self, op):
        """A property write or comparison takes the elements of the one captured property record that covers it."""
        r = op['property_request']
        matches = [
            p
            for p in self.resources['properties']
            if (p['object_index'], p['property_id']) == (r['object_index'], r['property_id'])
            and p.get('start_index', 1) <= r['start_index']
            and r['start_index'] + r['count'] <= p.get('start_index', 1) + p['count']
        ]
        if len(matches) == 1:
            p = matches[0]; raw = bytes.fromhex(p['data_hex'])
            _require(p['count'] > 0 and len(raw) % p['count'] == 0, 'Invalid property image extent')
            width = len(raw) // p['count']; start = (r['start_index'] - p.get('start_index', 1)) * width
            op['prepared_data_hex'] = raw[start:start + width*r['count']].hex()
            if 'write_mask_hex' in p:
                op['write_mask_hex'] = write_mask(p, len(raw))[start:start + width*r['count']].hex()
            self.resolve(op['index'], 'profile_image_property_unbound')


def resolve_relative_transfer(
    operation: dict, reference: bytes, *, allocated_size: int, chunk_size: int = 12
) -> list[dict]:
    """Materialize an offline transfer preview from a NEW PID7 response.

    System-B Configuration Procedures §3.5: zero is allocation failure; upper
    12 bits of PID_TABLE_REFERENCE are reserved. Memory above 64 KiB requires
    user-memory services. The caller supplies the negotiated allocation extent;
    this function never infers it from a captured address or a transfer window.
    """
    _require(operation.get('operation') == 'LdCtrlWriteRelMem'
             and operation.get('target', {}).get('kind') == 'runtime_table_reference',
             t("No bound relative memory transfer."))
    _require(isinstance(reference, bytes) and len(reference) == 4, t("Invalid table reference response."))
    base = int.from_bytes(reference,'big')
    _require(0 < base < 1 << 20, t("Failed allocation or reserved address bits."))
    _require(type(allocated_size) is int and 0 < allocated_size <= MAX_IMAGE_BYTES
             and base + allocated_size <= 1 << 20, t("Invalid allocated memory range."))
    _require(type(chunk_size) is int and 1 <= chunk_size <= 12, t("Invalid telegram payload length."))
    spans, requests = [], []
    attrs = operation.get('prepared_attributes', operation['attributes'])
    start, size = int(attrs.get('Offset','0')), int(attrs['Size'])
    _require(
        start >= 0 and size > 0 and start + size <= allocated_size, t("The transfer is outside the new allocation.")
    )
    for binding in operation.get('image_bindings', []):
        raw = bytes.fromhex(binding['data_hex'])
        offset = binding['offset']
        _require(type(offset) is int and offset >= start and len(raw) == binding['size']
                 and offset + len(raw) <= start + size, t("The image binding is outside the transfer."))
        spans.append((offset, raw, write_mask(binding, len(raw)), 'write_mask_hex' in binding))
    cursor = start
    for offset,raw,mask,has_mask in sorted(spans,key=lambda s:s[0]):
        _require(offset == cursor and bool(raw), t("The transfer data overlaps or has gaps."))
        cursor += len(raw)
        consumed = 0
        while consumed < len(raw):
            address = base + offset + consumed
            length = min(chunk_size, len(raw)-consumed)
            if address < 65536:
                length = min(length,65536-address)
            data = raw[consumed:consumed+length]
            requests.append({'service':'MemoryWrite' if address < 65536 else 'UserMemoryWrite',
                             'address':address, 'count':length, 'data_hex':data.hex(),
                             'readback_required':True, 'expected_readback_hex':data.hex()})
            if has_mask:
                part_mask = mask[consumed:consumed+length]
                requests[-1].update(write_mask_hex=part_mask.hex(),
                    preservation_read_required=any(m not in {0, 255} for m in part_mask),
                    expected_readback_hex=data.hex() if all(m == 255 for m in part_mask) else None)
            consumed += length
    _require(cursor == start + size, t("The transfer data is incomplete."))
    return requests


def plan_relative_transfer(operation, reference, *, allocated_size, capacity):
    """Validate the complete image, then split by service and path budget.

    Unlike the historical preview's fixed ceiling, these blocks use the
    actual per-service data capacity (MP §§3.16, 3.19). No block crosses 64 KiB.
    """
    from knxplain.transport.apdu import APDUCapacity
    _require(type(capacity) is APDUCapacity, 'Explicit APDU capacity required')
    preview = resolve_relative_transfer(operation, reference, allocated_size=allocated_size)
    raw = b''.join(bytes.fromhex(part['data_hex']) for part in preview)
    bindings = sorted(operation.get('image_bindings', []), key=lambda b: b['offset'])
    mask = b''.join(write_mask(b, b['size']) for b in bindings)
    has_mask = any('write_mask_hex' in b for b in bindings)
    address, consumed, requests = preview[0]['address'], 0, []
    while consumed < len(raw):
        current = address + consumed
        service = 'MemoryWrite' if current < 65536 else 'UserMemoryWrite'
        length = min(capacity.memory_chunk_size(service), len(raw) - consumed)
        if current < 65536: length = min(length, 65536 - current)
        data = raw[consumed:consumed + length].hex()
        requests.append({'service': service, 'address': current, 'count': length,
                         'data_hex': data, 'readback_required': True, 'expected_readback_hex': data})
        if has_mask:
            part_mask = mask[consumed:consumed + length]
            requests[-1].update(write_mask_hex=part_mask.hex(),
                preservation_read_required=any(m not in {0, 255} for m in part_mask),
                expected_readback_hex=data if all(m == 255 for m in part_mask) else None)
        consumed += length
    return requests


def memory_control_requests(operation, *, capacity, reference=None, allocated_size=None):
    """Bounded explicit Write/Compare memory controls, never captured bases.

    Standard/User address spaces are distinct. LC slave/filter semantics require
    their own contracts and cannot fall through to ordinary memory services.
    """
    from knxplain.downloads.plan import _number
    from knxplain.transport.apdu import APDUCapacity
    _require(type(capacity) is APDUCapacity, 'Explicit APDU capacity required')
    name = operation['operation']
    _require(name in {'LdCtrlWriteMem', 'LdCtrlCompareMem', 'LdCtrlCompareRelMem'},
             t("Unsupported memory operation."))
    relative = name.endswith('RelMem')
    compare = name.startswith('LdCtrlCompare')
    attrs = operation.get('prepared_attributes', operation['attributes'])
    size = _number(attrs, 'Size', maximum=MAX_IMAGE_BYTES)
    start = _number(attrs, 'Offset', 0) if relative else _number(attrs, 'Address')
    _require(size > 0, t("Empty memory transfer."))
    if relative:
        _require(type(reference) is bytes and len(reference) == 4 and 0 < int.from_bytes(reference, 'big') < 1 << 20,
                 t("Invalid relative reference."))
        _require(type(allocated_size) is int and 0 < allocated_size <= MAX_IMAGE_BYTES
                 and start + size <= allocated_size and int.from_bytes(reference, 'big') + allocated_size <= 1 << 20,
                 t("Relative comparison outside the allocation."))
        address = int.from_bytes(reference, 'big') + start
        space = None
    else:
        space = attrs.get('AddressSpace', 'Standard')
        _require(space in {'Standard', 'User'}, t("Unsupported memory address space."))
        address = start
        _require(address + size <= (65536 if space == 'Standard' else 1 << 20), t("Memory address space exceeded."))
    if 'inline_data_hex' in operation:
        raw = bytes.fromhex(operation['inline_data_hex'])
        _require(len(raw) == size, t("The inline memory data does not match the size."))
        mask = bytes([255]) * size
    else:
        cursor, parts, masks = start, [], []
        for binding in sorted(operation.get('image_bindings', []), key=lambda b: b['offset']):
            data = bytes.fromhex(binding['data_hex'])
            _require(binding['offset'] == cursor and len(data) == binding['size'] and bool(data),
                     t("The memory binding has gaps or overlaps."))
            parts.append(data)
            masks.append(write_mask(binding, len(data)))
            cursor += len(data)
        _require(cursor == start + size, t("Incomplete memory data."))
        raw, mask = b''.join(parts), b''.join(masks)
    if compare and 'Mask' in attrs:
        explicit = bytes.fromhex(attrs['Mask'])
        _require(len(explicit) == size, t("The compare mask does not match the size."))
        mask = bytes(a & b for a, b in zip(mask, explicit))
    requests, offset = [], 0
    while offset < size:
        current = address + offset
        service = ('UserMemory' if space == 'User' or relative and current >= 65536 else 'Memory') + (
            'Read' if compare else 'Write'
        )
        count = min(size - offset, capacity.memory_chunk_size(service))
        if service.startswith('Memory'):
            count = min(count, 65536 - current)
        requests.append({'service': service, 'address': current, 'count': count,
                         'data_hex': raw[offset:offset+count].hex(), 'write_mask_hex': mask[offset:offset+count].hex()})
        offset += count
    return requests
