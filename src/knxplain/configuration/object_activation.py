"""Certain/possible object activation without manufacturer-default guesses."""
from weakref import WeakKeyDictionary

from knxplain.configuration.parameter_context import contexts
from knxplain.products.application import _children, _local_name

_SCOPES = WeakKeyDictionary()


def program_contexts(app):
    """contexts(app) once per application, for read-only activation walks (the resolver walks many times)."""
    if app not in _SCOPES:
        _SCOPES[app] = contexts(app)
    return _SCOPES[app]


def object_activation(app, known):
    return object_activation_and_placed(app,known)[0]


def object_activation_and_placed(app, known, relevant=None):
    """object_activation plus the references (objects and parameters) placed for certain, from one walk. With
    `relevant` (relevant_nodes) only the references it was built for are decided; all others read as inactive."""
    certain,possible,_=_walk_program(app,known,relevant)
    return {ref:True if ref in certain else None if ref in possible else False for ref in app.object_refs()},certain


def parameter_activation(app, known):
    """Parameter reference -> True (placed under every remaining branch) or None (possibly placed). Absent: inactive."""
    certain,possible,_=_walk_program(app,known)
    fields={f['id'] for scope in program_contexts(app) for f in scope['fields']}
    return {ref:True if ref in certain else None for ref in possible if ref in fields}


def certain_numbers(app, known):
    """Object numbers active under every remaining branch, even when the active reference differs."""
    return _walk_program(app,known)[2]


def relevant_nodes(app, refs, numbers) -> frozenset:
    """Ids of the program elements (main program and module definitions) whose subtree holds one of `refs` (parameter
    references), an object reference with one of `numbers`, an Assign, or a module instance that holds one of them.
    Module definitions are shared by their instances, so an element counts when it counts for any instance. A walk
    restricted to these elements decides exactly the asked references."""
    keep=set()

    def marked(child, name, scope):
        if name=='Module':
            nested=scope['modules'].get(child.get('Id'))
            return nested is not None and nested['dynamic'] is not None and visit(nested['dynamic'],nested)
        ref=scope['transform'](child.get('RefId','')) if name in {'ParameterRefRef','ComObjectRefRef'} else None
        own=(name=='Assign' or (name=='ParameterRefRef' and ref in refs)
             or (name=='ComObjectRefRef' and getattr(app.object_ref(ref),'number',None) in numbers))
        return visit(child,scope) or own

    def visit(node, scope):
        hit=False
        for child in node:
            if marked(child,_local_name(child.tag),scope):
                keep.add(id(child));hit=True
        return hit
    main=program_contexts(app)[0]
    if main['dynamic'] is not None:visit(main['dynamic'],main)
    return frozenset(keep)


def _walk_program(app, known, relevant=None):
    """`relevant` (relevant_nodes) skips main program subtrees that cannot change the references asked for."""
    scopes=program_contexts(app)
    fixed={f['id']:f['reference_default'] for c in scopes for f in c['fields'] if f['fixed_selector']}

    def number(ref):
        found=app.object_ref(ref)
        return None if found is None else found.number

    def walk(node, scope, values):
        """An Assign changes `values` for everything after it, also after its block (parameter_context.activation);
        each choose branch and each module instance works on its own copy."""
        certain,possible,numbers=set(),set(),set(); transform=scope['transform']
        for child in node if node is not None else []:
            if relevant is not None and id(child) not in relevant:
                continue
            name=_local_name(child.tag)
            if name=='ComObjectRefRef':
                ref=transform(child.get('RefId'));certain.add(ref);possible.add(ref);numbers.add(number(ref))
                continue
            if name=='ParameterRefRef':
                ref=transform(child.get('RefId'));certain.add(ref);possible.add(ref)
                continue
            if name=='Assign':
                target=transform(child.get('TargetParamRefRef',''));source=child.get('SourceParamRefRef')
                value=values.get(transform(source)) if source else child.get('Value')
                if value is None:values.pop(target,None)
                else:values[target]=value
                continue
            if name=='choose':
                ref=child.get('ParamRefId');key=transform(ref)
                if key in values:options=[walk(app._select(child,{ref:values[key]}),scope,dict(values))]
                else:
                    options=[walk(branch,scope,dict(values)) for branch in _children(child,'when')]
                    if not any(b.get('default') == 'true' for b in _children(child, 'when')):
                        options.append((set(), set(), set()))
                a,b,c=(set.intersection(*(v[i] for v in options)) if i!=1 else set.union(*(v[1] for v in options))
                       for i in range(3)) if options else (set(),set(),set())
            elif name=='Module':
                nested=scope['modules'].get(child.get('Id'))
                a,b,c=walk(nested['dynamic'],nested,dict(values)) if nested else (set(),set(),set())
            else:
                a,b,c=walk(child,scope,values)
            certain.update(a);possible.update(b);numbers.update(c)
        return certain,possible,numbers
    certain,possible,numbers=walk(scopes[0]['dynamic'],scopes[0],{**fixed,**known})
    return certain,possible,numbers-{None}


def object_number_states(app, known):
    result={}
    for ref,state in object_activation(app,known).items():
        number=app.object_ref(ref).number
        if number is None:continue
        if number not in result or state is True or result[number] is False:
            result[number]=state
    return result
