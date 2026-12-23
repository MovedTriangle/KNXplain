"""Shared builders of the tests for context, app, launcher and virtual: a project in tmp_path and fake bus objects."""
import os
from datetime import datetime, timezone

import pytest

from configuration.service_fixtures import project_raw
from knxplain.projects.storage import ProjectStore
from knxplain.storage import locks
from knxplain.transport.monitor import BusEvent
from knxplain.web.context import WebContext

GATEWAY = 'gateway.invalid'
STORED_GATEWAY = 'stored.invalid'


@pytest.fixture(autouse=True)
def isolation(tmp_path, monkeypatch):
    """No KNXPLAIN_* variable of the shell and no real bus lock file reaches a test."""
    for name in [name for name in os.environ if name.startswith('KNXPLAIN_') and 'MUTANT' not in name]:
        monkeypatch.delenv(name)
    monkeypatch.setattr(locks, 'BUS_LOCK_PATH', str(tmp_path / 'bus.lock'))


def store_in(folder, *, gateway=None, settings=None, links=(('1/1/1', 1),)):
    store = ProjectStore.create(folder / 'project.json', project_raw(links=links), 'House')
    changes = dict(settings or {})
    if gateway:
        changes['communication'] = {'type': 'ip', 'host': gateway}
    if changes:
        store.save('settings', ['settings'], meta_update={'settings': {**store.settings, **changes}})
    return ProjectStore.open(store.path)


async def no_bus(*args):
    raise AssertionError('this test must not start a bus')


def build(store=None, **changes):
    """A WebContext with every path unset unless the test gives it."""
    options = dict(model=None, gateway_ip=None, draft_path=None, scan_path=None, products=None, discovery_path=None,
                   store=store, configuration_path=None, profiles_directory=None, project_application_source=None,
                   start_bus=no_bus)
    options.update(changes)
    return WebContext.create(**options)


class FakeBus:
    connected = True
    connection_epoch = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def __init__(self, events=()):
        self.mappings, self.queued, self.entered, self.closed = [], list(events), False, False

    def set_group_address_dpts(self, mapping):
        self.mappings.append(mapping)

    async def events(self):
        for event in self.queued:
            yield event

    async def __aenter__(self):
        self.entered = True
        return self

    async def __aexit__(self, *failure):
        self.closed = True


def bus_event(**changes):
    fields = dict(timestamp=datetime(2026, 1, 2, 3, 4, 5, 678901, tzinfo=timezone.utc), source='1.1.4',
                  destination='1/1/1', service='GroupValueWrite', raw='0x01', value='On', unit='u')
    fields.update(changes)
    return BusEvent(**fields)
