"""A small world for the configuration service: product folder, project data, stored readings and the service.

The product has two parameters (Mode, Delay) and two objects. Mode 0 activates object 1, Mode 1 shows Delay and
activates object 2. The mask is MV-0705, which proves the application state by the load state of the application
object, so a reading needs no family state resource. Both parameters live in the one product segment at 0x100.
"""
import hashlib
import json
import zipfile
from pathlib import Path

from configuration.activation_xml import choose, obj, parameter, reference, rr, static_of, memory, when
from configuration.conftest import APP, SEGMENT, application_xml
from knxplain.configuration.service import ConfigurationDraft
from knxplain.devices.profile_store import DeviceProfileStore
from knxplain.devices.keys import profile_name
from knxplain.projects.model import ProjectModel

MODE, DELAY, DOWNLOAD = f'{APP}_R-1', f'{APP}_R-2', f'{APP}_R-3'
LOOSE = DOWNLOAD
DEVICE, OTHER = 'a' * 32, 'b' * 32
ADDRESS, OTHER_ADDRESS = '1.1.4', '1.1.5'
PROGRAM = 'ApplicationNumber="176" ApplicationVersion="50"'
ALL_FLAGS = ('communication', 'read', 'write', 'transmit', 'update', 'read_on_init')


def product_xml(program=PROGRAM, selector=False, loose=False, extra=''):
    """The product. With `selector` it holds a download option (a load procedure that depends on parameter 3, which
    has no device memory). With `loose` (a type name from `TYPES`, or True for the enumeration) parameter 3 is a plain
    parameter without device memory. `extra` is appended to
    the Static element."""
    parameters = [parameter(1, 'B', 0, memory(0), Text='Mode'), parameter(2, 'U8', 5, memory(1), Text='Delay')]
    references = [reference(1), reference(2)]
    load = ''
    kind = 'B' if selector or loose is True else loose
    if kind:
        parameters.append(parameter(3, kind, 0 if kind == 'B' else 'abc', Text='Option'))
        references.append(reference(3))
    if selector:
        load = f'<LoadProcedures><choose ParamRefId="{DOWNLOAD}"><when test="0"/></choose></LoadProcedures>'
    static = static_of(['B', 'U8'] + ([kind] if kind not in (None, False, 'B', 'U8') else []), parameters, references)
    dynamic = rr(1) + choose(1, when('0', obj(1)), when('1', rr(2), obj(2))) + (rr(3) if kind else '')
    return application_xml('MV-0705', (1, 2), static=static + load + extra, dynamic=dynamic, program=program)


def write_product(folder, name='product.knxprod', xml=None, application=APP):
    """A product database with one application. Returns the path."""
    path = Path(folder) / name
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr(f'M-0083/{application}.xml', xml or product_xml())
    return path


def device_row(device_id, address, **changes):
    row = {'device_id': device_id, 'individual_address': address, 'name': f'Actuator {address}',
           'profile_name': profile_name({'manufacturer_name': 'MDT', 'order_number': 'AKK'}, device_id),
           'manufacturer_name': 'MDT', 'hardware_name': 'Switch actuator', 'order_number': 'AKK',
           'application': APP, 'communication_object_ids': [f'{device_id}/O-1_R-1', f'{device_id}/O-2_R-1']}
    row.update(changes)
    return row


def object_row(device_id, number, links=(), **flags):
    on = {name: name in ('communication', 'write') for name in ALL_FLAGS}
    on.update(flags)
    return {'name': f'Object {number}', 'number': number, 'text': f'Object {number}', 'function_text': 'Switch',
            'device_id': device_id, 'dpts': [], 'object_size': '1 Bit', 'flags': on,
            'group_address_links': list(links)}


def project_raw(devices=(DEVICE,), links=(('1/1/1', 1),)):
    """A project of actuators 1.1.4, 1.1.5, ... with the group address links `links` ((address, object number)) on the
    first device."""
    raw = {'info': {'name': 'House'}, 'devices': {}, 'communication_objects': {}, 'group_addresses': {},
           'locations': {}, 'group_ranges': {}}
    for index, device_id in enumerate(devices):
        raw['devices'][device_id] = device_row(device_id, f'1.1.{4 + index}')
        for number in (1, 2):
            raw['communication_objects'][f'{device_id}/O-{number}_R-1'] = object_row(device_id, number)
    for address, number in links:
        object_id = f'{devices[0]}/O-{number}_R-1'
        raw['communication_objects'][object_id]['group_address_links'].append(address)
        group = raw['group_addresses'].setdefault(address, {'name': address, 'dpt': None,
                                                            'communication_object_ids': []})
        group['communication_object_ids'].append(object_id)
    return raw


def snapshot(product, *, mode=1, delay=9, address=ADDRESS, links=None, finished='2026-11-06T22:48:22+00:00'):
    """A complete read of the product segment. `links` ([[number, group address], ...]) adds a table capture."""
    data = bytearray(256)
    data[0], data[1] = mode, delay
    result = {
        'address': address, 'application': APP, 'source_sha256': hashlib.sha256(Path(product).read_bytes()).hexdigest(),
        'complete': True, 'written': False, 'application_load_state_before': '01',
        'application_load_state_after': '01', 'mask': '0x0705',
        'program': {'manufacturer': 0x83, 'number': 176, 'version': 50}, 'finished': finished,
        'audit': [{'type': 'MemoryExtendedRead', 'address': 0x100, 'count': 250},
                  {'type': 'MemoryExtendedRead', 'address': 0x100 + 250, 'count': 6}],
        'segments': [{'id': SEGMENT, 'address': 256, 'size': 256, 'data_hex': bytes(data).hex(),
                      'sha256': hashlib.sha256(bytes(data)).hexdigest()}]}
    if links is not None:
        result['tables'] = {'links': links}
    return result


class World:
    """Project data, a product folder, a profile folder and the service on them."""

    def __init__(self, tmp_path, devices=(DEVICE,), links=(('1/1/1', 1),), **options):
        self.tmp_path = Path(tmp_path)
        self.folder = self.tmp_path / 'products'
        self.folder.mkdir(parents=True)
        self.product = write_product(self.folder)
        self.path = self.tmp_path / 'configuration-draft.json'
        self.profiles = self.tmp_path / 'device-profiles'
        self.store = DeviceProfileStore(self.profiles)
        self.stale = False
        self.source = None
        self.effective = None
        self.use(project_raw(devices, links))
        self.options = options
        self.draft = self.restart()

    def use(self, raw):
        """Replace the project data the service sees."""
        self.raw = raw
        self.model = ProjectModel(raw)

    def device(self, device_id=DEVICE):
        return self.model.device_configuration_identity(device_id)

    def read(self, device_id=DEVICE, **options):
        """Store a reading of the device in its profile, as a bus read does."""
        device = self.device(device_id)
        shot = snapshot(self.product, address=device['individual_address'], **options)
        record = {'format': 'knxplain-device-reading', 'version': 2, 'device_id': device_id,
                  'profile_name': device['profile_name'], 'snapshot': shot}
        self.store.write_reading(device, record)
        return record

    def fingerprint(self, device_id=DEVICE):
        return self.draft.describe(device_id)['fingerprint']

    def restart(self):
        """A new service on the same files, as after a restart. It becomes `draft`."""
        self.draft = ConfigurationDraft(lambda: self.model, [self.folder], self.path,
                                        effective_model=lambda: self.effective or self.model,
                                        project_application_source=lambda address: self.source,
                                        rewrite_stale_links=lambda: self.stale, **self.options)
        return self.draft

    def preset(self, entries):
        """Write a draft file with `entries` ({device id: entry}) and start the service on it."""
        self.path.write_text(json.dumps({'format': 'knxplain-configuration-draft', 'version': 2, 'devices': entries}))
        return self.restart()

    def stored(self):
        return json.loads(self.path.read_text())


def linked(raw, number, address, device_id=DEVICE):
    """A copy of the project data with object `number` of the device linked to the group address."""
    raw = json.loads(json.dumps(raw))
    object_id = f'{device_id}/O-{number}_R-1'
    raw['communication_objects'][object_id]['group_address_links'].append(address)
    group = raw['group_addresses'].setdefault(address, {'name': address, 'dpt': None, 'communication_object_ids': []})
    group['communication_object_ids'].append(object_id)
    return raw
