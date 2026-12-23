"""A small site for the device and link routes: a project, a product file and readings in `tmp_path`.

The app is bare: one `WebContext` with a fake bus and the routes of one module. Nothing connects a bus.
"""
import json
import zipfile
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI, HTTPException
from fastapi.exception_handlers import http_exception_handler
from fastapi.testclient import TestClient

from configuration.conftest import translated
from configuration.service_fixtures import DEVICE, OTHER, project_raw, snapshot, write_product
from knxplain import i18n
from knxplain.configuration import decoding
from knxplain.devices import datapoint_catalog, facts
from knxplain.devices.keys import profile_name
from knxplain.devices.masks import registry
from knxplain.devices.profile_store import DeviceProfileStore
from knxplain.projects import function_templates
from knxplain.projects.model import ProjectModel
from knxplain.projects.storage import ProjectStore
from knxplain.storage import locks
from knxplain.web.context import WebContext

SERIAL = '008300112233'
GATEWAY = 'gateway.invalid'
DUMMY = 'd' * 32


CONTRACT = Path(i18n.__file__).parents[1] / 'web' / 'static' / 'api-contract.json'


def missing_fields(endpoint, body):
    """The mandatory response fields of the endpoint in the API contract that the answer lacks (of each list row)."""
    shape = json.loads(CONTRACT.read_text(encoding='utf-8'))['endpoints'][endpoint]['response']
    if 'array' in shape:
        shape, rows = shape['array'], body
    else:
        rows = [body]
    required = [name for name, kind in shape['object'].items() if not (isinstance(kind, str) and kind.endswith('?'))]
    assert rows and required
    return [name for row in rows for name in required if name not in row]


def clear_caches():
    decoding._CACHE.clear()
    facts._CACHE.clear()
    registry._cache.clear()
    function_templates._templates.cache_clear()
    for name in vars(datapoint_catalog):
        clear = getattr(getattr(datapoint_catalog, name), 'cache_clear', None)
        if clear is not None:
            clear()


def recent(**age):
    return (datetime.now(timezone.utc) - timedelta(**age or {'minutes': 1})).isoformat(timespec='seconds')


class FakeBus:
    connected = True
    connection_epoch = 'epoch-1'
    gateway_endpoint = {'host': GATEWAY, 'port': 3671, 'transport': 'TUNNELING'}
    tunnel_address = '1.1.255'

    def __init__(self):
        self.management = SimpleNamespace(name='management')
        self.dpts = []

    def set_group_address_dpts(self, mapping):
        self.dpts.append(mapping)


def add_dummy_row(raw):
    row = {'device_id': DUMMY, 'individual_address': '1.1.200', 'name': 'Model', 'manufacturer_name': 'knxplain',
           'hardware_name': 'Dummy', 'order_number': 'Dummy', 'communication_object_ids': []}
    raw['devices'][DUMMY] = {**row, 'profile_name': profile_name(row, DUMMY)}


class Site:
    """`client` talks to the routes of `module`. `errors` holds every HTTPException detail before it becomes JSON."""

    def __init__(self, module, tmp_path, monkeypatch, *, devices=(DEVICE, OTHER), links=(('1/1/1', 1),),
                 readings=(DEVICE,), prepare=None, read_only=False, bus=True, reading=None, product=True,
                 extra_files=()):
        clear_caches()
        monkeypatch.setattr(locks, 'BUS_LOCK_PATH', str(tmp_path / 'bus.lock'))
        raw = project_raw(devices, links)
        if prepare is not None:
            prepare(raw)
        store = ProjectStore.create(tmp_path / 'project.json', raw, 'House')
        self.product = None
        if product:
            self.product = write_product(store.product_data_folder)
            with zipfile.ZipFile(self.product, 'a') as archive:
                for name, text in extra_files:
                    archive.writestr(name, text)
        model = ProjectModel(store.data)
        profiles = DeviceProfileStore(store.device_profiles_folder)
        for device_id in readings:
            identity = model.device_configuration_identity(device_id)
            options = {'finished': recent(), **(reading or {})}
            shot = snapshot(self.product, address=identity['individual_address'], **options)
            profiles.write_reading(identity, {'format': 'knxplain-device-reading', 'version': 2,
                                              'device_id': device_id, 'profile_name': identity['profile_name'],
                                              'snapshot': shot})
        self.store = ProjectStore.open(store.path)
        self.bus = FakeBus()
        self.connects = []

        async def start_bus(stack, host, ctx, hub, state, controls):
            self.connects.append(host)
            state['bus'] = self.bus

        self.web = WebContext.create(
            model=ProjectModel(self.store.data) if read_only else None,
            gateway_ip=GATEWAY if bus else None, draft_path=tmp_path / 'draft.json', scan_path=None,
            products=[store.product_data_folder], discovery_path=None, store=None if read_only else self.store,
            configuration_path=tmp_path / 'configuration-draft.json', profiles_directory=store.device_profiles_folder,
            project_application_source=None, start_bus=start_bus, bus=bus)
        self.tmp_path = tmp_path
        self.errors = []
        app = FastAPI()

        async def record(request, error):
            self.errors.append(error.detail)
            return await http_exception_handler(request, error)

        app.add_exception_handler(HTTPException, record)
        module.register(app, self.web)
        self.client = TestClient(app)
        if product:  # the first description writes the decoded values into the profile
            for device_id in readings:
                self.web.configuration.describe(device_id)

    def files(self):
        """The content of every file a route may change: project, drafts, profiles and history."""
        return {str(path.relative_to(self.tmp_path)): path.read_bytes()
                for path in sorted(self.tmp_path.rglob('*'))
                if path.is_file() and path.name != 'bus.lock'}

    def device(self, device_id=DEVICE):
        return self.store.data['devices'][device_id]

    def fingerprint(self, device_id=DEVICE):
        return self.web.configuration.describe(device_id)['fingerprint']

    def refusal(self, answer, status):
        """The answer is a refusal with `status` and a translated text, and no lock stays taken."""
        assert answer.status_code == status, answer.text
        detail = self.errors[-1]  # str(error) drops the Translated type, then the text is still a catalogue key
        assert translated(detail) or detail in i18n.catalog('de'), repr(detail)
        assert not self.web.edit_lock.locked()
        return self.errors[-1]


@contextmanager
def site_of(module, tmp_path, monkeypatch, **options):
    site = Site(module, tmp_path, monkeypatch, **options)
    with site.client:
        yield site
    clear_caches()
