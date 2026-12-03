"""Declarative parameter storage and per-reference activation, without defaults
for unknown device selectors. Module offsets require explicit numeric arguments.
"""
from knxplain.i18n import t
from knxplain.products.application import _child, _children, _local_name
from knxplain.products.parameters import _type_info


def contexts(app):
    main=_child(app.program,'Static')
    global_types={t.get('Id'):t for t in _children(_child(main,'ParameterTypes'),'ParameterType')}
    definitions={d.get('Id'):d for d in _children(_child(app.program,'ModuleDefs'),'ModuleDef')}
    result=[];seen=set()

    def scope(static,dynamic,transform,arguments,parent=None,depth=0,marker=None):
        if depth>16:raise ValueError(t("Module nesting exceeds supported bound"))
        types={**global_types,**{t.get('Id'):t for t in _children(_child(static,'ParameterTypes'),'ParameterType')}}
        params={};unions={}

        def walk(node,union=None):
            for child in node if node is not None else []:
                name=_local_name(child.tag)
                if name=='Union':
                    uid=f'scope{len(result)}:union{len(unions)}';unions[uid]=child
                    walk(child,(uid,child))
                elif name=='Parameter':params[child.get('Id')]=(child,union)
                elif name not in {'Memory','Property'}:walk(child,union)
        walk(_child(static,'Parameters'))
        fields=[]
        for ref in _children(_child(static,'ParameterRefs'),'ParameterRef'):
            if ref.get('RefId') not in params:raise ValueError(t("Parameter reference has no declaration"))
            parameter,union=params[ref.get('RefId')]
            memory,prop=_child(parameter,'Memory'),_child(parameter,'Property')
            inherited=memory is None and prop is None and union is not None
            if inherited:memory,prop=_child(union[1],'Memory'),_child(union[1],'Property')
            typ=types.get(parameter.get('ParameterType'));kind=typ[0] if typ is not None and len(typ)==1 else None
            field = {
                'id': transform(ref.get('Id')),
                'parameter': parameter,
                'reference': ref,
                'type': kind,
                'info': _type_info(typ),
                'union': union[0] if inherited else None,
                'default_union': parameter.get('DefaultUnionParameter', 'false') == 'true',
                'default': parameter.get('Value'),
                'reference_default': ref.get('Value', parameter.get('Value')),
                'invisible': ref.get('Access', parameter.get('Access', 'ReadWrite')) == 'None',
                'fixed_selector': memory is None
                and prop is None
                and kind is not None
                and _local_name(kind.tag) == 'TypeNone',
                'memory_backed': memory is not None or prop is not None,
            }
            field['module_marker']=marker
            location=memory if memory is not None else prop
            if location is not None:
                try:
                    bits=((16 if field['info'].get('encoding')=='DPT 9' else 32) if field['info']['kind']=='float'
                        else 24 if kind is not None and _local_name(kind.tag)=='TypeColor'
                        else int(kind.get('SizeInBit','0')) if kind is not None else 0)
                    offset=int(location.get('Offset','0'))+(int(parameter.get('Offset','0')) if inherited else 0)
                    bit=int(location.get('BitOffset','0'))+(int(parameter.get('BitOffset','0')) if inherited else 0)
                    argument=location.get('BaseOffset')
                    if argument is not None:
                        if argument not in arguments:raise ValueError(t("Unresolved module BaseOffset argument"))
                        offset+=arguments[argument]
                    if (not 0<bits<=65536*8 or offset<0 or not 0<=bit<=7 or bits>=8 and (bits%8 or bit)
                            or bits<8 and bit+bits>8):raise ValueError(t("Invalid parameter bit layout"))
                    if inherited and int(parameter.get('Offset', '0')) * 8 + int(
                        parameter.get('BitOffset', '0')
                    ) + bits > int(union[1].get('SizeInBit', '0')):
                        raise ValueError(t("Parameter exceeds union storage"))
                    target = (
                        ('segment', location.get('CodeSegment'))
                        if memory is not None
                        else ('property', int(prop.get('ObjectIndex')), int(prop.get('PropertyId')))
                    )
                    field.update(target=target,offset=offset,bits=bits,bit_offset=bit,width=(bits+7)//8)
                except (ValueError,TypeError) as error:field['layout_error']=str(error)
            fields.append(field)
        context = {
            'static': static,
            'dynamic': dynamic,
            'transform': transform,
            'fields': fields,
            'parent': parent,
            'modules': {},
            'marker': marker,
        }
        result.append(context)
        for module in dynamic.iter() if dynamic is not None else []:
            if _local_name(module.tag)!='Module':continue
            definition=definitions.get(module.get('RefId'))
            instance=transform(module.get('Id'))
            if definition is None or instance in seen:raise ValueError(t("Unknown or duplicate module instance"))
            seen.add(instance);numeric={}
            for arg in _children(module,'NumericArg'):
                try:
                    value=int(arg.get('Value',''))
                    if not 0<=value<0x1000000:raise ValueError()
                    numeric[arg.get('RefId')]=value
                except ValueError:pass

            def transform_child(key,d=definition.get('Id'),m=instance):
                return app.instance_id(d,m,key)

            child = scope(
                _child(definition, 'Static'),
                _child(definition, 'Dynamic'),
                transform_child,
                numeric,
                context,
                depth + 1,
                '__module__:' + instance,
            )
            context['modules'][module.get('Id')]=child
        return context
    scope(main,_child(app.program,'Dynamic'),lambda key:key,{})
    return result


def activation(app,scopes,known):
    """True/False/None for each reference; an unrelated unknown is never global."""
    result={f['id']:{'active':False,'dependencies':[]} for c in scopes for f in c['fields']}
    result.update({c['marker']:{'active':False,'dependencies':[]} for c in scopes if c['marker']})
    fixed={f['id']:f['reference_default'] for c in scopes for f in c['fields'] if f['fixed_selector']}
    supplied={**fixed,**known}

    def merge(parts):
        out={}
        for part in parts:
            for key,value in part.items():
                old=out.get(key)
                if old is None or value['active'] is True:
                    out[key] = value
                elif old['active'] is not True:
                    out[key] = {
                        'active': None,
                        'dependencies': sorted(set(old['dependencies']) | set(value['dependencies'])),
                    }
        return out

    def walk(node,context,values):
        parts=[];transform=context['transform']
        for child in node if node is not None else []:
            name=_local_name(child.tag)
            if name=='choose':
                key=transform(child.get('ParamRefId',''))
                if key in values:
                    selected=app._select(child,{child.get('ParamRefId'):values[key]})
                    parts.append(walk(selected,context,dict(values)))
                else:
                    branches=[walk(branch,context,dict(values)) for branch in _children(child,'when')]
                    if not any(b.get('default')=='true' for b in _children(child,'when')):branches.append({})
                    combined={}
                    for ref in set().union(*(set(b) for b in branches)):
                        states=[b.get(ref,{'active':False,'dependencies':[]}) for b in branches]
                        certain=all(s['active'] is True for s in states)
                        combined[ref] = {
                            'active': True if certain else None,
                            'dependencies': []
                            if certain
                            else sorted({key} | {d for s in states for d in s['dependencies']}),
                        }
                    parts.append(combined)
            elif name=='Assign':
                target=transform(child.get('TargetParamRefRef',''));source=child.get('SourceParamRefRef')
                value=values.get(transform(source)) if source else child.get('Value')
                if value is None:values.pop(target,None)
                else:values[target]=value
            elif name=='ParameterRefRef':parts.append({transform(child.get('RefId')):{'active':True,'dependencies':[]}})
            elif name=='Module':
                nested=context['modules'].get(child.get('Id'))
                if nested is not None:
                    parts.append({nested['marker']:{'active':True,'dependencies':[]}})
                    parts.append(walk(nested['dynamic'],nested,dict(values)))
            else:parts.append(walk(child,context,values))
        return merge(parts)
    result.update(walk(scopes[0]['dynamic'],scopes[0],dict(supplied)))
    return result
