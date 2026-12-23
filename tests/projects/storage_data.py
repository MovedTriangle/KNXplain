"""Synthetic projects for the tests of the project files, the model, the documents and the editing functions.

Every project is built in memory or in `tmp_path`. Nothing here reads a real project or the master data store.
The house has a building, a floor and a room, an actuator and a push button with linked objects, and one function.
"""
import copy

import pytest

from devices.profile_data import SWITCH_DPT, RawProject, hex_id
from knxplain.devices import facts
from knxplain.projects.format import META_KEY, SCHEMA_VERSION
from knxplain.projects.model import ProjectModel
from knxplain.projects.storage import ProjectStore

ACTOR, BUTTON, LONELY = hex_id(1), hex_id(2), hex_id(3)
ACTOR_SWITCH, ACTOR_STATUS, BUTTON_SEND = f'{ACTOR}/O-1_R-1', f'{ACTOR}/O-2_R-1', f'{BUTTON}/O-1_R-1'
FUNCTION = hex_id(77)
KITCHEN, GROUND, HOUSE = 'R-1', 'F-1', 'B-1'
NOW = '2026-01-01T00:00:00+00:00'


@pytest.fixture(autouse=True)
def fresh_caches():
    """`devices.facts` keeps the profiles it read, keyed by path and time stamp. mutmut forks every mutant from a
    process with a filled cache."""
    facts._CACHE.clear()
    yield
    facts._CACHE.clear()


def space(identifier, kind, devices=(), **children):
    return {'identifier': identifier, 'type': kind, 'devices': list(devices), 'spaces': children}


def rooms():
    """House > Ground floor > Kitchen with the actuator and the push button."""
    kitchen = space(KITCHEN, 'Room', [ACTOR, BUTTON])
    return {'House': space(HOUSE, 'Building', Ground=space(GROUND, 'Floor', Kitchen=kitchen))}


def function_unit():
    """The function 'Ceiling light' of the template 'switch' in the kitchen, in the block 10 to 19 of 1/1."""
    return {'id': FUNCTION, 'name': 'Ceiling light', 'template_id': 'switch', 'template_version': 1, 'trade': 1,
            'room_id': KITCHEN, 'area_id': GROUND, 'scope': 'area', 'origin': 'planned', 'base': 10, 'size': 10,
            'roles': {'switch': {'address': '1/1/10', 'objects': [ACTOR_SWITCH, BUTTON_SEND], 'dpt': None,
                                 'custom_address': False},
                      'switch_status': {'address': '1/1/11', 'objects': [ACTOR_STATUS], 'dpt': None,
                                        'custom_address': False}}}


def house(*, lonely=False, function=True):
    """The project data (no metadata). `lonely` adds a third device without a room, links and objects."""
    project = RawProject()
    actor = project.device(1, name='Actor', hardware='Switch Actuator')
    button = project.device(2, name='Button', hardware='Push Button')
    project.object(actor, 'O-1_R-1', 1, 'Channel A', 'Switch', write=True, links=['1/1/10'])
    project.object(actor, 'O-2_R-1', 2, 'Channel A', 'Status', SWITCH_DPT, transmit=True, links=['1/1/11'])
    project.object(button, 'O-1_R-1', 1, 'Rocker 1', 'Send', transmit=True, links=['1/1/10'])
    project.group('1/1/10', 'Ceiling light on/off')
    project.group('1/1/11', 'Ceiling light status')
    if lonely:
        project.device(3, name='Lonely', hardware='Weather Station')
    raw = project.raw()
    del raw['topology']
    raw['locations'] = rooms()
    raw['group_ranges'] = {'1': {'name': 'Lighting', 'group_ranges': {
        '1/1': {'name': 'Ground floor', 'group_ranges': {}}}}}
    raw['addressing'] = {'scheme': 'trade-area-function', 'version': 1,
                         'areas': {GROUND: {'space_id': GROUND, 'middle': 1}}}
    raw['function_units'] = {FUNCTION: function_unit()} if function else {}
    if not function:
        raw['addressing']['areas'] = {}
    return raw


def meta(**fields):
    return {'schema_version': SCHEMA_VERSION, 'name': 'House', 'created': NOW, 'modified': NOW, 'sources': [],
            'history': [], 'settings': {}, **fields}


def with_meta(raw=None, **fields):
    """The project data plus its metadata block, as `encode_project` and `ProjectModel` users hold it."""
    return {**(raw if raw is not None else house()), META_KEY: meta(**fields)}


def model(raw=None, **kwargs):
    return ProjectModel(raw if raw is not None else house(**kwargs))


def create(tmp_path, raw=None, name='House', **options):
    """A stored project in `tmp_path` with its device profiles."""
    return ProjectStore.create(tmp_path / 'project.json', copy.deepcopy(raw) if raw is not None else house(), name,
                               **options)
