"""XML builders for the activation tests: parameters, references, choose/when, Assign and modules.

Parameter n has the parameter id `{APP}_P-n` and the reference id `rid(n)`. Every parameter has a type from `TYPES`.
Object number n has the reference `oid(n)` (see `configuration.conftest.com_object`).
"""
from xml.etree import ElementTree

from configuration.conftest import APP, SEGMENT, application_xml
from knxplain.products.application import Application

TYPES = {
    'E': '<TypeRestriction Base="Value" SizeInBit="8"><Enumeration Text="a" Value="0"/>'
         '<Enumeration Text="b" Value="1"/><Enumeration Text="c" Value="2"/></TypeRestriction>',
    'B': '<TypeRestriction Base="Value" SizeInBit="8"><Enumeration Text="a" Value="0"/>'
         '<Enumeration Text="b" Value="1"/></TypeRestriction>',
    'None': '<TypeNone/>',
    'R12': '<TypeNumber Type="unsignedInt" SizeInBit="8" minInclusive="10" maxInclusive="12"/>',
    'R50': '<TypeNumber Type="unsignedInt" SizeInBit="8" minInclusive="50" maxInclusive="100"/>',
    'I63': '<TypeNumber Type="unsignedInt" SizeInBit="8" minInclusive="0" maxInclusive="63"/>',
    'I64': '<TypeNumber Type="unsignedInt" SizeInBit="8" minInclusive="0" maxInclusive="64"/>',
    'U8': '<TypeNumber Type="unsignedInt" SizeInBit="8" minInclusive="0" maxInclusive="255"/>',
    'U4': '<TypeNumber Type="unsignedInt" SizeInBit="4" minInclusive="0" maxInclusive="15"/>',
    'U1': '<TypeNumber Type="unsignedInt" SizeInBit="1" minInclusive="0" maxInclusive="1"/>',
    'U16': '<TypeNumber Type="unsignedInt" SizeInBit="16" minInclusive="0" maxInclusive="65535"/>',
    'Text': '<TypeText SizeInBit="64"/>',
    'DPT9': '<TypeFloat Encoding="DPT 9" minInclusive="-20" maxInclusive="40"/>',
    'IEEE': '<TypeFloat Encoding="IEEE-754 Single" minInclusive="-20" maxInclusive="40"/>',
    'Color': '<TypeColor SizeInBit="24"/>',
}


def rid(n):
    """Id of the parameter reference n."""
    return f'{APP}_R-{n}'


def oid(n, k=1):
    """Id of the k-th object reference of object number n (the first one comes with `make_app(objects=...)`)."""
    return f'{APP}_O-{n}_R-{k}'


def type_xml(*names):
    return '<ParameterTypes>' + ''.join(
        f'<ParameterType Id="{APP}_PT-{name}">{TYPES[name]}</ParameterType>' for name in names) + '</ParameterTypes>'


def parameter(n, kind='E', value=None, inner='', **attributes):
    """Parameter n of the type `kind`; `inner` holds Memory/Property children; attributes are plain XML attributes."""
    extra = ''.join(f' {k}="{v}"' for k, v in attributes.items() if v is not None)
    value = '' if value is None else f' Value="{value}"'
    return f'<Parameter Id="{APP}_P-{n}" ParameterType="{APP}_PT-{kind}"{value}{extra}>{inner}</Parameter>'


def reference(n, value=None, access=None, parameter_id=None):
    value = '' if value is None else f' Value="{value}"'
    access = '' if access is None else f' Access="{access}"'
    return f'<ParameterRef Id="{rid(n)}" RefId="{parameter_id or f"{APP}_P-{n}"}"{value}{access}/>'


def memory(offset=0, bit=0, segment=SEGMENT, **extra):
    more = ''.join(f' {k}="{v}"' for k, v in extra.items())
    return f'<Memory CodeSegment="{segment}" Offset="{offset}" BitOffset="{bit}"{more}/>'


def static_of(kinds, parameters, references):
    """The Static content for the given type names, parameter XML and reference XML."""
    return (type_xml(*kinds) + f'<Parameters>{"".join(parameters)}</Parameters>'
            f'<ParameterRefs>{"".join(references)}</ParameterRefs>')


def selectors(*numbers, kind='E', values=None):
    """Static content with one plain parameter and reference per number (defaults from `values`: {n: '1'})."""
    values = values or {}
    return static_of([kind], [parameter(n, kind, values.get(n)) for n in numbers],
                     [reference(n) for n in numbers])


def rr(n):
    return f'<ParameterRefRef RefId="{rid(n)}"/>'


def obj(n, k=1):
    return f'<ComObjectRefRef RefId="{oid(n, k)}"/>'


def extra_object_ref(n, k, size=None):
    """Another ComObjectRef k of object n (for `make_app(refs=...)`), optionally with its own ObjectSize."""
    size = '' if size is None else f' ObjectSize="{size}"'
    return f'<ComObjectRef Id="{oid(n, k)}" RefId="{APP}_O-{n}"{size}/>'


def when(test, *body):
    return f'<when test="{test}">{"".join(body)}</when>'


def otherwise(*body):
    return f'<when default="true">{"".join(body)}</when>'


def choose(n, *branches, tag='choose'):
    return f'<{tag} ParamRefId="{rid(n)}">{"".join(branches)}</{tag}>'


def assign(target, value=None, source=None):
    value = '' if value is None else f' Value="{value}"'
    source = '' if source is None else f' SourceParamRefRef="{rid(source)}"'
    return f'<Assign TargetParamRefRef="{rid(target)}"{value}{source}/>'


def block(*body, n=1):
    return f'<ParameterBlock Id="{APP}_PB-{n}" Text="x">{"".join(body)}</ParameterBlock>'


# ---- modules -----------------------------------------------------------------------------------------------------

MD = f'{APP}_MD-1'
MODULE = f'{APP}_MD-1_M-1'


def module_definition(static='', dynamic='', definition=MD, arguments=('A-1',)):
    args = ''.join(f'<Argument Id="{definition}_{a}" Name="{a}"/>' for a in arguments)
    return (f'<ModuleDef Id="{definition}" Name="m"><Arguments>{args}</Arguments>'
            f'<Static>{static}</Static><Dynamic>{dynamic}</Dynamic></ModuleDef>')


def module_ref(instance=MODULE, definition=MD, **numeric):
    """A Module element; `numeric` maps argument names to values, e.g. `module_ref(**{'A-1': '5'})`."""
    args = ''.join(f'<NumericArg RefId="{definition}_{name}" Value="{value}"/>' for name, value in numeric.items())
    return f'<Module Id="{instance}" RefId="{definition}">{args}</Module>'


def md_id(definition, key):
    """Definition level id `key` (for example 'R-1') in module definition `definition`."""
    return f'{definition}_{key}'


def instance(module, key, definition=MD):
    """Id of the item `key` of a definition in the module instance (what Application.instance_id builds)."""
    return Application.instance_id(definition, module, md_id(definition, key))


def with_modules(*definitions, **parts):
    """An application whose ModuleDefs section holds `definitions`; `parts` go to application_xml."""
    xml = application_xml(**parts).replace('</ApplicationProgram>',
                                           f'<ModuleDefs>{"".join(definitions)}</ModuleDefs></ApplicationProgram>')
    return Application(ElementTree.fromstring(xml))
