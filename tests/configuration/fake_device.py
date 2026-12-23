"""A KNX device in memory for the configuration reader: a management connection that answers read requests.

`FakeDevice.request` takes the APDU that the reader sends and returns an object with a `.payload`, like the xknx
management connection. Memory and properties come from a small model, so the xknx read procedures and the
device access of knxplain run unchanged. Nothing touches a bus or a network.
"""
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from types import SimpleNamespace

from xknx.exceptions import ManagementConnectionError
from xknx.telegram import apci

from knxplain.transport.answers import NEGATIVE_VALUE_ANSWER

NEGATIVE = f'Property read failed: object 0 PID 0 index 1 {NEGATIVE_VALUE_ANSWER}'


@dataclass
class Property:
    """One property: its elements, its data type and its maximum element count (default: the element count)."""
    elements: list
    type_: int = 0x04
    max_count: int | None = None
    access: int | None = None
    description_pid: int | None = None
    count_answer: bytes | None = None
    refuse_count: bool = False


@dataclass
class FakeDevice:
    """Memory (address to byte), properties ((object index, property id) to Property) and a request log."""
    mask: int = 0x0010
    memory: dict = field(default_factory=dict)
    properties: dict = field(default_factory=dict)
    session_level: int | None = 3
    security: object = None
    requests: list = field(default_factory=list)
    overrides: dict = field(default_factory=dict)
    events: list = field(default_factory=list)

    def poke(self, address, data):
        for offset, byte in enumerate(bytes(data)):
            self.memory[address + offset] = byte

    def peek(self, address, count):
        return bytes(self.memory.get(address + offset, 0) for offset in range(count))

    def set_property(self, index, pid, *elements, **options):
        """Elements are bytes; `type_`, `max_count`, `access`, `description_pid`, `count_answer`, `refuse_count`."""
        self.properties[index, pid] = Property(list(elements), **options)

    def change_on(self, match, nth, action):
        """Run `action()` before the `nth` request (1 based) for which `match(payload)` is true is answered."""
        self.events.append({'match': match, 'nth': nth, 'seen': 0, 'action': action})

    def override(self, kind, answer):
        """`answer(payload)` replaces the model for requests of type `kind`; it returns the response payload."""
        self.overrides[kind] = answer

    def count(self, kind, match=lambda payload: True):
        return sum(1 for payload in self.requests if type(payload) is kind and match(payload))

    async def request(self, payload, **kwargs):
        self.requests.append(payload)
        for event in self.events:
            if event['match'](payload):
                event['seen'] += 1
                if event['seen'] == event['nth']:
                    event['action']()
        if type(payload) in self.overrides:
            return SimpleNamespace(payload=self.overrides[type(payload)](payload))
        return SimpleNamespace(payload=self._answer(payload))

    def _answer(self, payload):
        kind = type(payload)
        if kind is apci.DeviceDescriptorRead:
            return SimpleNamespace(descriptor=payload.descriptor, value=self.mask)
        if kind is apci.MemoryRead:
            return SimpleNamespace(address=payload.address, data=self.peek(payload.address, payload.count))
        if kind is apci.MemoryExtendedRead:
            return SimpleNamespace(address=payload.address, return_code=0,
                                   data=self.peek(payload.address, payload.count))
        if kind is apci.PropertyValueRead:
            return self._value(payload)
        if kind is apci.PropertyDescriptionRead:
            return self._description(payload)
        if kind is apci.AuthorizeRequest:
            if self.session_level is None:
                raise ManagementConnectionError('no answer to the authorization')
            return SimpleNamespace(level=self.session_level)
        if kind is apci.FunctionPropertyExtStateRead:
            if self.security is None:
                raise ManagementConnectionError('no answer to the function property read')
            return self.security
        raise AssertionError(f'the fake device does not answer {kind.__name__}')

    def _value(self, payload):
        prop = self.properties.get((payload.object_index, payload.property_id))
        if prop is None or (payload.start_index == 0 and prop.refuse_count):
            return SimpleNamespace(count=0, data=b'')
        if payload.start_index == 0:
            data = prop.count_answer if prop.count_answer is not None else len(prop.elements).to_bytes(2, 'big')
            return SimpleNamespace(count=1, data=data)
        chosen = prop.elements[payload.start_index - 1:payload.start_index - 1 + payload.count]
        return SimpleNamespace(count=len(chosen), data=b''.join(chosen))

    def _description(self, payload):
        prop = self.properties.get((payload.object_index, payload.property_id))
        if prop is None:
            return SimpleNamespace(property_id=payload.property_id, type_=0, max_count=0, access=0)
        maximum = len(prop.elements) if prop.max_count is None else prop.max_count
        pid = payload.property_id if prop.description_pid is None else prop.description_pid
        return SimpleNamespace(property_id=pid, type_=prop.type_, max_count=maximum,
                               access=0x33 if prop.access is None else prop.access)


class FakeManagement:
    """The management object of the reader: `connection(address)` is an async context manager."""

    def __init__(self, device):
        self.device = device
        self.opened = []

    @asynccontextmanager
    async def connection(self, address):
        self.opened.append(str(address))
        yield self.device


def system2_device(*, manufacturer=0x83, number=5, version=2, own=0x1101, groups=(0x0801,), links=((1, 1),),
                   style=b'\0', load_state=b'\1'):
    """A BCU2 (mask 0020) with LSM management, same memory layout as `system1_device`. The program, the address
    table and the association table are interface objects 3, 1 and 2, each loaded (PID 5)."""
    device = FakeDevice(mask=0x0020)
    device.poke(0x115, style)
    device.set_property(3, 13, bytes([0, manufacturer, number >> 8, number & 0xFF, version]), type_=0x15)
    for index in (1, 2, 3):
        device.set_property(index, 1, bytes([0, index]))
        device.set_property(index, 5, load_state, type_=0x02)
    device.set_property(1, 7, (0x116).to_bytes(2, 'big'))
    device.set_property(2, 7, (0x150).to_bytes(2, 'big'))
    words = [own, *groups]
    device.poke(0x116, bytes([len(words)]) + b''.join(word.to_bytes(2, 'big') for word in words))
    device.poke(0x150, bytes([len(links)]) + b''.join(bytes(link) for link in links))
    return device


def system1_device(*, manufacturer=0x83, number=5, version=2, own=0x1101, groups=(0x0801,), links=((1, 1),),
                   run_status=0x20):
    """A BCU1 (mask 0010) with the memory layout of `configuration.conftest`: the address table at 0x116, the
    association table at 0x150, the group object table at 0x180. The application id is at 0x104."""
    device = FakeDevice(mask=0x0010)
    device.poke(0x60, bytes([run_status]))
    device.poke(0x104, bytes([manufacturer, number >> 8, number & 0xFF, version]))
    device.poke(0x111, bytes([0x50]))
    words = [own, *groups]
    device.poke(0x116, bytes([len(words)]) + b''.join(word.to_bytes(2, 'big') for word in words))
    device.poke(0x150, bytes([len(links)]) + b''.join(bytes(link) for link in links))
    return device
