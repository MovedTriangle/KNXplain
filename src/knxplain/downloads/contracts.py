"""Explicit operating case, session and route requirements for offline previews."""
from knxplain.downloads.runtime import snapshot_identity
from knxplain.transport.apdu import APDUCapacity, check


def execution_preview(image, *, operating_case='restore', session=None, contract=None):
    check(operating_case in {'restore','first_programming','application_change'}, 'Unknown operating case')
    session = session or {}
    check(type(session) is dict, 'Invalid execution session')
    capacity = APDUCapacity(**session.get('apdu_capacity', {}))
    captured = image.get('source_snapshot')
    blockers=[]
    if operating_case=='restore' and not captured:blockers.append('verified_capture_required')
    if operating_case in {'first_programming','application_change'} and image.get('generation_mode')!='product_project':
        blockers.append('explicit_product_project_image_required')
    if image.get('blockers'):blockers.append('image_prerequisites_unresolved')
    identity=session.get('identity_hex')
    if identity is None:
        blockers.append('fresh_identity_required')
    elif operating_case == 'restore' and captured and identity != snapshot_identity(captured).hex():
        blockers.append('source_identity_changed')
    elif operating_case!='restore':
        raw=bytes.fromhex(identity)
        check(len(raw)==7,'Invalid session identity')
        if int.from_bytes(raw[:2],'big') != image.get('mask_version'):blockers.append('target_mask_incompatible')
    if not session.get('connection_epoch'):blockers.append('session_epoch_required')
    # Route observations never become live route proof merely through a flag.
    if not session.get('route_evidence_digest'):blockers.append('route_evidence_required')
    states=session.get('load_states',{})
    check(type(states) is dict,'Invalid session load states')
    expected=0 if operating_case=='first_programming' else 1
    if not states or any(type(v) is not int or v!=expected for v in states.values()):
        blockers.append('loaded_states_required' if expected else 'unloaded_states_required')
    if operating_case=='application_change':
        if identity is None or session.get('previous_identity_hex') != identity:
            blockers.append('explicit_previous_application_identity_required')
    if operating_case!='restore':blockers.append('qualified_execution_profile_required')
    plan=image.get('bound_load_plan', image.get('load_plan', {}))
    if plan.get('blockers'):blockers.append('load_recipe_prerequisites_unresolved')
    if contract and contract.get('mcb_crc_owner')=='device_on_loaded':
        from knxplain.downloads.system_b import prepare_mcb_plan
        plan,_=prepare_mcb_plan(plan,contract)
    relative_bytes=0
    property_bytes=0
    absolute_bytes=0
    property_complete=True
    for op in plan.get('operations',[]):
        if op['operation'] in {'LdCtrlWriteRelMem','LdCtrlWriteMem'}:
            count=0
            for binding in op.get('image_bindings',[]):
                count+=sum(bool(m) for m in bytes.fromhex(binding.get('write_mask_hex','ff'*binding['size'])))
            if op['operation']=='LdCtrlWriteRelMem':relative_bytes+=count
            else:absolute_bytes+=count
        if op['operation']=='LdCtrlWriteProp':
            from knxplain.downloads.property_transfers import data_bytes
            try:
                from knxplain.downloads.resources import write_mask
                raw=data_bytes(op);count=op.get('property_request',{}).get('count',1)
                check(type(count) is int and count>0 and len(raw)%count==0,'Invalid property preview extent')
                width=len(raw)//count;mask=write_mask(op,len(raw))
                property_bytes+=sum(width for n in range(count) if any(mask[n*width:(n+1)*width]))
            except ValueError:
                property_complete=False
                if 'property_payload_unresolved' not in blockers:blockers.append('property_payload_unresolved')
    absolute_bytes += sum(
        sum(bool(m) for m in bytes.fromhex(t.get('write_mask_hex', 'ff' * t['size'])))
        for t in plan.get('absolute_transfers', [])
    )
    return {
        'operating_case': operating_case,
        'required_initial_state': 'Loaded' if expected else 'Unloaded',
        'session': {
            'connection_epoch': session.get('connection_epoch'),
            'route_evidence_digest': session.get('route_evidence_digest'),
            'apdu_capacity': vars(capacity),
        },
        'scope': {
            'download_mode': plan.get('mode', 'full'),
            'operation_count': len(plan.get('operations', [])),
            'relative_bytes': relative_bytes,
            'property_payload_bytes': property_bytes if property_complete else None,
            'state_control_operations': sum(
                'load_event' in o or 'prepared_load_event' in o for o in plan.get('operations', [])
            ),
            'absolute_bytes': absolute_bytes,
        },
        'completion': {'identity_recheck': True, 'readback': True, 'write_retry': False, 'loaded_state_required': True},
        'blockers': blockers,
        'offline_preconditions_complete': not blockers,
        'live_route_verified': False,
        'hardware_qualified': False,
        'write_authorized': False,
    }
