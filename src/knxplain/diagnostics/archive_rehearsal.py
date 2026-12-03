"""Independent bounded byte rehearsal of native archives; no bus run.

This verifies captured/candidate memory transfers on each archived profile.
It does not invent missing table memory, execute an unresolved load recipe or
convert a successful byte rehearsal into a full-download/hardware proof.
"""
import copy
import hashlib
import io
import json
import zipfile

from knxplain.products.application import Application
from knxplain.configuration.archive import verify_archive
from knxplain.configuration.image import build_image
from knxplain.transport import apdu as wire
from knxplain.i18n import t


class ArchiveMemory:
    """Sparse local memory whose initial bytes come exclusively from capture."""

    def __init__(self,segments):
        self.memory={}
        for segment in segments:
            start=segment['address']
            raw=bytes.fromhex(segment['data_hex'])
            if len(raw)!=segment['size'] or not 0<=start<0x1000000 or start+len(raw)>0x1000000:
                raise ValueError(t("Invalid archived memory region"))
            for offset,value in enumerate(raw):
                pos=start+offset
                if pos in self.memory and self.memory[pos]!=value:raise ValueError(t("Conflicting captured bytes"))
                self.memory[pos]=value

    def exchange(self,raw):
        request=wire.decode_request(raw,limit=16)
        service=request['service']
        if service not in {'MemoryRead','MemoryWrite','UserMemoryRead','UserMemoryWrite'}:
            raise ValueError(t("Unsupported archive-memory operation"))
        start,count=request['address'],request['count']
        if any(pos not in self.memory for pos in range(start,start+count)):
            raise ValueError(t("Transfer outside captured archive bytes"))
        if service.endswith('Write'):
            self.memory.update({start+i:b for i,b in enumerate(request['data'])})
            return None  # Ordinary unconfirmed write; the caller must read back.
        data=bytes(self.memory[pos] for pos in range(start,start+count))
        return wire.encode_response(request,data,limit=16)


def rehearse_archive(raw,*,parameters=None,memory_factory=ArchiveMemory):
    verify_archive(raw)
    with zipfile.ZipFile(io.BytesIO(raw)) as outer:
        original=json.loads(outer.read('offline-image.json'))
        with zipfile.ZipFile(io.BytesIO(outer.read('product.knxprod'))) as product:
            app=Application.from_archive(product,original['application'])
    image=build_image(app,original['source_snapshot'],parameters or {},address=original['address'],
                      product_sha256=original['product_sha256'])
    # Preserve actual captured coordinates, including relocated absolute layouts.
    captured=original['source_snapshot']['segments']
    model=memory_factory(captured)
    records=[];derived=[]
    for segment in image['segments']:
        if segment.get('source')=='ets_parameter_policy' and segment.get('device_values') is False:
            derived.append({'segment':segment['id'],'address':segment['address'],'size':segment['size'],
                'reason':'Product-derived download bytes; excluded from captured-memory-only rehearsal'})
            continue
        matches=[s for s in captured if s['id']==segment['id'] and s['size']==segment['size']]
        if len(matches)!=1:raise ValueError(t("Candidate has no unique captured memory source"))
        source=matches[0]
        desired=bytes.fromhex(segment['data_hex'])
        before=bytes.fromhex(source['data_hex'])
        start=source['address']
        cursor=0
        result=bytearray()
        while cursor<len(desired):
            address=start+cursor
            user=address>=65536
            amount=min(6,len(desired)-cursor,(0x1000000 if user else 65536)-address)
            if user and address+amount>0x100000:raise ValueError(t("Archived address exceeds supported user memory"))
            fields={'address':address,'count':amount}
            read={'service':'UserMemoryRead' if user else 'MemoryRead',**fields}
            first=wire.decode_response(read,model.exchange(wire.encode_request(read,limit=16)),limit=16)
            if first!=before[cursor:cursor+amount]:raise ValueError(t("Archived baseline differs before transfer"))
            write={'service':'UserMemoryWrite' if user else 'MemoryWrite',**fields,'data':desired[cursor:cursor+amount]}
            wire.decode_response(write,model.exchange(wire.encode_request(write,limit=16)),limit=16)
            after=wire.decode_response(read,model.exchange(wire.encode_request(read,limit=16)),limit=16)
            if after!=desired[cursor:cursor+amount]:raise ValueError(t("Archive rehearsal readback mismatch"))
            result.extend(after)
            cursor+=amount
        records.append({'segment':segment['id'],'address':start,'bytes_verified':len(result),
            'before_sha256':hashlib.sha256(before).hexdigest(),'after_sha256':hashlib.sha256(result).hexdigest(),
            'changed':before!=result})
    return {
        'format': 'knxplain-native-archive-rehearsal',
        'version': 1,
        'address': image['address'],
        'application': image['application'],
        'mask': original['source_snapshot']['mask'],
        'archive_sha256': hashlib.sha256(raw).hexdigest(),
        'simulation_only': True,
        'written': False,
        'hardware_verified': False,
        'download_ready': False,
        'restore_ready': False,
        'captured_memory_rehearsal_success': True,
        'segments': records,
        'bytes_verified': sum(r['bytes_verified'] for r in records),
        'parameters': parameters or {},
        'full_recipe_blockers': copy.deepcopy(image['bound_load_plan']['blockers']),
        'parameter_policy_changes': copy.deepcopy(
            [c for c in image['changes'] if c.get('kind') == 'ets_parameter_policy']
        ),
        'historical_recipe_diagnostics': copy.deepcopy(original['bound_load_plan']['blockers']),
        'derived_segments_outside_capture': derived,
        'full_recipe_graph_complete': image['bound_load_plan']['instruction_graph_complete'],
        'capture_coverage_complete': original['source_snapshot'].get('coverage_complete'),
        'full_transaction_executed': False,
        'scope': (
            'Captured memory bytes through standard/user-memory APCI codec; no inferred ranges, tables or unresolved '
            'load controls'
        ),
    }
