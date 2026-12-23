"""Products for the load plan tests: load procedures, selectors, modules and synthetic mask definitions.

`plan_app` builds an application whose Static section holds the given load procedures. `mask_xml` builds a mask
definition with one `HawkConfigurationData` element (procedures, resources and interface objects). A test puts it on
`app.mask_definition`, so the plan reads the mask content of the test and not a bundled mask file.
"""
from xml.etree import ElementTree

from configuration.activation_xml import (MD, MODULE, choose, module_definition, module_ref, otherwise, parameter,
                                          reference, rr, static_of, when, with_modules)
from configuration.conftest import APP, SEGMENT, make_app

DIGEST = 'ab' * 32
PRODUCT = 'ProductProcedure'
MERGED = 'MergedProcedure'
DEFAULT = 'DefaultProcedure'


def attributes(values):
    return ''.join(f' {key}="{value}"' for key, value in values.items())


def ctrl(name, *children, **values):
    """One load control `LdCtrl<name>`; `children` are handler elements such as `on_error(...)`."""
    return f'<LdCtrl{name}{attributes(values)}>{"".join(children)}</LdCtrl{name}>'


def on_error(**values):
    return f'<OnError{attributes(values)}/>'


def merge(merge_id):
    return ctrl('Merge', MergeId=merge_id)


def procedure(*controls, merge_id=None):
    """A product LoadProcedure; one with a MergeId is a template that a merge control inserts."""
    return f'<LoadProcedure{attributes({"MergeId": merge_id} if merge_id else {})}>{"".join(controls)}</LoadProcedure>'


def load_procedures(*procedures):
    return f'<LoadProcedures>{"".join(procedures)}</LoadProcedures>'


def plan_app(*procedures, style=PRODUCT, mask='MV-0020', static='', dynamic='', program='', masked=None,
             code=None, tables=None):
    """An application with the load procedures; `masked` is a mask definition (see `mask_xml`) for the plan."""
    parts = {'static': static + (load_procedures(*procedures) if procedures else ''),
             'dynamic': dynamic, 'program': (f'LoadProcedureStyle="{style}" ' if style else '') + program}
    if code is not None:
        parts['code'] = code
    if tables is not None:
        parts['tables'] = tables
    app = make_app(mask, **parts)
    app.master_data_sha256 = DIGEST
    return with_mask(app, masked)


def with_mask(app, masked):
    if masked is not None:
        app.mask_definition = ElementTree.fromstring(masked)
    return app


def resource(name, access='remote', *, space=None, reference_to=None, prop=None, start=None, flavour=None,
             length=None, extra=''):
    """A mask Resource with its Location and ResourceType."""
    location = {'AddressSpace': space, 'InterfaceObjectRef': reference_to, 'PropertyID': prop, 'StartAddress': start}
    kind = {'Flavour': flavour, 'Length': length}
    where = (f'<Location{attributes({k: v for k, v in location.items() if v is not None})}/>'
             if space is not None else '')
    typ = (f'<ResourceType{attributes({k: v for k, v in kind.items() if v is not None})}/>'
           if flavour is not None or length is not None else '')
    return f'<Resource Name="{name}" Access="{access}">{where}{typ}{extra}</Resource>'


def mask_procedure(*controls, subtype='all', access='remote', kind='Load'):
    return (f'<Procedure ProcedureType="{kind}" ProcedureSubType="{subtype}" Access="{access}">'
            f'{"".join(controls)}</Procedure>')


def interface_objects(*types):
    """Interface objects with indexes 0, 1, 2 ... of the given object types."""
    return ''.join(f'<InterfaceObject Index="{i}" ObjectType="{t}"/>' for i, t in enumerate(types))


def mask_xml(*, procedures=(), resources=(), objects='', model='Bcu2', legacy=''):
    """A mask definition; `legacy` is the XML of further `HawkConfigurationData` elements (a legacy version)."""
    return (f'<MaskVersion ManagementModel="{model}"><HawkConfigurationData><Procedures>{"".join(procedures)}'
            f'</Procedures><Resources>{"".join(resources)}</Resources><InterfaceObjects>{objects}'
            f'</InterfaceObjects></HawkConfigurationData>{legacy}</MaskVersion>')


def style_resource(value='2', access='remote'):
    """ManagementStyle resource with a constant style: 1 simple, 2 LSM."""
    return resource('ManagementStyle', access, space='Constant', start=value)


def selector_static(*numbers, values=None):
    """Static content with one enumeration parameter per number (a selector without memory)."""
    return static_of(['E'], [parameter(n, 'E', (values or {}).get(n)) for n in numbers],
                     [reference(n) for n in numbers])


def selector_dynamic(*numbers):
    return ''.join(rr(n) for n in numbers)


__all__ = ['APP', 'SEGMENT', 'MD', 'MODULE', 'choose', 'module_definition', 'module_ref', 'otherwise', 'when',
           'with_modules']
