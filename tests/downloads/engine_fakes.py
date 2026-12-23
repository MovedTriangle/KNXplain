"""A fake device adapter and builders for the tests of the download workflow engine (`downloads/engine.py`).

The fake adapter records every request and answers it from a small device model: property values, property
descriptions, a load state per interface object and a memory. A test changes the model or installs a hook that
answers, delays or breaks a request. It never opens a socket.
"""
import asyncio
import copy
from contextlib import asynccontextmanager

from knxplain.configuration.image import IMAGE_VERSION
from knxplain.downloads.engine import DownloadWorkflow
from knxplain.downloads.plan import encode_load_event
from knxplain.downloads.runtime import PropertyDescription, WaitPolicy
from knxplain.transport import apdu as wire
from knxplain.transport.apdu import PropertyReadRefused

IDENTITY = bytes.fromhex('07b00064184110')
MASTER = '11' * 32
# Event codes of DMP_LoadStateMachineWrite and the state the load state machine reaches
STATE_OF_EVENT = {4: 0, 1: 2, 3: 2, 2: 1}
FAST = WaitPolicy(timeout=1, interval=.001, max_polls=5)
# The in-memory simulator is the only adapter that may run with an accelerated wait; a fake adapter needs this one
NORMATIVE = WaitPolicy(timeout=30, interval=.001, max_polls=5)


def run(coroutine):
    return asyncio.run(coroutine)


def description(obj, pid, *, pdt=2, writable=False, max_count=1, read=15, write=15, index=1):
    """The seven bytes of an A_PropertyDescription_Response behind the two APCI octets."""
    return (bytes([obj, pid, index, pdt | (128 if writable else 0)]) + max_count.to_bytes(2, 'big')
            + bytes([read << 4 | write]))


def PropertyDescriptionOf(*, obj=2, pid=1, pdt=4, writable=False, max_count=1, read=15, write=15):
    return PropertyDescription(obj, pid, 1, pdt, writable, max_count, read, write)


class FakeAdapter:
    """Answers the semantic requests of the workflow like a device and records them.

    `props` maps (object index, property id) to the bytes of all elements, `descriptions` to the seven bytes of
    the description. `hook(request)` may return bytes (the answer), raise, or return None to use the model.
    """

    def __init__(self, *, props=None, descriptions=None, object_types=(), identity=IDENTITY, security=None,
                 authorize_level=None, hook=None, memory_verify_mode=False):
        self.props = dict(props or {})
        self.descriptions = dict(descriptions or {})
        self.object_types = list(object_types)
        self.identity = identity
        self.security = security
        if authorize_level is not None:
            self.free_authorize = True
        self.authorize_level = authorize_level
        self.hook = hook
        self.memory_verify_mode = memory_verify_mode
        self.memory = {}
        self.requests = []
        self.close_calls = 0
        self.close_error = None
        self.bad_apdu = None
        self.tamper = None  # changes a response in place before the workflow sees it

    def services(self):
        return [r['service'] for r in self.requests]

    def of(self, service):
        return [r for r in self.requests if r['service'] == service]

    def close(self):
        self.close_calls += 1
        if self.close_error is not None:
            raise self.close_error

    async def exchange(self, request):
        self.requests.append(copy.deepcopy(request))
        data = self.hook(copy.deepcopy(request)) if self.hook else None
        if asyncio.iscoroutine(data):
            data = await data
        if data is None:
            data = self.answer(request)
        response = {**request, 'data': data}
        if request['service'] in wire.SUPPORTED:
            response['_apdu'] = self.apdu(request, data)
        if self.tamper is not None:
            self.tamper(response)
        return response

    def apdu(self, request, data):
        raw = wire.encode_request(request).hex()
        verify = request['service'] in wire.MEMORY_WRITES and self.memory_verify_mode
        if request['service'] in wire.MEMORY_WRITES and not verify:
            apdu = {'request_hex': raw, 'response_hex': None}
        else:
            apdu = {'request_hex': raw,
                    'response_hex': wire.encode_response(request, data, verify_mode=self.memory_verify_mode).hex()}
        return apdu if self.bad_apdu is None else self.bad_apdu(apdu)

    def answer(self, request):
        service = request['service']
        if service == 'Identity':
            return self.identity
        if service == 'Authorize':
            return bytes([self.authorize_level])
        if service == 'SecurityModeRead':
            return self.security if self.security is not None else bytes([0, 0, 0])
        if service == 'ObjectType':
            return self.object_type(request['object_index'])
        if service == 'Description':
            return self.descriptions[request['object_index'], request['property_id']]
        if service == 'ReadProperty':
            return self.read_property(request)
        if service in {'WriteProperty', 'LoadEvent'}:
            return self.write_property(request)
        if service.endswith('Read'):
            return bytes(self.memory.get(request['address'] + i, 0) for i in range(request['count']))
        if service.endswith('Write'):
            for i, value in enumerate(request['data']):
                self.memory[request['address'] + i] = value
            return request['data'] if self.memory_verify_mode else b''
        return b''

    def object_type(self, index):
        if index >= len(self.object_types):
            raise PropertyReadRefused('refused')
        return self.object_types[index].to_bytes(2, 'big')

    def width(self, key):
        raw = self.descriptions.get(key)
        return wire_width(raw[3] & 63) if raw is not None else 1

    def read_property(self, request):
        key = request['object_index'], request['property_id']
        if key not in self.props:
            raise PropertyReadRefused('refused')
        width, start, count = self.width(key), request['start_index'], request['count']
        if start == 0:
            return (len(self.props[key]) // width).to_bytes(2, 'big')
        return self.props[key][(start - 1) * width:(start - 1 + count) * width]

    def write_property(self, request):
        key = request['object_index'], request['property_id']
        data = request['data']
        if request['service'] == 'LoadEvent':
            state = bytes([STATE_OF_EVENT[data[0]]])
            self.props[key] = state
            return state
        width, start = self.width(key), request['start_index']
        old = bytearray(self.props.get(key, b''))
        old[(start - 1) * width:(start - 1) * width + len(data)] = data
        self.props[key] = bytes(old)
        return data


def wire_width(pdt):
    return PropertyDescriptionOf(pdt=pdt).width


TABLE, APP_REF, APP = 1, 3, 2  # address table (reference = object index), application program (reference, object index)


def standard_device(**changes):
    """Objects 0 (device), 1 (address table, reference 1) and 2 (application program, reference 3), all Loaded."""
    descriptions, props = {(0, 71): description(0, 71, pdt=4, max_count=8),
                           (0, 14): description(0, 14, pdt=51, writable=True)}, {
        (0, 71): bytes.fromhex('000000010003'), (0, 14): b'\x00'}
    for obj, kind, base in ((TABLE, 1, 0x1000), (APP, 3, 0x2000)):
        descriptions.update({(obj, 1): description(obj, 1, pdt=4),
                             (obj, 5): description(obj, 5, pdt=17, writable=True),
                             (obj, 7): description(obj, 7, pdt=20)})
        props.update({(obj, 1): kind.to_bytes(2, 'big'), (obj, 5): b'\x01', (obj, 7): base.to_bytes(4, 'big')})
    device = FakeAdapter(props=props, descriptions=descriptions, object_types=[0, 1, 3])
    for name, value in changes.items():
        setattr(device, name, value)
    return device


def add_second_program(device, contract_value):
    """Adds the second application program (type 4, reference 4, object index 3), Loaded."""
    device.object_types.append(4)
    device.props[0, 71] += b'\x00\x04'
    device.descriptions.update({(3, 1): description(3, 1, pdt=4), (3, 5): description(3, 5, pdt=17, writable=True),
                                (3, 7): description(3, 7, pdt=20)})
    device.props.update({(3, 1): b'\x00\x04', (3, 5): b'\x01', (3, 7): bytes.fromhex('00003000')})
    contract_value['types'][4] = 4
    contract_value['lsms'] = [*contract_value['lsms'], 4]
    for pid, pdt, width in ((1, 4, 2), (5, 17, 1), (7, 20, 4)):
        contract_value['properties'][4, pid] = {'pdt': pdt, 'width': width}


def states_hook(obj, states):
    """Answers the next reads of the load state of `obj` with the given states, then repeats the last one."""
    queue = list(states)

    def hook(request):
        if request['service'] == 'ReadProperty' and (request['object_index'], request['property_id']) == (obj, 5):
            return bytes([queue.pop(0) if len(queue) > 1 else queue[0]])
        return None
    return hook


def contract(**changes):
    """Verified profile contract: reference 0 device, 1 address table, 3 application; 1 and 3 are load machines."""
    value = {
        'master_data_sha256': MASTER,
        'types': {0: 0, 1: 1, 3: 3},
        'lsms': [1, 3],
        'properties': {(0, 14): {'pdt': 51, 'width': 1}, (0, 71): {'pdt': 4, 'width': 2}},
    }
    for ref in (1, 3):
        value['properties'].update({(ref, 1): {'pdt': 4, 'width': 2}, (ref, 5): {'pdt': 17, 'width': 1},
                                    (ref, 7): {'pdt': 20, 'width': 4}})
    value.update(changes)
    return value


def operation(index, name, attributes=None, **fields):
    """One load control. A load state event gets its planned `load_event`."""
    attributes = {key: str(value) for key, value in (attributes or {}).items()}
    op = {'index': index, 'operation': name, 'attributes': attributes}
    event = encode_load_event(name, attributes) if 'LsmIdx' in attributes else None
    if event is not None:
        op['load_event'] = event
    op.update(fields)
    return op


def standard_plan(data_hex='01020304'):
    """Connect, reload the application program with one relative transfer of the data, restart."""
    size = len(data_hex) // 2
    return [
        operation(0, 'LdCtrlConnect'),
        operation(1, 'LdCtrlUnload', {'LsmIdx': APP_REF}),
        operation(2, 'LdCtrlLoad', {'LsmIdx': APP_REF}),
        operation(3, 'LdCtrlRelSegment', {'LsmIdx': APP_REF, 'Size': size, 'Mode': 0, 'Fill': 0}),
        operation(4, 'LdCtrlWriteRelMem', {'ObjIdx': APP_REF, 'Offset': 0, 'Size': size},
                  image_bindings=[{'offset': 0, 'size': size, 'data_hex': data_hex}],
                  target={'kind': 'runtime_table_reference'}),
        operation(5, 'LdCtrlLoadCompleted', {'LsmIdx': APP_REF}),
        operation(6, 'LdCtrlRestart'),
    ]


def load_plan(operations, **changes):
    plan = {'operations': list(operations), 'blockers': [], 'resource_binding_complete': True,
            'instruction_graph_complete': True, 'mode': 'full', 'absolute_transfers': []}
    plan.update(changes)
    return plan


def image(operations=(), **changes):
    """The unchanged restore image of the Schneider 1.1.7 fixture that the context-free route accepts."""
    value = {'version': IMAGE_VERSION, 'address': '1.1.7', 'sha256': 'ab' * 32,
             'source_snapshot': {'mask': '0x07B0', 'program': {'manufacturer': 100, 'number': 6209, 'version': 16}},
             'parameters': {}, 'changes': {}, 'bound_load_plan': load_plan(operations)}
    value.update(changes)
    return value


def workflow(adapter=None, *, operations=(), timeout=.5, contract_value=None, **options):
    """A workflow over the fake adapter. Preflight has not run."""
    adapter = adapter if adapter is not None else standard_device()
    options.setdefault('wait_policy', FAST)
    image_value = options.pop('image_value', None) or image(operations)
    contract_value = contract() if contract_value is None else contract_value
    return DownloadWorkflow(image_value, adapter, timeout, contract=contract_value, **options)


def connected(adapter=None, **options):
    """A workflow with a discovered session: descriptions, object mapping and the PID 7 observations."""
    flow = workflow(adapter, **options)
    run(flow.discover())
    return flow


class FakeClock:
    """Stands in for `asyncio` in `wait_state`: sleeping advances a counter, nothing waits."""

    def __init__(self):
        self.now = 0.0
        self.sleeps = []
        self.timeouts = []

    def get_running_loop(self):
        return self

    def time(self):
        return self.now

    async def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds

    @asynccontextmanager
    async def timeout(self, seconds):
        self.timeouts.append(seconds)
        yield


class FakeContext:
    """An archive context of an offline execution (System 7 style) with recorded calls."""
    memory_mapped = False
    device_control = True
    native_profile_kind = 'fake'
    coupled_lsms = None
    event_state = b'\x02'  # the load state that an event reports

    def __init__(self, *, states=None, **changes):
        self.states = dict(states or {})
        self.calls, self.flows = [], []  # `flows` holds the workflow that each call received
        self.identity = IDENTITY
        for name, value in changes.items():
            setattr(self, name, value)

    def validate(self, image_value, adapter, contract_value):
        self.calls.append('validate')
        return self.identity

    async def state(self, flow, obj):
        self.flows.append(flow)
        self.calls.append(('state', obj))
        return self.states.get(obj, b'\x01')

    async def event(self, flow, op):
        self.flows.append(flow)
        self.calls.append(('event', op['index']))
        return self.event_state

    async def load_data(self, flow, index):
        self.flows.append(flow)
        self.calls.append(('load_data', index))
