"""Offline task-control encoding, Management Procedures §3.31.3.4."""
import copy

from knxplain.i18n import t
from knxplain.products.application import _child
from knxplain.downloads.plan import _number

TASKS = {'LdCtrlTaskSegment','LdCtrlTaskPtr','LdCtrlTaskCtrl1','LdCtrlTaskCtrl2'}


def _m112_lsm(declared):
    """LSM type of the application for memory-mapped M112 controls, from its ApplicationLoadStatus address."""
    from knxplain.downloads.mask_features import m112_status_type
    statuses=[r for r in declared if r.get('Name')=='ApplicationLoadStatus' and 'remote' in r.get('Access','').split()]
    return m112_status_type(statuses[0]) if len(statuses)==1 else None


def application_lsm(declared):
    """LsmIdx of the application in the image: the object of the mask's ApplicationLoadControl, taken from its
    ImgLocation if present (0300 legacy: image object 3, device object 7), else its Location. For memory-mapped
    M112 controls the LSM type of its ApplicationLoadStatus (0700 has no captured application object)."""
    controls=[r for r in declared if r.get('Name')=='ApplicationLoadControl' and 'remote' in r.get('Access','').split()]
    if len(controls)!=1:return None
    type_=_child(controls[0],'ResourceType')
    if type_ is not None and type_.get('Flavour')=='LoadControl_M112':return _m112_lsm(declared)
    location=_child(controls[0],'ImgLocation')
    if location is None:location=_child(controls[0],'Location')
    if location is None or location.get('AddressSpace')!='SystemProperty' or location.get('InterfaceObjectRef') is None:
        return None
    return int(location.get('InterfaceObjectRef'))


def encode_task_event(name, attrs, *, identity=None):
    """Encode all documented task payloads; unspecified fields are errors."""
    if name not in TASKS:
        raise ValueError(t("Unknown task command."))
    if ('LsmIdx' in attrs) == ('ObjType' in attrs):
        raise ValueError(t("A task needs exactly one unique object addressing."))
    if 'LsmIdx' in attrs:
        target={'kind':'runtime_lsm_object','lsm_index':_number(attrs,'LsmIdx',maximum=255)}
    else:
        target={'kind':'runtime_object_type','object_type':_number(attrs,'ObjType',maximum=65535),
                'occurrence':_number(attrs,'Occurrence',0,255)}

    def word(key):
        return _number(attrs,key,maximum=65535).to_bytes(2,'big')
    if name=='LdCtrlTaskSegment':
        if not isinstance(identity,dict) or any(type(identity.get(k)) is not int or not 0<=identity[k]<=limit
                for k,limit in [('pei_type',255),('manufacturer',65535),('number',65535),('version',255)]):
            raise ValueError(t("TaskSegment needs a complete, bounded identifier."))
        data = (
            bytes([3, 2])
            + word('Address')
            + bytes([identity['pei_type']])
            + identity['manufacturer'].to_bytes(2, 'big')
            + identity['number'].to_bytes(2, 'big')
            + bytes([identity['version']])
        )
    elif name=='LdCtrlTaskPtr':
        data=bytes([3,3])+word('InitPtr')+word('SavePtr')+word('SerialPtr')+bytes(2)
    elif name=='LdCtrlTaskCtrl1':
        data=bytes([3,4])+word('Address')+bytes([_number(attrs,'Count',maximum=255)])+bytes(5)
    else:
        data=bytes([3,5])+word('Callback')+word('Address')+word('Seg0')+word('Seg1')
    return {'procedure':'DMP_LoadStateMachineWrite_RCo_IO','property_id':5,'start_index':1,'count':1,
            'target':target,'data_hex':data.hex(),'object_resolved':False,'response_validation_required':True}


def bind_task_events(app,image,bound_plan):
    """Bind current ETS task rules; historical archive annotations live in the reader."""
    from knxplain.downloads.load_rules import resources, program_identity
    from knxplain.downloads.mask_features import StyleUnresolved, management_style
    plan=copy.deepcopy(bound_plan)
    plan['task_bindings']=[]
    declared=resources(app) or []
    # ETS InternalCreateImage (06000b8f) translates the style into ResourceMgmtStyle: simple -> enum0, LSM -> enum1.
    # PatchApplicationProgramIdTask (06001cc0) tests enum1, not the raw resource value. Mixing these selected the
    # legacy ID. A BCU2 memory style comes from the capture.
    try:style={'simple':0,'lsm':1}.get(management_style(app,image.get('source_snapshot')))
    except StyleUnresolved:style=None
    option=_child(_child(app.program,'Static'),'Options')
    patch=option.get('LegacyPatchManufacturerIdInTaskSegment','false') if option is not None else 'false'
    if patch not in {'true','false'}:raise ValueError(t("The option for the legacy manufacturer patch is invalid."))
    context=image.get('load_context',{})
    online=context.get('online_task_identity_hex')
    raw_online=bytes.fromhex(online) if online is not None else None
    for op in plan['operations']:
        name,attrs,pos=op['operation'],op['attributes'],op['index']
        if name not in TASKS:continue
        identity=None;source='explicit_control_fields'
        if name=='LdCtrlTaskSegment':
            index=int(attrs['LsmIdx']) if 'LsmIdx' in attrs else None
            app_lsm=application_lsm(declared) or (image.get('source_snapshot') or {}).get('application_object')
            if index in {1,2} or attrs.get('ObjType') in {'1','2'}:
                identity = {'manufacturer': 0, 'number': 0, 'version': 0, 'pei_type': 0}
                source = 'table_task_identity_not_applicable'
            elif (index is not None and index==app_lsm) or attrs.get('ObjType')=='3':
                if style not in {0,1}:
                    plan['blockers'].append({'code':'task_management_style_unresolved','index':pos});continue
                identity=program_identity(app) if style==1 else {'manufacturer':2,'number':0,'version':255}
                if style!=1 and patch=='true':
                    if raw_online is not None and len(raw_online) == 5:
                        identity['manufacturer'] = int.from_bytes(raw_online[:2], 'big')
                    application_ids = [
                        r
                        for r in declared
                        if r.get('Name') == 'ApplicationId' and 'remote' in r.get('Access', '').split()
                    ]
                    if len(application_ids)!=1:
                        plan['blockers'].append({'code': 'online_task_identity_resource_unresolved', 'index': pos})
                        continue
                    location=_child(application_ids[0],'Location')
                    if (
                        location is None
                        or location.get('AddressSpace') != 'SystemProperty'
                        or location.get('PropertyID') != '13'
                    ):
                        plan['blockers'].append({'code': 'online_task_identity_resource_unresolved', 'index': pos})
                        continue
                    op['task_context_request'] = {
                        'object_index': int(location.get('InterfaceObjectRef')),
                        'property_id': 13,
                        'start_index': 1,
                        'count': 1,
                    }
                    if raw_online is not None:op['expected_online_task_identity_hex']=raw_online.hex()
                identity['pei_type']=_number(app.program.attrib,'PeiType',maximum=255)
                source='ets_task_identity'
            else:
                plan['blockers'].append({'code': 'task_resource_context_unresolved', 'index': pos, 'lsm_index': index})
                continue
        try:event=encode_task_event(name,attrs,identity=identity)
        except ValueError as error:
            plan['blockers'].append({'code':'task_fields_unresolved','index':pos,'detail':str(error)});continue
        op['prepared_load_event']=event
        plan['task_bindings'].append(
            {
                'index': pos,
                'operation': name,
                'source': source,
                'identity': identity,
                'online_context_supplied': raw_online is not None,
                'online_context_required': bool(op.get('task_context_request')),
            }
        )
    plan['resource_binding_complete']=not plan['blockers']
    return plan
