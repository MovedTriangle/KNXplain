"""Whole programming flows over the HTTP interface: preview, approval, execution and the finished job.

The device is always a local model. The application runs in the test process without a socket and without a bus: a
flow in the mode `real` gets the socket-free System 7 tunnel of `virtual_tunnel` as its connection. Run these
tests with `-m e2e`. They do not count for the mutation runs.
"""
import json
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from configuration.image_snapshots import ADDRESS, ref
from configuration.service_fixtures import DEVICE, device_row
from knxplain.devices.profile_store import DeviceProfileStore
from knxplain.projects.model import ProjectModel
from knxplain.projects.storage import ProjectStore
from knxplain.storage import locks
from knxplain.web.app import create_app
from programming.virtual_tunnel import VirtualProgrammingBackend
from simulation import system7_data

pytestmark = pytest.mark.e2e

SERIAL = '008300112233'
RUNNING = {'queued', 'reading_before', 'programming', 'reading_after', 'resolving', 'device_verified'}
CHANGE = {ref('byte'): '42'}
# The MDT model completes the load of the application only after a task segment with the program identity.
PROCEDURE = system7_data.SYSTEM7_PROCEDURE.replace(
    '<LdCtrlLoadCompleted LsmIdx="3"/>',
    '<LdCtrlTaskSegment LsmIdx="3" Address="256"/><LdCtrlLoadCompleted LsmIdx="3"/>')


class ModelBus:
    """A tunnel connection whose far end is the local System 7 model. `lose_result` drops the answer of a finished
    download, as a broken connection does."""
    connected = True
    connection_epoch = 'model-epoch'
    gateway_endpoint = {'host': '127.0.0.1', 'port': 3671, 'transport': 'TUNNELING'}
    individual_address = '1.1.255'

    def __init__(self, lose_result=False):
        self.lose_result, self.executions, self.backend = lose_result, 0, None

    def programming_backend(self, context):
        bus = self

        class RealContract(VirtualProgrammingBackend):
            simulated = False

            async def execute(self, context, journal):
                bus.executions += 1
                outcome = await super().execute(context, journal)
                if bus.lose_result:
                    raise TimeoutError('answer lost')
                return outcome
        self.backend = self.backend or RealContract(context)
        return self.backend


def recent():
    return time.strftime('%Y-%m-%dT%H:%M:%S+00:00', time.gmtime(time.time() - 60))


@pytest.fixture
def house(tmp_path, monkeypatch):
    """A project with one System 7 actuator, its product file and a reading that is one minute old."""
    monkeypatch.setattr(locks, 'BUS_LOCK_PATH', str(tmp_path / 'bus.lock'))
    item = system7_data.product('MV-0705', PROCEDURE, program=system7_data.PRODUCT_STYLE + ' PeiType="0"')
    snapshot = system7_data.with_mcb(system7_data.base_reading(item, '0x0705', finished=recent()))
    row = device_row(DEVICE, ADDRESS, communication_object_ids=[], knx_serial_number=SERIAL)
    raw = {'info': {'name': 'House'}, 'devices': {DEVICE: row}, 'communication_objects': {}, 'group_addresses': {},
           'locations': {}, 'group_ranges': {}}
    store = ProjectStore.create(tmp_path / 'project.json', raw, 'House')
    (store.product_data_folder / 'device.knxprod').write_bytes(item.bytes)
    profiles = DeviceProfileStore(store.device_profiles_folder)
    profiles.write_reading(ProjectModel(store.data).device_configuration_identity(DEVICE), {
        'format': 'knxplain-device-reading', 'version': 2, 'device_id': DEVICE,
        'profile_name': row['profile_name'], 'snapshot': snapshot})
    store = ProjectStore.open(store.path)  # the project data also holds facts of the reading
    app = create_app(store=store, products=[store.product_data_folder], draft_path=tmp_path / 'draft.json',
                     configuration_path=tmp_path / 'configuration-draft.json')
    with TestClient(app) as client:
        yield SimpleNamespace(client=client, programming=app.state.programming, store=store)


def configuration(house):
    return house.client.get(f'/api/devices/{DEVICE}/configuration').json()


def preview(house, mode='simulation', parameters=CHANGE):
    answer = house.client.post(f'/api/devices/{DEVICE}/programming/preview', json={
        'fingerprint': configuration(house)['fingerprint'], 'parameters': parameters, 'mode': mode})
    assert answer.status_code == 200, answer.text
    return answer.json()


def approve(house, review, **changes):
    return house.client.post(f'/api/devices/{DEVICE}/programming/execute', json={
        'review_token': review['review_token'], 'approval_digest': review['approval_digest'], 'confirmed': True,
        **changes})


def finished(house, job_id):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        report = house.client.get(f'/api/programming/{job_id}').json()
        if report['status'] not in RUNNING:
            return report
        time.sleep(.01)
    raise AssertionError(f'the job did not end: {report}')


def device_value(house):
    return next(row for row in configuration(house)['parameters'] if row['id'] == ref('byte'))['device_value']


class TestSimulatedJob:
    def test_an_approved_preview_ends_as_a_completed_simulation_and_changes_no_project_file(self, house):
        before = house.store.path.read_bytes()
        review = preview(house)

        started = approve(house, review)
        report = finished(house, started.json()['job_id'])

        assert started.status_code == 202
        assert report['status'] == 'simulation_completed' and report['success'] and report['verified'], report
        assert report['actual_values'] == CHANGE
        assert not (report['written'] or report['hardware_verified'] or report['local_published'])
        assert house.store.path.read_bytes() == before
        assert device_value(house) == '10'

    def test_an_approval_works_only_once(self, house):
        review = preview(house)
        finished(house, approve(house, review).json()['job_id'])

        again = approve(house, review)

        assert again.status_code == 409
        assert len(house.programming.jobs()) == 1

    @pytest.mark.parametrize('changes', [{'confirmed': False}, {'approval_digest': '0' * 64}],
                             ids=['not confirmed', 'other digest'])
    def test_without_the_approval_of_exactly_this_preview_no_job_starts(self, house, changes):
        review = preview(house)

        answer = approve(house, review, **changes)

        assert answer.status_code == 409
        assert house.programming.jobs() == []


class TestRealJobAgainstTheLocalModel:
    def test_a_completed_job_publishes_the_new_reading_and_clears_the_draft(self, house):
        bus = ModelBus()
        house.programming.connected_bus = lambda: bus
        saved = house.client.put(f'/api/devices/{DEVICE}/configuration', json={
            'fingerprint': configuration(house)['fingerprint'], 'parameters': CHANGE})
        assert saved.status_code == 200, saved.text

        report = finished(house, approve(house, preview(house, 'real')).json()['job_id'])

        assert report['status'] == 'completed' and report['hardware_verified'] and report['local_published'], report
        assert device_value(house) == '42'
        assert configuration(house)['proposals'] == {}
        assert bus.executions == 1

    def test_a_lost_answer_is_resolved_by_reading_and_never_by_a_second_download(self, house):
        bus = ModelBus(lose_result=True)
        house.programming.connected_bus = lambda: bus
        job_id = approve(house, preview(house, 'real')).json()['job_id']
        lost = finished(house, job_id)

        answer = house.client.post(f'/api/programming/{job_id}/recover')
        resolved = finished(house, job_id)

        assert lost['status'] == 'delivery_unknown' and lost['state_uncertain'], lost
        assert answer.status_code == 202, answer.text
        assert resolved['status'] == 'completed' and resolved['actual_values'] == CHANGE, resolved
        assert bus.executions == 1

    def test_a_new_connection_after_the_preview_stops_the_job_before_the_first_write(self, house):
        bus = ModelBus()
        house.programming.connected_bus = lambda: bus
        review = preview(house, 'real')
        bus.connection_epoch = 'reconnected'

        answer = approve(house, review)

        assert answer.status_code == 409
        assert house.programming.jobs() == [] and bus.executions == 0


class TestBatch:
    def test_one_approval_runs_the_listed_device_and_completes_the_batch(self, house):
        review = house.client.post('/api/programming/batch/preview', json={'mode': 'simulation', 'devices': [
            {'device_id': DEVICE, 'fingerprint': configuration(house)['fingerprint'], 'parameters': CHANGE}]}).json()

        started = house.client.post('/api/programming/batch/execute', json={
            'batch_token': review['batch_token'], 'batch_digest': review['batch_digest'], 'confirmed': True})
        batch_id = started.json()['batch_id']
        deadline = time.monotonic() + 30
        while (report := house.client.get(f'/api/programming/batch/{batch_id}').json())['status'] == 'running':
            assert time.monotonic() < deadline, report
            time.sleep(.01)

        assert report['status'] == 'completed', json.dumps(report)
        assert [row['status'] for row in report['devices']] == ['simulation_completed']
