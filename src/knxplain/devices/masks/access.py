"""Read primitives shared by the selected family procedures; no family selection."""
from dataclasses import dataclass

from xknx.exceptions import ManagementConnectionError
from xknx.telegram import apci

from knxplain.devices.masks.errors import DeviceNotLoaded
from knxplain.i18n import t


@dataclass
class DeviceAccess:
    connection: object
    property_read: object
    memory_read: object

    async def property(self, index, pid, count=1, start=1, max_apdu=15):
        return await self.property_read(self.connection, index, pid, count, start, max_apdu)

    async def memory(self, address, count, max_apdu=15):
        if address + count <= 0x10000:
            return await self.memory_read(self.connection, address, count, max_apdu)
        return await self._memory_request(address, count, extended=True)

    async def router_memory(self, address, count):
        return await self._memory_request(address, count, extended=False)

    async def _memory_request(self, address, count, *, extended):
        from knxplain.devices.masks.errors import UnsupportedLayout
        limit = 0x1000000 if extended else 0x10000
        if not 0 <= address < limit or not 1 <= count <= 65536 or address + count > limit:
            raise UnsupportedLayout(t('Invalid memory region.'))
        data = bytearray()
        while len(data) < count:
            current, size = address + len(data), min(8, count - len(data))
            request = (apci.MemoryExtendedRead(address=current, count=size) if extended else
                       apci.RouterMemoryRead(memory_address=current, number=size))
            reply = (await self.connection.request(payload=request)).payload
            expected = apci.MemoryExtendedReadResponse if extended else apci.RouterMemoryResponse
            reply_address = getattr(reply, 'address' if extended else 'memory_address', None)
            if (not isinstance(reply, expected) or reply_address != current or len(reply.data) != size
                    or extended and getattr(reply, 'return_code', 0) != 0):
                raise UnsupportedLayout(t('Invalid memory answer.'))
            data.extend(reply.data)
        return bytes(data)

    async def description(self, index, pid):
        return (await self.connection.request(payload=apci.PropertyDescriptionRead(
            object_index=index, property_id=pid, property_index=0))).payload

    async def max_apdu(self):
        try:
            data = await self.property(0, 56)
        except ManagementConnectionError:
            return 15
        return int.from_bytes(data, 'big') or 15

    async def loaded(self, index):
        state = int.from_bytes(await self.property(index, 5), 'big')
        if state != 1:
            names = {
                0: t('unloaded'),
                1: t('loaded'),
                2: t('loading'),
                3: t('load error'),
                4: t('unloading'),
                5: t('load completing'),
            }
            raise DeviceNotLoaded(
                t(
                    "Load state of object {index} is {state} ({name}).",
                    index=index,
                    state=state,
                    name=names.get(state, t('unknown state')),
                )
            )

    async def program_at(self, indices):
        for index in indices:
            try:
                if await self.property(index, 1) != b'\0\x03':
                    continue
                data = await self.property(index, 13)
            except ManagementConnectionError:
                continue
            if len(data) == 5:
                return index, data
        return None
