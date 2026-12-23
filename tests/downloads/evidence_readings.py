"""Mask definitions, products and reading evidence for the tests of the evidence modules of `downloads/`.

A System B product (`MV-07B0`) uses the bundled mask data. Its profile objects are 0->0, 1->1, 2->2, 3->9, 4->3, 5->4
(reference -> object type). Tests that need other mask data replace `app.mask_definition` with `with_mask`.
"""
import hashlib
from xml.etree import ElementTree

from configuration.conftest import NS, make_app

IO_LIST = [0, 9, 4, 1, 2, 3]  # runtime object types: reference 3 (type 9) is at index 1, reference 5 (type 4) at 2
APPLICATION_ID = bytes.fromhex('00830b5e' '0b')


def resource(name, *, access='remote', space=None, ref=None, pid=None, start='0', length=None, flavour=None,
             image=None):
    """Resource XML with an optional Location, ImgLocation and ResourceType (`image` is the image object)."""
    location = ''
    if space is not None:
        attributes = [f'AddressSpace="{space}"']
        attributes += [f'InterfaceObjectRef="{ref}"'] if ref is not None else []
        attributes += [f'PropertyID="{pid}"'] if pid is not None else []
        attributes += [f'StartAddress="{start}"'] if start is not None else []
        location = f'<Location {" ".join(attributes)}/>'
    if image is not None:
        location += f'<ImgLocation AddressSpace="SystemProperty" InterfaceObjectRef="{image}" PropertyID="5"/>'
    kind = ''
    if length is not None or flavour is not None:
        attributes = [f'Length="{length}"'] if length is not None else []
        attributes += [f'Flavour="{flavour}"'] if flavour is not None else []
        kind = f'<ResourceType {" ".join(attributes)}/>'
    access_attribute = f' Access="{access}"' if access is not None else ''
    return f'<Resource Name="{name}"{access_attribute}>{location}{kind}</Resource>'


def identity_resource(name='ApplicationId', **changes):
    """A five-byte program identity resource in the form that the identity capture accepts."""
    own = {'ApplicationId': '4', 'PeiprogId': '5'}[name] if name in {'ApplicationId', 'PeiprogId'} else '4'
    values = {'space': 'SystemProperty', 'ref': own, 'pid': '13', 'start': '0', 'length': '5'} | changes
    return resource(name, **values)


def hawk(resources=(), procedures='', objects=(), features='', legacy=None):
    """HawkConfigurationData XML. `objects` are (index, object type) pairs."""
    legacy_attribute = f' LegacyVersion="{legacy}"' if legacy is not None else ''
    rows = ''.join(f'<InterfaceObject Index="{i}" ObjectType="{k}"/>' for i, k in objects)
    return (f'<HawkConfigurationData{legacy_attribute}><Features>{features}</Features>'
            f'<Resources>{"".join(resources)}</Resources><Procedures>{procedures}</Procedures>'
            f'<InterfaceObjects>{rows}</InterfaceObjects></HawkConfigurationData>')


def with_mask(app, *configs, model='SystemB'):
    """Replace the mask definition of `app` with one built from HawkConfigurationData XML."""
    app.mask_definition = ElementTree.fromstring(
        f'<MaskVersion xmlns="{NS}" ManagementModel="{model}">{"".join(configs)}</MaskVersion>')
    return app


def system_b(**parts):
    return make_app('MV-07B0', **parts)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def row(kind, index=None, pid=None, start=None, count=None):
    """One audit row; absent fields stay out."""
    fields = {'type': kind, 'object_index': index, 'property_id': pid, 'start_index': start, 'count': count}
    return {k: v for k, v in fields.items() if v is not None}


def bracketed_audit(keys, *, count=1, memory=1, kind_reads=True, value_reads=True):
    """The audit of stable bracketing reads for properties (index, pid): type read, description, value read,
    the memory reads, then the same again. Every read is a separate row."""
    def round_of():
        rows = [row('PropertyValueRead', i, 1, 1, 1) for i, _ in keys] if kind_reads else []
        rows += [row('PropertyDescriptionRead', i, p) for i, p in keys]
        rows += [row('PropertyValueRead', i, p, 1, count) for i, p in keys] if value_reads else []
        return rows
    return round_of() + [row('MemoryRead')] * memory + round_of()


def resolution(audit, *, io_list=None):
    """The resolution evidence of a System B reading: the procedure, the object list and the read of PID 71."""
    return {'object_resolution': 'io_list', 'io_list': list(IO_LIST if io_list is None else io_list),
            'audit': [row('PropertyValueRead', 0, 71, 1, 1)] + audit}


def identity_capture(reference=4, data=APPLICATION_ID):
    """A stable capture of a program identity at its fixed index (object type 3 for 4, type 4 for 5)."""
    record = {'object_reference': reference, 'object_index': reference, 'property_id': 13, 'count': 1,
              'data_type': 21, 'object_type': 3 if reference == 4 else 4, 'data_hex': data.hex(),
              'sha256': digest(data)}
    return {'before': record, 'after': dict(record)}


def identity_snapshot(references=(4, 5), **changes):
    keys = [(r, 13) for r in references]
    snapshot = resolution(bracketed_audit(keys)) | {
        'resource_properties': [identity_capture(r) for r in references]}
    return snapshot | changes


def reference_capture(reference=5, index=2, data=bytes.fromhex('00012345')):
    record = {'object_reference': reference, 'object_index': index, 'property_id': 7, 'count': 1,
              'data_type': 9, 'data_hex': data.hex(), 'sha256': digest(data)}
    return {'before': record, 'after': dict(record)}


def reference_snapshot(**changes):
    snapshot = resolution(bracketed_audit([(2, 7)])) | {'reference_properties': [reference_capture()]}
    return snapshot | changes


def second_program_app():
    """A System B product that has a real second program, so that its table reference is a read target."""
    app = system_b()
    app.download_program_context = {'expected_ap2': {'manufacturer': 131, 'number': 7, 'version': 1}}
    return app


def plan_write_app(*writes):
    """A System B product whose program holds LdCtrlWriteProp elements; `writes` are attribute strings."""
    static = ''.join(f'<LdCtrlWriteProp {w}/>' for w in writes)
    return system_b(static=static)


def write_capture(reference=3, index=1, pid=60, count=1, data=bytes.fromhex('1234'), data_type=4, **extra):
    record = {'object_reference': reference, 'object_index': index, 'property_id': pid, 'count': count,
              'data_type': data_type, 'data_hex': data.hex(), 'sha256': digest(data)}
    return {'before': record, 'after': dict(record), **extra}


def write_snapshot(captures=None, *, count=1, **changes):
    """A reading with one captured plan-write property (reference 3 at index 1, PID 60)."""
    captures = [write_capture(count=count)] if captures is None else captures
    snapshot = resolution(bracketed_audit([(1, 60)], count=count, kind_reads=False)) | {
        'write_properties': captures}
    return snapshot | changes


def procedure(kind='Load', sub='all', access='remote', body=''):
    """Procedure XML of a mask; `body` holds the load controls."""
    access_attribute = f' Access="{access}"' if access is not None else ''
    return f'<Procedure ProcedureType="{kind}" ProcedureSubType="{sub}"{access_attribute}>{body}</Procedure>'


def style_resource(space='Constant', start='2', access='remote'):
    """The ManagementStyle resource: a constant (1 simple, 2 LSM) or a memory location that the device selects."""
    return resource('ManagementStyle', access=access, space=space, start=start, length=1)
