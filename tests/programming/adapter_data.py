"""A fake xknx tunnel in memory and a small System B job for the tests of the two real adapters.

The tunnel records every telegram. It never opens a socket. A test changes its values or sets `override` to answer
one telegram in another way.
"""
import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

from xknx.telegram import IndividualAddress, apci

ADDRESS = '1.1.7'
LOCAL = '1.1.255'
SERIAL = '0007f62e0e28'
ARCHIVE_SHA = 'a' * 64
PROGRAM = bytes.fromhex('0083001234')
IDENTITY_B = bytes.fromhex('07b0') + PROGRAM
APPLICATION = 5  # runtime index of the application object, profile reference 4
IO_LIST = [0, 1, 2, 9, 11, 3]


def run(coroutine):
    return asyncio.run(coroutine)


class Tunnel:
    """What an adapter uses of xknx: the session state, one management connection and its telegrams."""

    def __init__(self, *, mask=0x07B0, serial=SERIAL, program=PROGRAM, io_list=IO_LIST, address=ADDRESS,
                 application=APPLICATION):
        self.current_address = IndividualAddress(LOCAL)
        self.connection_manager = SimpleNamespace(connected_since='epoch-1')
        self.management = self
        self.address, self.source = address, address
        self.mask, self.io_list = mask, list(io_list)
        self.values = {(0, 11): bytes.fromhex(serial), (application, 13): program,
                       (APPLICATION, 7): (0x1000).to_bytes(4, 'big')}
        self.sent, self.waits, self.opened = [], [], []
        self.left = 0
        self.override = None

    @asynccontextmanager
    async def connection(self, address):
        self.opened.append(str(address))
        try:
            yield self
        finally:
            self.left += 1

    async def send_data(self, payload, wait_for_ack=True):
        self.sent.append(payload)
        self.waits.append(wait_for_ack)

    async def request(self, payload):
        self.sent.append(payload)
        reply = self.override(payload) if self.override else None
        if reply is None:
            reply = self.answer(payload)
        return SimpleNamespace(source_address=IndividualAddress(self.source), payload=reply)

    def answer(self, payload):
        kind = type(payload)
        if kind is apci.DeviceDescriptorRead:
            return apci.DeviceDescriptorResponse(descriptor=0, value=self.mask)
        if kind is apci.PropertyValueRead:
            return self.property_response(payload, self.property_value(payload))
        if kind is apci.PropertyValueWrite:
            return self.property_response(payload, payload.data)
        if kind is apci.PropertyDescriptionRead:
            return apci.PropertyDescriptionResponse(object_index=payload.object_index, property_id=payload.property_id,
                                                    property_index=1, type_=4, max_count=1, access=0xff)
        if kind is apci.MemoryRead:
            return apci.MemoryResponse(address=payload.address, data=bytes(payload.count))
        if kind is apci.MemoryWrite:
            return apci.MemoryResponse(address=payload.address, data=payload.data)
        if kind is apci.UserMemoryWrite:
            return apci.UserMemoryResponse(address=payload.address, data=payload.data)
        assert kind is apci.AuthorizeRequest, payload
        return apci.AuthorizeResponse(level=3)

    def property_value(self, read):
        key = read.object_index, read.property_id
        if key == (0, 71):
            if read.start_index == 0:
                return len(self.io_list).to_bytes(2, 'big')
            part = self.io_list[read.start_index - 1:read.start_index - 1 + read.count]
            return b''.join(kind.to_bytes(2, 'big') for kind in part)
        if read.property_id == 1:
            return self.io_list[read.object_index].to_bytes(2, 'big')
        return self.values.get(key, b'\0')

    @staticmethod
    def property_response(payload, data):
        return apci.PropertyValueResponse(object_index=payload.object_index, property_id=payload.property_id,
                                          count=payload.count, start_index=payload.start_index, data=data)


def plan_operation(name, attributes=None, **fields):
    return {'operation': name, 'attributes': attributes or {}, **fields}


def property_op(pid, start, count, raw, *, obj=4, mask=None):
    op = plan_operation('LdCtrlWriteProp', index=0, property_request={'object_index': obj, 'property_id': pid,
                                                             'start_index': start, 'count': count},
                        inline_data_hex=raw.hex())
    if mask is not None:
        op['write_mask_hex'] = mask.hex()
    return op


UNLOAD = bytes([4]) + bytes(9)
LOAD = bytes([1]) + bytes(9)


def system_b_operations():
    """One plan with each kind of write: load events, two properties, a relative and an absolute memory block."""
    return [
        plan_operation('LdCtrlUnload', {'LsmIdx': '4'}, load_event={'data_hex': UNLOAD.hex()}),
        plan_operation('LdCtrlLoad', {'LsmIdx': '4'}, load_event={'data_hex': LOAD.hex()}),
        plan_operation('LdCtrlRelSegment', {'LsmIdx': '4', 'Size': '8'}),
        property_op(13, 1, 1, PROGRAM),
        property_op(52, 2, 3, bytes.fromhex('a1a2b1b2c1c2')),
        plan_operation('LdCtrlWriteRelMem', {'ObjIdx': '4', 'Offset': '0', 'Size': '4'},
                       target={'kind': 'runtime_table_reference'},
                       image_bindings=[{'offset': 0, 'size': 4, 'data_hex': '11223344'}]),
        plan_operation('LdCtrlWriteMem', {'Address': '256', 'Size': '4'}, inline_data_hex='55667788'),
    ]


class Job:
    """Stands in for `RealSystemBExecution` while the adapter is tested: the reading, the plan and the approval."""

    def __init__(self, operations=None, *, snapshot=None, contract=None):
        self.serial_number, self.approved_archive_sha256 = SERIAL, ARCHIVE_SHA
        self.identity_bytes = IDENTITY_B
        self.operations = system_b_operations() if operations is None else operations
        self.snapshot = {'io_list': list(IO_LIST), 'application_object': APPLICATION} if snapshot is None else snapshot
        self.typed = {'types': {0: 0, 4: 3}} if contract is None else contract
        self.allowed = True

    def contract(self):
        return self.typed

    def candidate(self):
        return {'address': ADDRESS, 'source_snapshot': self.snapshot,
                'bound_load_plan': {'operations': self.operations}}

    def approved(self):
        return self.allowed
