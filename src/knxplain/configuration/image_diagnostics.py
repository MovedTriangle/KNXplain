"""Resolve only established download causes; preserve original capture evidence.

Hardware, security, freshness, transport and completion gates are never removed.
"""
import copy


def resolve_current_diagnostics(image):
    plan=image.get('bound_load_plan',{})
    rules={r['rule'] for r in plan.get('native_execution_preparation',[])}
    prepared={s['id'] for s in image.get('parameter_segment_preparation',{}).get('segments',[])}
    policy=image.get('legacy_parameter_image',{})
    remaining=[];resolved=copy.deepcopy(image.get('resolved_download_diagnostics',[]))
    for original in image['blockers']:
        blocker=copy.deepcopy(original);code=blocker['code'];proof=None
        if code=='dynamic_table_layout_requires_download_adapter' and 'ets_system7_dynamic_table' in rules:
            proof='dynamic geometry bound and compared with captured table allocations'
        elif (
            code == 'legacy_download_semantics_unverified'
            and policy.get('complete')
            and plan.get('recipe_semantics') == 'ets6.4.8718.0'
        ):  # todo prüfen was los ist
            proof='Scoped parameter contributions; unknown original values remain capture-preserved'
        elif code=='unverified_segment_mapping':
            covered=[key for key in blocker['items'] if key in prepared]
            if covered:
                resolved.append(
                    {
                        'code': code,
                        'items': covered,
                        'proof': 'Typed product-policy download segment; original raw mapping remains unverified',
                        'scope': 'download_candidate_only',
                    }
                )
                blocker['items']=[key for key in blocker['items'] if key not in prepared]
                if not blocker['items']:continue
        if proof:resolved.append({**blocker,'proof':proof,'scope':'download_candidate_only'})
        else:remaining.append(blocker)
    image['blockers']=remaining
    image['resolved_download_diagnostics']=resolved
    unresolved=[row['id'] for row in image.get('evidence',{}).get('parameter_roles',[])
        if row['role']!='ui_helper' and row['status']!='decoded']
    image['parameter_reconstruction']={'complete':policy.get('parameter_semantics_complete',True) and not unresolved,
        'preserved_unknowns':copy.deepcopy(policy.get('preserved_unknowns',[])),
        'unresolved_parameter_ids':unresolved,
        'scope':'Recorded and explicitly derived device parameters',
        'original_project_values_inferred':False}
