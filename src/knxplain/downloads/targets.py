"""Logical profile references and zero-based object occurrences, never addresses."""
import copy

from knxplain.products.application import _child, _children
from knxplain.transport.apdu import check, integer


def _configuration(app):
    configs = [c for c in _children(app.mask_definition, 'HawkConfigurationData') if c.get('LegacyVersion') is None]
    return configs[0] if len(configs) == 1 else None


def profile_objects(app):
    """Logical reference -> object type. Masks without indexed interface objects (System 300) take them from
    their resources (`resource_objects`)."""
    config = _configuration(app)
    if config is None:
        return {}
    result = {}
    for node in _children(_child(config, 'InterfaceObjects'), 'InterfaceObject'):
        if node.get('Index') is None:
            continue  # System 300 declares object types only, see resource_objects
        ref, kind = int(node.get('Index')), int(node.get('ObjectType'))
        check(ref not in result, 'Duplicate logical object reference')
        result[ref] = kind
    return result or resource_objects(app)


def _remote_resources(config):
    return [r for r in _children(_child(config, 'Resources'), 'Resource') if 'remote' in r.get('Access', '').split()]


def lsm_locations(app):
    """Image LSM -> (address space, reference) of the device load control (`LoadControl_Bcu2`, PID 5).

    The image LSM is the `ImgLocation` object of the control if present, else its `Location` object; the device
    object is its `Location` (0300 legacy: image LSM 3 -> device object 7). In the `SystemProperty` space the
    reference is an object index, in the `Property` space an object type. Controls without a Location are skipped."""
    config = _configuration(app)
    result = {}
    for resource in _remote_resources(config) if config is not None else []:
        typ, location = _child(resource, 'ResourceType'), _child(resource, 'Location')
        if (not resource.get('Name', '').endswith('LoadControl') or typ is None
                or typ.get('Flavour') != 'LoadControl_Bcu2' or location is None or location.get('PropertyID') != '5'):
            continue
        image = _child(resource, 'ImgLocation')
        image = location if image is None or image.get('AddressSpace') != 'SystemProperty' else image
        ref = int(image.get('InterfaceObjectRef'))
        check(ref not in result, 'Duplicate image load state machine')
        result[ref] = location.get('AddressSpace'), int(location.get('InterfaceObjectRef'))
    return result


def resource_objects(app):
    """Logical references of a mask without indexed interface objects (System 300), from its resources.

    In the `Property` space every resource object is addressed by its type, so the reference is the type. The image
    LSMs of the load controls are numbered like the BCU2 objects, whose number is their standard object type
    (1 address table, 2 association table, 3 application); SIMULATION ASSUMPTION for 0300 legacy, see
    docs/developer/status.md."""
    config = _configuration(app)
    if config is None:
        return {}
    result = {ref: ref for ref in lsm_locations(app)}
    for resource in _remote_resources(config):
        location = _child(resource, 'Location')
        if location is not None and location.get('AddressSpace') == 'Property':
            result[int(location.get('InterfaceObjectRef'))] = int(location.get('InterfaceObjectRef'))
    return result


def occurrences(types):
    return {ref: sorted(r for r, k in types.items() if k == kind).index(ref) for ref, kind in types.items()}


def resolve_targets(app, operations):
    types = profile_objects(app)
    result = copy.deepcopy(operations)
    for op in result:
        attrs = op['attributes']
        if 'ObjType' not in attrs or op['operation'] == 'LdCtrlDeclarePropDesc':
            continue
        check('ObjIdx' not in attrs and 'LsmIdx' not in attrs, 'Conflicting object targets')
        kind, occurrence = int(attrs['ObjType']), int(attrs.get('Occurrence', '0'))
        integer(kind, 65535, 'object type')
        integer(occurrence, 255, 'object occurrence')
        matches = sorted(ref for ref, k in types.items() if k == kind)
        if occurrence >= len(matches):
            continue  # Remains symbolic and fails the contract/preflight, never guessed.
        op['source_target'] = dict(attrs)
        attrs.pop('ObjType'); attrs.pop('Occurrence', None)
        attrs['LsmIdx' if op['operation'] in {'LdCtrlUnload', 'LdCtrlLoad', 'LdCtrlLoadCompleted',
            'LdCtrlRelSegment', 'LdCtrlAbsSegment', 'LdCtrlTaskSegment', 'LdCtrlTaskPtr',
            'LdCtrlTaskCtrl1', 'LdCtrlTaskCtrl2'} else 'ObjIdx'] = str(matches[occurrence])
    return result


def runtime_mapping(kinds, contract):
    result = {}
    for ref, kind in contract['types'].items():
        matches = [i for i, k in enumerate(kinds) if k == kind]
        occurrence = contract.get('occurrences', {}).get(ref)
        if occurrence is None:
            check(len(matches) == 1, 'Missing/ambiguous runtime object type')
            occurrence = 0
        integer(occurrence, 255, 'object occurrence')
        check(occurrence < len(matches), 'Missing runtime object occurrence')
        result[ref] = matches[occurrence]
    check(len(set(result.values())) == len(result), 'Aliased runtime objects')
    return result
