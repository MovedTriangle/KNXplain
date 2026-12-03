"""Bounded reads of an explicitly selected resource location.

Families select resources and formats. This module only implements KNX address
spaces; it never probes alternate locations or selects a device family.
"""
from xml.etree import ElementTree as E

from knxplain.devices.masks.errors import UnsupportedLayout
from knxplain.i18n import t
from knxplain.transport.answers import is_negative_answer


def child(resource, name):
    return next((c for c in resource if c.tag.rsplit('}', 1)[-1] == name), None)


def select(profile, name, *, style=None):
    candidates = [r for raw in profile.resources if (r := E.fromstring(raw)).get('Name') == name
                  and 'remote' in r.get('Access', '').split()
                  and (r.get('MgmtStyle') is None or r.get('MgmtStyle') == style)]
    if len(candidates) != 1:
        raise UnsupportedLayout(
            t(
                '{definition}: Resource {name} is not available uniquely ({style}).',
                definition=profile.definition_id,
                name=name,
                style=style,
            )
        )
    resource = candidates[0]
    rights = child(resource, 'AccessRights')
    if rights is None or rights.get('Read') == 'None':
        raise UnsupportedLayout(t('{name} is not a readable resource.', name=name))
    return resource


def exact(data, size):
    if not isinstance(data, bytes) or len(data) != size:
        raise UnsupportedLayout(t('Answer length {length} instead of {size}.', length=len(data), size=size))
    return data


async def scan_object_types(access, limit=256):
    """Object type (PID 1) at index 0, 1, 2 ... until the first negative answer: the object list of a device without
    PID_IO_LIST (Busch-Jaeger 1.1.11, 25 Nov 2026). Any other error stops the scan, it is no end of the list."""
    types = []
    for index in range(limit):
        try:
            raw = await access.property(index, 1)
        except Exception as error:
            if not is_negative_answer(error):
                raise
            break
        if len(raw) != 2:
            raise UnsupportedLayout(t('Object {index} reports an invalid object type.', index=index))
        types.append(int.from_bytes(raw, 'big'))
    if not types or types[0] != 0:
        raise UnsupportedLayout(t('Object 0 is not the device object (type 0).'))
    return types


class ResourceAccess:
    def __init__(self, access, profile, *, style=None):
        self.access, self.profile, self.style = access, profile, style
        self._object_types, self._checked, self.object_list_source = None, set(), None

    def resource(self, name):
        return select(self.profile, name, style=self.style)

    async def object_types(self):
        """The object types of PID_IO_LIST in device order (position = object index), read with a stability check.
        A device that refuses PID_IO_LIST gives the same list through PID 1 (scan_object_types, A5 Step 3)."""
        try:
            count_raw = await self.access.property(0, 71, start=0)
        except Exception as error:
            if not is_negative_answer(error):
                raise
            return self._remember(await scan_object_types(self.access), 'object_type_scan')
        if len(count_raw) not in {2, 4}:
            raise UnsupportedLayout(t('Invalid IO_LIST length.'))
        count = int.from_bytes(count_raw, 'big')
        if not 1 <= count <= 256:
            raise UnsupportedLayout(t('IO_LIST exceeds the object index limit.'))
        data = exact(await self.access.property(0, 71, count), count * 2)
        if await self.access.property(0, 71, start=0) != count_raw:
            raise UnsupportedLayout(t('IO_LIST changed during the object resolution.'))
        return self._remember([int.from_bytes(data[i:i+2], 'big') for i in range(0, len(data), 2)], 'pid_io_list')

    def _remember(self, types, source):
        if self._object_types is not None and (self._object_types, self.object_list_source) != (types, source):
            raise UnsupportedLayout(t('The IO_LIST mapping changed during the reading.'))
        self._object_types, self.object_list_source = types, source
        return types

    async def object_index(self, location):
        reference = int(location.get('InterfaceObjectRef'))
        if location.get('AddressSpace') in {'Property', 'RelativeMemoryByObjectType'}:
            types = await self.object_types()
            indices = [i for i, value in enumerate(types) if value == reference]
            occurrence = int(location.get('Occurrence', '0'))
            if not 0 <= occurrence < len(indices):
                raise UnsupportedLayout(
                    t(
                        'Object type {reference}, occurrence {occurrence} is missing.',
                        reference=reference,
                        occurrence=occurrence,
                    )
                )
            return indices[occurrence]
        if not 0 <= reference <= 255:
            raise UnsupportedLayout(t('Object index outside the address space.'))
        await self.check_object_type(reference)
        return reference

    async def check_object_type(self, index):
        """A fixed position is read only where the device reports the object type the mask declares (PID 1),
        once per access. The device object 0 is fixed by the standard, undeclared positions have no type."""
        expected = getattr(self.profile, 'object_types', {}).get(index)
        if index == 0 or expected is None or index in self._checked:
            return
        raw = await self.access.property(index, 1)
        found = int.from_bytes(raw, 'big') if len(raw) == 2 else raw.hex()
        if found != expected:
            raise UnsupportedLayout(
                t(
                    'Object {index} reports type {found}, the mask requires type {expected}.',
                    index=index,
                    found=found,
                    expected=expected,
                )
            )
        self._checked.add(index)

    async def address(self, resource, seen=()):
        location = child(resource, 'Location')
        space = location.get('AddressSpace')
        start = int(location.get('StartAddress', '0'))
        if space in {'StandardMemory', 'LcFilterMemory'}:
            return start
        if space == 'Pointer':
            name = location.get('PtrResource')
            if name in seen or len(seen) >= 8:
                raise UnsupportedLayout(t('Cyclic resource pointers.'))
            pointer = self.resource(name)
            data = await self.read_resource(pointer, seen=(*seen, name))
            flavour = child(pointer, 'ResourceType').get('Flavour')
            if flavour not in {'Ptr_StandardMemory', 'Ptr_StandardMemory100'} or len(data) not in {1, 2, 4}:
                raise UnsupportedLayout(t('Unknown pointer format.'))
            return int.from_bytes(data, 'big') + (0x100 if flavour == 'Ptr_StandardMemory100' else 0)
        if space in {'RelativeMemory', 'RelativeMemoryByObjectType'}:
            index = await self.object_index(location)
            base = await self.access.property(index, int(location.get('PropertyID')))
            if len(base) not in {2, 4}:
                raise UnsupportedLayout(t('Invalid memory reference.'))
            return int.from_bytes(base, 'big') + start
        raise UnsupportedLayout(t('{space} is not a memory address.', space=space))

    async def read(self, name, size=None):
        return await self.read_resource(self.resource(name), size)

    async def read_resource(self, resource, size=None, *, seen=()):
        location, kind = child(resource, 'Location'), child(resource, 'ResourceType')
        if location is None or kind is None:
            raise UnsupportedLayout(t('Incomplete resource.'))
        size = int(kind.get('Length')) if size is None else size
        if not 1 <= size <= 65536:
            raise UnsupportedLayout(t('Resource length outside the bounded read range.'))
        space = location.get('AddressSpace')
        if space == 'Constant':
            return int(location.get('StartAddress')).to_bytes(size, 'big')
        if space in {'SystemProperty', 'Property'}:
            if int(location.get('StartAddress', '0')) != 0:
                raise UnsupportedLayout(t('Unsupported property byte offset.'))
            index = await self.object_index(location)
            return exact(await self.access.property(index, int(location.get('PropertyID'))), size)
        address = await self.address(resource, seen)
        limit = 0x1000000 if self.profile.family == 'system_b' else 0x10000
        if not 0 <= address < limit or address + size > limit:
            raise UnsupportedLayout(t('Memory region outside the KNX address space.'))
        if space == 'LcFilterMemory':
            return exact(await self.access.router_memory(address, size), size)
        return exact(await self.access.memory(address, size), size)

    async def byte_table(self, name):
        resource = self.resource(name)
        space = child(resource, 'Location').get('AddressSpace')
        if space in {'SystemProperty', 'Property'}:
            location = child(resource, 'Location')
            index = await self.object_index(location)
            pid = int(location.get('PropertyID'))
            raw_count = await self.access.property(index, pid, start=0)
            if len(raw_count) not in {2, 4}:
                raise UnsupportedLayout(t('Invalid property count.'))
            count = int.from_bytes(raw_count, 'big')
            if not 1 <= count <= 511:
                raise UnsupportedLayout(t('Invalid byte table length.'))
            data = exact(await self.access.property(index, pid, count), count)
            if await self.access.property(index, pid, start=0) != raw_count:
                raise UnsupportedLayout(t('The property count changed during the reading.'))
            return None, data
        address = await self.address(resource)
        if not 0 <= address < 65536:
            raise UnsupportedLayout(t('Byte table outside the 16-bit memory.'))
        count = exact(await self.access.memory(address, 1), 1)[0]
        if address + 1 + 2 * count > 65536:
            raise UnsupportedLayout(t('Byte table exceeds the 16-bit memory.'))
        data = exact(await self.access.memory(address, 1 + 2 * count), 1 + 2 * count)
        if data[0] != count:
            raise UnsupportedLayout(t('The table length changed during the reading.'))
        return address, data


async def program(access, profile, *, style=None):
    resources = ResourceAccess(access, profile, style=style)
    resource = resources.resource('ApplicationId')
    data = await resources.read_resource(resource)
    if len(data) == 4:
        data = b'\0' + data
    if len(data) != 5:
        raise UnsupportedLayout(t('Unknown ApplicationId format.'))
    location = child(resource, 'Location')
    index = (
        await resources.object_index(location)
        if location.get('AddressSpace') in {'SystemProperty', 'Property'}
        else None
    )
    return index, data


async def require_loaded(resources, names):
    from knxplain.devices.masks.errors import DeviceNotLoaded
    for name in names:
        if await resources.read(name) != b'\x01':
            raise DeviceNotLoaded(t('{name}: not loaded.', name=name))
