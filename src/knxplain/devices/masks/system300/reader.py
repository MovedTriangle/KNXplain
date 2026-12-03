"""System 300 selects its exact resource schema using live PID 72 first.

The first descriptor uses indexed byte-array tables. The second uses object
types (IO_LIST resolution) and typed table elements. Neither is a BCU2 alias.
"""
from knxplain.devices.masks.resources import ResourceAccess, program, require_loaded, child, exact
from knxplain.devices.masks.memory_tables import read_byte_tables
from knxplain.devices.masks.errors import UnsupportedLayout
from knxplain.i18n import t
from knxplain.devices.table_data import RawTables

# Element width of the property tables (descriptor 01000001…, docs/developer/configuration/communication-tables.md
# §System300)
TABLE_WIDTHS = {'GroupAddressTable': 2, 'GroupAssociationTable': 4, 'GroupObjectTable': 6}
# The mask declares no interface object of type 2, so the association table has no PDT declaration there
UNDECLARED_TABLE_PDTS = {'GroupAssociationTable': 'PDT_GENERIC_04'}


def _local(node):
    return node.tag.rsplit('}', 1)[-1]


def _children(node, name):
    return [c for c in (node if node is not None else []) if _local(c) == name]


def _declared_pdts(config):
    """(object type, PID) -> PDT token of the interface objects the mask declares by type."""
    return {(int(o.get('ObjectType')), int(p.get('PropertyID'))): p.get('PropertyDataType')
            for objects in _children(config, 'InterfaceObjects') for o in _children(objects, 'InterfaceObject')
            for p in _children(o, 'Property')}


def table_types(definition) -> dict[str, tuple[int, int]]:
    """(PDT, element width) of each property table from the mask file: the PDT its resource's object type declares
    for the resource PID. A declaration whose size is not the element width is refused."""
    from xknx.profile.const import PropertyDataType
    configs = [c for c in _children(definition, 'HawkConfigurationData') if c.get('LegacyVersion') is None]
    if len(configs) != 1:
        raise UnsupportedLayout(t("System 300 needs exactly one current mask configuration."))
    declared = _declared_pdts(configs[0])
    resources = {r.get('Name'): r for group in _children(configs[0], 'Resources') for r in _children(group, 'Resource')}
    result = {}
    for name, width in TABLE_WIDTHS.items():
        location = (_children(resources[name], 'Location') or [None])[0] if name in resources else None
        if location is None or location.get('AddressSpace') != 'Property':
            raise UnsupportedLayout(t("{name}: no property table in the mask file.", name=name))
        key = int(location.get('InterfaceObjectRef')), int(location.get('PropertyID'))
        token = declared.get(key, UNDECLARED_TABLE_PDTS.get(name))
        if token not in PropertyDataType.__members__ or PropertyDataType[token].size != width:
            raise UnsupportedLayout(
                t("{name}: the property data type of the mask file does not match the element width.", name=name)
            )
        result[name] = PropertyDataType[token].value, width
    return result


def _definition(profile):
    from xml.etree import ElementTree as E
    from knxplain.devices.masks import registry
    return E.fromstring(registry.definitions()[profile.definition_id].DEFINITION_XML)


async def resolve(access, catalog):
    descriptor = exact(await access.property(0, 72), 10)
    return catalog.resolve(0x0300, management_descriptor=descriptor)


async def read_program(access, profile):
    return await program(access, profile)


async def read_order(access, profile):
    return await ResourceAccess(access, profile).read('DeviceOrderId')


async def read_tables(access, profile):
    resources = ResourceAccess(access, profile)
    await require_loaded(resources, ('GroupAddressTableLoadStatus', 'GroupAssociationTableLoadStatus'))
    if profile.management_descriptor == '01000000000000000000':
        return await read_byte_tables(resources)
    if profile.management_descriptor != '01000001000000000000':
        raise UnsupportedLayout(t("System 300 needs an assigned management descriptor."))
    data, types = [], table_types(_definition(profile))
    for name in ('GroupAddressTable', 'GroupAssociationTable'):
        pdt, width = types[name]
        location = child(resources.resource(name), 'Location')
        index = await resources.object_index(location)
        pid = int(location.get('PropertyID'))
        description = await access.description(index, pid)
        if description.property_id != pid or description.type_ & 63 != pdt:
            raise UnsupportedLayout(t("{name}: wrong property data type.", name=name))
        raw_count = await access.property(index, pid, start=0)
        if len(raw_count) not in {2, 4}:
            raise UnsupportedLayout(t("Invalid table counter."))
        count = int.from_bytes(raw_count, 'big')
        if not 0 <= count <= min(description.max_count, 4095):
            raise UnsupportedLayout(t("The table counter exceeds the declared capacity."))
        data.append(exact(await access.property(index, pid, count), count * width) if count else b'')
        if await access.property(index, pid, start=0) != raw_count:
            raise UnsupportedLayout(t("The table counter changed during reading."))
    return RawTables('property', *data)
