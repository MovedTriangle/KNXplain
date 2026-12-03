"""Synthetic protocol peers for mask reader and capture tests; no hardware evidence.

Responses follow Resources 03.05.01 and the pinned ETS master definitions (see fixtures/mask-readers).
"""
from contextlib import asynccontextmanager
from types import SimpleNamespace

from xknx.telegram import apci

ADDRESS = bytes.fromhex('03110109011234')
ASSOCIATION = bytes.fromhex('03010402070108')
PROGRAM = bytes.fromhex('0001010203')


class Peer:
    def __init__(self, *, memory=None, properties=None, descriptions=None):
        self.data = memory or {}
        self.props = properties or {}
        self.descriptions = descriptions or {}
        self.calls = []

    async def memory(self, address, count, max_apdu=15):
        self.calls.append(('memory', address, count))
        matches = [data[address-base:address-base+count] for base, data in self.data.items()
                   if base <= address and address + count <= base + len(data)]
        assert len(matches) == 1, (address, count)
        return matches[0]

    def patch(self, address, data):
        """Change device memory in place, inside the one block that holds it."""
        base, = [b for b, raw in self.data.items() if b <= address and address + len(data) <= b + len(raw)]
        raw = bytearray(self.data[base])
        raw[address - base:address - base + len(data)] = data
        self.data[base] = bytes(raw)

    async def property(self, index, pid, count=1, start=1, max_apdu=15):
        self.calls.append(('property', index, pid, count, start))
        if pid == 1 and (index, pid) not in self.props and 0 <= index <= 4:
            # Object type like a mask-conform System 7 or System 2 device: type == index for objects 0..4 (C12).
            # System B peers set PID 1 themselves; a test sets another type to model a contradicting device.
            return index.to_bytes(2, 'big')
        data = self.props[index, pid]
        if isinstance(data, tuple):
            width, body = data
            return (len(body)//width).to_bytes(2, 'big') if start == 0 else body[(start-1)*width:(start-1+count)*width]
        assert count == 1 and start == 1
        return data

    async def description(self, index, pid):
        return SimpleNamespace(property_id=pid, type_=self.descriptions[index, pid], max_count=128)

    async def loaded(self, index):
        assert await self.property(index, 5) == b'\1'

    async def max_apdu(self):
        return 15

    async def program_at(self, indices):
        assert len(indices) == 1
        index = indices[0]
        assert await self.property(index, 1) == b'\0\3'
        return index, await self.property(index, 13)


class WirePeer:
    """Uses real xknx read procedures, with responses at the request boundary."""
    def __init__(self,mask,peer):
        self.mask,self.peer,self.sent=mask,peer,[]

    async def request(self,payload,**kwargs):
        self.sent.append(payload)
        if isinstance(payload,apci.DeviceDescriptorRead):
            return SimpleNamespace(payload=SimpleNamespace(descriptor=0,value=self.mask))
        if isinstance(payload,apci.MemoryRead):
            raw=await self.peer.memory(payload.address,payload.count)
            return SimpleNamespace(payload=SimpleNamespace(address=payload.address,data=raw))
        if isinstance(payload,apci.PropertyValueRead):
            raw=await self.peer.property(payload.object_index,payload.property_id,payload.count,payload.start_index)
            return SimpleNamespace(payload=SimpleNamespace(data=raw,count=payload.count))
        if isinstance(payload,apci.PropertyDescriptionRead):
            return SimpleNamespace(payload=await self.peer.description(payload.object_index,payload.property_id))
        if isinstance(payload,apci.AuthorizeRequest):  # the free-key level query of products with plan-write targets
            return SimpleNamespace(payload=SimpleNamespace(level=15))
        raise AssertionError(payload)


class Management:
    def __init__(self,connection):
        self.conn=connection
    @asynccontextmanager
    async def connection(self,address):
        yield self.conn
