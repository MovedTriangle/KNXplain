"""Audited two-octet mask-entry fixups."""
import copy
import hashlib

from knxplain.products.application import _child, _children, _local_name
from knxplain.transport.apdu import check


def apply_fixups(app, segments):
    result=copy.deepcopy(segments); records=[]; claims={}
    static=_child(app.program,'Static')
    fixups=_children(_child(static,'Fixups'),'Fixup')
    if not fixups:return result, records
    entries={}
    for e in app.mask_definition.iter() if app.mask_definition is not None else []:
        if _local_name(e.tag)=='MaskEntry':
            key = e.get('Name', e.get('Id'))
            value = (
                int(e.get('Address', '-1'), 0) if e.get('Address', '').startswith('0x') else int(e.get('Address', '-1'))
            )
            check(key not in entries and 0<=value<=65535,'Invalid/ambiguous mask entry')
            entries[key]=value
    for fixup in fixups:
        function=fixup.get('FunctionRef')
        check(function in entries,'Fixup mask entry unavailable: '+str(function))
        matches=[s for s in result if s['id']==fixup.get('CodeSegment')]
        check(len(matches)==1,'Fixup requires an explicit segment')
        segment=matches[0]; raw=bytearray.fromhex(segment['data_hex'])
        mask=bytearray.fromhex(segment.get('write_mask_hex','ff'*len(raw)))
        offsets=[int(n.text or '-1') for n in _children(fixup,'Offset')]
        check(bool(offsets) and len(offsets)<=4096,'Invalid fixup offsets')
        for offset in offsets:
            check(0<=offset<=len(raw)-2,'Fixup exceeds segment')
            value=entries[function].to_bytes(2,'big')
            for n,b in enumerate(value):
                key=segment['id'],offset+n
                check(key not in claims or claims[key]==b,'Conflicting fixups')
                claims[key]=b
            before=raw[offset:offset+2].hex(); raw[offset:offset+2]=value; mask[offset:offset+2]=b'\xff\xff'
            records.append({'segment':segment['id'],'offset':offset,'before_hex':before,'data_hex':value.hex(),
                            'entry':function,'source':'product_fixup_and_mask_entry'})
        segment.update(data_hex=raw.hex(),sha256=hashlib.sha256(raw).hexdigest())
        if 'write_mask_hex' in segment:segment['write_mask_hex']=mask.hex()
    return result,records
