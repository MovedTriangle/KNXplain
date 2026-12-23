"""A web context with a project in `tmp_path`, a local bus fake and recording job services for the bus route tests."""
import re
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from knxplain import i18n
from knxplain.projects.model import ProjectModel
from knxplain.projects.storage import ProjectStore
from knxplain.storage import locks
from knxplain.web.context import WebContext

# Only a name in the released test network. Nothing opens a socket: the bus and the probe are fakes.
GATEWAY = '10.10.255.250'
ACTUATOR, SENSOR, DUMMY = 'a' * 32, 'b' * 32, 'd' * 32
UNKNOWN = 'e' * 32
FOREIGN = {'origin': 'http://evil.example'}
CROSS_SITE = {'sec-fetch-site': 'cross-site'}
SAME_ORIGIN = {'origin': 'http://testserver', 'sec-fetch-site': 'same-origin'}
FLAGS = ('communication', 'read', 'write', 'transmit', 'update', 'read_on_init')


def _object(device, number, text, function, dpt, links, *on):
    return {'name': text, 'number': number, 'text': text, 'function_text': function, 'device_id': device,
            'dpts': [{'main': dpt[0], 'sub': dpt[1]}], 'object_size': '1 Bit',
            'flags': {name: name == 'communication' or name in on for name in FLAGS},
            'group_address_links': list(links)}


def _device(device_id, address, name, hardware, objects):
    return {'device_id': device_id, 'individual_address': address, 'name': name, 'profile_name': f'mdt_akk_{device_id}',
            'manufacturer_name': 'MDT', 'hardware_name': hardware, 'order_number': 'AKK',
            'communication_object_ids': objects}


def project_raw():
    """An actuator with one switch channel and its status, a push button and a dummy device."""
    switch, status, button = f'{ACTUATOR}/O-1', f'{ACTUATOR}/O-2', f'{SENSOR}/O-1'
    groups = {address: {'name': name, 'dpt': {'main': main, 'sub': sub}, 'communication_object_ids': list(members)}
              for address, name, main, sub, members in (
                  ('1/1/1', 'Light', 1, 1, (switch, button)), ('1/1/2', 'Light status', 1, 1, (status,)),
                  ('1/1/3', 'Secure', 1, 1, ()), ('1/1/4', 'Value', 5, 1, ()), ('1/1/5', '', 1, 1, ()))}
    groups['1/1/3']['data_secure'] = True
    return {
        'info': {'name': 'House'},
        'devices': {
            ACTUATOR: _device(ACTUATOR, '1.1.4', 'Actuator', 'Switch actuator', [switch, status]),
            SENSOR: _device(SENSOR, '1.1.5', 'Button', 'Push button', [button]),
            DUMMY: _device(DUMMY, '0.0.1', 'Home server', 'Dummy', []),
        },
        'communication_objects': {
            switch: _object(ACTUATOR, 1, 'Channel A', 'Switch', (1, 1), ['1/1/1'], 'write'),
            status: _object(ACTUATOR, 2, 'Channel A', 'State', (1, 1), ['1/1/2'], 'transmit'),
            button: _object(SENSOR, 1, 'Button 1', 'Switch', (1, 1), ['1/1/1'], 'transmit'),
        },
        'group_addresses': groups, 'group_ranges': {},
        'locations': {name: {'identifier': identifier, 'type': 'Room', 'devices': list(devices), 'spaces': {}}
                      for name, identifier, devices in (('Office', 'room-1', (ACTUATOR,)), ('Hall', 'room-2', ()))},
    }


class FakeManagement:
    """A device management that never answers. `connections` names every address a route asked for."""

    def __init__(self):
        self.connections = []

    def connection(self, address):
        self.connections.append(str(address))
        raise TimeoutError('no answer')


class FakeBus:
    """A connected monitor. Every telegram it would send is only recorded."""

    def __init__(self, host=GATEWAY):
        self.connected = True
        self.connection_epoch = datetime.now(timezone.utc) - timedelta(minutes=1)
        self.gateway_endpoint = {'host': host}
        self.management = FakeManagement()
        self.writes, self.reads = [], []
        self.error = None

    async def write_switch(self, address, value):
        if self.error:
            raise self.error
        self.writes.append((address, value))

    async def read_group(self, address):
        if self.error:
            raise self.error
        self.reads.append(address)

    def set_group_address_dpts(self, mapping):
        pass


def user_text(detail):
    """True for a text with a German catalogue entry. An answer holds plain JSON, so the English source (with its
    placeholders filled) is looked up again."""
    for source in i18n.catalog('de'):
        literal = re.split(r'\{\w*\}', source)
        if sum(map(len, literal)) >= 10 and re.fullmatch('.*'.join(map(re.escape, literal)), detail, re.S):
            return True
    return False


def refusal(answer, status):
    """The route refused with `status` and a text for the user. Returns the text."""
    assert answer.status_code == status, answer.text
    assert user_text(answer.json()['detail']), answer.json()
    return answer.json()['detail']


def bus_lock_is_held():
    """True while somebody holds the process lock of the bus (the file in `tmp_path`)."""
    try:
        with locks.exclusive_reader():
            return False
    except BlockingIOError:
        return True


class FakeService:
    """A job service that records each call. `result` and `error` set the answer of the next calls."""

    def __init__(self):
        self.calls, self.open_jobs = [], []
        self.busy = self.batch_running = False
        self.result, self.error = {'ok': True}, None
        self.lock_held, self.edit_locked = [], []
        self.edit_lock = None

    def jobs(self):
        return list(self.open_jobs)

    def pending(self):
        return list(self.open_jobs)

    def record(self, name, *args, **kwargs):
        self.calls.append((name, args, kwargs))
        self.edit_locked.append(bool(self.edit_lock and self.edit_lock.locked()))
        if self.error:
            raise self.error
        return self.result

    async def record_async(self, name, *args):
        self.lock_held.append(bus_lock_is_held())
        return self.record(name, *args)

    def names(self):
        return [call[0] for call in self.calls]


class FakeCommissioning(FakeService):
    def __init__(self, bus_of=lambda: None):
        super().__init__()
        self.couplers, self.connected_bus = set(), bus_of
        self.review = {'mode': 'simulation'}

    def capabilities(self):
        return self.record('capabilities')

    def is_coupler(self, address):
        return address in self.couplers

    def prepare(self, *args):
        return self.record('prepare', *args)

    def prepare_coupler(self, *args, **kwargs):
        return self.record('prepare_coupler', *args, **kwargs)

    def prepare_rollback(self, *args):
        return self.record('prepare_rollback', *args)

    def prepare_new_device(self, *args, **kwargs):
        return self.record('prepare_new_device', *args, **kwargs)

    def consume(self, *args):
        self.record('consume', *args)
        return self.review

    async def run(self, review):
        return await self.record_async('run', review)

    async def recover(self, job_id):
        return await self.record_async('recover', job_id)

    async def read_coupler_inputs(self, *args):
        return await self.record_async('read_coupler_inputs', *args)

    async def query_factory(self):
        return await self.record_async('query_factory')

    async def detect_programming(self):
        return await self.record_async('detect_programming')


class FakeProgramming(FakeService):
    def capabilities(self):
        return self.record('capabilities')

    def report(self, *args):
        return self.record('report', *args)

    def batch_report(self, *args):
        return self.record('batch_report', *args)

    def prepare(self, *args, **kwargs):
        return self.record('prepare', *args, **kwargs)

    def prepare_batch(self, *args):
        return self.record('prepare_batch', *args)

    def start(self, *args):
        return self.record('start', *args)

    def start_batch(self, *args):
        return self.record('start_batch', *args)

    def recover(self, *args):
        return self.record('recover', *args)


def rig(tmp_path, *registers, editable=True, gateway=None, bus=None, raw=None):
    """The context with a fake bus start and an app with only the routes of `registers`.

    `gateway` is the configured host without a connection: the first bus action calls the fake start, which connects
    `rig.next_bus`. `bus` is a connection that already stands."""
    raw = raw or project_raw()
    store = ProjectStore.create(tmp_path / 'project.json', raw, 'House') if editable else None
    started = []
    holder = SimpleNamespace(next_bus=None)

    async def start_bus(stack, host, ctx, hub, state, controls):
        started.append(host)
        state['bus'] = holder.next_bus

    web = WebContext.create(
        model=None if store else ProjectModel(raw), gateway_ip=gateway or (bus and bus.gateway_endpoint['host']),
        draft_path=tmp_path / 'draft.json', scan_path=None, products=None, discovery_path=None, store=store,
        configuration_path=tmp_path / 'configuration-draft.json', profiles_directory=None,
        project_application_source=None, start_bus=start_bus)
    web.state['bus'] = bus
    app = FastAPI()
    for register in registers:
        register(app, web)

    def files():
        """Project file and drafts as they are on disk."""
        return {path.name: path.read_bytes() for path in sorted(tmp_path.glob('*.json'))}

    holder.web, holder.app, holder.client, holder.bus = web, app, TestClient(app), bus
    holder.started, holder.files, holder.before = started, files, files()
    return holder


def with_fakes(built):
    """Replace the job services by recorders. The guards of the context stay the real ones."""
    built.commissioning = built.web.commissioning = FakeCommissioning(built.web.connected_bus)
    built.programming = built.web.programming = FakeProgramming()
    built.commissioning.edit_lock = built.programming.edit_lock = built.web.edit_lock
    return built
