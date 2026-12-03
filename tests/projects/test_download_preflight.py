"""Independent read-only management replies; never contacts hardware."""
from fixture_data import current_archive, current_archive_path, current_project
import asyncio
import copy
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, contextmanager
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace

import pytest
from xknx.exceptions import ManagementConnectionError, ManagementConnectionRefused, ManagementConnectionTimeout
from xknx.telegram import IndividualAddress, apci

from knxplain.downloads.candidate import archive_input
from knxplain.downloads.preflight import ReadOnlyManagementAdapter, inspect_archive
from knxplain.transport.apdu import PropertyAccessError

ARCHIVE = current_archive_path('1.1.7')


@lru_cache(maxsize=1)
def candidate():
    return archive_input(ARCHIVE.read_bytes())


class Connection:
    def __init__(self, hook=None, permutation=None, authorize_level=3):
        self.authorize_level = authorize_level  # None: the device does not answer A_Authorize
        _, contract = candidate()
        self.mapping = permutation or {i: i for i in range(1, 6)}
        self.types = {0: 0, **{self.mapping[r]: t for r, t in contract['types'].items()}}
        self.descriptions = {}
        for (ref, pid), spec in contract['properties'].items():
            obj = self.mapping[ref]
            self.descriptions[obj, pid] = [spec['pdt'], pid in {5, 13}, 8 if (ref, pid) == (4, 27) else 1, 255]
        self.descriptions.update({(0, 71): [4, False, 6, 255], (0, 14): [51, True, 1, 255], (0, 56): [4, False, 1, 255]})
        self.hook = hook
        self.sent = []

    async def request(self, payload):
        self.sent.append(payload)
        if type(payload) is apci.DeviceDescriptorRead:
            reply = apci.DeviceDescriptorResponse(descriptor=0, value=0x07b0)
        elif type(payload) is apci.AuthorizeRequest:
            assert payload.key == 0xFFFFFFFF, 'Only the public free key may reach the device'
            if self.authorize_level is None:
                raise ManagementConnectionTimeout('no A_Authorize response')
            reply = apci.AuthorizeResponse(level=self.authorize_level)
        elif type(payload) is apci.PropertyDescriptionRead:
            pdt, writable, count, access = self.descriptions[payload.object_index, payload.property_id]
            reply = apci.PropertyDescriptionResponse(object_index=payload.object_index,
                property_id=payload.property_id, property_index=2, type_=pdt | (128 if writable else 0),
                max_count=count, access=access)
        elif type(payload) is apci.PropertyValueRead:
            obj, pid = payload.object_index, payload.property_id
            if (obj, pid) == (0, 71):
                data = (b'\x00\x06' if payload.start_index == 0 else
                        b''.join(self.types[i].to_bytes(2, 'big') for i in
                                 range(payload.start_index - 1, payload.start_index - 1 + payload.count)))
            elif pid == 1: data = self.types[obj].to_bytes(2, 'big')
            elif pid == 5: data = b'\x01'
            elif pid == 13: data = bytes.fromhex('0064184110') if obj == self.mapping[4] else bytes(5)
            elif pid == 14: data = b'\x00'
            elif pid == 56: data = b'\x00\x0f'
            else: raise AssertionError((obj, pid))
            reply = apci.PropertyValueResponse(object_index=obj, property_id=pid,
                start_index=payload.start_index, count=payload.count, data=data)
        else: raise AssertionError('Non-read APCI reached fake connection')
        telegram = SimpleNamespace(source_address=IndividualAddress('1.1.7'), payload=reply)
        if self.hook: await self.hook(payload, telegram)
        return telegram


class Management:
    def __init__(self, conn):
        self.conn, self.opened, self.closed = conn, 0, 0

    @asynccontextmanager
    async def connection(self, address):
        assert address == IndividualAddress('1.1.7')
        self.opened += 1
        try: yield self.conn
        finally: self.closed += 1


def run(conn=None, **kwargs):
    management = Management(conn or Connection())
    async def scenario():
        lock = asyncio.Lock()
        report = await inspect_archive(ARCHIVE.read_bytes(), management, bus_lock=lock, **kwargs)
        assert not lock.locked()
        return report
    report = asyncio.run(scenario())
    assert management.closed == management.opened
    return report


def test_read_observation_keeps_source_pid27_and_all_execution_blockers():
    conn = Connection()
    report = run(conn)
    assert report['complete'] and report['identity_matches'], report
    assert report['status'] == 'observed_with_blockers'
    assert report['read_only'] and not report['mutation_attempted']
    assert not report['written'] and not report['download_ready'] and not report['restore_ready']
    assert not report['success'] and not report['spec_conformant']
    assert 'MCB-001' not in report['specification_blockers']
    assert all(d['pdt'] == 24 for d in report['property_descriptions'] if d['property_id'] == 27)
    assert any(r['property_id'] == 27 and r['status'] == 'not_writable' for r in report['rights'])
    assert report['path_capacity']['target']['value'] == 15
    assert report['path_capacity']['status'] == 'unresolved'
    assert report['apdu_capacity']['request_limit'] == 16
    assert all(type(p) in {apci.DeviceDescriptorRead, apci.PropertyDescriptionRead, apci.PropertyValueRead,
                           apci.AuthorizeRequest} for p in conn.sent)
    authorizations = [p for p in conn.sent if type(p) is apci.AuthorizeRequest]
    assert len(authorizations) == 1 and authorizations[0].key == 0xFFFFFFFF
    assert report['session_access_level'] == {'source': 'a_authorize_free_key', 'level': 3, 'key': 'FFFFFFFF'}
    assert all(x['type'] in {'DeviceDescriptorRead', 'PropertyDescriptionRead', 'PropertyValueRead', 'AuthorizeRequest'}
               for x in report['read_audit'])
    assert [x for x in report['read_audit'] if x['type'] == 'AuthorizeRequest'] == [{'type': 'AuthorizeRequest', 'key': 0xFFFFFFFF}]


def test_runtime_object_permutation_is_resolved_on_read_path():
    mapping = {1: 5, 2: 4, 3: 3, 4: 2, 5: 1}
    report = run(Connection(permutation=mapping))
    assert report['complete'], report
    assert all(r['mapping'] == mapping for r in report['runtime_objects'])


@pytest.mark.parametrize('service', ['Connect', 'Disconnect', 'Identity', 'Restart', 'RestartModel',
                                    'LoadEvent', 'WriteProperty', 'MemoryWrite', 'UserMemoryWrite', 'MemoryRead'])
def test_read_adapter_rejects_other_services_before_dispatch(service):
    conn = Connection()
    adapter = ReadOnlyManagementAdapter(conn, '1.1.7')
    with pytest.raises(PropertyAccessError): asyncio.run(adapter.exchange({'service': service}))
    assert not conn.sent


async def corrupt_mask(request, telegram):
    if type(request) is apci.DeviceDescriptorRead: telegram.payload.value = 0x0705


async def corrupt_program(request, telegram):
    if type(request) is apci.PropertyValueRead and request.property_id == 13: telegram.payload.data = bytes(5)


async def corrupt_state(request, telegram):
    if type(request) is apci.PropertyValueRead and request.property_id == 5: telegram.payload.data = b'\x02'


async def corrupt_source(request, telegram):
    telegram.source_address = IndividualAddress('1.1.8')


async def corrupt_response_type(request, telegram):
    telegram.payload = apci.DeviceDescriptorRead()


async def corrupt_count(request, telegram):
    if type(request) is apci.PropertyValueRead: telegram.payload.count = 0


async def corrupt_short(request, telegram):
    if type(request) is apci.PropertyValueRead: telegram.payload.data = b''


async def corrupt_property_target(request, telegram):
    if type(request) is apci.PropertyDescriptionRead: telegram.payload.property_id += 1


async def corrupt_pdt(request, telegram):
    if type(request) is apci.PropertyDescriptionRead and request.property_id == 27: telegram.payload.type_ = 26


async def corrupt_read_denied(request, telegram):
    if type(request) is apci.PropertyValueRead:
        telegram.payload = apci.PropertyValueResponse(object_index=request.object_index, property_id=request.property_id,
                                                      start_index=request.start_index, count=0, data=b'')


async def corrupt_verify(request, telegram):
    if type(request) is apci.PropertyValueRead and request.property_id == 14: telegram.payload.data = b'\x04'


@pytest.mark.parametrize('corrupt, status', [
    pytest.param(corrupt_mask, 'mismatch', id='mask'),
    pytest.param(corrupt_program, 'mismatch', id='program'),
    pytest.param(corrupt_state, 'mismatch', id='state'),
    pytest.param(corrupt_source, 'protocol_error', id='source'),
    pytest.param(corrupt_response_type, 'protocol_error', id='response_type'),
    pytest.param(corrupt_count, 'protocol_error', id='count'),
    pytest.param(corrupt_short, 'protocol_error', id='short'),
    pytest.param(corrupt_property_target, 'protocol_error', id='property_target'),
    pytest.param(corrupt_pdt, 'mismatch', id='pdt'),
    pytest.param(corrupt_read_denied, 'read_refused', id='read_denied'),
    pytest.param(corrupt_verify, 'mismatch', id='verify'),
])
def test_wrong_identity_state_rights_or_response_never_passes(corrupt, status):
    report = run(Connection(corrupt))
    assert not report['complete'] and report['status'] == status
    assert not report['mutation_attempted'] and not report['download_ready']


def test_a_wrong_mask_stops_after_the_first_request():
    conn = Connection(corrupt_mask)
    run(conn)
    assert len(conn.sent) == 1


@pytest.mark.parametrize('scope', ['required', 'pid56'])
def test_negative_description_is_problem_without_absence_fallback(scope):
    async def negative(request, telegram):
        if type(request) is apci.PropertyDescriptionRead and request.property_id == (7 if scope == 'required' else 56):
            reply = telegram.payload
            reply.type_, reply.max_count, reply.access = 0, 0, 0
    conn = Connection(negative)
    report = run(conn)
    assert not report['complete'] and report['status'] == 'description_problem'
    assert report['path_capacity']['status'] == 'unresolved'
    assert conn.sent[-1].property_id == (7 if scope == 'required' else 56)
    assert report['apdu_capacity']['source'] == 'explicit_adapter_context'


@pytest.mark.parametrize('exception,status', [(TimeoutError, 'timeout'), (ManagementConnectionTimeout, 'timeout'),
    (ConnectionError, 'disconnected'), (ManagementConnectionRefused, 'disconnected'),
    (ManagementConnectionError, 'management_error')])
def test_connection_failures_are_classified_without_retry(exception, status):
    async def fail(request, telegram): raise exception('test failure')
    conn = Connection(fail)
    report = run(conn)
    assert report['status'] == status and not report['complete'] and len(conn.sent) == 1


@pytest.mark.parametrize('kind,status', [('timeout', 'timeout'), ('disconnect', 'disconnected'), ('escape', 'unsupported_value')])
def test_target_probe_failure_stops_without_budget_change_or_further_reads(kind, status):
    async def fail(request, telegram):
        if type(request) is apci.PropertyValueRead and request.property_id == 56:
            if kind == 'timeout': raise ManagementConnectionTimeout('capacity timeout')
            if kind == 'disconnect': raise ManagementConnectionRefused('capacity disconnect')
            telegram.payload.data = b'\x00\xff'
    conn = Connection(fail)
    report = run(conn)
    assert report['status'] == status and not report['complete']
    assert report['path_capacity']['target']['status'] == status
    assert conn.sent[-1].property_id == 56 and report['apdu_capacity']['request_limit'] == 16


def test_second_observation_detects_metadata_drift():
    seen = 0
    async def drift(request, telegram):
        nonlocal seen
        if type(request) is apci.PropertyDescriptionRead and request.property_id == 13 and request.object_index == 4:
            seen += 1
            if seen == 2: telegram.payload.access = 0xfe
    report = run(Connection(drift))
    assert not report['complete'] and report['status'] == 'mismatch'


def test_write_rights_are_reported_without_authorization_or_write():
    conn = Connection()
    conn.descriptions[4, 13][3] = 0xf0
    report = run(conn)
    assert report['complete']
    assert any(r['property_id'] == 13 and r['status'] == 'access_denied' for r in report['rights'])
    assert not report['mutation_attempted']


def test_shared_lock_and_cancellation_release_connection():
    async def scenario():
        entered = asyncio.Event()
        async def block(request, telegram):
            entered.set()
            await asyncio.Future()
        management, lock = Management(Connection(block)), asyncio.Lock()
        task = asyncio.create_task(inspect_archive(ARCHIVE.read_bytes(), management, bus_lock=lock))
        await asyncio.wait_for(entered.wait(), 1)
        assert lock.locked()
        task.cancel()
        with pytest.raises(asyncio.CancelledError): await task
        assert not lock.locked() and management.opened == management.closed == 1
    asyncio.run(scenario())


def test_lock_wait_obeys_total_timeout_without_opening_connection():
    async def scenario():
        lock = asyncio.Lock()
        management = Management(Connection())
        async with lock:
            report = await inspect_archive(ARCHIVE.read_bytes(), management, bus_lock=lock, timeout=.01)
            assert report['status'] == 'timeout' and management.opened == 0
    asyncio.run(scenario())


def test_cleanup_failure_invalidates_complete_observation():
    class BrokenCleanup(Management):
        @asynccontextmanager
        async def connection(self, address):
            try: yield self.conn
            finally: raise ManagementConnectionError('Disconnect failed')
    async def scenario():
        return await inspect_archive(ARCHIVE.read_bytes(), BrokenCleanup(Connection()), bus_lock=asyncio.Lock())
    report = asyncio.run(scenario())
    assert not report['complete'] and report['status'] == 'management_error'


@pytest.mark.parametrize('raw, kwargs, error, match', [
    pytest.param(ARCHIVE.read_bytes(), {'address': '1.1.8'}, ValueError, 'weicht von der Adresse des Kandidaten ab', id='address'),
    pytest.param(b'not an archive', {}, ValueError, 'Kandidatenarchiv ist ungültig', id='archive'),
    pytest.param(current_archive('1.1.14'), {}, ValueError, 'System-B-Restore-Kandidat', id='other_device'),
    pytest.param(ARCHIVE.read_bytes(), {'timeout': float('nan')}, ValueError, 'Zeitlimit der Vorprüfung ist ungültig', id='timeout'),
    pytest.param(ARCHIVE.read_bytes(), {'bus_lock': None}, TypeError, 'Shared bus lock required', id='lock'),
])
def test_invalid_offline_inputs_never_open_management(raw, kwargs, error, match):
    async def scenario():
        management = Management(Connection())
        with pytest.raises(error, match=match): await inspect_archive(raw, management, **{'bus_lock': asyncio.Lock(), **kwargs})
        assert management.opened == 0
    asyncio.run(scenario())


@pytest.mark.parametrize('phase', ['open', 'close'])
def test_connection_open_and_cleanup_have_bounded_deadlines(phase):
    class HangingContext:
        def __init__(self, phase): self.phase = phase
        async def __aenter__(self):
            if self.phase == 'open': await asyncio.Future()
            return Connection()
        async def __aexit__(self, *args):
            if self.phase == 'close': await asyncio.Future()
    class HangingManagement:
        def __init__(self, phase): self.phase = phase
        def connection(self, address): return HangingContext(self.phase)
    async def scenario():
        lock = asyncio.Lock()
        report = await inspect_archive(ARCHIVE.read_bytes(), HangingManagement(phase),
                                       bus_lock=lock, request_timeout=.01)
        assert report['status'] == 'timeout' and not report['complete'] and not lock.locked()
    asyncio.run(scenario())


PREFLIGHT_URL = '/api/devices/929a318b0985597bb2521292262c1dee/configuration/download-preflight'


@pytest.fixture
def preflight_api(tmp_path, monkeypatch):
    """The app with a fake bus; the first observation blocks on the bus until `release` is set."""
    import threading
    from fastapi.testclient import TestClient
    from knxplain.web import app as app_module
    from knxplain.configuration.service import ConfigurationDraft
    from knxplain.projects.storage import ProjectStore
    from cross_cutting.test_controls import FakeBus

    entered, release = threading.Event(), threading.Event()

    async def pause(request, telegram):
        if not entered.is_set():
            entered.set()
            while not release.is_set():
                await asyncio.sleep(.01)
    conn = Connection(pause)
    bus = FakeBus()
    bus.management = Management(conn)
    monkeypatch.setattr(app_module, 'BusMonitor', lambda *a, **kw: bus)

    def archive(self, address, values, fingerprint):
        if fingerprint != 'current':
            raise ValueError('Stale fingerprint')
        return ARCHIVE.read_bytes()

    def describe(self, address, values, fingerprint):
        if fingerprint != 'current':
            raise ValueError('Stale fingerprint')
        return {}
    monkeypatch.setattr(ConfigurationDraft, 'offline_archive', archive)
    monkeypatch.setattr(ConfigurationDraft, 'describe', describe)
    store = ProjectStore.create(tmp_path / 'project.json', current_project(), 'Preflight')
    with TestClient(app_module.create_app(store=store, gateway_ip='test')) as client:
        yield SimpleNamespace(client=client, store=store, before=store.path.read_bytes(), conn=conn, bus=bus,
                              entered=entered, release=release)


@contextmanager
def observation_in_progress(api):
    """A first preflight holds the shared bus lock inside the block; it is let go when the block ends."""
    with ThreadPoolExecutor(max_workers=1) as executor:
        task = executor.submit(api.client.post, PREFLIGHT_URL, json={'fingerprint': 'current'})
        try:
            assert api.entered.wait(3)
            yield task
        finally:
            api.release.set()


@pytest.mark.parametrize('request_changes, status', [
    pytest.param({'json': {'fingerprint': 'current'}, 'headers': {'Origin': 'https://foreign.test'}}, 403, id='foreign-origin'),
    pytest.param({'json': {'fingerprint': 'stale'}}, 422, id='stale-fingerprint'),
    pytest.param({'json': {'fingerprint': 'current', 'allow_model_exceptions': True}}, 422, id='model-exceptions-not-allowed'),
])
def test_a_refused_preflight_request_never_reaches_the_bus(preflight_api, request_changes, status):
    api = preflight_api
    assert api.client.post(PREFLIGHT_URL, **request_changes).status_code == status
    assert not api.conn.sent
    assert api.store.path.read_bytes() == api.before and not api.bus.writes


@pytest.mark.parametrize('competitor_url, competitor_body', [
    pytest.param(PREFLIGHT_URL, {'fingerprint': 'current'}, id='second-preflight'),
    pytest.param('/api/devices/2917dbd20f7b5633ba519ca8077600e1/configuration/read', {'fingerprint': 'current'}, id='configuration-read'),
])
def test_a_bus_request_during_a_running_observation_is_refused_without_opening_the_bus(preflight_api, competitor_url, competitor_body):
    api = preflight_api
    with observation_in_progress(api):
        assert api.client.post(competitor_url, json=competitor_body).status_code == 409
    assert api.bus.management.opened == api.bus.management.closed == 1


def test_the_observation_completes_and_preserves_the_local_project(preflight_api):
    api = preflight_api
    api.release.set()
    response = api.client.post(PREFLIGHT_URL, json={'fingerprint': 'current'})
    assert response.status_code == 200, response.text
    assert response.json()['complete'] and not response.json()['download_ready']
    assert api.store.path.read_bytes() == api.before and not api.bus.writes
    assert api.bus.management.opened == api.bus.management.closed == 1


def test_read_api_rejects_basis_changed_during_observation(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from knxplain.web import app as app_module
    from knxplain.configuration.service import ConfigurationDraft
    from knxplain.projects.storage import ProjectStore
    from knxplain.projects.format import read_project
    def project_raw():
        return current_project()
    from cross_cutting.test_controls import FakeBus
    from knxplain.configuration.service import ConfigurationError
    basis = {'fingerprint': 'current'}
    async def edit_the_project_during_the_observation(request, telegram):
        basis['fingerprint'] = 'edited'
    bus = FakeBus()
    bus.management = Management(Connection(edit_the_project_during_the_observation))
    monkeypatch.setattr(app_module, 'BusMonitor', lambda *a, **kw: bus)
    def check(fingerprint):
        if fingerprint != basis['fingerprint']: raise ConfigurationError('The project, the product file or the stored reading changed.')
    def archive(self, address, values, fingerprint):
        check(fingerprint)
        return ARCHIVE.read_bytes()
    def describe(self, address, values, fingerprint):
        check(fingerprint)
        return {}
    monkeypatch.setattr(ConfigurationDraft, 'offline_archive', archive)
    monkeypatch.setattr(ConfigurationDraft, 'describe', describe)
    store = ProjectStore.create(tmp_path / 'project.json', project_raw(), 'Preflight')
    with TestClient(app_module.create_app(store=store, gateway_ip='test')) as client:
        response = client.post('/api/devices/929a318b0985597bb2521292262c1dee/configuration/download-preflight', json={'fingerprint': 'current'})
        assert response.status_code == 422 and 'changed' in response.text
    assert bus.management.opened == bus.management.closed == 1


def test_device_control_drift_is_checked_after_observation():
    reads = 0
    async def drift(request, telegram):
        nonlocal reads
        if type(request) is apci.PropertyValueRead and request.property_id == 14:
            reads += 1
            if reads == 2: telegram.payload.data = b'\x04'
    report = run(Connection(drift))
    assert report['status'] == 'mismatch' and not report['complete']
    assert not report['identity_matches'] and not report['mutation_attempted']


def test_preflight_run_cannot_dispatch_inherited_download_workflow():
    from knxplain.downloads.preflight import DownloadPreflight
    image, contract = copy.deepcopy(candidate())
    conn = Connection()
    engine = DownloadPreflight(image, ReadOnlyManagementAdapter(conn, '1.1.7'), contract, .1)
    with pytest.raises(PropertyAccessError): asyncio.run(engine.run())
    assert not conn.sent
