"""Synthetic data for the tests of the parameter modules of `projects/`: flag projects, dummy projects, adoption
projects, product files and a fake `ConfigurationDraft`.

Nothing here reads a real project, the folder `projects/` of the checkout or the master data store. Projects and
product files are built in memory or in `tmp_path`.
"""
import copy

from configuration.activation_xml import choose
from configuration.conftest import APP, NS, application_xml
from knxplain.devices.keys import profile_name
from knxplain.products.application import Application
from knxplain.projects.format import META_KEY
from knxplain.projects.model import ProjectModel
from xml.etree import ElementTree

FLAG_NAMES = ('communication', 'read', 'write', 'transmit', 'update', 'read_on_init')
CHANGES = 'communication_flag_changes'


def hex_id(number):
    """A permanent device or function id: 32 lowercase hex characters."""
    return f'{number:032x}'


def flags(*on):
    """The six communication flags with the named ones on."""
    return {name: name in on for name in FLAG_NAMES}


# ---- flag projects ------------------------------------------------------------------------------------------------

DEVICE_A, DEVICE_B = hex_id(1), hex_id(2)


def flag_project(*, settings=None, links=None):
    """Two devices. DEVICE_A has the objects O-1 (number 1) and O-2 (number 2), DEVICE_B has O-1 (number 1).
    `settings` is the project settings of the metadata, `links` {object id: [group addresses]}."""
    links = links or {}

    def entry(owner, number):
        object_id = f'{owner}/O-{number}'
        return object_id, {'number': number, 'flags': flags('communication', 'read'),
                           'group_address_links': list(links.get(object_id, ['1/1/1']))}

    objects = dict([entry(DEVICE_A, 1), entry(DEVICE_A, 2), entry(DEVICE_B, 1)])
    raw = {'devices': {DEVICE_A: {'communication_object_ids': [f'{DEVICE_A}/O-1', f'{DEVICE_A}/O-2']},
                       DEVICE_B: {'communication_object_ids': [f'{DEVICE_B}/O-1']}},
           'communication_objects': objects}
    if settings is not None:
        raw[META_KEY] = {'settings': copy.deepcopy(settings)}
    return raw


def with_flags(raw, object_id, **on):
    """A copy of `raw` in which the object has exactly the named flags on."""
    new = copy.deepcopy(raw)
    new['communication_objects'][object_id]['flags'] = flags(*[name for name, value in on.items() if value])
    return new


# ---- dummy and adoption projects ----------------------------------------------------------------------------------

def location(identifier, kind, *, devices=(), spaces=None):
    return {'identifier': identifier, 'type': kind, 'devices': list(devices), 'spaces': spaces or {}}


def device_record(device_id, address, name, hardware='Switch Actuator', *, objects=(), **more):
    record = {'device_id': device_id, 'individual_address': address, 'name': name, 'manufacturer_name': 'Acme',
              'hardware_name': hardware, 'order_number': 'A1', 'communication_object_ids': list(objects)}
    record['profile_name'] = profile_name(record, device_id)
    return {**record, **more}


def object_record(owner, number, text, *, dpt=None, write=False, transmit=False, read=False, links=(),
                  communication=True):
    return {'number': number, 'text': text, 'function_text': '', 'dpts': [dpt] if dpt else [],
            'flags': {'read': read, 'write': write, 'communication': communication, 'update': False,
                      'read_on_init': False, 'transmit': transmit},
            'device_id': owner, 'group_address_links': list(links)}


def project_raw(devices=(), objects=None, groups=None, *, locations=None, units=None):
    """Project data of the given device records, object records {id: record} and group addresses {address: record}."""
    raw = {'info': {'name': 'House'}, 'devices': {d['device_id']: d for d in devices},
           'communication_objects': objects or {}, 'group_addresses': groups or {}, 'locations': locations or {},
           'group_ranges': {}}
    if units is not None:
        raw['function_units'] = units
    return raw


def group_record(name, linked=(), dpt=None):
    record = {'name': name, 'communication_object_ids': list(linked)}
    if dpt is not None:
        record['dpt'] = dpt
    return record


DUMMY, REAL = hex_id(0x10), hex_id(0x11)
SWITCH, TEMPERATURE = {'main': 1, 'sub': 1}, {'main': 9, 'sub': 1}


def dummy_project(*, units=None):
    """A dummy device (0.0.1, in the room Kitchen) with the objects O-1 (switch, receives, group 1/1/1) and O-3
    (temperature, sends, group 1/1/2), and a real actuator (1.1.1) with O-1 on group 1/1/1. Rooms: Kitchen and Hall."""
    kitchen, hall = location('r-kitchen', 'Room', devices=[DUMMY]), location('r-hall', 'Room')
    locations = {'House': location('b-house', 'Building', spaces={'Ground': location('f-ground', 'Floor', spaces={
        'Kitchen': kitchen, 'Hall': hall})})}
    devices = [device_record(DUMMY, '0.0.1', 'Home Assistant', 'Dummy', objects=[f'{DUMMY}/O-1', f'{DUMMY}/O-3'],
                             manufacturer_name='KNXplain', order_number='Dummy'),
               device_record(REAL, '1.1.1', 'Actuator', 'Switch Actuator', objects=[f'{REAL}/O-1'])]
    objects = {f'{DUMMY}/O-1': object_record(DUMMY, 1, 'Light', dpt=SWITCH, write=True, links=['1/1/1']),
               f'{DUMMY}/O-3': object_record(DUMMY, 3, 'Temperature', dpt=TEMPERATURE, transmit=True,
                                             links=['1/1/2']),
               f'{REAL}/O-1': object_record(REAL, 1, 'Switch', dpt=SWITCH, write=True, links=['1/1/1'])}
    groups = {'1/1/1': group_record('Light', [f'{DUMMY}/O-1', f'{REAL}/O-1'], SWITCH),
              '1/1/2': group_record('Temperature', [f'{DUMMY}/O-3'], TEMPERATURE)}
    return project_raw(devices, objects, groups, locations=locations, units=units)


# ---- adoption plants ------------------------------------------------------------------------------------------------

ROOMS = {'r-kitchen': 'Kitchen', 'r-hall': 'Hall', 'r-stairs': 'Stairs'}  # Room, Corridor, Stairway of the floor Ground
ROOM_KINDS = {'r-kitchen': 'Room', 'r-hall': 'Corridor', 'r-stairs': 'Stairway'}
DIMMER = {'main': 5, 'sub': 1}
SHUTTER_MOVE = {'main': 1, 'sub': 8}


class Plant:
    """Project data with actuators, buttons, group addresses and a building, built step by step for the adoption tests.

    The building is House (Building) > Ground (Floor) > Kitchen (Room), Hall (Corridor), Stairs (Stairway), and the
    floor Upper. A device can stand in any of these spaces (`room` is the identifier of the space)."""

    def __init__(self):
        self.devices, self.objects, self.groups, self.places = {}, {}, {}, {}
        self.next_device = 0x20

    def device(self, name, hardware, room=None):
        identifier = hex_id(self.next_device)
        self.next_device += 1
        self.devices[identifier] = device_record(identifier, f'1.1.{self.next_device - 0x20}', name, hardware)
        if room:
            self.places[identifier] = room
        return identifier

    def actuator(self, name='Actuator', hardware='Switch Actuator', room=None):
        return self.device(name, hardware, room)

    def button(self, name='Button', room=None):
        return self.device(name, 'Push Button', room)

    def object(self, device, number, text, *, write=False, transmit=False, dpt=SWITCH, communication=True):
        """A group object. `dpt` is a dict or None (no declared type)."""
        object_id = f'{device}/O-{number}'
        self.objects[object_id] = object_record(device, number, text, dpt=dpt, write=write, transmit=transmit,
                                                communication=communication)
        self.devices[device]['communication_object_ids'].append(object_id)
        return object_id

    def group(self, address, objects, dpt=SWITCH, name=None):
        """A group address with the datapoint type `dpt` (dict or None) and the objects that it links."""
        self.groups[address] = group_record(name or f'Group {address}', objects, dpt)
        for object_id in objects:
            self.objects[object_id]['group_address_links'].append(address)

    def link(self, address, *objects):
        """Link more objects to a group address that exists already."""
        for object_id in objects:
            self.groups[address]['communication_object_ids'].append(object_id)
            self.objects[object_id]['group_address_links'].append(address)

    def channel(self, actuator, button, address, status_address, number=1, text='Channel A', dpt=SWITCH):
        """A switch channel: the actuator receives on `address` from the button and reports on `status_address`."""
        command = self.object(actuator, number * 2 - 1, text, write=True, dpt=dpt)
        report = self.object(actuator, number * 2, text, transmit=True, dpt=dpt)
        press = self.object(button, number * 2 - 1, f'Key {number}', transmit=True, dpt=dpt)
        lamp = self.object(button, number * 2, f'Lamp {number}', write=True, dpt=dpt)
        self.group(address, [command, press], dpt)
        self.group(status_address, [report, lamp], dpt)
        return command, report

    def locations(self):
        def space(identifier, kind, spaces=None):
            return location(identifier, kind, devices=[d for d, room in self.places.items() if room == identifier],
                            spaces=spaces)

        rooms = {name: space(identifier, ROOM_KINDS[identifier]) for identifier, name in ROOMS.items()}
        return {'House': space('b-house', 'Building', {'Ground': space('f-ground', 'Floor', rooms),
                                                       'Upper': space('f-upper', 'Floor')})}

    def raw(self):
        return project_raw(list(copy.deepcopy(self.devices).values()), copy.deepcopy(self.objects),
                           copy.deepcopy(self.groups), locations=self.locations())

    def model(self):
        return ProjectModel(self.raw())


# ---- applications with parameters, channels and objects ------------------------------------------------------------

_TYPES = {
    'E3': (f'<ParameterType Id="{APP}_PT-E3"><TypeRestriction Base="Value" SizeInBit="8"><Enumeration Text="off" '
           'Value="0"/><Enumeration Text="dimmer" Value="1"/><Enumeration Text="switch" Value="2"/>'
           '</TypeRestriction></ParameterType>'),
    'U8': (f'<ParameterType Id="{APP}_PT-U8"><TypeNumber Type="unsignedInt" SizeInBit="8" minInclusive="0" '
           'maxInclusive="255"/></ParameterType>'),
    'T': f'<ParameterType Id="{APP}_PT-T"><TypeText SizeInBit="64"/></ParameterType>',
    'None': f'<ParameterType Id="{APP}_PT-None"><TypeNone/></ParameterType>',
    'Time': (f'<ParameterType Id="{APP}_PT-Time"><TypeTime Unit="Seconds" SizeInBit="8" minInclusive="0" '
             'maxInclusive="100"/></ParameterType>'),
}


def ref(number):
    """The id of the parameter reference n of `program`."""
    return f'{APP}_R-{number}'


def program(parameters=(), *, dynamic='', objects=(), object_attributes=None, module_defs='', refs='',
            object_texts=None, unnumbered=(), static_extra='', plain=False):
    """An application. `parameters` is a list of `(number, type, default, text, name)` or the same with a sixth item of
    extra XML attributes (for example `Access="Read"`). The types are E3 (off, dimmer, switch), U8, T (text), Time
    (seconds, 0 to 100) and None. The reference of parameter n has the id `ref(n)`. `objects` are object numbers;
    `object_attributes` is {number: XML attributes of its ComObject}; `object_texts` {number: its text}; the objects
    in `unnumbered` lose their number; `refs` is more ComObjectRef XML; `module_defs` is ModuleDefs XML; `plain` drops
    the XML namespace."""
    used = {item[1] for item in parameters}
    body, references = [], []
    for number, kind, default, text, name, *extra in parameters:
        value = '' if default is None else f' Value="{default}"'
        body.append(f'<Parameter Id="{APP}_P-{number}" Name="{name}" ParameterType="{APP}_PT-{kind}"{value} '
                    f'Text="{text}" {extra[0] if extra else ""}/>')
        references.append(f'<ParameterRef Id="{ref(number)}" RefId="{APP}_P-{number}"/>')
    static = (f'<ParameterTypes>{"".join(_TYPES[kind] for kind in _TYPES if kind in used)}</ParameterTypes>'
              f'<Parameters>{"".join(body)}</Parameters><ParameterRefs>{"".join(references)}</ParameterRefs>')
    xml = application_xml('MV-0020', objects, static=static + static_extra, dynamic=dynamic, refs=refs)
    for number, text in (object_texts or {}).items():
        xml = xml.replace(f'Text="Object {number}"', f'Text="{text}"', 1)
    for number in unnumbered:
        xml = xml.replace(f'Number="{number}" ', '', 1)
    for number, attributes in (object_attributes or {}).items():
        xml = xml.replace(f'<ComObject Id="{APP}_O-{number}" ', f'<ComObject Id="{APP}_O-{number}" {attributes} ', 1)
    xml = xml.replace('</ApplicationProgram>', f'{module_defs}</ApplicationProgram>')
    if plain:
        xml = xml.replace(f' xmlns="{NS}"', '')
    return Application(ElementTree.fromstring(xml))


def param(number, access=None):
    extra = '' if access is None else f' Access="{access}"'
    return f'<ParameterRefRef RefId="{ref(number)}"{extra}/>'


def channel(identifier, text, *body):
    return f'<Channel Id="{APP}_{identifier}" Text="{text}">{"".join(body)}</Channel>'


def block(identifier, text, *body):
    return f'<ParameterBlock Id="{APP}_{identifier}" Text="{text}">{"".join(body)}</ParameterBlock>'


def obj(number, k=1, access=None):
    """The k-th reference of object n."""
    extra = '' if access is None else f' Access="{access}"'
    return f'<ComObjectRefRef RefId="{APP}_O-{number}_R-{k}"{extra}/>'


def switch_on(number, *branches):
    """A choose on the parameter reference n."""
    return choose(number, *branches)


# ---- rows of describe_parameters, built by hand --------------------------------------------------------------------

ON_OFF = ({'value': '0', 'text': 'off'}, {'value': '1', 'text': 'on'})


def make_row(identifier, *, path=(('c1', 'Channel A'),), text='Delay', name=..., default='0', value=None,
             kind='integer', visible=True, editable=True, **more):
    """A row as `describe_parameters` returns it. `path` is a tuple of `(id, text)` steps of the group. The value is
    the default unless it is given. `more` adds or replaces fields (`options`, `min`, `max`, `device_value`, ...)."""
    row = {'id': identifier, 'text': text, 'name': text if name is ... else name, 'default': default,
           'value': default if value is None else value, 'device_value': None, 'visible': visible,
           'editable': editable, 'kind': kind, 'proposed': False, 'local': False,
           'group_ids': [step[0] for step in path], 'group_labels': [step[1] for step in path]}
    if kind == 'enum':
        row['options'] = [dict(option) for option in ON_OFF]
    elif kind in ('integer', 'duration'):
        row.update(min='0', max='255')
    row.update(more)
    return row


# ---- the fake ConfigurationDraft ----------------------------------------------------------------------------------

class FakeConfiguration:
    """What `device_rows` and its callers need from the app's `ConfigurationDraft`: `_catalog`, `entries`, `describe`,
    `profile_store` and `effective_model`. Every call is recorded; the answers are prepared by the test."""

    def __init__(self, app, path, *, device=None, entries=None, described=None, model=None, store=None):
        self.app, self.path = app, path
        self.device = device or {'individual_address': '1.1.7', 'device_id': 'a' * 32}
        self._entries = {} if entries is None else entries
        self.described = described
        self.model = model
        self.profile_store = store
        self.calls = []

    def _catalog(self, device_id):
        self.calls.append(('_catalog', device_id))
        if device_id != self.device.get('device_id'):
            raise KeyError(device_id)
        return self.app, self.path, self.device, None, None

    def entries(self):
        return self._entries

    def describe(self, device_id):
        self.calls.append(('describe', device_id))
        if isinstance(self.described, Exception):
            raise self.described
        return self.described

    def effective_model(self):
        return self.model


class FakeStore:
    """A device profile store that returns a prepared report, or raises a prepared error."""

    def __init__(self, report=None, error=None):
        self.report, self.error, self.calls, self.apps = report, error, [], []

    def load(self, app, **keywords):
        self.apps.append(app)
        self.calls.append(keywords)
        if self.error is not None:
            raise self.error
        return self.report, None


def product_file(folder, name='product.knxprod'):
    """A file that `xml_database` passes on and `file_hash` reads. Its content is no product."""
    path = folder / name
    path.write_bytes(b'synthetic product file')
    return path
