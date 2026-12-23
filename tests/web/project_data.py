"""A small app for the route tests of the project, function, logic and building routes.

Every app is built per test on a project in `tmp_path`. No socket, no gateway: the bus is a fake that only records.
Requests run in German, so a refusal text can be checked against the German catalogue.
"""
import copy
import re
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from knxplain import i18n
from knxplain.configuration import decoding
from knxplain.devices import datapoint_catalog, facts
from knxplain.devices.masks import registry
from knxplain.i18n import using_language
from knxplain.projects import function_templates, matrix
from knxplain.simulation import logic
from knxplain.storage import locks
from knxplain.web.context import WebContext

FOREIGN = ({'origin': 'http://other.example'}, {'sec-fetch-site': 'cross-site'})


def clear_caches():
    facts._CACHE.clear()
    registry._cache.clear()
    decoding._CACHE.clear()
    matrix._UNITS.clear()
    logic._FEEDBACK.clear()
    function_templates._templates.cache_clear()
    datapoint_catalog.datapoint_catalog.cache_clear()
    datapoint_catalog._by_id.cache_clear()
    datapoint_catalog._entries_with_codec_support.cache_clear()


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Empty caches and a bus lock file of its own for every test."""
    monkeypatch.setattr(locks, 'BUS_LOCK_PATH', str(tmp_path / 'bus.lock'))
    clear_caches()
    yield
    clear_caches()


class InGerman:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        with using_language('de'):
            await self.app(scope, receive, send)


class FakeMonitor:
    connected = True

    def __init__(self):
        self.mappings = []

    def set_group_address_dpts(self, mapping):
        self.mappings.append(mapping)


class Rig:
    """The app of one route module on a WebContext, with a fake bus. `hosts` and `closed` record the connections."""

    def __init__(self, tmp_path, module, *, store=None, model=None, gateway_ip=None, bus=True, products=None):
        self.hosts, self.closed, self.tmp_path = [], [], tmp_path

        async def start_bus(stack, host, context, hub, state, controls):
            self.hosts.append(host)
            state['bus'] = FakeMonitor()
            stack.callback(self.closed.append, host)

        self.web = WebContext.create(
            model=model, gateway_ip=gateway_ip, draft_path=tmp_path / 'draft.json', scan_path=None,
            products=products, discovery_path=None, store=store, configuration_path=None, profiles_directory=None,
            project_application_source=None, start_bus=start_bus, bus=bus)
        app = FastAPI()
        module.register(app, self.web)
        self.client = TestClient(InGerman(app))

    @property
    def store(self):
        return self.web.ctx.store

    def saved(self):
        """What a refusal must leave as it was: the project file, the link draft and the parameter draft."""
        paths = [self.tmp_path / 'draft.json', self.tmp_path / 'configuration-draft.json']
        if self.store is not None:
            paths.append(self.store.path)
        return [path.read_bytes() if path.exists() else None for path in paths]

    def actions(self):
        return [entry['action'] for entry in self.store.meta['history']]


def refusal(rig, status, call):
    """Run `call` and pin that it is refused with `status`, that nothing was saved or connected and that the edit lock
    is free again. Returns `detail`."""
    before, hosts = rig.saved(), list(rig.hosts)
    answer = call()
    assert answer.status_code == status, answer.text
    assert rig.saved() == before
    assert rig.hosts == hosts
    assert not rig.web.edit_lock.locked()
    return answer.json()['detail']


def pending(rig, kind):
    """Make the device job services report a running or an unresolved job."""
    if kind == 'commissioning':
        rig.web.commissioning.jobs = lambda: [{'id': 'job'}]
    else:
        rig.web.programming.pending = lambda: [{'id': 'job'}]


def german(source, **values):
    return i18n.catalog('de')[source].format(**values)


def translated_text(text):
    """Whether `text` is a German catalogue text, with any values in its placeholders."""
    for source, entry in i18n.catalog('de').items():
        literal = re.split(r'\{\w*\}', entry)
        if len(''.join(literal).strip()) < 4:
            continue
        if re.fullmatch('.*?'.join(re.escape(part) for part in literal), text, re.DOTALL) and entry != source:
            return True
    return False


def fresh(raw):
    return copy.deepcopy(raw)


__all__ = ['FOREIGN', 'FakeMonitor', 'Rig', 'SimpleNamespace', 'fresh', 'german', 'isolated', 'pending', 'refusal',
           'translated_text']
