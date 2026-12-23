"""Fakes of the bus for the reading modules of `devices/`: a management object, devices that answer, stay silent
or refuse, a broadcast of serial replies and a small project model. Nothing touches a bus, a network or a project.

`FakeDevice` and its builders come from `configuration.fake_device`: the xknx read procedures and the device
access of knxplain run unchanged on it.
"""
import asyncio
import copy
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from xknx.exceptions import ManagementConnectionRefused, ManagementConnectionTimeout
from xknx.telegram import IndividualAddress, apci

from configuration.fake_device import FakeDevice, system1_device, system2_device  # noqa: F401
from knxplain.devices.masks import registry
from knxplain.devices.tables import DeviceTables

SERIAL = bytes.fromhex('00fa00000a0b')
SERIAL_HEX = SERIAL.hex()


class Fresh:
    """A parameter value that is a dict, a list or a bytearray: every `.value` is a new copy.

    mutmut runs each test twice in one process, so a parametrized object must not keep a state. The holder is
    never changed. Its repr is the repr of the value, so `ids=safe_id` writes readable ids.
    """

    def __init__(self, value):
        self._value = copy.deepcopy(value)

    @property
    def value(self):
        return copy.deepcopy(self._value)

    def __repr__(self):
        return repr(self._value)


def cases(*values):
    """Parameter values for dicts, lists and bytearrays: `[Fresh(value), ...]`."""
    return [Fresh(value) for value in values]


def run(coroutine):
    return asyncio.run(coroutine)


def device_key(number):
    """A permanent device identifier: 32 lowercase hex characters."""
    return f'{number:032x}'


def audit_row(**changes):
    """The audit row of the one allowed security state query."""
    return {'type': 'FunctionPropertyExtStateRead', 'interface_object_type': 17, 'object_instance': 1,
            'property_id': 51, 'data_hex': '0000'} | changes


@pytest.fixture
def isolated_masters(monkeypatch, tmp_path):
    """Point the master data store to an empty folder, so only the shipped mask modules count."""
    monkeypatch.setenv('KNXPLAIN_CATALOG', str(tmp_path / 'no-catalog'))
    registry._cache.clear()
    yield
    registry._cache.clear()


class Silent:
    """A connection to an address without a device: every request runs into the timeout of the management."""

    def __init__(self):
        self.requests = []

    async def request(self, payload, **kwargs):
        self.requests.append(payload)
        raise ManagementConnectionTimeout('no answer')


class Hanging:
    """A connection whose device never answers and never times out by itself."""

    async def request(self, payload, **kwargs):
        await asyncio.Event().wait()


class Occupied:
    """A connection that the device refuses on the first request."""

    async def request(self, payload, **kwargs):
        raise ManagementConnectionRefused('disconnected')


class Answering:
    """A connection of an address with a device: the device descriptor is answered with `mask`."""
    address = '0.0.0'  # xknx writes the address of the connection into a debug note

    def __init__(self, mask=0x0010):
        self.mask = mask
        self.requests = []

    async def request(self, payload, **kwargs):
        self.requests.append(payload)
        return SimpleNamespace(payload=SimpleNamespace(descriptor=payload.descriptor, value=self.mask))


class FakeBroadcast:
    """`management.broadcast`: an async generator of the prepared replies, which records request and timeout."""

    def __init__(self, replies=()):
        self.replies = list(replies)
        self.calls = []

    async def request(self, payload, timeout=None):
        self.calls.append((payload, timeout))
        for reply in self.replies:
            yield reply


def serial_reply(source, serial=SERIAL, address='0.0.0'):
    payload = apci.IndividualAddressSerialResponse(serial=serial, address=IndividualAddress(address))
    return SimpleNamespace(source_address=IndividualAddress(source), payload=payload)


def other_reply(source):
    """A broadcast reply that is no serial response."""
    return SimpleNamespace(source_address=IndividualAddress(source), payload=apci.DeviceDescriptorRead(descriptor=0))


class BusManagement:
    """The management object: `connection(address)` opens the prepared connection of that address.

    `devices` maps an individual address text to a connection or to an exception that opening raises. An address
    that is not in it stays silent. `peak` is the largest number of connections that were open at the same time.
    """

    def __init__(self, devices=None, replies=()):
        self.devices = dict(devices or {})
        self.broadcast = FakeBroadcast(replies)
        self.opened = []
        self.open_now = 0
        self.peak = 0

    @asynccontextmanager
    async def connection(self, address):
        key = str(address)
        self.opened.append(key)
        target = self.devices.get(key)
        if target is None:
            target = self.devices[key] = Silent()
        if isinstance(target, Exception):
            raise target
        self.open_now += 1
        self.peak = max(self.peak, self.open_now)
        try:
            await asyncio.sleep(0)
            yield target
        finally:
            self.open_now -= 1


class FakeModel:
    """The part of `ProjectModel` that scan and discovery use.

    `devices` maps a device id to its individual address. `names`, `versions`, `tables` (id to (group addresses,
    links)), `objects` ((id, number) to a label) and `groups` (address to name) are optional.
    """

    def __init__(self, devices, *, dummies=(), names=None, versions=None, tables=None, objects=None, groups=None):
        self.devices = dict(devices)
        self.dummies = set(dummies)
        self.names = dict(names or {})
        self.versions = dict(versions or {})
        self.tables = dict(tables or {})
        self.objects = dict(objects or {})
        self.group_addresses = {address: SimpleNamespace(name=name) for address, name in (groups or {}).items()}

    def real_devices(self):
        return [key for key in self.devices if key not in self.dummies]

    def individual_address(self, key):
        return self.devices[key]

    def device_name(self, key):
        return self.names.get(key, '')

    def device_id_at_address(self, address):
        return next((key for key, value in self.devices.items() if value == address), None)

    def is_dummy(self, key):
        return key in self.dummies

    def has_device(self, key):
        return key in self.devices

    def project_application_version(self, key):
        return self.versions.get(key)

    def expected_tables(self, key):
        groups, links = self.tables.get(key, ((), ()))
        return DeviceTables(None, tuple(groups), frozenset(links))

    def object_by_number(self, key, number):
        label = self.objects.get((key, number))
        return None if label is None else SimpleNamespace(label=label)


class ReadingDevice(FakeDevice):
    """A `FakeDevice` whose property descriptions also name the object index, as the xknx response does."""
    address = '0.0.0'  # xknx writes the address of the connection into a debug note

    def _description(self, payload):
        answer = super()._description(payload)
        answer.object_index = payload.object_index
        return answer


def with_object_index(device):
    """The same device, answering property descriptions with the object index."""
    device.__class__ = ReadingDevice
    return device


def serial_device(mask=0x0912, serial=SERIAL):
    """A device of a mask without program identity, which reports its serial number (PID 11 of object 0)."""
    device = ReadingDevice(mask=mask)
    device.set_property(0, 11, serial, type_=22)
    return device


def program_device(*, serial=SERIAL, manufacturer=0x83, number=5, version=2):
    """A BCU2 device (mask 0020) with a loaded application and a serial number."""
    device = with_object_index(system2_device(manufacturer=manufacturer, number=number, version=version))
    device.set_property(0, 11, serial, type_=22)
    return device


class FakeSerialManagement:
    """The management object of `read_serial_identity`: every connection leads to the same device."""

    def __init__(self, device, replies=()):
        self.device = device
        self.broadcast = FakeBroadcast(replies)
        self.opened = []

    @asynccontextmanager
    async def connection(self, address):
        self.opened.append(str(address))
        yield self.device
