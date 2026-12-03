"""Whole-element property transfers with shared bit preservation and no retries."""
from knxplain.downloads.resources import merge_masked_data, write_mask
from knxplain.downloads.runtime import PropertyDescription
from knxplain.downloads.system_b import validate_loaded_mcb
from knxplain.i18n import t
from knxplain.transport import apdu as wire


def data_bytes(op):
    value = op.get('prepared_data_hex', op.get('inline_data_hex'))
    wire.check(value is not None, 'Unbound property data')
    return bytes.fromhex(value)


def comparison_data(op):
    raw = data_bytes(op)
    attrs = op.get('prepared_attributes', op['attributes'])
    explicit = bytes.fromhex(op.get('prepared_mask_hex', attrs.get('Mask', 'ff' * len(raw))))
    wire.check(len(explicit) == len(raw), 'Property comparison mask width mismatch')
    known = write_mask(op, len(raw))
    return raw, bytes(a & b for a, b in zip(explicit, known))


def plan_write(op, contract, capacity):
    r = op['property_request']
    typ = contract['properties'][r['object_index'], r['property_id']]
    wire.check(typ['pdt'] != 0, 'PDT_CONTROL requires an atomic load event, not WriteProp')
    raw = data_bytes(op)
    mask = write_mask(op, len(raw))
    wire.check(not ('write_mask_hex' in op and r['property_id'] in {5, 6, 27}),
               'Control/device-generated property cannot use a write mask')
    return wire.property_write_requests(r['object_index'], r['property_id'], r['start_index'], r['count'], raw,
        element_width=typ['width'], capacity=capacity, atomic=typ.get('atomic', False)), mask


async def write_property(engine, op):
    parts, mask = plan_write(op, engine.contract, engine.capacity)
    r = op['property_request']; obj = engine.objects[r['object_index']]; pid = r['property_id']
    desc = engine.descriptions[obj, pid]
    raw = data_bytes(op)
    desc.validate_write_data(raw, r['count'])
    engine._authorize(desc, r['start_index'], r['count'], write=True)
    width = desc.write_width
    device_crc = pid == 27 and engine.contract.get('mcb_crc_owner') == 'device_on_loaded'
    record = {'operation_index': engine.index, 'object_index': obj, 'property_id': pid,
              'count': r['count'], 'completed_chunks': 0, 'completed': False}
    engine.report.setdefault('property_writes', []).append(record)
    for part in parts:
        start, count = part['start_index'], part['count']
        offset = (start - r['start_index']) * width
        part_mask = mask[offset:offset + count * width]
        # Skip whole zero elements; never slice bytes within a property element.
        element = 0
        while element < count:
            if not any(part_mask[element*width:(element+1)*width]):
                element += 1
                continue
            end = element + 1
            while end < count and any(part_mask[end*width:(end+1)*width]):
                end += 1
            data = part['data'][element*width:end*width]
            selected = part_mask[element*width:end*width]
            baseline = None
            if any(m != 255 for m in selected):
                baseline = await engine.prop(obj, pid, start + element, end - element)
            data = merge_masked_data(data, selected, baseline)
            if engine.partial_context is not None and pid == 13:
                current = await engine.prop(obj, pid, start + element, end - element)
                if current == data:
                    engine.report['skipped_unchanged_properties'].append({**r, 'data_hex': data.hex(),
                        'source': 'fresh_equal_read; local no-op policy'})
                    element = end
                    continue
            fields = dict(object_index=obj, property_id=pid, start_index=start + element, count=end - element)
            confirmation = await engine.call('WriteProperty', None if device_crc else data, **fields, data=data)
            if device_crc:
                validate_loaded_mcb(confirmation, data, count=end-element)
                if op['attributes'].get('Verify') == 'true':
                    observed = await engine.prop(obj, pid, start + element, end - element)
                    validate_loaded_mcb(observed, data, count=end-element)
            else:
                await engine.prop(obj, pid, start + element, end - element, data)
            # Store each element separately: overlapping later writes replace
            # its expectation, and reconnect checks retain every element.
            for n in range(end-element):
                engine.written_properties[obj, pid, start + element + n] = data[n*width:(n+1)*width]
            record['completed_chunks'] += 1
            element = end
    record['completed'] = True


def declaration(attrs, types):
    """ETS DeclarePropDesc is session-local metadata, never extra write rights."""
    from knxplain.downloads.plan import _number
    from xknx.profile.const import PropertyDataType
    token = attrs.get('PropType')
    try:
        pdt = PropertyDataType[token].value
    except KeyError as error:
        raise ValueError(t("The declared property datatype is not supported.")) from error
    refs = (
        [int(attrs['ObjIdx'])]
        if 'ObjIdx' in attrs
        else [ref for ref, kind in types.items() if kind == _number(attrs, 'ObjType', maximum=65535)]
    )
    wire.check(bool(refs) and not ('ObjIdx' in attrs and 'ObjType' in attrs), 'Invalid declaration target')
    wire.check(attrs.get('Writable') in {'true', 'false'}, 'Invalid declared write flag')
    descriptions = []
    for ref in refs:
        wire.check(ref in types, 'Unknown declaration object')
        desc = PropertyDescription(ref, _number(attrs, 'PropId', maximum=255), 0, pdt,
            attrs['Writable'] == 'true', _number(attrs, 'MaxElements', maximum=4095),
            _number(attrs, 'ReadAccess', maximum=15), _number(attrs, 'WriteAccess', maximum=15))
        wire.check(desc.max_count > 0, 'Empty declared property')
        desc.width
        descriptions.append(desc)
    return descriptions
