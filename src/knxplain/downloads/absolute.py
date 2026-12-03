"""Bind captured absolute bytes to the standard load-data phase, offline only."""
import copy
import hashlib

from knxplain.downloads.mask_features import load_controls, table_storage
from knxplain.i18n import t
from knxplain.products.application import _child


def bind_absolute_transfers(app, image, bound_plan):
    """Management Procedures §3.31.4: data precedes LoadCompleted.

    This prepares separate transfer sections, not transport calls. A table
    allocation must match its own table geometry; adjacent tables must never
    accidentally supply bytes to each other's declared allocation windows.
    Unverified supplemental bytes are excluded. Product defaults require an
    explicit typed parameter-policy result before they can supply a segment.
    """
    plan = copy.deepcopy(bound_plan)
    plan['absolute_transfers'] = []
    if table_storage(app) != 'memory' or not load_controls(app):
        return plan  # Relative or property tables, or no load state machines (System 1 writes memory directly)
    static = _child(app.program,'Static')
    table_ids = {}
    for index,name in [(1,'AddressTable'),(2,'AssociationTable')]:
        node = _child(static,name)
        if node is not None:
            table_ids[index] = node.get('CodeSegment')
    sources = [s for s in image.get('segments',[]) if s.get('kind','absolute') == 'absolute']
    pending = {}

    def blocker(code,index,**details):
        plan['blockers'].append({'code':code,'index':index,**details})

    def transfer(allocation, completion):
        attrs, pos = allocation['attributes'],allocation['index']
        index,start,size = int(attrs['LsmIdx']),int(attrs['Address']),int(attrs['Size'])
        current=plan.get('recipe_semantics')=='ets6.4.8718.0'
        controls=allocation.get('control_state',{})
        if current and not controls.get('EnableSegmentWrite',True):
            plan['bindings'].append({'index':pos,'rule':'ets_abs_segment_write_disabled'})
            return
        if index in {1,2}:
            captured = [
                dict(s, id=f'captured-table-{index}')
                for s in image.get('table_segments', [])
                if s['object_index'] == index
            ]
            if not captured:
                captured = [s for s in sources if s['id'] == table_ids.get(index)]
            if len(captured) != 1 or captured[0]['address'] != start or captured[0]['size'] != size:
                blocker('absolute_table_geometry_mismatch',pos,object_index=index,
                        declared_address=start,declared_size=size,
                        captured=[{'address':s['address'],'size':s['size']} for s in captured])
                return
        else:
            captured = [s for s in sources if s['id'] not in table_ids.values()
                        and s['address'] < start+size and start < s['address']+s['size']]
        if current and not captured:
            unresolved=image.get('parameter_segment_preparation',{}).get('unresolved',[])
            if any(s['address']<=start<s['address']+s['size'] for s in unresolved):
                blocker('native_background_parameter_context_unresolved',pos,address=start,size=size)
            else:
                plan['bindings'].append({'index':pos,'rule':'ets_abs_segment_without_image_no_transfer'})
            return
        pieces = []
        for s in captured:
            raw = bytes.fromhex(s['data_hex'])
            if len(raw) != s['size']:
                raise ValueError(t("Incomplete absolute transfer source."))
            low,high = max(start,s['address']),min(start+size,s['address']+s['size'])
            if low < high:
                from knxplain.downloads.resources import write_mask

                pieces.append(
                    (
                        low,
                        raw[low - s['address'] : high - s['address']],
                        s['id'],
                        write_mask(s, s['size'])[low - s['address'] : high - s['address']],
                    )
                )
        cursor, raw, ids, masks = start,bytearray(),[],bytearray()
        for low,piece,key,mask in sorted(pieces,key=lambda p:p[0]):
            if low != cursor:
                blocker('absolute_transfer_source_gap_or_overlap',pos)
                return
            raw.extend(piece);masks.extend(mask);cursor += len(piece);ids.append(key)
        if cursor != start+size:
            blocker('absolute_transfer_source_missing',pos,address=start,size=size)
            return
        plan['absolute_transfers'].append({'allocation_index':pos,'before_operation':completion,
            'lsm_index':index,'address':start,'size':size,'data_hex':raw.hex(),
            'sha256':hashlib.sha256(raw).hexdigest(),'source_segment_ids':ids,'readback_required':True})
        if current:
            plan['absolute_transfers'][-1]['write_mask_hex']=masks.hex()
            plan['absolute_transfers'][-1]['control_state']=dict(controls)
            from knxplain.downloads.load_rules import memory_write_option, CONTROL_DEFAULTS
            option=memory_write_option(controls or CONTROL_DEFAULTS,verify=True,supports_verify_mode=False)
            plan['absolute_transfers'][-1]['write_option']=option
            if option==3:blocker('m112_verify_mode_forbidden',pos)
        plan['bindings'].append(
            {'index': pos, 'rule': 'captured_absolute_load_data', 'before_operation': completion, 'bytes': size}
        )
        plan['blockers'] = [
            b
            for b in plan['blockers']
            if not (b.get('index') == pos and b['code'] == 'implicit_segment_transfer_not_compiled')
        ]

    for op in plan['operations']:
        name,attrs,pos = op['operation'],op['attributes'],op['index']
        if name == 'LdCtrlLoad':
            index = int(attrs['LsmIdx'])
            if pending.get(index):
                blocker('absolute_load_phase_restarted',pos,lsm_index=index)
            pending[index] = []
        elif name == 'LdCtrlAbsSegment' and attrs.get('MemType') == '3':
            index = int(attrs['LsmIdx'])
            if index not in pending:
                blocker('absolute_allocation_without_loading',pos)
            else:
                pending[index].append(op)
        elif name == 'LdCtrlLoadCompleted':
            index = int(attrs['LsmIdx'])
            allocations = pending.pop(index,[])
            ranges = sorted(
                (int(a['attributes']['Address']), int(a['attributes']['Address']) + int(a['attributes']['Size']))
                for a in allocations
            )
            if any(a[1]>b[0] for a,b in zip(ranges,ranges[1:])):
                blocker('overlapping_absolute_allocations',pos,lsm_index=index)
                continue
            for allocation in allocations:
                transfer(allocation,pos)
        elif name == 'LdCtrlTaskCtrl1':
            address,count = int(attrs['Address']),int(attrs['Count'])
            if not 0 <= address <= 65535 or not 0 <= count <= 255:
                raise ValueError(t("TaskCtrl1 is outside the documented value range."))
            raw = b'\x03\x04' + address.to_bytes(2,'big') + bytes([count]) + bytes(5)
            op['prepared_load_event'] = {'procedure':'DMP_LoadStateMachineWrite_RCo_IO','property_id':5,
                'start_index':1,'count':1,'target':{'kind':'runtime_lsm_object','lsm_index':int(attrs['LsmIdx'])},
                'data_hex':raw.hex(),'object_resolved':False,'response_validation_required':True}
    for index,allocations in pending.items():
        if allocations:
            blocker('absolute_load_phase_not_completed',allocations[0]['index'],lsm_index=index)
    plan['resource_binding_complete'] = not plan['blockers']
    return plan
