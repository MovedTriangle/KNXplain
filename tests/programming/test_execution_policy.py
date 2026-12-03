"""Hardware evidence per mask (A4): 07B0 is proven by the real null job on 1.1.7 (job bdd000c1).
A first trial binds to mask and mode (A5): a partial mode on a proven mask may run one null job as its trial."""
import json
from types import SimpleNamespace

import pytest

from cross_cutting.test_release_gate_baseline import RAW
from knxplain.programming import execution_policy
from knxplain.programming.service import Programming
from programming.test_release_gate_evidence import SERIAL
from programming.test_release_gate_trials import DEVICE, trial

APP_07B0 = SimpleNamespace(mask_version=0x07B0)


def test_07b0_is_hardware_proven():
    execution_policy.require_hardware_evidence(APP_07B0)


def test_a_proven_mask_gets_no_second_full_first_trial():
    with pytest.raises(ValueError, match='nicht vorgesehen'):
        execution_policy.require_hardware_evidence(APP_07B0, first_hardware_trial=True)


@pytest.mark.parametrize('mode', ['grp', 'par', 'par,grp'])
def test_a_partial_mode_on_a_proven_mask_may_run_a_first_trial(mode):
    execution_policy.require_trial_mask(APP_07B0, mode)
    execution_policy.require_hardware_evidence(APP_07B0, first_hardware_trial=True, download_mode=mode)


def test_a_partial_first_trial_needs_a_proven_mask():
    with pytest.raises(ValueError, match='0x0701 nicht vorgesehen'):
        execution_policy.require_trial_mask(SimpleNamespace(mask_version=0x0701), 'grp')


def service(tmp_path, proven):
    """The programming service of a project whose device completed one real job per proven mode."""
    folder = tmp_path / 'programming-jobs'
    for number, mode in enumerate(proven):
        job_id = f'{number:032x}'
        report = trial(download_mode=mode, job_id=job_id)
        (folder / job_id).mkdir(parents=True)
        (folder / job_id / 'candidate.zip').write_bytes(report.pop('candidate_archive'))
        (folder / job_id / 'before.json').write_text(json.dumps(report.pop('before_reading')))
        (folder / job_id / 'verified-reading.json').write_text(json.dumps({'snapshot': report.pop('verified_reading')}))
        (folder / job_id / 'report.json').write_text(json.dumps(report))
    store = SimpleNamespace(data={'devices': {DEVICE: {'knx_serial_number': SERIAL}}}, folder=tmp_path)
    return Programming(SimpleNamespace(store=store), None, None, lambda: None, None, None)


def test_a_partial_first_trial_is_refused_once_the_device_proved_the_mode(tmp_path):
    with pytest.raises(ValueError, match='grp.*schon belegt'):
        service(tmp_path, ['grp']).partial_evidence(DEVICE, RAW, simulated=False, download_mode='grp', first_hardware_trial=True)


def test_a_partial_first_trial_runs_while_the_mode_is_unproven(tmp_path):
    evidence = service(tmp_path, ['par']).partial_evidence(DEVICE, RAW, simulated=False, download_mode='grp',
                                                           first_hardware_trial=True)
    assert evidence == frozenset()
