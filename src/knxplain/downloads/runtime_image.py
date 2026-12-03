"""Bounded, temporal image overlays. Reads are values, never write authority."""
import copy

from knxplain.transport.apdu import check


def location(op):
    a = op.get('prepared_attributes', op['attributes']); name = op['operation']
    if name.endswith('Prop'):
        r = op['property_request']
        return ('property', r['object_index'], r['property_id']), r['start_index'], r['count']
    if name.endswith('RelMem'):
        return ('relative', int(a['ObjIdx'])), int(a.get('Offset', 0)), int(a['Size'])
    return ('memory', a.get('AddressSpace', 'Standard')), int(a['Address']), int(a['Size'])


class RuntimeImage:
    def __init__(self, limit=65536):
        self.values = {}
        self.limit = limit
        self.size = 0

    def load(self, op, raw, *, width=1):
        key, start, count = location(op)
        check(type(raw) is bytes and len(raw) == count * width and count > 0, 'Invalid runtime image read')
        added = sum(width for i in range(start, start+count) if (key, i) not in self.values)
        check(self.size + added <= self.limit, 'Runtime image budget exceeded')
        for n in range(count):
            old = self.values.get((key, start+n))
            check(old is None or len(old) == width, 'Runtime property element width changed')
            self.values[key, start+n] = raw[n*width:(n+1)*width]
        self.size += added

    def materialize(self, op, *, width=1):
        result = copy.deepcopy(op)
        if not op.get('runtime_image_source'):
            return result
        key, start, count = location(op)
        base = op.get('prepared_data_hex', op.get('inline_data_hex'))
        if base is None and op.get('image_bindings'):
            base = ''.join(b['data_hex'] for b in sorted(op['image_bindings'], key=lambda b:b['offset']))
        raw = bytes.fromhex(base) if base is not None else None
        check(raw is None or len(raw) == width * count, 'Runtime image baseline extent mismatch')
        # An absolute-memory op with image bindings ignores runtime reads and writes its bound bytes; runtime reads
        # supply only ops without bindings (Hawk Image.Merge is no blanket overwrite).
        # Otherwise BCU2 would restore the old table count at 278 that LdCtrlLoadImageMem read before the rewrite.
        defined = key[0] == 'memory' and op.get('image_bindings') and raw is not None
        parts = []
        for n in range(count):
            value = None if defined else self.values.get((key, start+n))
            if value is None and raw is not None:
                value = raw[n*width:(n+1)*width]
            check(value is not None and len(value) == width, 'Missing runtime image dependency')
            parts.append(value)
        data = b''.join(parts)
        if key[0] == 'property':
            result['prepared_data_hex'] = data.hex()
        else:
            result.pop('inline_data_hex', None)
            result['image_bindings'] = [{'offset':start, 'size':count, 'data_hex':data.hex()}]
            bindings = sorted(op.get('image_bindings', []),key=lambda b:b['offset'])
            if any('write_mask_hex' in b for b in bindings):
                from knxplain.downloads.resources import write_mask
                mask=b''.join(write_mask(b,b['size']) for b in bindings)
                check(len(mask)==count,'Runtime image write mask extent mismatch')
                result['image_bindings'][0]['write_mask_hex']=mask.hex()
            result['target'] = {'kind':'runtime_table_reference' if key[0] == 'relative' else 'absolute_memory'}
        return result


def bind_dependencies(plan):
    """Only earlier reads can supply missing bytes. Preserve unrelated plans."""
    reads = {}
    result = copy.deepcopy(plan)
    for op in result['operations']:
        name = op['operation']
        if name not in {'LdCtrlLoadImageMem', 'LdCtrlLoadImageRelMem', 'LdCtrlLoadImageProp',
                        'LdCtrlWriteMem', 'LdCtrlWriteRelMem', 'LdCtrlWriteProp',
                        'LdCtrlCompareMem', 'LdCtrlCompareRelMem', 'LdCtrlCompareProp'}:
            continue
        key, start, count = location(op)
        if count == 0 and {'code': 'property_write_without_elements', 'index': op['index']} in result['blockers']:
            continue  # zero-element property write, already blocked by the planner
        check(count > 0 and count <= 65536, 'Invalid runtime image extent')
        if name.startswith('LdCtrlLoadImage'):
            reads.setdefault(key, []).append((start, start+count, op['index']))
        elif 'inline_data_hex' not in op:
            matches = [(a,b,i) for a,b,i in reads.get(key, []) if a < start+count and start < b]
            if not matches:
                continue
            op['runtime_image_source'] = [i for _,_,i in matches]
            covered = {n for a,b,_ in matches for n in range(max(a,start), min(b,start+count))}
            if len(covered) == count:
                result['blockers'] = [b for b in result['blockers'] if not (b.get('index') == op['index']
                    and b['code'] in {'incomplete_transfer_image', 'profile_image_property_unbound'})]
    result['resource_binding_complete'] = not result['blockers']
    return result


def preflight_dependencies(operations):
    previous = {}
    for op in operations:
        required = op.get('runtime_image_source', [])
        check(type(required) is list and all(type(i) is int and i in previous for i in required),
              'Missing/forward runtime image dependency')
        if required:
            key,start,count=location(op)
            check(
                all(
                    previous[i][0] == key and previous[i][1] < start + count and start < previous[i][1] + previous[i][2]
                    for i in required
                ),
                'Unrelated runtime image dependency',
            )
        if op['operation'].startswith('LdCtrlLoadImage'):
            previous[op['index']] = location(op)
