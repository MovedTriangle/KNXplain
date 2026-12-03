"""System 300 load state is resolved using the selected descriptor resource.

The memory format (descriptor 01000000…) keeps its object table in the ComObjectTable code segment; it needs
absolute reads like BCU2. The property format (descriptor 01000001…) holds it in object type 9, PID 51.
"""
from knxplain.configuration.errors import ConfigurationReadError
from knxplain.devices.masks.resources import ResourceAccess, child, exact
from knxplain.i18n import t

STATE_RESOURCE = 'ApplicationLoadStatus'
MANAGEMENT_STYLE = None
PARAMETER_KINDS = frozenset({'absolute', 'property'})


def object_resolution(app):
    """How profile references find their runtime object index (configuration/object_resolution.py). The property
    format declares its interface objects by type only, so a reference is a type found in the IO list. The memory
    format declares none: every resource is a SystemProperty at a fixed index."""
    from knxplain.downloads.targets import _configuration
    from knxplain.products.application import _child, _children
    config = _configuration(app)
    objects = _children(_child(config, 'InterfaceObjects'), 'InterfaceObject') if config is not None else []
    return 'io_list' if any(o.get('Index') is None for o in objects) else 'fixed'


def accepts_state(raw):
    return raw == b'\1'


async def verify_live(access, profile):
    if exact(await access.property(0, 72), 10).hex() != profile.management_descriptor:
        raise ConfigurationReadError(t("The management descriptor of the device does not match the product file."))


TABLE_RESOURCES = ('GroupAddressTable', 'GroupAssociationTable', 'GroupObjectTable')


async def capture_group_objects(access, record, profile, *, capture_property):
    """Property format: the object table and the device objects (IO_LIST scan) of all three tables, which the
    offline image needs to check the reads and to plan the WriteProp loads."""
    location = child(profile.resource('GroupObjectTable'), 'Location')
    if location.get('AddressSpace') != 'Property':
        return
    resources = ResourceAccess(access, profile)
    record['table_properties'] = []
    for name in TABLE_RESOURCES:
        table = child(profile.resource(name), 'Location')
        record['table_properties'].append({'resource': name, 'object_type': int(table.get('InterfaceObjectRef')),
                                           'object_index': await resources.object_index(table),
                                           'property_id': int(table.get('PropertyID'))})
    index = record['table_properties'][-1]['object_index']
    record['group_object_table'] = await capture_property(index, int(location.get('PropertyID')))
