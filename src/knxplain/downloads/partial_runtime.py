"""Fresh observations and retention checks in the shared offline workflow."""
from knxplain.downloads.engine import require
from knxplain.downloads.resources import plan_relative_transfer
from knxplain.downloads.partial import PROGRAM_ID_PID, compile_partial_download, write_is_covered
from knxplain.i18n import t


def validate_template(engine):
    plan = engine.image['bound_load_plan']
    for blocker in plan['blockers']:
        code = blocker['code']
        if code in {'partial_preliminaries_required', 'partial_reference_baseline_required'}:
            continue
        if code == 'profile_image_property_unbound':
            op = plan['operations'][blocker['index']]
            if op['operation'] == 'LdCtrlCompareProp' and op['property_request']['property_id'] == 7:
                continue
        raise ValueError(t("A partial instruction is not resolved: {code}", code=code))


def has_mcb(engine, ref):
    """The profile contract declares a memory control table (PID 27) for this object. Some products have none."""
    return (ref, 27) in engine.contract['properties']


async def observe(engine):
    """Identities, the observations of the preliminaries and the table references of both program objects."""
    identities = {}
    for ref in (4, 5):
        obj = engine.objects[ref]
        identities[obj] = await engine.prop(obj, PROGRAM_ID_PID)

    def identity(raw):
        require(len(raw) == 5, 'Invalid current application identity')
        return {
            'manufacturer': int.from_bytes(raw[:2], 'big'),
            'number': int.from_bytes(raw[2:4], 'big'),
            'version': raw[4],
        }

    observations = {'mask_compatible':True,
        'ap1_state':(await engine.prop(engine.objects[4], 5))[0], 'ap1':identity(identities[engine.objects[4]]),
        'ap2_state':(await engine.prop(engine.objects[5], 5))[0], 'ap2':identity(identities[engine.objects[5]])}
    references = {ref: await engine.prop(engine.objects[ref], 7) for ref in (4, 5)}
    return identities, observations, references


async def capture_baseline(engine, original, selected, references):
    """Read the memory of every relative segment; a selected one must equal the archived source."""
    sizes = {int(o['attributes']['LsmIdx']): int(o.get('prepared_attributes', o['attributes'])['Size'])
             for o in original['bound_load_plan']['operations'] if o['operation'] == 'LdCtrlRelSegment'}
    baseline = {}
    for op in original['bound_load_plan']['operations']:
        if op['operation'] != 'LdCtrlWriteRelMem':
            continue
        ref = int(op['attributes']['ObjIdx'])
        obj = engine.objects[ref]
        reference = await engine.prop(obj, 7)
        references[ref] = reference
        size = sizes[ref]
        requests = plan_relative_transfer(op, reference, allocated_size=size, capacity=engine.capacity)
        captured = []
        for request in requests:
            data = await engine.call(
                request['service'].replace('Write', 'Read'), address=request['address'], count=request['count']
            )
            if obj in selected:
                require(data == bytes.fromhex(request['data_hex']), 'Partial baseline differs from archived source')
            captured.append({**request, 'data_hex':data.hex()})
        engine.allocations[obj] = (int.from_bytes(reference, 'big'), size, reference)
        baseline[obj] = {'reference':reference, 'requests':captured, 'selected':obj in selected,
                         'mcb':has_mcb(engine, ref)}
        if baseline[obj]['mcb']:
            await engine.loaded_mcb(obj)
    return baseline


def require_outside_writes_covered(engine, rebuilt, original, selected, identities):
    """Every property write outside the selected objects keeps the observed identity or repeats the captured value."""
    for op in rebuilt['operations']:
        if op['operation'] != 'LdCtrlWriteProp':
            continue
        request = op['property_request']
        obj = engine.objects[request['object_index']]
        if obj in selected:
            continue
        identity_kept = request['property_id'] == PROGRAM_ID_PID and identities.get(obj) == bytes.fromhex(
            op.get('prepared_data_hex', op.get('inline_data_hex')))
        # Another property outside needs the capture with the same bytes, as the mode offer demanded
        unchanged = request['property_id'] != PROGRAM_ID_PID and write_is_covered(original, op, set())
        require(identity_kept or unchanged, 'Partial property change outside selected application')


async def begin(engine):
    """Read live simulator state twice; rebuild before any mutation is sent."""
    app, original, _ = engine.partial_context.source()
    plan = engine.image['bound_load_plan']
    selected = {engine.objects[int(o['attributes']['LsmIdx'])] for o in plan['operations'] if 'load_event' in o}
    identities, observations, references = await observe(engine)
    baseline = await capture_baseline(engine, original, selected, references)
    for obj, raw in identities.items():
        await engine.prop(obj, PROGRAM_ID_PID, expected=raw)
    for ref, reference in references.items():
        await engine.prop(engine.objects[ref], 7, expected=reference)
    for obj in baseline:
        await engine.verify_memory(baseline[obj]['requests'])
        if baseline[obj]['mcb']:
            await engine.loaded_mcb(obj, previous=engine.mcb_stamps[obj])
    rebuilt = compile_partial_download(app, engine.image, mode=engine.partial_context.mode,
        observations=observations, baseline=references)
    require(
        not rebuilt['blockers'] and rebuilt['resource_binding_complete'],
        'Fresh partial preliminaries failed: ' + str(rebuilt['blockers']),
    )
    require_outside_writes_covered(engine, rebuilt, original, selected, identities)

    def shape(p):
        return [(o['operation'],o['attributes'],o['index']) for o in p['operations']]
    require(shape(plan) == shape(rebuilt), 'Partial graph changed during observation')
    plan['operations'][:] = rebuilt['operations']
    rebuilt['operations'] = plan['operations']  # Preserve the run-loop iterator.
    engine.image['bound_load_plan'] = rebuilt
    engine.partial_baseline = baseline
    engine.partial_identities = identities
    rebuilt['preliminaries']['ap2_state'] = observations['ap2_state']
    engine.report.update(
        partial_preliminaries=rebuilt['preliminaries'],
        baseline_freshness_proven=True,
        baseline_scope='two stable local simulator reads, not an atomic or hardware capture',
        partial_selected_objects=sorted(selected),
        partial_comparisons=[],
        skipped_unchanged_properties=[],
        retention_checks=[],
    )


async def verify_retention(engine):
    for obj, record in engine.partial_baseline.items():
        if record['selected']:
            continue
        await engine.prop(obj, 7, expected=record['reference'])
        await engine.verify_memory(record['requests'])
        engine.report['retention_checks'].append({'operation_index':engine.index,'object_index':obj,
            'bytes_verified':sum(r['count'] for r in record['requests'])})
    for obj, identity in engine.partial_identities.items():
        if (obj, PROGRAM_ID_PID, 1) not in engine.written_properties:
            await engine.prop(obj, PROGRAM_ID_PID, expected=identity)
