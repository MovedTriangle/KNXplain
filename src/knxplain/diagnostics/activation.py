"""Offline conditional-dependency evidence, never a visibility/gate override.

Do not evaluate an unknown selector using its manufacturer default. Distinguish
known-excluded occurrences from descendants blocked by an unknown parent.
Modules and Assign need separate semantics and remain explicitly unsupported.
"""
from collections import Counter

from knxplain.products.application import _child, _children, _local_name
from knxplain.i18n import t


def inspect_activation(app, decoded):
    if decoded.get('application') != app.id:
        raise ValueError(t("Activation report application mismatch"))
    rows = {row['id']: row for row in decoded['parameters']}
    values = {key: value for key, value in decoded['values'].items()
              if rows.get(key, {}).get('status') == 'decoded'
              and rows[key].get('value') == value}
    dynamic = _child(app.program, 'Dynamic')
    occurrences, unsupported = [], []
    unknown = {}

    def record(node, status, guards, **extra):
        if len(occurrences) >= 4096:
            raise ValueError(t("Activation diagnostic occurrence limit exceeded"))
        occurrences.append({'occurrence': len(occurrences) + 1,
            'selector': node.get('ParamRefId'), 'status': status,
            'guards': list(guards), **extra})

    def mark(node, status, guards, cause):
        if _local_name(node.tag) == 'choose':
            record(node, status, guards, blocked_by=cause)
        for child in node:
            mark(child, status, guards, cause)

    def walk(node, guards):
        for child in node:
            tag = _local_name(child.tag)
            if tag == 'Module':
                unsupported.append({'kind': 'Module', 'id': child.get('Id')})
                mark(child, 'blocked_by_unsupported_module', guards, child.get('Id'))
            elif tag == 'choose':
                key = child.get('ParamRefId')
                row = rows.get(key, {})
                if key in values:
                    value, source = values[key], 'decoded_value'
                elif row.get('fixed_selector') and key in app.defaults:
                    value, source = app.defaults[key], 'storage_free_TypeNone_constant'
                else:
                    record(child, 'unresolved', guards)
                    unknown.setdefault(key, {'id': key, 'parameter_id': row.get('parameter_id'),
                        'name': row.get('name'), 'reason': row.get('reason'),
                        'memory_backed': row.get('memory_backed'),
                        'manufacturer_default': app.defaults.get(key),
                        'default_used': False})
                    for branch in child:
                        mark(branch, 'blocked_by_unknown_parent', guards, key)
                    continue
                record(child, 'evaluated', guards, value=value, value_source=source)
                selected = app._select(child, {key: value})
                guard = {'selector': key, 'value': value}
                for branch in child:
                    if branch is selected:
                        walk(branch, guards + [guard])
                    else:
                        mark(branch, 'excluded_by_known_condition', guards + [guard], key)
            else:
                walk(child, guards)

    if dynamic is None:
        unsupported.append({'kind': 'missing_Dynamic'})
    else:
        assignments = [n for n in dynamic.iter() if _local_name(n.tag) == 'Assign']
        if assignments:
            unsupported.extend({'kind': 'Assign', 'target': n.get('TargetParamRefRef')} for n in assignments)
            mark(dynamic, 'blocked_by_unsupported_assign', [], 'Assign semantics not evaluated')
        else:
            walk(dynamic, [])
    return {
        'format': 'knxplain-activation-diagnostics',
        'version': 1,
        'application': app.id,
        'scope': 'main Dynamic conditional dependencies; no module expansion or Assign evaluation',
        'global_unverified_selector_count': len(decoded.get('unverified_selectors', [])),
        'encountered_unknown_selectors': list(unknown.values()),
        'occurrence_status_counts': dict(Counter(row['status'] for row in occurrences)),
        'occurrences': occurrences,
        'unsupported': unsupported,
        'diagnostic_dependencies_resolved': not unknown and not unsupported,
        'decoder_visibility_reliable': decoded['visibility_reliable'],
        'decoder_gate_changed': False,
        'download_ready': False,
        'written': False,
    }
