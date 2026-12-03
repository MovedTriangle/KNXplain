"""Explicit future download choices, never reconstructed device values."""
from knxplain.i18n import t
from knxplain.products.application import _child, _local_name
from knxplain.configuration.parameter_context import contexts, activation


def selector_fields(app, scopes=None):
    root = _child(_child(app.program, 'Static'), 'LoadProcedures')
    ids = {n.get('ParamRefId', n.get('RefId')) for n in root.iter()
           if _local_name(n.tag) in {'choose', 'Choose'}} if root is not None else set()
    if not ids:
        return {}
    scopes = contexts(app) if scopes is None else scopes
    return {f['id']: f for c in scopes for f in c['fields'] if f['id'] in ids
            and not f['memory_backed'] and not f['fixed_selector'] and f['info']['kind'] == 'enum'}


def validate_selector_policy(app, policy, known):
    if type(policy) is not dict or len(policy) > 64:
        raise ValueError(t("Download options must be a bounded mapping."))
    if not policy:
        return dict(known), {}
    scopes = contexts(app)
    fields = selector_fields(app, scopes)
    for key, value in policy.items():
        field = fields.get(key)
        if field is None or type(value) is not str or value not in {o['value'] for o in field['info']['options']}:
            raise ValueError(t("Invalid download option or memory-bound parameter."))
    values = {**known, **policy}
    states = activation(app, scopes, values)
    if not all(states[key]['active'] is True for key in policy):
        raise ValueError(t("The download option is not provably active."))
    return values, states


def describe_selector_policy(app, policy, known):
    validate_selector_policy(app, policy, known)
    return [{'id': key, 'text': f['reference'].get('Text', f['parameter'].get('Text', f['parameter'].get('Name', key))),
             'options': f['info']['options'], 'value': policy.get(key),
             'source': 'explicit_download_policy', 'device_value_reconstructed': False}
            for key, f in selector_fields(app).items()]
