"""Real System B partial jobs: same candidate as the offline job, admitted only per proven mode or as first trial.

1.1.7 System B archive (07B0) with a synthetic link draft; no bus access.
"""
from fixture_data import current_archive
import asyncio
import io
import json
import zipfile

import pytest

from knxplain.configuration.archive import package_image
from knxplain.configuration.image import build_image
from knxplain.downloads.candidate import archive_input
from knxplain.programming import execution_policy
from knxplain.programming.job import context_for
from knxplain.programming.release_gate import GateEvidence, proven_partial_modes, trial_proves
from knxplain.simulation.system_b import SystemBExecution
from programming.test_release_gate_trials import DEVICE, GATEWAY, trial
from programming.test_release_gate_evidence import SERIAL

RAW = current_archive('1.1.7')
NEW_LINK = [15, '3/7/200']


def linked_archive():
    """The 1.1.7 archive with object 15 linked to a free group address: a group-mode change."""
    app, image = SystemBExecution(RAW).source()
    snapshot = image['source_snapshot']
    configuration = {'links': [*snapshot['tables']['links'], NEW_LINK], 'flags': {}}
    linked = build_image(app, snapshot, {}, address=image['address'], product_sha256=image['product_sha256'],
                         load_context=image.get('load_context'), table_configuration=configuration)
    with zipfile.ZipFile(io.BytesIO(RAW)) as archive:
        product = archive.read('product.knxprod')
    return package_image(linked, product, json.dumps(snapshot).encode())


@pytest.fixture
def proven_mask(monkeypatch):
    """The mask itself has its hardware evidence (decision E2); the partial mode still needs its own."""
    monkeypatch.setattr(execution_policy, 'HARDWARE_PROVEN_MASKS', frozenset({0x0705, 0x07B0}))


def test_real_partial_context_matches_offline_candidate(proven_mask):
    raw = linked_archive()
    offline = context_for(raw, {}, SERIAL, simulated=True, download_mode='grp')
    real = context_for(raw, {}, SERIAL, download_mode='grp', proven_partial_modes=frozenset({'grp'}))
    assert type(real).__name__ == 'RealSystemBExecution' and real.download_mode == 'grp'
    candidate = real.candidate()
    assert NEW_LINK in candidate['tables']['links']
    assert json.dumps(candidate, sort_keys=True) == json.dumps(offline.candidate(), sort_keys=True)
    assert real.contract() == offline.contract()


@pytest.mark.parametrize('mode', ['par', 'grp', 'par,grp'])
def test_real_partial_refused_without_partial_evidence(proven_mask, mode):
    with pytest.raises(ValueError, match=f'Teilprogrammierung im Modus {mode}.*Hardwarenachweis'):
        context_for(RAW, {}, SERIAL, download_mode=mode)


@pytest.fixture
def par_evidence():
    """Gate evidence with one completed `par` trial of the device."""
    return GateEvidence(serial_number=SERIAL, trials=(trial(download_mode='par'),), gateway=dict(GATEWAY),
                        device_id=DEVICE)


def test_a_par_trial_proves_exactly_the_mode_par(par_evidence):
    assert proven_partial_modes(par_evidence, archive_input(RAW)[0]) == frozenset({'par'})


def test_real_partial_is_allowed_for_a_mode_with_its_own_evidence(proven_mask):
    context = context_for(RAW, {}, SERIAL, download_mode='par', proven_partial_modes=frozenset({'par'}))
    assert context.download_mode == 'par'


def test_real_partial_is_refused_for_a_mode_the_evidence_does_not_cover(proven_mask):
    with pytest.raises(ValueError, match='Teilprogrammierung im Modus grp.*Hardwarenachweis'):
        context_for(linked_archive(), {}, SERIAL, download_mode='grp', proven_partial_modes=frozenset({'par'}))


@pytest.mark.usefixtures('unproven_07b0')
def test_mode_evidence_does_not_replace_the_mask_evidence():
    with pytest.raises(ValueError, match='0x07B0.*nicht freigegeben'):
        context_for(RAW, {}, SERIAL, download_mode='par', proven_partial_modes=frozenset({'par'}))


@pytest.mark.usefixtures('unproven_07b0')
def test_first_trial_partial_job_needs_no_mode_evidence_but_must_change_nothing():
    context = context_for(RAW, {}, SERIAL, download_mode='grp', first_hardware_trial=True)
    assert type(context).__name__ == 'RealSystemBExecution' and context.download_mode == 'grp'
    with pytest.raises(ValueError, match='Ein erster Hardwareversuch darf nichts ändern.'):
        context_for(linked_archive(), {}, SERIAL, download_mode='grp', first_hardware_trial=True)


def test_evidence_of_another_device_proves_no_mode():
    evidence = GateEvidence(serial_number=SERIAL, trials=(trial(download_mode='par', device_id='f' * 32),),
                            gateway=dict(GATEWAY), device_id=DEVICE)
    assert proven_partial_modes(evidence, archive_input(RAW)[0]) == frozenset()


def stub_adapter(context):
    from types import SimpleNamespace
    from knxplain.programming.adapter.system_b import RealSystemBAdapter
    xknx = SimpleNamespace(connection_manager=SimpleNamespace(connected_since=1), current_address='1.1.250')
    return RealSystemBAdapter(xknx, context, gateway={}, journal=lambda audit: None, allow_mutations=True)


def test_the_real_adapter_allows_exactly_the_operations_of_the_partial_plan(proven_mask):
    from knxplain.downloads.system_b import prepare_mcb_plan
    context = context_for(linked_archive(), {}, SERIAL, download_mode='grp', proven_partial_modes=frozenset({'grp'}))
    plan, contract = context.partial().candidate()['bound_load_plan'], context.contract()
    if contract.get('mcb_crc_owner') == 'device_on_loaded':
        plan, _ = prepare_mcb_plan(plan, contract)
    adapter = stub_adapter(context)
    operations = plan['operations']
    assert adapter.property_ops == [op for op in operations if op['operation'] == 'LdCtrlWriteProp']
    assert [op for op, _ in adapter.memory_ops] == [op for op in operations
                                                    if op['operation'] in {'LdCtrlWriteRelMem', 'LdCtrlWriteMem'}]
    assert adapter.events == {(int(op['attributes']['LsmIdx']), bytes.fromhex(op['load_event']['data_hex']))
                              for op in operations if 'load_event' in op}
    full = context_for(linked_archive(), {}, SERIAL, first_hardware_trial=False, proven_partial_modes=frozenset())
    assert stub_adapter(full).property_ops != adapter.property_ops


def test_a_real_partial_execution_is_approved_for_its_own_mode(proven_mask):
    context = context_for(linked_archive(), {}, SERIAL, download_mode='grp', proven_partial_modes=frozenset({'grp'}))
    assert context.approved_download_mode == 'grp' and context.approve_full_download is False
    context.validate(context.candidate(), stub_adapter(context), context.contract())


@pytest.mark.parametrize('changes', [dict(approved_download_mode='par'),
                                     dict(approve_full_download=True, approved_download_mode=''),
                                     dict(approve_basic_restart=False)],
                         ids=['approval of another mode', 'full download approval instead of the mode', 'no basic restart approval'])
def test_a_real_partial_execution_needs_the_approval_of_its_own_mode(proven_mask, changes):
    from dataclasses import replace
    context = context_for(linked_archive(), {}, SERIAL, download_mode='grp', proven_partial_modes=frozenset({'grp'}))
    other = replace(context, **changes)
    with pytest.raises(ValueError, match='Freigabe für diesen Downloadumfang'):
        other.validate(other.candidate(), stub_adapter(other), other.contract())


def test_an_unadmitted_partial_mode_stops_before_any_exchange(proven_mask):
    import asyncio
    from dataclasses import replace
    from knxplain.programming.backend import ProgrammingBackend
    context = context_for(RAW, {}, SERIAL, download_mode='par', proven_partial_modes=frozenset({'par'}))
    other = replace(context, approved_download_mode='grp')
    sent = []

    class NoBus:
        connection_manager, current_address = type('M', (), {'connected_since': 1})(), '1.1.250'

        def __getattr__(self, name):
            sent.append(name)
            raise AssertionError('no bus access expected')
    result = asyncio.run(ProgrammingBackend(NoBus(), '192.0.2.10').execute(other, lambda audit: None))
    assert not result['success'] and 'Freigabe für diesen Downloadumfang' in result['error']['message']
    assert sent == []


@pytest.mark.e2e
def test_a_real_group_mode_job_runs_through_the_backend_and_reads_back_the_link(proven_mask):
    from types import SimpleNamespace
    from knxplain.configuration.reader import read_configuration
    from knxplain.programming.backend import ProgrammingBackend
    from knxplain.simulation.system_b_reading import SystemBReading
    from programming.test_system_b_real import Tunnel
    context = context_for(linked_archive(), {}, SERIAL, download_mode='grp', proven_partial_modes=frozenset({'grp'}))
    baseline = context.partial()
    tunnel = Tunnel(SimpleNamespace(archive=baseline.archive, parameters=(), candidate=baseline.candidate), serial=SERIAL)
    app, original, _ = baseline.source()
    reader = SystemBReading(tunnel.device, app, original)  # seeds the device with the reading, as the offline job does
    journal = []

    def read_back():  # the offline reader of the device model; the tunnel stub only carries the job's services
        return asyncio.run(read_configuration(reader, original['address'], app, original['product_sha256']))
    before = read_back()
    assert NEW_LINK not in before['tables']['links']
    report = asyncio.run(ProgrammingBackend(tunnel, '192.0.2.10').execute(context, journal.append))
    assert report['success'], report.get('error')
    assert report['partial_mode'] == 'grp' and report['simulation_only'] is False
    assert journal[-1]['restart_dispatched'] is True and journal[-1]['mutations']
    after = read_back()
    assert NEW_LINK in after['tables']['links']
    assert after['segments'] == before['segments']


def run_real_partial_job(mode):
    """A real parameter job (`par`, `par,grp`) through the backend on the simulated device, with both readings.

    Returns the archive and parameters of the job, the backend report, the journal and the readings before and after.
    """
    from types import SimpleNamespace
    from knxplain.configuration.reader import read_configuration
    from knxplain.programming.backend import ProgrammingBackend
    from knxplain.simulation.system_b_reading import SystemBReading
    from programming.test_programming_system_b import KEY
    from programming.test_system_b_real import Tunnel
    raw, parameters = (linked_archive() if mode == 'par,grp' else RAW), {KEY: '1'}
    context = context_for(raw, parameters, SERIAL, download_mode=mode, proven_partial_modes=frozenset({mode}))
    baseline = context.partial()  # carries the unchanged start state of the device, not the parameters
    tunnel = Tunnel(SimpleNamespace(archive=baseline.archive, parameters=(), candidate=baseline.candidate), serial=SERIAL)
    app, original, _ = baseline.source()
    reader = SystemBReading(tunnel.device, app, original)
    journal = []

    def read_back():
        return asyncio.run(read_configuration(reader, original['address'], app, original['product_sha256']))
    before = read_back()
    report = asyncio.run(ProgrammingBackend(tunnel, '192.0.2.10').execute(context, journal.append))
    return raw, parameters, report, journal, before, read_back()


def read_candidate(mode):
    raw = linked_archive() if mode == 'par,grp' else RAW
    from programming.test_programming_system_b import KEY
    return context_for(raw, {KEY: '1'}, SERIAL, download_mode=mode, proven_partial_modes=frozenset({mode})).candidate()


def parameter_segment_hex(image, mode):
    """Data of the one parameter segment (offset 0 of the application program object) of an image or a reading."""
    from knxplain.downloads.partial import parameter_segments, partial_profile
    app, original = SystemBExecution(RAW).source()
    segment_id = parameter_segments(read_candidate(mode), partial_profile(app, original)['application_object'])[0]['id']
    return next(s['data_hex'] for s in image['segments'] if s['id'] == segment_id)


@pytest.mark.e2e
@pytest.mark.parametrize('mode', ['par', 'par,grp'])
def test_a_real_partial_job_runs_through_the_backend_and_reads_back(proven_mask, mode):
    _, _, report, journal, before, after = run_real_partial_job(mode)
    assert report['success'] is True, report.get('error')
    assert report['partial_mode'] == mode and report['simulation_only'] is False
    assert journal[-1]['restart_dispatched'] is True and journal[-1]['mutations']
    assert after['segments'] != before['segments']
    assert parameter_segment_hex(after, mode) == parameter_segment_hex(read_candidate(mode), mode)
    assert parameter_segment_hex(after, mode) != parameter_segment_hex(before, mode)
    if mode == 'par':
        assert after['tables'] == before['tables']
    else:
        assert NEW_LINK not in before['tables']['links'] and NEW_LINK in after['tables']['links']


@pytest.mark.e2e
@pytest.mark.parametrize('mode', ['par', 'par,grp'])
def test_a_real_partial_job_report_proves_its_partial_selection(proven_mask, mode):
    """The report is shaped like trial() and carries the values of the run and the readings, not placeholders."""
    import hashlib
    raw, parameters, result, journal, before, after = run_real_partial_job(mode)
    assert result['success'] is True, result.get('error')
    report = trial(download_mode=mode, parameters=parameters, candidate_archive=raw,
                   archive_sha256=hashlib.sha256(raw).hexdigest(), success=result['success'],
                   simulated=result['simulation_only'], restart_dispatched=journal[-1]['restart_dispatched'],
                   before_reading=before, verified_reading=after)

    def proven(candidate_report):
        return trial_proves(candidate_report, archive_input(RAW)[0], device_id=DEVICE, serial_number=SERIAL,
                            gateway=dict(GATEWAY))
    assert 'PARTIAL_SELECTION:' + mode in proven(report)
    assert proven({**report, 'verified_reading': before}) == frozenset()  # negative control: nothing was read back


def stored_trial(tmp_path, mode):
    """A completed real partial job of the project device in the service's job folder."""
    from cross_cutting.test_gate_report import DEVICE as PROJECT_DEVICE
    from programming.test_release_gate_trials import write_job
    write_job(tmp_path / 'programming-jobs' / ('a' * 32), trial(device_id=PROJECT_DEVICE, download_mode=mode))


def real_preview(client, mode, **changes):
    from programming.test_first_hardware_trial import trial_preview
    return trial_preview(client, first_hardware_trial=False, download_mode=mode, **changes)


def test_service_derives_the_mode_evidence_from_the_device_jobs(tmp_path, proven_mask):
    from programming.test_first_hardware_trial import trial_app
    from cross_cutting.test_gate_report import DEVICE as PROJECT_DEVICE
    client, service = trial_app(tmp_path)
    with client:
        refused = real_preview(client, 'par')
        assert refused.status_code == 422 and 'Hardwarenachweis' in refused.json()['detail']
        stored_trial(tmp_path, 'par')
        assert service.proven_partial_modes(PROJECT_DEVICE, RAW) == frozenset({'par'})
        assert real_preview(client, 'grp').status_code == 422
        review = real_preview(client, 'par')
        assert review.status_code == 200, review.text
        assert review.json()['download_mode'] == 'par'


@pytest.mark.integration
def test_a_started_real_partial_job_rebuilds_its_context_with_the_mode_evidence(tmp_path, proven_mask):
    from programming.test_first_hardware_trial import trial_app
    from cross_cutting.test_gate_report import DEVICE as PROJECT_DEVICE
    from programming.test_programming import finished
    client, service = trial_app(tmp_path)
    stored_trial(tmp_path, 'par')
    with client:
        review = real_preview(client, 'par').json()
        started = client.post(f'/api/devices/{PROJECT_DEVICE}/programming/execute', json={
            'review_token': review['review_token'], 'approval_digest': review['approval_digest'], 'confirmed': True})
        assert started.status_code == 202, started.text
        report = finished(client, started.json()['job_id'])
    # the test bus refuses its backend: the job got past the context with its mode evidence and wrote nothing
    assert report['status'] == 'failed_before_write' and 'Kein Buszugriff im Test' in report['error'], report


@pytest.mark.integration
def test_the_read_only_recovery_of_a_real_partial_job_needs_no_mode_evidence(tmp_path, proven_mask):
    import json
    import shutil
    from programming.test_first_hardware_trial import trial_app
    from cross_cutting.test_gate_report import DEVICE as PROJECT_DEVICE
    from programming.test_programming import finished
    client, service = trial_app(tmp_path)
    stored_trial(tmp_path, 'par')
    with client:
        review = real_preview(client, 'par').json()
        job_id = client.post(f'/api/devices/{PROJECT_DEVICE}/programming/execute', json={
            'review_token': review['review_token'], 'approval_digest': review['approval_digest'],
            'confirmed': True}).json()['job_id']
        finished(client, job_id)
        path = service.folder(job_id) / 'report.json'
        path.write_text(json.dumps({**json.loads(path.read_text()), 'status': 'delivery_unknown', 'write_attempted': True}))
        shutil.rmtree(tmp_path / 'programming-jobs' / ('a' * 32))  # the mode evidence is gone
        assert client.post(f'/api/programming/{job_id}/recover').status_code == 202
        report = finished(client, job_id)
    # recovery got past the context without mode evidence and stopped only at the test bus
    assert 'Kein Buszugriff im Test' in report['error'] and 'Hardwarenachweis' not in report['error'], report


@pytest.mark.usefixtures('unproven_07b0')
def test_a_real_first_trial_partial_preview_needs_no_mode_evidence(tmp_path):
    from programming.test_first_hardware_trial import observed_path, trial_app, trial_preview
    from cross_cutting.test_gate_report import DEVICE as PROJECT_DEVICE
    client, service = trial_app(tmp_path)
    with client:
        service.observe_path(PROJECT_DEVICE, observed_path())
        review = trial_preview(client, download_mode='grp')
        assert review.status_code == 200, review.text
        assert review.json()['download_mode'] == 'grp' and review.json()['first_hardware_trial'] is True
