"""Immutable difference baselines and reviewable sparse transfer decisions."""
import copy
import hashlib
import json
from pathlib import Path

from knxplain.devices.keys import require_device_id
from knxplain.downloads.resources import write_mask
from knxplain.transport.apdu import check, APDUCapacity


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def resources(image):
    result=[]
    for s in image.get('download_resources',{}).get('relative_segments',[]):
        result.append({'key':['relative',s['object_index'],s.get('offset',0)],'data_hex':s['data_hex'],
                       'write_mask_hex':write_mask(s,s['size']).hex()})
    for t in image.get('bound_load_plan',{}).get('absolute_transfers',[]):
        result.append({'key':['absolute',t['address']],'data_hex':t['data_hex'],
                       'write_mask_hex':write_mask(t,t['size']).hex()})
    for p in image.get('properties',[]):
        if p['property_id'] in {5,6,27}:continue
        raw=bytes.fromhex(p['data_hex'])
        result.append({'key':['property',p['object_index'],p['property_id'],p.get('start_index',1)],
                       'data_hex':raw.hex(),'write_mask_hex':write_mask(p,len(raw)).hex()})
    check(len(result)<=4096 and sum(len(r['data_hex'])//2 for r in result)<=65536,'Difference resource budget exceeded')
    check(len({tuple(r['key']) for r in result})==len(result),'Duplicate difference resources')
    return sorted(result,key=lambda r:str(r['key']))


def baseline_state(image, *, device_id, session, delivery_known=True, observed_snapshot=None):
    require_device_id(device_id)
    check(delivery_known is True and type(session) is dict and bool(session.get('connection_epoch')),
          'Uncertain delivery or incomplete session cannot establish a baseline')
    check(session.get('simulation_only') is True and type(session.get('route_evidence_digest')) is str
          and bool(session['route_evidence_digest']) and type(session.get('apdu_capacity')) is dict,
          'Difference state requires explicit offline route/session/capacity context')
    APDUCapacity(**session['apdu_capacity'])
    captured=observed_snapshot if observed_snapshot is not None else image.get('source_snapshot')
    check(
        type(captured) is dict and captured.get('complete') is True,
        'Verified source capture required for difference state',
    )
    actual={}
    for s in captured.get('segments',[])+captured.get('table_segments',[])+captured.get('supplemental_segments',[]):
        raw=bytes.fromhex(s['data_hex'])
        if s.get('kind')=='relative':  # the image side names the reference
            actual[('relative',s['object_reference'],s.get('offset',0))]=raw
        elif 'address' in s:
            for n,b in enumerate(raw):
                key=('absolute',s['address']+n)
                check(key not in actual or actual[key]==b,'Conflicting captured difference evidence')
                actual[key]=b
    tables=captured.get('tables') or {}
    for p in captured.get('properties',[]):
        actual[('property',p['object_reference'],p['property_id'],p.get('start_index',1))]=bytes.fromhex(p['data_hex'])
    if tables.get('layout') in {'property','property_compact'}:
        for obj, field, width in [
            (1, 'address_hex', 2),
            (2, 'association_hex', 2 if tables['layout'] == 'property_compact' else 4),
        ]:
            raw=bytes.fromhex(tables[field]);prefix=(len(raw)//width).to_bytes(2,'big')+raw
            actual.setdefault(('relative',obj,0),prefix)
        group=captured.get('group_object_table')
        if group:actual.setdefault(('relative',3,0),group['count'].to_bytes(2,'big')+bytes.fromhex(group['data_hex']))
    for r in resources(image):
        key=tuple(r['key']);raw=bytes.fromhex(r['data_hex'])
        if key[0]=='absolute':
            check(
                all(('absolute', key[1] + n) in actual for n in range(len(raw))),
                'Incomplete captured difference evidence',
            )
            observed=bytes(actual[('absolute',key[1]+n)] for n in range(len(raw)))
        else:observed=actual.get(key)
        check(observed==raw,'Candidate/default bytes cannot establish an observed difference baseline')
    state = {
        'format': 'knxplain-difference-baseline',
        'version': 1,
        'device_id': device_id,
        'application': image['application'],
        'product_sha256': image['product_sha256'],
        'session': copy.deepcopy(session),
        'capture_sha256': digest(captured),
        'resources': resources(image),
        'delivery_known': True,
    }
    state['sha256']=digest(state)
    return state


def validate_state(state, *, device_id, session):
    require_device_id(device_id)
    check(type(state) is dict and state.get('format')=='knxplain-difference-baseline' and state.get('version')==1,
          'Invalid difference baseline')
    check(
        state.get('sha256') == digest({k: v for k, v in state.items() if k != 'sha256'}),
        'Difference baseline digest mismatch',
    )
    check(state.get('device_id')==device_id and state.get('session')==session and state.get('delivery_known') is True,
          'Stale/foreign/uncertain difference baseline; full transfer fallback is forbidden')
    check(session.get('simulation_only') is True,'Unqualified physical difference state')
    check(type(session.get('apdu_capacity')) is dict,'Missing difference APDU context')
    APDUCapacity(**session['apdu_capacity'])


def save_state(directory, state):
    validate_state(state,device_id=state['device_id'],session=state['session'])
    path=Path(directory)/state['device_id']/(state['sha256']+'.json')
    path.parent.mkdir(parents=True,exist_ok=True)
    raw=json.dumps(state,sort_keys=True,indent=2)+'\n'
    if path.exists():check(path.read_text()==raw,'Immutable baseline collision')
    else:
        from knxplain.storage.atomic import durable_write
        durable_write(path,raw.encode())
    return path


def load_state(path, *, device_id, session):
    path=Path(path)
    check(path.stat().st_size<=2_000_000,'Difference state file budget exceeded')
    state=json.loads(path.read_text());validate_state(state,device_id=device_id,session=session)
    return state


def difference_plan(image, state, *, device_id, session, available_modes=('full',)):
    validate_state(state,device_id=device_id,session=session)
    check(state['application']==image['application'] and state['product_sha256']==image['product_sha256'],
          'Difference product identity changed')
    check(state.get('capture_sha256')==digest(image.get('source_snapshot')),'Difference capture provenance changed')
    before={tuple(r['key']):bytes.fromhex(r['data_hex']) for r in state['resources']}
    transfers=[];roles=set()
    for r in resources(image):
        key=tuple(r['key']);old=before.get(key);raw=bytes.fromhex(r['data_hex']);mask=bytes.fromhex(r['write_mask_hex'])
        check(old is not None,'Unverified difference resource')
        changed=bytes(m if i>=len(old) or (raw[i]^old[i])&m else 0 for i,m in enumerate(mask))
        if any(changed) or len(old)!=len(raw):
            role='groups' if key[0]=='relative' and key[1] in {1,2,3} else 'parameters'
            roles.add(role);transfers.append({**r,'difference_mask_hex':changed.hex(),
                'payload_bytes':sum(bool(m) for m in changed),'role':role})
    check(
        set(before) == {tuple(r['key']) for r in resources(image)},
        'Removed difference resource requires an explicit new contract',
    )
    preferred='par,grp' if len(roles)==2 else 'grp' if roles=={'groups'} else 'par' if roles else 'none'
    mode=preferred if preferred in available_modes else 'full' if preferred!='none' else 'none'
    check(mode=='none' or mode in available_modes,'No supported download mode for difference')
    return {'baseline_sha256':state['sha256'],'mode':mode,'transfers':transfers,
            'payload_bytes':sum(t['payload_bytes'] for t in transfers),
            'scope_fixed_at_preview':True,'fallback_on_invalid_baseline':False,'write_authorized':False}
