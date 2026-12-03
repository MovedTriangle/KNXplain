"""Hardware evidence from completed real job reports (decision E4): only for the very device and gateway."""
from copy import deepcopy
import hashlib
import json

import pytest

from knxplain.downloads.candidate import archive_input
from knxplain.i18n import language, using_language
from knxplain.programming.release_gate import GateEvidence, inspect_release_evidence, trial_proves
from cross_cutting.test_release_gate_baseline import NOW, RAW, SNAPSHOT, codes
from programming.test_release_gate_evidence import SERIAL, proven_path

IMAGE = archive_input(RAW)[0]
DEVICE = '0123456789abcdef0123456789abcdef'
GATEWAY = {'host': '192.0.2.10', 'port': 3671, 'transport': 'TUNNELING'}
BASE = {'REAL_TRANSPORT', 'COMPLETION', 'RETENTION_AND_BASE'}


def identity():
    return {'serial_number': SERIAL, 'serial_address_read': {'status': 'confirmed_at_expected_address'}}


def trial(**changes):
    """report.json of a completed real job with the readings the job stored before and after."""
    report = {'job_id': 'a' * 32, 'device_id': DEVICE, 'serial_number': SERIAL, 'address': SNAPSHOT['address'],
              'simulated': False, 'status': 'completed', 'success': True, 'verified': True, 'hardware_verified': True,
              'state_uncertain': False, 'restart_dispatched': True, 'download_mode': 'full',
              'endpoint': dict(GATEWAY), 'connection_epoch': '2026-11-15 10:00:00+00:00',
              'identity_before_capture': identity(), 'identity_after_capture': identity(),
              'parameters': {}, 'first_hardware_trial': True, 'candidate_archive': RAW,
              'archive_sha256': hashlib.sha256(RAW).hexdigest(),
              'before_reading': deepcopy(SNAPSHOT), 'verified_reading': deepcopy(SNAPSHOT)}
    report.update(changes)
    return report


def flipped_reading():
    reading = deepcopy(SNAPSHOT)
    segment = reading['segments'][0]
    segment['data_hex'] = ('00' if segment['data_hex'][:2] != '00' else '01') + segment['data_hex'][2:]
    return reading


@pytest.mark.parametrize('change', [
    pytest.param(dict(verified_reading=flipped_reading()), id='flipped verified reading'),
    pytest.param(dict(candidate_archive=None), id='no candidate archive'),
    pytest.param(dict(candidate_archive=b'not a zip'), id='candidate archive is not a zip'),
    pytest.param(dict(parameters={'unknown': '1'}), id='unknown parameter')])
def test_stored_success_flags_alone_prove_nothing(change):
    """The gate checks the stored verified reading against the job's own candidate again."""
    assert proves(trial(**change)) == frozenset()


def test_a_candidate_other_than_the_approved_archive_proves_nothing():
    import hashlib
    approved = hashlib.sha256(RAW).hexdigest()
    assert proves(trial(archive_sha256=approved)) == BASE
    assert proves(trial(archive_sha256='0' * 64)) == frozenset()
    assert proves(trial(archive_sha256=None)) == frozenset()


def proves(report, **binding):
    values = dict(device_id=DEVICE, serial_number=SERIAL, gateway=GATEWAY)
    values.update(binding)
    return trial_proves(report, IMAGE, **values)


def test_successful_trial_opens_transport_completion_retention():
    assert proves(trial()) == BASE
    evidence = GateEvidence(serial_number=SERIAL, trials=(trial(),), gateway=dict(GATEWAY), device_id=DEVICE)
    report = inspect_release_evidence(RAW, evidence, NOW)
    assert not BASE & codes(report)
    assert {'PARTIAL_SELECTION', 'USER_WRITE_APPROVAL'} <= codes(report) and not report['real_profile_ready']
    assert report['trial_evidence'] == [{'job_id': 'a' * 32, 'endpoint': GATEWAY, 'proves': sorted(BASE)}]


@pytest.mark.parametrize('change,binding', [
    pytest.param(dict(serial_number='000c00500ff2'), {}, id='report of another serial'),
    pytest.param({}, dict(serial_number='000c00500ff2'), id='binding to another serial'),
    pytest.param(dict(device_id='f' * 32), {}, id='report of another device'),
    pytest.param({}, dict(serial_number=None), id='binding without serial'),
    pytest.param(dict(verified_reading={**SNAPSHOT, 'mask': '0x0705'}), {}, id='other mask'),
    pytest.param(dict(verified_reading={**SNAPSHOT, 'program': {**SNAPSHOT['program'], 'version': 17}}), {},
                 id='other program version')])
def test_trial_of_other_device_opens_nothing(change, binding):
    assert proves(trial(**change), **binding) == frozenset()


@pytest.mark.parametrize('change', [dict(success=False), dict(state_uncertain=True), dict(status='delivery_unknown'),
                                    dict(simulated=True), dict(verified=False), dict(hardware_verified=False)])
def test_failed_or_uncertain_trial_opens_nothing(change):
    assert proves(trial(**change)) == frozenset()


def test_partial_trial_opens_only_its_mode():
    assert proves(trial(download_mode='par')) == BASE | {'PARTIAL_SELECTION:par'}
    evidence = GateEvidence(serial_number=SERIAL, trials=(trial(download_mode='grp'),), gateway=dict(GATEWAY),
                            device_id=DEVICE)
    report = inspect_release_evidence(RAW, evidence, NOW)
    assert report['partial_selection_proven'] == ['grp'] and 'PARTIAL_SELECTION' in codes(report)


def moved_reading():
    moved = deepcopy(SNAPSHOT)
    moved['segments'][0]['base_address'] += 16
    return moved


@pytest.mark.parametrize('change,binding,expected', [
    pytest.param({}, dict(gateway={**GATEWAY, 'host': '192.0.2.11'}), {'COMPLETION', 'RETENTION_AND_BASE'},
                 id='other gateway'),
    pytest.param({}, dict(gateway=None), {'COMPLETION', 'RETENTION_AND_BASE'}, id='no gateway'),
    pytest.param(dict(identity_after_capture={'serial_number': '000c00500ff2'}), {}, {'COMPLETION', 'RETENTION_AND_BASE'},
                 id='other serial after the job'),
    pytest.param(dict(restart_dispatched=False), {}, {'REAL_TRANSPORT', 'RETENTION_AND_BASE'}, id='no restart'),
    # a reading that is not Loaded already fails the repeated readback check, so the whole trial proves nothing
    pytest.param(dict(verified_reading={**SNAPSHOT, 'application_load_state_after': '02'}), {}, frozenset(),
                 id='application not loaded'),
    pytest.param(dict(verified_reading=moved_reading()), {}, frozenset(), id='moved verified reading'),
    pytest.param(dict(before_reading=moved_reading()), {}, {'REAL_TRANSPORT', 'COMPLETION'}, id='moved before reading')])
def test_trial_parts_need_their_own_evidence(change, binding, expected):
    assert proves(trial(**change), **binding) == expected


@pytest.mark.parametrize(('broken', 'proven'), [
    ({}, frozenset()),
    ({'device_id': DEVICE}, frozenset()),
    (trial(verified_reading=None), frozenset()),
    (trial(endpoint='x'), {'COMPLETION', 'RETENTION_AND_BASE'}),  # an unknown endpoint proves no real transport
])
def test_unreadable_trial_opens_nothing_or_only_what_it_proves(broken, proven):
    assert proves(broken) == proven


def test_path_from_another_gateway_keeps_the_active_path_closed():
    path = proven_path()
    assert 'ACTIVE_PATH' not in codes(inspect_release_evidence(RAW, GateEvidence(path=path, gateway=dict(GATEWAY)), NOW))
    other = {**GATEWAY, 'host': '192.0.2.11'}
    assert 'ACTIVE_PATH' in codes(inspect_release_evidence(RAW, GateEvidence(path=path, gateway=other), NOW))
    assert 'ACTIVE_PATH' in codes(inspect_release_evidence(RAW, GateEvidence(path=path), NOW))
    assert 'ACTIVE_PATH' in codes(inspect_release_evidence(RAW, GateEvidence(path=proven_path(local_interface=None), gateway=GATEWAY), NOW))


def write_job(folder, report, *, before=SNAPSHOT, after=SNAPSHOT):
    folder.mkdir(parents=True)
    stored = {k: v for k, v in report.items() if k not in {'before_reading', 'verified_reading', 'candidate_archive'}}
    (folder / 'report.json').write_text(json.dumps(stored))
    (folder / 'candidate.zip').write_bytes(report['candidate_archive'])
    (folder / 'before.json').write_text(json.dumps(before))
    (folder / 'verified-reading.json').write_text(json.dumps({'snapshot': after}))


def test_project_evidence_loads_the_real_job_reports_of_the_device(tmp_path):
    jobs = tmp_path / 'programming-jobs'
    write_job(jobs / ('a' * 32), trial())
    write_job(jobs / ('b' * 32), trial(job_id='b' * 32, device_id='f' * 32))
    write_job(jobs / ('c' * 32), trial(job_id='c' * 32, simulated=True))
    (jobs / ('d' * 32)).mkdir()
    (jobs / ('d' * 32) / 'report.json').write_text('{broken')
    project = {'devices': {DEVICE: {'knx_serial_number': SERIAL}}}
    evidence = GateEvidence.from_project(project, DEVICE, jobs_folder=jobs, gateway=GATEWAY)
    assert [t['job_id'] for t in evidence.trials] == ['a' * 32] and evidence.device_id == DEVICE
    assert evidence.trials[0]['verified_reading'] == SNAPSHOT and evidence.trials[0]['before_reading'] == SNAPSHOT
    assert evidence.trials[0]['candidate_archive'] == RAW
    assert not BASE & codes(inspect_release_evidence(RAW, evidence, NOW))
    write_job(jobs / ('e' * 32), trial(job_id='e' * 32), after=flipped_reading())
    forged = GateEvidence.from_project(project, DEVICE, jobs_folder=jobs, gateway=GATEWAY)
    assert [row['job_id'] for row in inspect_release_evidence(RAW, forged, NOW)['trial_evidence']] == ['a' * 32]
    assert GateEvidence.from_project(project, DEVICE, jobs_folder=tmp_path / 'missing').trials == ()


def test_trial_checks_the_archive_in_its_preview_language(tmp_path, monkeypatch):
    from knxplain.programming import job

    folder = tmp_path / ('a' * 32)
    write_job(folder, trial())
    (folder / 'source.json').write_text(json.dumps({'language': 'en'}))
    project = {'devices': {DEVICE: {'knx_serial_number': SERIAL}}}
    evidence = GateEvidence.from_project(project, DEVICE, jobs_folder=tmp_path, gateway=GATEWAY)
    context_for = job.context_for

    def english_context(*args, **kwargs):
        assert language() == 'en'
        return context_for(*args, **kwargs)

    monkeypatch.setattr(job, 'context_for', english_context)
    with using_language('de'):
        assert proves(evidence.trials[0]) == BASE


@pytest.mark.research
def test_project_gate_report_and_cli_show_the_real_job_reports_of_the_device(tmp_path):
    import subprocess
    import sys
    from knxplain.programming.gate_report import inspect_device, open_project_configuration
    from cross_cutting.test_gate_report import DEVICE as PROJECT_DEVICE, make_project, store_identity
    make_project(tmp_path)
    store_identity(tmp_path)
    write_job(tmp_path / 'programming-jobs' / ('a' * 32), trial(device_id=PROJECT_DEVICE))
    store, configuration = open_project_configuration(tmp_path / 'project.json')
    report = inspect_device(configuration, store.data, PROJECT_DEVICE, NOW, jobs_folder=tmp_path / 'programming-jobs')
    assert report['trial_evidence'] == [{'job_id': 'a' * 32, 'endpoint': GATEWAY,
                                         'proves': ['COMPLETION', 'RETENTION_AND_BASE']}]
    assert 'REAL_TRANSPORT' in codes(report), 'offline there is no active gateway to bind the transport to'
    output = tmp_path / 'report.json'
    result = subprocess.run([sys.executable, 'scripts/offline/inspect_release_evidence.py', '--output', str(output),
                             '--project', str(tmp_path / 'project.json'), '--device-id', PROJECT_DEVICE],
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert [row['job_id'] for row in json.loads(output.read_text())['trial_evidence']] == ['a' * 32]


def test_a_stored_before_reading_must_be_the_source_state_of_the_candidate():
    """Plan C5: the gate checks the stored before reading against the candidate's source state again; a reading with
    the same layout but other bytes proves no retention."""
    assert proves(trial(before_reading=flipped_reading())) == {'REAL_TRANSPORT', 'COMPLETION'}
    assert proves(trial(before_reading=None)) == {'REAL_TRANSPORT', 'COMPLETION'}
    assert proves(trial()) == BASE
