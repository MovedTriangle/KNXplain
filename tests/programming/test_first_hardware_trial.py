"""First hardware trial (decision E3): a null job may run before the four hardware-evidence blockers are open.

It changes nothing, admits only the trial masks and still needs identity, baseline, path and the user approval.
No bus access; the 1.1.7 System B archive and a synthetic 07B0 product.
"""
from fixture_data import current_archive, current_fixture_archive
import asyncio
from copy import deepcopy
from datetime import timedelta
import hashlib
import json

import pytest

from family_archives import product_bytes, property_system_b
from family_products import PARAMETER, Management, WirePeer
from knxplain.configuration.archive import package_image
from knxplain.configuration.image import build_image
from knxplain.configuration.reader import read_configuration
from knxplain.programming.execution_policy import require_hardware_evidence
from knxplain.programming.job import context_for, require_unchanged
from fixture_data import fixture_path
from knxplain.programming.release_gate import GateEvidence, ReleaseBlocked, inspect_release_evidence, require_release
from programming.test_execution_profile import application
from programming.test_programming import finished
from cross_cutting.test_release_gate_baseline import NOW, RAW, codes, later_reading
from programming.test_release_gate_evidence import SERIAL, gateway_interface, observation, proven_path

pytestmark = pytest.mark.usefixtures('unproven_07b0')  # tests of the first-trial mechanism (conftest)

E3 = {'RETENTION_AND_BASE', 'COMPLETION', 'REAL_TRANSPORT', 'PARTIAL_SELECTION'}
GATEWAY = {'host': '192.0.2.10', 'port': 3671, 'transport': 'TUNNELING'}


def synthetic_07b0(parameters=None):
    app, peer = property_system_b('MV-07B0')
    product = product_bytes(app)
    sha256 = hashlib.sha256(product).hexdigest()
    snapshot = asyncio.run(read_configuration(Management(WirePeer(app.mask_version, peer)), '1.1.1', app, sha256))
    image = build_image(app, snapshot, parameters or {}, address='1.1.1', product_sha256=sha256)
    return package_image(image, product, json.dumps(snapshot).encode())


def test_first_trial_allows_trial_mask_07b0_without_hardware_proof():
    system_b = application(0x07B0, 'SystemB')
    require_hardware_evidence(system_b, first_hardware_trial=True)
    with pytest.raises(ValueError, match='0x07B0.*nicht freigegeben'):
        require_hardware_evidence(system_b)


@pytest.mark.parametrize('mask,model', [(0x0705, 'BimM112'), (0x17B0, 'SystemB'), (0x0701, 'BimM112')],
                         ids=['0705', '17B0', '0701'])
def test_first_trial_refuses_a_mask_outside_the_trial_masks(mask, model):
    with pytest.raises(ValueError, match=f'erster Hardwareversuch ist für Maske 0x{mask:04X} nicht vorgesehen'):
        require_hardware_evidence(application(mask, model), first_hardware_trial=True)


@pytest.mark.parametrize('simulated', [False, True])
def test_first_trial_on_a_mask_outside_the_trial_masks_is_refused_in_the_context(simulated):
    led = current_fixture_archive(fixture_path('archives/led-parameter-write/corrected-task-candidate.zip')).read_bytes()  # mask 0705
    with pytest.raises(ValueError, match='erster Hardwareversuch ist für Maske 0x0705 nicht vorgesehen'):
        context_for(led, {}, '00010203abcd', simulated=simulated, first_hardware_trial=True)


def candidate():
    return deepcopy(context_for(RAW, {}, SERIAL, first_hardware_trial=True).candidate())


def flip(hex_text):
    return ('00' if hex_text[:2] != '00' else '01') + hex_text[2:]


def test_first_trial_accepts_an_unchanged_candidate():
    require_unchanged(candidate())


def change_segment(image):
    image['segments'][0]['data_hex'] = flip(image['segments'][0]['data_hex'])


def change_tables(image):
    image['tables'] = {**image['tables'], 'links': [*image['tables'].get('links', []), [99, '31/7/255']]}


def change_object_table(image):
    image['group_object_table'] = {**(image.get('group_object_table') or {}), 'sha256': '0' * 64}


@pytest.mark.parametrize('change', [change_segment, change_tables, change_object_table],
                         ids=['segment', 'tables', 'object table'])
def test_first_trial_compares_segments_tables_and_object_table_without_parameters(change):
    image = candidate()
    change(image)
    assert not image['parameters'] and not image['changes']
    with pytest.raises(ValueError, match='Ein erster Hardwareversuch darf nichts ändern.'):
        require_unchanged(image)


def plan_writes(image):
    return [op for op in image['bound_load_plan']['operations'] if op['operation'] == 'LdCtrlWriteProp']


def test_first_trial_refuses_a_planned_property_write_that_differs_from_the_reading():
    image = candidate()
    application_id = next(op for op in plan_writes(image) if op['attributes']['PropId'] == '13')
    application_id['prepared_data_hex'] = flip(application_id['prepared_data_hex'])
    with pytest.raises(ValueError, match='Ein erster Hardwareversuch darf nichts ändern.'):
        require_unchanged(image)


@pytest.mark.parametrize('object_index,property_id', [('0', '86'), ('9', '27')])
def test_first_trial_refuses_a_planned_property_write_the_reading_does_not_contain(object_index, property_id):
    image = candidate()
    extra = deepcopy(plan_writes(image)[0])
    extra['attributes'] = {'ObjIdx': object_index, 'PropId': property_id, 'Verify': 'false', 'InlineData': '00'}
    extra.pop('prepared_data_hex', None)
    extra['inline_data_hex'] = '00'
    image['bound_load_plan']['operations'].append(extra)
    with pytest.raises(ValueError, match=f'Property {object_index}/{property_id}.*Auslesung nicht enthält'):
        require_unchanged(image)


@pytest.mark.parametrize('operation', ['LdCtrlWriteMem', 'LdCtrlWriteRelMem'])
def test_first_trial_refuses_a_planned_memory_write_with_inline_product_data(operation):
    image = candidate()
    image['bound_load_plan']['operations'].append({
        'operation': operation, 'attributes': {'ObjIdx': '4', 'Address': '4096', 'Offset': '0', 'Size': '1',
                                               'InlineData': '00'}, 'inline_data_hex': '00'})
    with pytest.raises(ValueError, match='Speicher mit Daten aus der Produktdatei'):
        require_unchanged(image)


def test_a_product_writing_uncaptured_properties_cannot_run_a_first_trial():
    """Busch-Jaeger 1.1.11 writes properties of object 0 that no reading captures: no uncompared null job."""
    raw = current_archive('1.1.11')
    with pytest.raises(ValueError, match='Auslesung nicht enthält'):
        context_for(raw, {}, '0007f62e0e28', first_hardware_trial=True)


def test_first_trial_context_admits_an_unchanged_07b0_job():
    context = context_for(RAW, {}, SERIAL, first_hardware_trial=True)
    assert type(context).__name__ == 'RealSystemBExecution'
    with pytest.raises(ValueError, match='0x07B0.*nicht freigegeben'):
        context_for(RAW, {}, SERIAL)


def test_first_trial_refuses_any_change():
    context_for(synthetic_07b0(), {}, SERIAL, first_hardware_trial=True)
    changed = synthetic_07b0({PARAMETER: '43'})
    with pytest.raises(ValueError, match='Ein erster Hardwareversuch darf nichts ändern.'):
        context_for(changed, {PARAMETER: '43'}, SERIAL, first_hardware_trial=True)
    with pytest.raises(ValueError, match='Ein erster Hardwareversuch darf nichts ändern.'):
        context_for(changed, {PARAMETER: '43'}, SERIAL, simulated=True, first_hardware_trial=True)


def full_evidence(**changes):
    values = dict(readings=(later_reading(),), serial_number=SERIAL, identity=observation(),
                  path=proven_path(), gateway=dict(GATEWAY))
    values.update(changes)
    return GateEvidence(**values)


def test_first_trial_waives_only_the_four_hardware_evidence_blockers():
    report = inspect_release_evidence(RAW, full_evidence(), NOW, first_hardware_trial=True)
    assert codes(report) == {'USER_WRITE_APPROVAL'}
    assert report['first_hardware_trial'] is True and set(report['waived_for_first_hardware_trial']) == E3
    assert not report['real_profile_ready']
    assert E3 <= codes(inspect_release_evidence(RAW, full_evidence(), NOW))


def test_first_trial_still_requires_identity_baseline_path_and_user_approval():
    report = inspect_release_evidence(RAW, GateEvidence(), NOW, first_hardware_trial=True)
    assert codes(report) == {'HARDWARE_IDENTITY', 'FRESH_BASELINE', 'ACTIVE_PATH', 'USER_WRITE_APPROVAL'}
    stale = proven_path(finished=(NOW - timedelta(hours=25)).isoformat())
    assert 'ACTIVE_PATH' in codes(inspect_release_evidence(RAW, full_evidence(path=stale), NOW, first_hardware_trial=True))
    with pytest.raises(ReleaseBlocked) as error:
        require_release(RAW, full_evidence(), NOW, first_hardware_trial=True)
    assert codes(error.value.report) == {'USER_WRITE_APPROVAL'}


class TunnelBus:
    connected = True
    connection_epoch = 'trial-epoch'
    gateway_endpoint = dict(GATEWAY)
    individual_address = '1.1.250'

    def programming_backend(self, context):
        raise ValueError('Kein Buszugriff im Test.')


def trial_app(tmp_path, *, identity=True, history=True):
    from fastapi.testclient import TestClient
    from knxplain.projects.storage import ProjectStore
    from knxplain.web.app import create_app
    from cross_cutting.test_gate_report import DEVICE, history_file, make_project, store_identity
    make_project(tmp_path)
    if history:
        history_file(tmp_path, later_reading())
    if identity:
        store_identity(tmp_path)
    else:  # the stored serial without a read-only identity observation
        store = ProjectStore.open(tmp_path / 'project.json')
        raw = deepcopy(store.data)
        raw['devices'][DEVICE]['knx_serial_number'] = SERIAL
        store.save('observe_serial', ['serial without observation'], raw)
    app = create_app(store=ProjectStore.open(tmp_path / 'project.json'), products=[tmp_path],
                     draft_path=tmp_path / 'draft.json', configuration_path=tmp_path / 'configuration-draft.json')
    service = app.state.programming
    service.connected_bus, service.clock = TunnelBus, lambda: NOW
    return TestClient(app), service


def trial_preview(client, **changes):
    from cross_cutting.test_gate_report import DEVICE
    fingerprint = client.get(f'/api/devices/{DEVICE}/configuration').json()['fingerprint']
    body = {'fingerprint': fingerprint, 'parameters': {}, 'mode': 'real', 'first_hardware_trial': True, **changes}
    return client.post(f'/api/devices/{DEVICE}/programming/preview', json=body)


def observed_path(endpoint=GATEWAY, epoch='trial-epoch'):
    return proven_path(local_interface=gateway_interface(endpoint, connection_epoch=epoch))


def test_a_preflight_of_an_older_connection_epoch_keeps_active_path_closed(tmp_path, monkeypatch):
    from cross_cutting.test_gate_report import DEVICE
    client, service = trial_app(tmp_path)
    with client:
        service.observe_path(DEVICE, observed_path())
        assert trial_preview(client).status_code == 200
        monkeypatch.setattr(TunnelBus, 'connection_epoch', 'reconnected')
        refused = trial_preview(client)
        assert refused.status_code == 422 and 'ACTIVE_PATH' in refused.json()['detail']
        service.observe_path(DEVICE, observed_path(epoch='reconnected'))
        assert trial_preview(client).status_code == 200


def test_a_preflight_without_connection_epoch_keeps_active_path_closed(tmp_path):
    from cross_cutting.test_gate_report import DEVICE
    client, service = trial_app(tmp_path)
    with client:
        service.observe_path(DEVICE, proven_path(local_interface=gateway_interface(GATEWAY)))
        refused = trial_preview(client)
        assert refused.status_code == 422 and 'ACTIVE_PATH' in refused.json()['detail']


def test_a_malformed_local_interface_keeps_active_path_closed(tmp_path):
    from cross_cutting.test_gate_report import DEVICE
    client, service = trial_app(tmp_path)
    with client:
        service.observe_path(DEVICE, proven_path(local_interface='eth0'))
        refused = trial_preview(client)
        assert refused.status_code == 422 and 'ACTIVE_PATH' in refused.json()['detail']


def test_a_real_first_trial_preview_needs_the_observed_path_identity_and_baseline(tmp_path):
    from cross_cutting.test_gate_report import DEVICE
    client, service = trial_app(tmp_path, identity=False, history=False)
    with client:
        refused = trial_preview(client)
        assert refused.status_code == 422
        assert all(code in refused.json()['detail'] for code in ('ACTIVE_PATH', 'FRESH_BASELINE', 'HARDWARE_IDENTITY'))
        assert 'USER_WRITE_APPROVAL' not in refused.json()['detail'] and 'COMPLETION' not in refused.json()['detail']
        service.observe_path(DEVICE, observed_path({**GATEWAY, 'host': '192.0.2.11'}))
        assert 'ACTIVE_PATH' in trial_preview(client).json()['detail']


@pytest.fixture
def open_trial(tmp_path):
    """A trial app whose active gateway has an observed preflight."""
    from cross_cutting.test_gate_report import DEVICE
    client, service = trial_app(tmp_path)
    with client:
        service.observe_path(DEVICE, observed_path())
        yield client, service


def test_a_real_first_trial_preview_stays_closed_without_a_preflight_of_the_active_gateway(tmp_path):
    client, _ = trial_app(tmp_path)
    with client:
        assert 'ACTIVE_PATH' in trial_preview(client).json()['detail']


def test_a_real_first_trial_preview_opens_with_the_preflight_and_waives_the_hardware_evidence(open_trial):
    client, _ = open_trial
    review = trial_preview(client)
    assert review.status_code == 200, review.text
    body = review.json()
    assert body['first_hardware_trial'] is True and body['release_gate']['blockers'] == ['USER_WRITE_APPROVAL']
    assert set(body['release_gate']['waived_for_first_hardware_trial']) == E3


def test_a_real_first_trial_review_stores_the_trial_flag_in_its_plan(open_trial):
    client, service = open_trial
    body = trial_preview(client).json()
    assert service.reviews[body['review_token']]['plan']['first_hardware_trial'] is True


def test_a_real_preview_without_the_trial_flag_stays_refused_on_the_same_path(open_trial):
    client, _ = open_trial
    assert trial_preview(client, first_hardware_trial=False).status_code == 422


def test_a_real_first_trial_preview_with_a_parameter_change_is_refused(open_trial):
    client, _ = open_trial
    changed = trial_preview(client, parameters={'x': '1'})
    assert changed.status_code == 422 and 'darf nichts ändern' in changed.json()['detail']


@pytest.mark.integration
def test_the_job_report_records_the_trial_flag_and_gateway_and_refuses_a_changed_flag(tmp_path):
    from knxplain.programming.job import ProgrammingJob
    from cross_cutting.test_gate_report import DEVICE
    client, service = trial_app(tmp_path)
    with client:
        service.observe_path(DEVICE, observed_path())
        review = trial_preview(client).json()
        started = client.post(f'/api/devices/{DEVICE}/programming/execute', json={
            'review_token': review['review_token'], 'approval_digest': review['approval_digest'], 'confirmed': True})
        assert started.status_code == 202, started.text
        job = started.json()
        assert job['first_hardware_trial'] is True and job['endpoint'] == GATEWAY
        assert job['connection_epoch'] == 'trial-epoch'
        report = finished(client, job['job_id'])
        assert report['status'] == 'failed_before_write' and not report['write_attempted'], report
    folder = service.folder(job['job_id'])
    report = json.loads((folder / 'report.json').read_text())
    report['first_hardware_trial'] = False
    (folder / 'report.json').write_text(json.dumps(report))
    with pytest.raises(ValueError, match='Hardwareversuchs wurde verändert'):
        ProgrammingJob(folder, None)


@pytest.mark.parametrize('mode', ['simulation', 'real'])
def test_a_first_trial_preview_for_a_mask_outside_the_trial_masks_is_refused(tmp_path, mode):
    from fastapi.testclient import TestClient
    from programming.test_programming import setup
    app, _ = setup(tmp_path)  # MDT actuator, mask 0705
    app.state.programming.connected_bus = TunnelBus
    device = 'e853ca55d7c359e0963e1b093bc4ecef'
    with TestClient(app) as client:
        fingerprint = client.get(f'/api/devices/{device}/configuration').json()['fingerprint']
        response = client.post(f'/api/devices/{device}/programming/preview', json={
            'fingerprint': fingerprint, 'parameters': {}, 'mode': mode, 'first_hardware_trial': True})
        assert response.status_code == 422
        assert response.json()['detail'] == 'Ein erster Hardwareversuch ist für Maske 0x0705 nicht vorgesehen.'


@pytest.mark.integration
def test_a_stored_trial_gate_of_another_archive_is_refused(tmp_path):
    """Plan C5: the release gate of a first trial is bound to the archive of the job."""
    import hashlib
    from knxplain.programming.job import ProgrammingJob
    from cross_cutting.test_gate_report import DEVICE
    client, service = trial_app(tmp_path)
    with client:
        service.observe_path(DEVICE, observed_path())
        review = trial_preview(client).json()
        started = client.post(f'/api/devices/{DEVICE}/programming/execute', json={
            'review_token': review['review_token'], 'approval_digest': review['approval_digest'], 'confirmed': True})
        job = started.json()
        finished(client, job['job_id'])
    folder = service.folder(job['job_id'])
    source = json.loads((folder / 'source.json').read_text())
    assert source['release_gate']['archive_sha256'] == source['archive_sha256']
    source['release_gate']['archive_sha256'] = '0' * 64
    (folder / 'source.json').write_text(json.dumps(source))
    report = json.loads((folder / 'report.json').read_text())
    report['approval_digest'] = hashlib.sha256(json.dumps(source, sort_keys=True).encode()).hexdigest()
    (folder / 'report.json').write_text(json.dumps(report))
    with pytest.raises(ValueError, match='Das Gate des ersten Hardwareversuchs gehört zu einem anderen Archiv.'):
        ProgrammingJob(folder, None)
