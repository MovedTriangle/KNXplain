"""Synthetic project data for the tests of the linking modules: a house with floors, rooms, sensors and actuators.

Nothing here reads a real project or the master data store. Every project is built in memory.
"""
import copy
import re
from contextlib import contextmanager
from functools import lru_cache
from types import SimpleNamespace

import pytest

from configuration.conftest import refused
from devices.profile_data import RawProject, SWITCH_DPT, STATUS_DPT
from knxplain import i18n
from knxplain.projects.model import ProjectModel

LEVEL_DPT = {'main': 5, 'sub': 1}
TEMPERATURE_DPT = {'main': 9, 'sub': 1}


@pytest.fixture(autouse=True)
def fresh_caches():
    """Caches of the code under test and of the modules it calls: the three `lru_cache` functions of the datapoint
    catalog and the answers that `matrix` keeps per model."""
    from knxplain.devices import datapoint_catalog
    from knxplain.projects import matrix

    def clear():
        for cached in (datapoint_catalog.datapoint_catalog, datapoint_catalog._by_id,
                       datapoint_catalog._entries_with_codec_support):
            cached.cache_clear()
        matrix._UNITS.clear()

    clear()
    yield
    clear()


@pytest.fixture
def german():
    """The language of the user texts is German, so a refusal can be tied to a catalogue entry."""
    with i18n.using_language('de'):
        yield


@lru_cache(maxsize=None)
def _pattern(source):
    """The German text of `source` as a pattern: every named placeholder matches any text."""
    german_text = i18n.catalog('de').get(source)
    assert german_text is not None, f'no German text for: {source!r}'
    parts = re.split(r'\{\w+(?::[^}]*)?\}', german_text)
    return re.compile('.*?'.join(re.escape(part) for part in parts), re.DOTALL)


def says(text, source):
    """A plain text (a plan error has lost its source) is the German text of the catalogue entry `source`."""
    return _pattern(source).fullmatch(text) is not None


def mentions(text, source):
    """The German text of the catalogue entry `source` is part of `text` (a validation error wraps it)."""
    return _pattern(source).search(text) is not None


@contextmanager
def refusing(source, error=ValueError):
    """The block raises `error` with the translated text of `source`: the check that answered is named."""
    with refused(error) as caught:
        yield caught
    assert caught.value.args[0].source == source, caught.value.args[0].source


def refusal_of(plan, source):
    """The plan is refused with exactly one error that is the German text of `source`."""
    assert not plan.ok
    assert len(plan.errors) == 1, plan.errors
    assert says(plan.errors[0], source), plan.errors[0]


class House(RawProject):
    """A `RawProject` with a building tree, the address style of the automatic scheme and function units."""

    def __init__(self):
        super().__init__()
        self.locations, self._spaces = {}, {}
        self.extra = {}

    def space(self, name, kind, parent=None):
        identifier = f'S-{len(self._spaces) + 1}'
        record = {'identifier': identifier, 'type': kind, 'devices': [], 'spaces': {}}
        (self.locations if parent is None else self._spaces[parent]['spaces'])[name] = record
        self._spaces[identifier] = record
        return identifier

    def place(self, device, space):
        self._spaces[space]['devices'].append(device)

    def sensor(self, number, name='Taster', room=None):
        device = self.device(number, name=name, hardware='Push button')
        if room:
            self.place(device, room)
        return device

    def actuator(self, number, name='Aktor', room=None):
        device = self.device(number, name=name, hardware='Switch Actuator')
        if room:
            self.place(device, room)
        return device

    def sends(self, device, local, number, text='Taste', function='Schalten', dpt=SWITCH_DPT, links=(), **kwargs):
        return self.object(device, local, number, text, function, dpt, transmit=True, links=links, **kwargs)

    def receives(self, device, local, number, text='Kanal', function='Schalten', dpt=SWITCH_DPT, links=(), **kwargs):
        return self.object(device, local, number, text, function, dpt, write=True, links=links, **kwargs)

    def raw(self):
        data = super().raw()
        data['info'] = {'name': 'Test', 'group_address_style': 'ThreeLevel'}
        data['locations'] = copy.deepcopy(self.locations)
        data.update(copy.deepcopy(self.extra))
        return data

    def model(self):
        return ProjectModel(self.raw())


def home():
    """Two floors with three rooms, two push buttons, an actuator with four channels and a status object.

    Devices: 1 and 2 are sensors in the kitchen and the living room, 3 is an actuator in no room.
    Objects: every sensor has the sending object O-1, the actuator has the receiving objects O-1 to O-4 and the sending
    status object O-5.
    """
    house = House()
    building = house.space('Haus', 'Building')
    ground, upper = house.space('EG', 'Floor', building), house.space('OG', 'Floor', building)
    kitchen, living = house.space('Kueche', 'Room', ground), house.space('Wohnen', 'Room', ground)
    bath = house.space('Bad', 'Room', upper)
    button = house.sensor(1, 'Taster Kueche', kitchen)
    button_living = house.sensor(2, 'Taster Wohnen', living)
    actuator = house.actuator(3, 'Aktor')
    house.sends(button, 'O-1', 1)
    house.sends(button_living, 'O-1', 1)
    for number in range(1, 5):
        house.receives(actuator, f'O-{number}', number, text=f'Kanal {number}')
    house.sends(actuator, 'O-5', 5, text='Status', function='Rueckmeldung', dpt=STATUS_DPT)
    return house, SimpleNamespace(
        building=building, ground=ground, upper=upper, kitchen=kitchen, living=living, bath=bath, button=button,
        button_living=button_living, actuator=actuator, key=f'{button}/O-1', key_living=f'{button_living}/O-1',
        channels=[f'{actuator}/O-{n}' for n in range(1, 5)], status=f'{actuator}/O-5')


def info(identifier='d/O-1', dpts=(), *, sends=False, receives=False, addresses=(), device='d', name='Geraet',
         number=1, text='Objekt', function='', location=()):
    """An `ObjectInfo` without a project, for the functions that only compare two objects."""
    from knxplain.projects.model import ObjectInfo
    return ObjectInfo(id=identifier, device=device, device_name=name, number=number, text=text, function=function,
                      dpts=tuple(dpts), sends=sends, receives=receives, group_addresses=tuple(addresses),
                      location=tuple(location))


def planned(model, template_id='switch', name='Licht', room=None, **request):
    """Plan a function and return the model that holds it. A plan that is not ok fails the test."""
    from knxplain.projects.functions import plan_function
    plan = plan_function(model, template_id=template_id, name=name, room_id=room, **request)
    assert plan.ok, plan.errors
    return model.with_changes(list(plan.changes)), plan
