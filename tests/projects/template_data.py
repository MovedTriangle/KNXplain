"""Synthetic data for the tests of room templates, function templates and function groups.

Every project is built in memory. Nothing here reads a real project, the folder `projects/` or the master data
store. Device identifiers are UUIDs with 32 lowercase hex characters, as project format 6 requires.
"""
import copy
from contextlib import contextmanager

import pytest

from devices.profile_data import RawProject, hex_id
from knxplain import i18n
from knxplain.devices import datapoint_catalog
from knxplain.i18n import using_language
from knxplain.projects.function_templates import _templates
from knxplain.projects.editing import EditError


def clear_caches():
    """The caches that the code under test reads: the template sets and the data type catalog."""
    _templates.cache_clear()
    datapoint_catalog.datapoint_catalog.cache_clear()
    datapoint_catalog._by_id.cache_clear()
    datapoint_catalog._entries_with_codec_support.cache_clear()


@pytest.fixture
def fresh_caches():
    clear_caches()
    yield
    clear_caches()


def german(source, **values):
    """The German text of an English source text. A missing catalogue entry fails the test."""
    return i18n.catalog('de')[source].format(**values)


@contextmanager
def sentence(source, error=EditError, **values):
    """The block must raise `error`, and its text must hold the German text of `source`.

    For refusals that carry a plain `str` (the source is lost on the way): the text is already in the language of the
    user, so the German catalogue text proves both the translation and the check that answered."""
    with using_language('de'), pytest.raises(error) as caught:
        yield caught
    assert german(source, **values) in str(caught.value), f'{str(caught.value)!r} lacks the text of {source!r}'


# ---- function groups ----------------------------------------------------------------------------------------------

def entry(number, name='Entry', dpt='1.001'):
    return {'id': hex_id(number), 'name': name, 'dpt': dpt}


def group(number, main, entries=(), name=None):
    """A stored function group. Its id is `hex_id(number)`; the entries are ready records."""
    return {'id': hex_id(number), 'name': name or f'Group {main}', 'main_group': main, 'entries': list(entries)}


def groups_raw(*groups, ranges=None):
    """Project data (the part that function groups read and write) with exactly these groups."""
    raw = {'function_groups': {g['id']: copy.deepcopy(g) for g in groups}}
    if ranges is not None:
        raw['group_ranges'] = ranges
    return raw


# ---- a house with rooms, actuators and push buttons ---------------------------------------------------------------

SWITCH = {'main': 1, 'sub': 1}
DIM = {'main': 3, 'sub': 7}
VALUE = {'main': 5, 'sub': 1}
MAIN_ONLY = {'main': 1, 'sub': None}


class House(RawProject):
    """A project with a room tree. The ids of the spaces are readable (`room-kitchen`), the devices are numbered."""

    def __init__(self):
        super().__init__()
        self.tree, self._index = {}, {}

    def space(self, name, kind, identifier, parent=None):
        record = {'identifier': identifier, 'type': kind, 'devices': [], 'spaces': {}}
        (self._index[parent]['spaces'] if parent else self.tree)[name] = record
        self._index[identifier] = record
        return identifier

    def place(self, device, space):
        self._index[space]['devices'].append(device)

    def actuator(self, number, space, *, name=None, objects=2):
        """A switch actuator in `space` with channel objects: odd numbers receive (write), even ones send."""
        device = self.device(number, name=name or f'Actuator {number}', hardware='Switch Actuator')
        for index in range(1, objects + 1):
            receives = index % 2 == 1
            self.object(device, f'O-{index}', index, 'Channel', 'Switch' if receives else 'Status', SWITCH,
                        write=receives, transmit=not receives)
        self.place(device, space)
        return device

    def button(self, number, space, *, name=None, dpt=SWITCH):
        """A push button in `space` with one sending object."""
        device = self.device(number, name=name or f'Button {number}', hardware='Push Button')
        self.object(device, 'O-1', 1, 'Button', 'Press', dpt, transmit=True)
        self.place(device, space)
        return device

    def raw(self):
        data = super().raw()
        data['locations'] = copy.deepcopy(self.tree)
        data['info']['group_address_style'] = 'ThreeLevel'
        return data


def standard_house():
    """Building > Ground floor (Kitchen, Hall, Stairs, Board) and First floor (Bedroom).

    Kitchen: actuator 1 (objects O-1 receives, O-2 sends), push button 2, and in its Cabinet an actuator 3. Hall:
    actuator 4. Bedroom: actuator 5. Nothing is linked yet."""
    house = House()
    house.space('House', 'Building', 'building')
    house.space('Ground floor', 'Floor', 'floor-0', 'building')
    house.space('First floor', 'Floor', 'floor-1', 'building')
    house.space('Kitchen', 'Room', 'room-kitchen', 'floor-0')
    house.space('Cabinet', 'DistributionBoard', 'cabinet', 'room-kitchen')
    house.space('Hall', 'Corridor', 'room-hall', 'floor-0')
    house.space('Stairs', 'Stairway', 'room-stairs', 'floor-0')
    house.space('Board room', 'DistributionBoard', 'board', 'floor-0')
    house.space('Bedroom', 'Room', 'room-bedroom', 'floor-1')
    house.actuator(1, 'room-kitchen')
    house.button(2, 'room-kitchen')
    house.actuator(3, 'cabinet')
    house.actuator(4, 'room-hall')
    house.actuator(5, 'room-bedroom')
    return house


def object_id(device, local='O-1'):
    return f'{hex_id(device)}/{local}'
