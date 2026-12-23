"""A complete System 7 world for the programming service: project, product folder, stored reading, configuration
service and a model bus. Everything lives in tmp_path. The model bus opens no socket."""
import asyncio
import hashlib
import io
import json
import threading
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from configuration.service_fixtures import device_row
from knxplain.configuration.service import ConfigurationDraft
from knxplain.programming.offline import OfflineProgrammingBackend, OfflineSystem7Execution
from knxplain.programming.service import Programming
from knxplain.projects.format import read_project
from knxplain.projects.model import ProjectModel
from knxplain.projects.storage import ProjectStore
from simulation.system7_data import system7_archive

DEVICE, OTHER = 'a' * 32, 'b' * 32
ADDRESSES = {DEVICE: '1.1.5', OTHER: '1.1.6'}
MODEL_ENDPOINT = {'transport': 'TUNNELING', 'port': 3671, 'host': 'gateway.invalid'}
SERIAL = '008300000001'


def moved(snapshot, address):
    """The reading of the same device content under another individual address: its address table names it."""
    area, line, number = map(int, address.split('.'))
    text = json.dumps(snapshot).replace('031105', f'03{area:x}{line:x}{number:02x}')
    result = {**json.loads(text), 'address': address}
    for row in result['table_segments']:
        row['sha256'] = hashlib.sha256(bytes.fromhex(row['data_hex'])).hexdigest()
    return result


class ModelBackend(OfflineProgrammingBackend):
    """The offline model behind a real (not simulated) job: the job publishes what the model holds."""
    simulated = False

    def __init__(self, context, bus):
        super().__init__(OfflineSystem7Execution(context.archive, context.parameters,
                                                 serial_number=context.serial_number))
        self.bus, self.xknx = bus, bus.xknx

    def require_context(self, context):
        assert context.archive == self.context.archive

    async def execute(self, context, journal):
        self.bus.executions += 1
        self.bus.before_execute()
        journal(dict(self.bus.audit))
        return await super().execute(self.context, journal)

    async def acquire(self, context):
        self.require_context(context)
        snapshot = await super().acquire(self.context)
        self.bus.acquisitions += 1
        return snapshot

    async def identity(self, context):
        return {'address': self.original['address'], 'serial_number': context.serial_number}


class ModelBus:
    def __init__(self):
        self.connection_epoch = 7
        self.gateway_endpoint = dict(MODEL_ENDPOINT)
        self.xknx = None
        self.executions = self.acquisitions = 0
        self.before_execute = lambda: None
        self.audit = {'mutations': ['load'], 'restart_attempted': True, 'restart_dispatched': True}
        self.backends = []

    def programming_backend(self, context):
        backend = ModelBackend(context, self)
        self.backends.append(backend)
        return backend


class World:
    def __init__(self, tmp_path, devices=(DEVICE,)):
        self.root = Path(tmp_path)
        archive = zipfile.ZipFile(io.BytesIO(system7_archive()))
        (self.root / 'products').mkdir(parents=True)
        (self.root / 'products' / 'product.knxprod').write_bytes(archive.read('product.knxprod'))
        rows = {d: device_row(d, ADDRESSES[d], communication_object_ids=[],
                              knx_serial_number=SERIAL) for d in devices}
        ProjectStore.create(self.root / 'project.json', {
            'info': {}, 'devices': rows, 'communication_objects': {}, 'group_addresses': {}, 'locations': {},
            'group_ranges': {}}, 'House')
        self.store = ProjectStore.open(self.root / 'project.json')
        self.model = ProjectModel(self.store.data)
        self.edit_lock = threading.RLock()
        self.configuration = ConfigurationDraft(lambda: self.model, [self.root / 'products'],
                                                self.root / 'configuration-draft.json')
        self.draft_path = self.root / 'links.json'
        self.draft_path.write_text('{}')
        finished = datetime.now(timezone.utc).isoformat()
        self.snapshot = json.loads(archive.read('reading.json'))
        for device_id in devices:
            device = self.model.device_configuration_identity(device_id)
            self.configuration.profile_store.write_reading(device, {
                'format': 'knxplain-device-reading', 'version': 2, 'device_id': device_id,
                'profile_name': device['profile_name'],
                'snapshot': {**moved(self.snapshot, ADDRESSES[device_id]), 'finished': finished}})
        self.ctx = SimpleNamespace(store=self.store, model=self.model, reload=self.reload)
        self.bus = ModelBus()
        self.connected = True
        self.service = self.new_service()

    def new_service(self, **options):
        return Programming(self.ctx, self.configuration, self.draft_path,
                           lambda: self.bus if self.connected else None, asyncio.Lock(), self.edit_lock, **options)

    def reload(self, apply):
        self.store.data = read_project(self.store.path)
        self.model = self.ctx.model = ProjectModel(self.store.data)
        apply(self.model)

    def fingerprint(self, device_id=DEVICE):
        return self.configuration.describe(device_id)['fingerprint']

    def parameter(self, index=0):
        return self.configuration.describe(DEVICE)['parameters'][index]['id']

    def prepare(self, parameters=None, mode='simulation', device_id=DEVICE, **options):
        return self.service.prepare(device_id, self.fingerprint(device_id), parameters or {}, mode, **options)

    def confirm(self, review, device_id=DEVICE):
        return self.service.start(device_id, review['review_token'], review['approval_digest'], True)

    def program(self, parameters=None, mode='simulation'):
        """Preview, confirm and wait for the job. Returns (queued report, final report)."""
        async def flow():
            queued = self.confirm(self.prepare(parameters, mode))
            return queued, await self.service.last_task
        return asyncio.run(flow())

    def item(self, device_id=DEVICE, parameters=None, **more):
        return {'device_id': device_id, 'fingerprint': self.fingerprint(device_id),
                'parameters': parameters or {}, **more}

    def batch(self, items=None, mode='simulation', before_wait=lambda: None):
        """Preview, confirm and run a batch. Returns (preview, started report, final report)."""
        async def flow():
            preview = self.service.prepare_batch(items or [self.item()], mode)
            started = self.service.start_batch(preview['batch_token'], preview['batch_digest'], True)
            initial = json.loads(json.dumps(started))
            before_wait()
            await asyncio.gather(*list(self.service.tasks))
            return preview, initial, self.service.batch_report(started['batch_id'])
        return asyncio.run(flow())

    def job_folders(self):
        return sorted(p.parent for p in (self.root / 'programming-jobs').glob('*/report.json'))

    def write_job(self, job_id, **report):
        folder = self.root / 'programming-jobs' / job_id
        folder.mkdir(parents=True, exist_ok=True)
        data = {'job_id': job_id, 'simulated': False, 'status': 'completed', **report}
        (folder / 'report.json').write_text(json.dumps(data))
        return folder
