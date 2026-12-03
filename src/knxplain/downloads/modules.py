"""Instantiate module recipes using explicit, reviewable relocation context."""
import copy

from knxplain.configuration.parameter_context import contexts, activation
from knxplain.products.application import _child, _children, _local_name
from knxplain.transport.apdu import check


def templates(app, image, values):
    definitions = _children(_child(app.program, 'ModuleDefs'), 'ModuleDef')
    if not any(_child(_child(d, 'Static'), 'LoadProcedures') is not None for d in definitions):
        return {}, []
    scopes = contexts(app); states = activation(app, scopes, values)
    supplied = image.get('load_context', {}).get('module_load_context', {})
    check(type(supplied) is dict and len(supplied) <= 256, 'Invalid module load context')
    result, blockers = {}, []
    markers = {s['marker'] for s in scopes[1:]}
    check(set(supplied) <= markers, 'Unknown module load context instance')
    for scope in scopes[1:]:
        procedures = _children(_child(scope['static'], 'LoadProcedures'), 'LoadProcedure')
        if not procedures or states.get(scope['marker'], {}).get('active') is False:
            continue
        context = supplied.get(scope['marker'])
        if states.get(scope['marker'], {}).get('active') is not True or context is None:
            blockers.append({'code':'module_load_context_missing', 'instance':scope['marker']})
            continue
        check(type(context) is dict and set(context) == {'offset'} and type(context['offset']) is int
              and 0 <= context['offset'] <= 65535, 'Invalid module relocation')
        for procedure in procedures:
            node = copy.deepcopy(procedure)
            for control in node.iter():
                for key in ('Address', 'Offset', 'InitPtr', 'SavePtr', 'SerialPtr'):
                    if key in control.attrib:
                        shifted = int(control.get(key)) + context['offset']
                        check(shifted < 1 << 20, 'Module relocation overflow')
                        control.set(key, str(shifted))
                if _local_name(control.tag) in {'choose', 'Choose'}:
                    key = 'ParamRefId' if control.get('ParamRefId') is not None else 'RefId'
                    control.set(key, scope['transform'](control.get(key)))
            result.setdefault(node.get('MergeId'), []).append((node, scope['marker'], context['offset']))
    return result, blockers
