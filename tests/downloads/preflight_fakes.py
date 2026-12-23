"""Fakes for the read-only preflight tests: a candidate, a device on the management connection and a local gateway.

The preflight reads over an XKNX management connection. `FakeDevice` answers the read services (device descriptor,
property description, property value, A_Authorize) like a System B device. It builds real APCI payloads, so the real
`ReadOnlyManagementAdapter` and the real APDU checks run. `FakeLocalConnection` answers the cEMI M_PropRead of the
local interface of the gateway. Nothing opens a socket.

The default candidate has the runtime objects 0 (device), 1 (application program, profile reference 4) and 2
(second program, reference 5). The profile references and the runtime indexes differ, so a test sees a wrong
mapping.
"""
import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

from xknx.cemi import CEMIFrame, CEMIMessageCode, CEMIMPropInfo, CEMIMPropReadResponse
from xknx.exceptions import ManagementConnectionRefused, ManagementConnectionTimeout
from xknx.profile.const import ResourceObjectType
from xknx.telegram import IndividualAddress, apci

from knxplain.configuration.image import IMAGE_VERSION

TARGET = '1.1.7'
GATEWAY = '1.1.5'
TUNNEL = '1.1.250'
MASK = 0x07B0
PROGRAM = {'manufacturer': 0x0064, 'number': 0x1841, 'version': 0x10}
PROGRAM_BYTES = bytes.fromhex('0064184110')
# Free access level of an unauthorized session
FREE_LEVEL = 3
ENDPOINT = {'host': '192.0.2.10', 'port': 3671}


def thaw(value):
    """A parametrized case holds no mutable object. A tuple of (name, value) pairs stands for a dictionary, and
    `()` for an empty one. Any other value stays as it is."""
    pairs = isinstance(value, tuple) and all(isinstance(item, tuple) and len(item) == 2 and isinstance(item[0], str)
                                             for item in value)
    return {name: thaw(inner) for name, inner in value} if pairs else value


def candidate_image(**changes):
    """An unchanged System B restore candidate with two load state machines and one program identity write."""
    plan = [
        {'operation': 'LdCtrlLoad', 'attributes': {'LsmIdx': '4'}, 'index': 0, 'load_event': {'event': 1}},
        {'operation': 'LdCtrlLoad', 'attributes': {'LsmIdx': '5'}, 'index': 1, 'load_event': {'event': 1}},
        {'operation': 'LdCtrlWriteProp', 'attributes': {'ObjIdx': '4', 'PropId': '13'}, 'index': 2,
         'inline_data_hex': PROGRAM_BYTES.hex(),
         'property_request': {'object_index': 4, 'property_id': 13, 'start_index': 1, 'count': 1}},
    ]
    image = {'version': IMAGE_VERSION, 'address': TARGET, 'sha256': 'ab' * 32, 'parameters': {}, 'changes': {},
             'source_snapshot': {'mask': f'0x{MASK:04X}', 'program': dict(PROGRAM)},
             'bound_load_plan': {'operations': plan, 'blockers': [], 'bindings': []}}
    return image | changes


def candidate_contract(**changes):
    contract = {'types': {4: 3, 5: 4}, 'lsms': [4, 5], 'mcb_crc_owner': 'device_on_loaded',
                'master_data_sha256': 'cd' * 32,
                'properties': {(4, 1): {'pdt': 4, 'width': 2}, (4, 5): {'pdt': 2, 'width': 1},
                               (4, 13): {'pdt': 21, 'width': 5},
                               (5, 1): {'pdt': 4, 'width': 2}, (5, 5): {'pdt': 2, 'width': 1}}}
    return contract | changes


def prop(pdt, value, *, writable=False, max_count=1, access=0xFF):
    """One property of a fake device: the description and the bytes of all its elements."""
    return {'pdt': pdt, 'writable': writable, 'max_count': max_count, 'access': access, 'value': value}


def device_properties():
    """The properties of the default candidate device. The key is (runtime object index, property id)."""
    return {
        (0, 14): prop(51, b'\x00', writable=True),
        (0, 56): prop(4, b'\x00\x0f'),
        (0, 71): prop(4, b'\x00\x00\x00\x03\x00\x04', max_count=8),
        (1, 1): prop(4, b'\x00\x03'),
        (1, 5): prop(2, b'\x01', writable=True),
        (1, 13): prop(21, PROGRAM_BYTES, writable=True),
        (2, 1): prop(4, b'\x00\x04'),
        (2, 5): prop(2, b'\x01', writable=True),
    }


class FakeDevice:
    """A KNX device that answers reads. `hook(request, telegram)` may change the answer or raise an error.

    `authorize_level=None` lets A_Authorize time out. `sent` lists every payload that reached the device.
    """

    def __init__(self, address=TARGET, *, mask=MASK, properties=None, authorize_level=FREE_LEVEL, hook=None):
        self.address, self.mask, self.authorize_level, self.hook = address, mask, authorize_level, hook
        self.properties = device_properties() if properties is None else properties
        self.sent = []

    async def request(self, payload):
        self.sent.append(payload)
        reply = await self._reply(payload)
        telegram = SimpleNamespace(source_address=IndividualAddress(self.address), payload=reply)
        if self.hook:
            await self.hook(payload, telegram)
        return telegram

    async def _reply(self, request):
        kind = type(request)
        if kind is apci.DeviceDescriptorRead:
            return apci.DeviceDescriptorResponse(descriptor=0, value=self.mask)
        if kind is apci.AuthorizeRequest:
            assert request.key == 0xFFFFFFFF, 'only the public free key may reach a device'
            if self.authorize_level is None:
                raise ManagementConnectionTimeout('no A_Authorize response')
            return apci.AuthorizeResponse(level=self.authorize_level)
        if kind is apci.PropertyDescriptionRead:
            return self._description(request)
        if kind is apci.PropertyValueRead:
            return self._value(request)
        raise AssertionError(f'a request that does not read reached the fake device: {kind.__name__}')

    def _description(self, request):
        key = request.object_index, request.property_id
        found = self.properties.get(key)
        if found is None:  # a negative description: the property is unknown
            return apci.PropertyDescriptionResponse(object_index=key[0], property_id=key[1], property_index=0,
                                                    type_=0, max_count=0, access=0)
        return apci.PropertyDescriptionResponse(
            object_index=key[0], property_id=key[1], property_index=2,
            type_=found['pdt'] | (128 if found['writable'] else 0), max_count=found['max_count'],
            access=found['access'])

    def _value(self, request):
        found = self.properties[request.object_index, request.property_id]
        width = _width(found['pdt'])
        if request.start_index == 0:  # the element count
            data = (len(found['value']) // width).to_bytes(2, 'big')
        else:
            first = (request.start_index - 1) * width
            data = found['value'][first:first + request.count * width]
        return apci.PropertyValueResponse(object_index=request.object_index, property_id=request.property_id,
                                          start_index=request.start_index, count=request.count, data=data)


def router_device(address, *, mask=0x091A, forwarding=80):
    """A router. The standard masks 0910 and 0911 have no properties; any other mask has a router object."""
    if mask in (0x0910, 0x0911):
        return FakeDevice(address, mask=mask, properties={})
    return FakeDevice(address, mask=mask, properties={
        (0, 71): prop(4, b'\x00\x00\x00\x06', max_count=8), (1, 1): prop(4, b'\x00\x06'),
        (1, 58): prop(4, forwarding.to_bytes(2, 'big'))})


def _width(pdt):
    return {2: 1, 4: 2, 51: 1}.get(pdt, pdt - 16 if 17 <= pdt <= 36 else 1)


class FakeManagement:
    """The management object that opens a connection per device address. An unknown address refuses."""

    def __init__(self, *devices):
        self.devices = {device.address: device for device in devices}
        self.attempted, self.opened, self.closed = [], [], []

    @asynccontextmanager
    async def connection(self, address):
        key = str(address)
        self.attempted.append(key)
        if key not in self.devices:
            raise ManagementConnectionRefused(f'no device {key}')
        self.opened.append(key)
        try:
            yield self.devices[key]
        finally:
            self.closed.append(key)


class FakeContext:
    """An async context manager around a value, like `management.connection(...)`; it records its exit."""

    def __init__(self, value, *, enter_delay=0, exit_delay=0):
        self.value, self.enter_delay, self.exit_delay = value, enter_delay, exit_delay
        self.entered = self.exited = False
        self.exit_arguments = None

    async def __aenter__(self):
        await asyncio.sleep(self.enter_delay)
        self.entered = True
        return self.value

    async def __aexit__(self, *arguments):
        await asyncio.sleep(self.exit_delay)
        self.exited, self.exit_arguments = True, arguments
        return False


def local_replies(*changes):
    """The answers of the local interface of gateway 1.1.5: (object type, property id) -> bytes, or ('problem',
    code). `changes` are pairs ((object type, property id), answer) that replace a default."""
    replies = {(0, 57): bytes([0x11]), (0, 58): bytes([0x05]), (0, 56): (100).to_bytes(2, 'big'),
               (8, 68): (96).to_bytes(2, 'big'), (8, 69): (80).to_bytes(2, 'big')}
    return replies | dict(changes)


def local_response(object_type, pid, data, *, start_index=1, elements=1, code=CEMIMessageCode.M_PROP_READ_CON):
    info = CEMIMPropInfo(object_type=ResourceObjectType(object_type), object_instance=1, property_id=pid,
                         number_of_elements=elements, start_index=start_index)
    return CEMIFrame(code=code, data=CEMIMPropReadResponse(property_info=info, data=data))


class FakeLocalConnection:
    """The cEMI side of the gateway. `request` answers a M_PropRead of the allowlist from `replies`.

    A value `('problem', code)` is the negative answer with that error code. `reply(frame, request)` of a test may
    replace the answer.
    """

    def __init__(self, replies=None, *, reply=None):
        self.replies = local_replies() if replies is None else replies
        self.requests, self.replace, self.matcher = [], reply, None

    async def request(self, request, matches=None):
        self.requests.append(request)
        self.matcher = matches
        info = request.data.property_info
        object_type, pid = int(info.object_type), info.property_id
        value = self.replies[object_type, pid]
        if isinstance(value, tuple):
            frame = local_response(object_type, pid, bytes([value[1]]), elements=0)
        else:
            frame = local_response(object_type, pid, value)
        return self.replace(frame, request) if self.replace else frame


class FakeReader:
    """The part of a download workflow that `inspect_router` reads: Descriptor, Description and property reads."""

    def __init__(self, *, mask=b'\x09\x20', descriptions=None, values=None):
        from knxplain.downloads.runtime import PropertyDescription
        self.report = {'trace': [{'service': 'Descriptor'}]}
        self.mask, self.values, self.calls = mask, values or {}, []
        self.descriptions = {key: PropertyDescription(key[0], key[1], 0, pdt, False, max_count, 15, 15)
                             for key, (pdt, max_count) in (descriptions or {}).items()}

    async def call(self, service):
        self.calls.append(service)
        return self.mask

    async def describe(self, obj, pid):
        self.calls.append(('describe', obj, pid))
        return self.descriptions[obj, pid]

    async def prop(self, obj, pid, start=1, count=1, expected=None):
        self.calls.append(('prop', obj, pid, start, count))
        data = self.values[obj, pid, start, count]
        if expected is not None and data != expected:
            raise ValueError('read-back differs')
        return data


def router_reader(*, object_types=(0, 6), forwarding=15, count=None, mask=b'\x09\x1a', io_list=(4, 8),
                  router_type=(4, 1), forwarding_type=(4, 1)):
    """A reader of a router with the given object types in its IO list; the router object is the one of type 6.

    `io_list`, `router_type` and `forwarding_type` are the (datatype, maximum count) of PID 71, of PID 1 of the
    router object and of its PID 58.
    """
    types = b''.join(kind.to_bytes(2, 'big') for kind in object_types)
    number = len(object_types) if count is None else count
    index = list(object_types).index(6) if 6 in object_types else None
    descriptions = {(0, 71): io_list}
    values = {(0, 71, 0, 1): number.to_bytes(2, 'big'), (0, 71, 1, number): types}
    if index is not None:
        descriptions |= {(index, 1): router_type, (index, 58): forwarding_type}
        values |= {(index, 1, 1, 1): b'\x00\x06', (index, 58, 1, 1): forwarding.to_bytes(2, 'big')}
    return FakeReader(mask=mask, descriptions=descriptions, values=values)
