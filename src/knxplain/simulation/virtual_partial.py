"""Explicit partial policy of the fixed local fixture, not a KNX profile rule."""
import copy

from knxplain.transport import apdu as wire
from knxplain.i18n import t

MODES = {'full':{1,2,3,4}, 'par':{4}, 'grp':{1,2,3}, 'par,grp':{1,2,3,4}}


def selected_plan(image,mode):
    if mode not in MODES:
        raise ValueError(t("Unknown virtual download mode"))
    plan=copy.deepcopy(image['bound_load_plan'])
    if plan['blockers'] or not plan['resource_binding_complete']:
        raise ValueError(t("Unbound virtual source plan"))
    selected,positions,operations=MODES[mode],{},[]
    for op in plan['operations']:
        attrs=op.get('prepared_attributes',op['attributes'])
        ref=attrs.get('LsmIdx',attrs.get('ObjIdx'))
        if ref is not None and int(ref) not in selected:
            continue
        positions[op['index']]=len(operations)
        op['index']=len(operations)
        operations.append(op)
    plan['operations']=operations
    plan['mode']=mode
    plan['bindings']=[dict(b,index=positions[b['index']]) for b in plan.get('bindings',[]) if b['index'] in positions]
    return plan


async def verify_retention(engine):
    mode=engine.virtual_context.mode
    if mode=='full':return
    for segment in engine.image['source_snapshot']['segments']:
        ref=segment['object_reference']  # the reading's object_index is already the runtime index
        if ref in MODES[mode]:continue
        obj=engine.objects[ref]
        reference=bytes.fromhex(segment['reference_hex'])
        await engine.prop(obj,7,expected=reference)
        raw=bytes.fromhex(segment['data_hex'])
        base=int.from_bytes(reference,'big')+segment.get('offset',0)
        cursor=0
        while cursor<len(raw):
            amount=min(engine.capacity.memory_chunk_size(),len(raw)-cursor)
            service='MemoryRead' if base+cursor<65536 else 'UserMemoryRead'
            await engine.call(service,raw[cursor:cursor+amount],address=base+cursor,count=amount)
            cursor+=amount
        engine.report.setdefault('retention_checks',[]).append({'operation_index':engine.index,
            'object_index':obj,'bytes_verified':len(raw),'scope':'unchosen virtual allocation'})
