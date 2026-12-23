"""Synthetic data for the tests of the mask folders `system_b` and `system300`: profiles, a scripted device that also
answers property descriptions, the APDU size and the load state, and a few bytes builders. Nothing here reads the real
`catalog/` store or a bus."""
from types import SimpleNamespace

from devices.mask_master import Device, profile, resource_xml
from knxplain.devices.masks.access import DeviceAccess
from knxplain.devices.masks.catalog import MaskCatalog
from knxplain.devices.masks.errors import DeviceNotLoaded
from knxplain.i18n import t


class TableDevice(Device):
    """A `Device` with the extra calls of the table readers.

    `descriptions` maps (index, pid) to `description(...)`, `apdu` is the answer of the APDU size query (an exception
    is raised), `unloaded` holds the object indices whose load state is not `loaded`. The calls land in `calls`,
    every property read lands in `reads` with its `max_apdu` argument.
    """

    program_at = DeviceAccess.program_at

    def __init__(self, properties=None, *, descriptions=None, apdu=15, unloaded=(), **options):
        super().__init__(properties, **options)
        self.descriptions, self.apdu, self.unloaded, self.reads = dict(descriptions or {}), apdu, set(unloaded), []

    async def property(self, index, pid, count=1, start=1, max_apdu=15):
        self.reads.append((index, pid, count, start, max_apdu))
        return await super().property(index, pid, count, start, max_apdu)

    async def description(self, index, pid):
        self.calls.append(('description', index, pid))
        found = self.descriptions[(index, pid)]
        if isinstance(found, Exception):
            raise found
        return found

    async def max_apdu(self):
        self.calls.append(('max_apdu',))
        return self.apdu

    async def loaded(self, index):
        self.calls.append(('loaded', index))
        if index in self.unloaded:
            raise DeviceNotLoaded(t('{name}: not loaded.', name=str(index)))


def description(property_id=23, type_=4, max_count=10):
    """The answer of a property description read."""
    return SimpleNamespace(property_id=property_id, type_=type_, max_count=max_count)


def count_of(number, width=2):
    return number.to_bytes(width, 'big')


def table_device(address=b'', association=b'', *, address_type=4, association_type=20, address_max=10,
                 association_max=10, count_width=2, properties=None, **options):
    """A System B device with the two table objects at index 1 and 2.

    The property data type of the association table is 20 (4 byte elements) or 18 (2 byte elements). The answers
    of the property reads honour the requested element count. `properties` replaces single answers.
    """
    width = 4 if association_type == 20 else 2
    answers = {
        (1, 1): b'\x00\x01', (2, 1): b'\x00\x02',
        (1, 23, 0): count_of(len(address) // 2, count_width),
        (2, 23, 0): count_of(len(association) // width, count_width),
        (1, 23): lambda count, start: address[:count * 2],
        (2, 23): lambda count, start: association[:count * width],
        **(properties or {}),
    }
    descriptions = {(1, 23): description(23, address_type, address_max),
                    (2, 23): description(23, association_type, association_max)}
    return TableDevice(answers, descriptions=descriptions, **options)


def system_b_profile(*resources, mask=0x07B0, objects=None):
    """A System B profile with the resources given as XML texts."""
    return profile(*resources, family='system_b', model='SystemB', mask=mask, definition=f'MV-{mask:04X}',
                   objects=objects)


def table_resource(name, reference, *, pid=7, space='RelativeMemory', start=0, **options):
    """A `Resource` that places a table at an interface object property."""
    return resource_xml(name, space, start=start, pid=pid, ref=reference, length=2, **options)


def real_profile(mask, descriptor=None):
    """The profile of a bundled mask definition (source modules, no master data store)."""
    return MaskCatalog().resolve(mask, management_descriptor=descriptor)


NS = 'http://knx.org/xml/project/23'
TABLES = {'GroupAddressTable': ('Property', 1, 23), 'GroupAssociationTable': ('Property', 2, 23),
          'GroupObjectTable': ('Property', 9, 51)}
DECLARED = {(1, 23): 'PDT_GENERIC_02', (1, 51): 'PDT_UNSIGNED_CHAR', (9, 51): 'PDT_GENERIC_06',
            (9, 52): 'PDT_GENERIC_08'}


def system300_definition(*, tables=None, declared=None, configs=1, legacy=False, namespace=True):
    """A System 300 `MaskVersion` as an element. `tables` maps a table name to (space, object, pid) or to None
    (resource missing); `declared` maps (object type, pid) to a property data type token. `configs` current
    configurations are written, `legacy` adds a configuration with `LegacyVersion`.
    `namespace=False` writes the file without an XML namespace."""
    from xml.etree import ElementTree as E
    placed = {**TABLES, **(tables or {})}
    resources = ''.join(
        f'<Resource Name="{name}" Access="remote"><Location AddressSpace="{space}" InterfaceObjectRef="{ref}" '
        f'PropertyID="{pid}" StartAddress="0"/></Resource>' for name, (space, ref, pid) in
        ((n, v) for n, v in placed.items() if v is not None))
    entries = {**DECLARED, **(declared or {})}
    types = sorted({kind for kind, _ in entries})
    objects = ''.join(
        f'<InterfaceObject ObjectType="{kind}">' + ''.join(
            f'<Property PropertyID="{pid}" PropertyDataType="{token}"/>'
            for (k, pid), token in entries.items() if k == kind and token is not None) + '</InterfaceObject>'
        for kind in types)
    config = f'<HawkConfigurationData><Resources>{resources}</Resources><InterfaceObjects>{objects}</InterfaceObjects>'\
             '</HawkConfigurationData>'
    old = '<HawkConfigurationData LegacyVersion="1"><Resources/></HawkConfigurationData>' if legacy else ''
    xmlns = f' xmlns="{NS}"' if namespace else ''
    return E.fromstring(f'<MaskVersion{xmlns} Id="MV-0300">{config * configs}{old}</MaskVersion>')
