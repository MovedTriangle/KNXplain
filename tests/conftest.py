from pathlib import Path
from tempfile import mkdtemp

import pytest

from knxplain.projects.model import ProjectModel


def _obj(device: str, number: int, text: str, function: str, dpt: dict | None, *, write: bool, transmit: bool, gas: list[str]) -> dict:
    return {
        "name": text, "number": number, "text": text, "function_text": function, "description": "",
        "device_address": device, "device_application": "M-0001_A-0001", "module_def": None, "channel": None,
        "dpts": [dpt] if dpt else [], "object_size": "1 Bit", "dpas": None,
        "flags": {"read": False, "write": write, "communication": True, "update": False, "read_on_init": False, "transmit": transmit},
        "group_address_links": gas,
    }


SWITCH = {"main": 1, "sub": 1}
DIM = {"main": 3, "sub": 7}
TEMP = {"main": 9, "sub": 1}

# Objects: aktor ch1 linked, ch2 and ch4 free, dim free, taster A linked, taster B free, taster temperature
RAW = {
    "info": {"name": "Testhaus", "group_address_style": "ThreeLevel"},
    "devices": {
        "1.1.1": {"name": "Aktor", "hardware_name": "ACT-4 Switch Actuator", "manufacturer_name": "Acme", "order_number": "A4",
                  "communication_object_ids": ["1.1.1/O-1", "1.1.1/O-2", "1.1.1/O-3", "1.1.1/O-4"]},
        "1.1.2": {"name": "Taster", "hardware_name": "BTN", "manufacturer_name": "Acme", "order_number": "B1",
                  "communication_object_ids": ["1.1.2/O-1", "1.1.2/O-2", "1.1.2/O-3"]},
    },
    "communication_objects": {
        "1.1.1/O-1": _obj("1.1.1", 1, "Channel {{ChNo}}: ", "Switch", SWITCH, write=True, transmit=False, gas=["1/1/1"]),
        "1.1.1/O-2": _obj("1.1.1", 2, "Channel {{ChNo}}: ", "Switch", SWITCH, write=True, transmit=False, gas=[]),
        "1.1.1/O-3": _obj("1.1.1", 3, "Channel {{ChNo}}: ", "Dimming", DIM, write=True, transmit=False, gas=[]),
        "1.1.1/O-4": _obj("1.1.1", 4, "Channel {{ChNo}}: ", "Switch", SWITCH, write=True, transmit=False, gas=[]),
        "1.1.2/O-1": _obj("1.1.2", 4, "Switch A", "Function 1", SWITCH, write=True, transmit=True, gas=["1/1/1"]),
        "1.1.2/O-2": _obj("1.1.2", 5, "Switch B", "Function 2", SWITCH, write=True, transmit=True, gas=[]),
        "1.1.2/O-3": _obj("1.1.2", 6, "Temperature", "Sensor", TEMP, write=False, transmit=True, gas=[]),
    },
    "group_addresses": {
        "1/1/1": {"name": "Küche-Licht", "dpt": SWITCH, "communication_object_ids": ["1.1.1/O-1", "1.1.2/O-1"]},
        "1/1/7": {"name": "Anderes-Licht", "dpt": SWITCH, "communication_object_ids": []},
        "9/9/9": {"name": "Unbenutzt", "dpt": None, "communication_object_ids": []},
    },
    "group_ranges": {
        "1": {"name": "Licht", "group_ranges": {"1/1": {"name": "EG", "group_ranges": {}}}},
        "2": {"name": "Rollladen", "group_ranges": {"2/0": {"name": "Auf/Ab", "group_ranges": {}}}},
    },
    "locations": {
        "Haus": {"type": "Building", "identifier": "B-1", "devices": [], "spaces": {
            "EG": {"type": "Floor", "identifier": "F-1", "devices": [], "spaces": {
                "Küche": {"type": "Room", "identifier": "R-1", "devices": ["1.1.1", "1.1.2"], "spaces": {}},
                "Bad": {"type": "Room", "identifier": "R-2", "devices": [], "spaces": {}}}}}},
    },
    "topology": {},
}


from device_fixtures import identified
LEGACY_RAW = RAW
RAW = identified(RAW)


@pytest.fixture
def model() -> ProjectModel:
    return ProjectModel(RAW)


@pytest.fixture(scope='session')
def isolated_knx_root(tmp_path_factory):
    return tmp_path_factory.mktemp('knx-state', numbered=False)


@pytest.fixture(autouse=True)
def isolated_knx_state(isolated_knx_root, monkeypatch):
    """Allocate private bus and catalog paths without scanning other tests' directories."""
    state = Path(mkdtemp(dir=isolated_knx_root))
    catalog = state / 'catalog'
    catalog.mkdir()
    monkeypatch.setattr('knxplain.storage.locks.BUS_LOCK_PATH', str(state / 'bus.lock'))
    monkeypatch.setenv('KNXPLAIN_CATALOG', str(catalog))


@pytest.fixture(autouse=True)
def german_messages():
    """Python tests run in German, so the German expectations of the tests stay valid; a test may switch to English."""
    from knxplain.i18n import language, set_language
    before = language()
    set_language('de')
    yield
    set_language(before)


def own_text(message: str) -> str:
    """The text a message brings itself, in English: the source of a t() result with t() values in English and other values as {}.
    A plain str is all its own: if it holds German, it was built from t() with an f-string, + or join and lost its source."""
    from knxplain.i18n import Translated
    if not isinstance(message, Translated):
        return message
    if not message.values:
        return message.source
    return message.source.format(**{name: own_text(value) if isinstance(value, Translated) else "{}" for name, value in message.values.items()})


@pytest.fixture(autouse=True)
def english_history(monkeypatch):
    """Every test that writes the project history checks that each message still knows its English source."""
    from cross_cutting.test_i18n_interface import GERMAN
    from knxplain.projects.storage import ProjectStore
    save = ProjectStore.save

    def checked(self, action, messages, *args, **kwargs):
        lost = [message for message in ([] if isinstance(messages, str) else messages) if GERMAN.search(own_text(message))]
        assert not lost, f"history message without English source: {lost!r}"
        return save(self, action, messages, *args, **kwargs)
    monkeypatch.setattr(ProjectStore, "save", checked)


@pytest.fixture(autouse=True)
def fixture_readings_may_be_old(request, monkeypatch):
    """Fixture readings are historic. Only a test marked `reading_age` sees the 24 hour rule of real programming."""
    if request.node.get_closest_marker('reading_age') is None:
        monkeypatch.setattr('knxplain.programming.service.require_recent_reading', lambda snapshot, now=None: None)


@pytest.fixture
def unproven_07b0(monkeypatch):
    """The mask policy before A4: 07B0 is the trial mask without hardware evidence. Tests of the first-trial
    mechanism use 07B0 as their example mask, because no other mask has a trial-capable fixture."""
    from knxplain.programming import execution_policy
    monkeypatch.setattr(execution_policy, 'HARDWARE_PROVEN_MASKS', frozenset({0x0705}))
    monkeypatch.setattr(execution_policy, 'TRIAL_MASKS', frozenset({0x07B0}))


def pytest_configure(config):
    config.addinivalue_line('markers', 'reading_age: keep the 24 hour reading age rule of real programming active')
    config.addinivalue_line('markers', 'e2e: slow end-to-end flows, skipped by default; run with -m e2e, all with -m ""')
    config.addinivalue_line('markers', 'research: tests of the ETS research tools (diagnostics, scripts/offline), skipped '
                                       'by default; run with -m research, all with -m ""')
    config.addinivalue_line('markers', 'integration: crosses a process, socket, web app or job boundary; runs by default, '
                                       'a fast unit-only run is -m "not e2e and not research and not integration"')


_legacy_obj = _obj

def _obj(device, *args, **kwargs):
    result = _legacy_obj(device, *args, **kwargs)
    result['device_id'] = result.pop('device_address')
    return result
