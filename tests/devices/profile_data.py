"""Synthetic data for the profile tests: project data with switch objects, device profile files and objects.

Nothing here reads a real project or the master data store. Projects and files are built in memory or in `tmp_path`.
"""
import copy
import hashlib
from datetime import datetime, timedelta, timezone

from configuration.activation_xml import choose, obj, otherwise, rid, selectors, when
from configuration.conftest import APP, application_xml
from knxplain.devices.keys import profile_name
from knxplain.products.application import Application
from knxplain.projects.model import ProjectModel
from knxplain.transport.monitor import BusEvent
from xml.etree import ElementTree

# ---- project data for the switch controls ------------------------------------------------------------------------

EPOCH = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
SWITCH_DPT = {'main': 1, 'sub': 1}
STATUS_DPT = {'main': 1, 'sub': 11}


def hex_id(number):
    """A permanent device ID: 32 lowercase hex characters."""
    return f'{number:032x}'


def object_flags(*, write=False, transmit=False, communication=True):
    return {'read': False, 'write': write, 'communication': communication, 'update': False, 'read_on_init': False,
            'transmit': transmit}


class RawProject:
    """Builds the project data that `ProjectModel` takes. The group address records follow the links of the objects."""

    def __init__(self):
        self.devices, self.objects, self.groups = {}, {}, {}

    def device(self, number, *, address=None, name='Actor', hardware='Switch Actuator'):
        identifier = hex_id(number)
        self.devices[identifier] = {
            'device_id': identifier, 'profile_name': f'acme_a_{identifier}',
            'individual_address': address or f'1.1.{number}',
            'name': name, 'hardware_name': hardware, 'manufacturer_name': 'Acme', 'order_number': 'A',
            'application': 'M-0001_A-0001', 'communication_object_ids': []}
        return identifier

    def object(self, device, local, number, text, function, dpt=SWITCH_DPT, *, write=False, transmit=False,
               links=(), communication=True):
        object_id = f'{device}/{local}'
        self.objects[object_id] = {
            'device_id': device, 'number': number, 'text': text, 'function_text': function,
            'dpts': [dpt] if dpt else [], 'flags': object_flags(write=write, transmit=transmit,
                                                                communication=communication),
            'group_address_links': list(links)}
        self.devices[device]['communication_object_ids'].append(object_id)
        return object_id

    def switch(self, device, local, number, text='Channel A', function='Switch', links=(), **kwargs):
        """A receiving object with the switch type."""
        return self.object(device, local, number, text, function, write=True, links=links, **kwargs)

    def status(self, device, local, number, text='Channel A', function='Status', links=(), **kwargs):
        """A sending object with the status type."""
        return self.object(device, local, number, text, function, STATUS_DPT, transmit=True, links=links, **kwargs)

    def group(self, address, name=None, dpt=SWITCH_DPT, data_secure=False):
        record = {'name': name or f'Group {address}', 'dpt': dpt}
        self.groups[address] = {**record, 'data_secure': True} if data_secure else record

    def raw(self):
        groups = {}
        for address, record in self.groups.items():
            groups[address] = {**record, 'communication_object_ids': []}
        for object_id, record in self.objects.items():
            for address in record['group_address_links']:
                group = groups.setdefault(address, {'name': f'Group {address}', 'dpt': SWITCH_DPT,
                                                    'communication_object_ids': []})
                group['communication_object_ids'].append(object_id)
        for group in groups.values():
            if group['dpt'] is None:
                del group['dpt']
        return {'info': {'name': 'Test'}, 'devices': copy.deepcopy(self.devices),
                'communication_objects': copy.deepcopy(self.objects), 'group_addresses': groups,
                'locations': {}, 'group_ranges': {}, 'topology': {}}

    def model(self):
        return ProjectModel(self.raw())


def channel_project(*, switch_links=('1/1/1',), status_links=('1/5/1',), switch_function='Switch'):
    """One actuator `A` (1.1.1) with the channel `Channel A`: a switch object and a status object."""
    project = RawProject()
    device = project.device(1, address='1.1.1')
    project.switch(device, 'O-1', 1, links=switch_links, function=switch_function)
    project.status(device, 'O-2', 2, links=status_links)
    return project, device


def bus_event(*, value=1, source='1.1.1', destination='1/5/1', timestamp=None, service='GroupValueWrite', raw=None):
    return BusEvent(timestamp=timestamp or EPOCH + timedelta(seconds=10), source=source, destination=destination,
                    service=service, raw=raw if raw is not None else f'0x{value:02x}', value=str(bool(value)),
                    unit=None)


class FakeBus:
    """A bus monitor that records the group writes and reads and calls `on_write` or `on_read` while they run."""

    def __init__(self, *, connected=True, epoch=EPOCH):
        self.connected, self.connection_epoch = connected, epoch
        self.writes, self.reads = [], []
        self.on_write = self.on_read = None
        self.error = None

    async def write_switch(self, address, value):
        self.writes.append((address, value))
        if self.on_write:
            self.on_write()
        if self.error:
            raise self.error

    async def read_group(self, address):
        self.reads.append(address)
        if self.on_read:
            self.on_read()


class FixedClock:
    """A replacement for the `time` module of `controls`: `monotonic` returns the value that a test sets."""

    def __init__(self, now=1000.0):
        self.now = now

    def monotonic(self):
        return self.now


# ---- applications with objects ------------------------------------------------------------------------------------

def object_app(attributes=None, *, objects=(1, 2, 3), static=None, dynamic=None, unnumbered=(), **parts):
    """An application with the given group objects. `attributes` is {number: 'XML attributes of its ComObject'}.

    Without `static` and `dynamic` the application has one selector (parameter 1, default 1): object 1 is always
    active, object 2 for the value 1 and object 3 for the value 2. The objects in `unnumbered` lose their number.
    """
    if static is None:
        static = selectors(1, values={1: '1'})
        dynamic = obj(1) + choose(1, when('1', obj(2)), when('2', obj(3)), otherwise())
    xml = application_xml(objects=objects, static=static, dynamic=dynamic or '', **parts)
    for number, text in (attributes or {}).items():
        xml = xml.replace(f'<ComObject Id="{APP}_O-{number}" ', f'<ComObject Id="{APP}_O-{number}" {text} ', 1)
    for number in unnumbered:
        xml = xml.replace(f'Number="{number}" ', '', 1)
    return Application(ElementTree.fromstring(xml))


SELECTOR = rid(1)


def device_raw(app, identifier, locals_, *, links=None, flags=None):
    """Project data with one device whose objects are the named local keys of `app` ('O-2_R-1').

    `links` is {local key: [group addresses]}, `flags` {local key: flag dict}."""
    from knxplain.devices.objects import object_entry
    entries = {}
    for local in locals_:
        entry = object_entry(identifier, app.object_ref(f'{app.id}_{local}'), (links or {}).get(local))
        if flags and local in flags:
            entry['flags'] = flags[local]
        entries[f'{identifier}/{local}'] = entry
    return {'devices': {identifier: {'communication_object_ids': list(entries)}},
            'communication_objects': entries, 'group_addresses': {}}


# ---- device profile files -----------------------------------------------------------------------------------------

ADDRESS = '1.1.7'
FACTS = {'manufacturer_name': 'Acme', 'hardware_name': 'Switch 4', 'order_number': 'SW-4',
         'application': APP, 'knx_serial_number': '0083:0000AB12'}


def device(number=7, **facts):
    """A project device record with its permanent identity and facts."""
    identifier = hex_id(number)
    record = {'device_id': identifier, 'individual_address': f'1.1.{number}', **{**FACTS, **facts}}
    record['profile_name'] = profile_name(record, identifier)
    return record


def reading_record(record, snapshot):
    """A stored reading of `device` (format knxplain-device-reading)."""
    return {'format': 'knxplain-device-reading', 'version': 2, 'device_id': record['device_id'],
            'profile_name': record['profile_name'], 'snapshot': copy.deepcopy(snapshot)}


def sha(data):
    return hashlib.sha256(data).hexdigest()
