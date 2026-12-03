"""A5: a recovery that settles a job must not keep the error of the earlier run as its current error
(job afe36936 showed status completed with the old readback error)."""
import asyncio
import json

from knxplain.programming.job import context_for
from programming.test_local_readback import LOCAL, RAW, readback, stored_job

OLD = 'ValueError: Zurückgelesene Parameter stimmen nicht mit dem Auftrag überein.'


def verified_job(tmp_path, snapshot):
    """A job whose device state was verified but not yet published locally, with the error of the earlier run."""
    (tmp_path / 'verified-reading.json').write_text(json.dumps({'snapshot': snapshot}))
    return stored_job(tmp_path, {LOCAL: 'x'}, verified=True, status='local_pending', error=OLD)


def test_a_recovered_completed_job_keeps_the_old_error_only_as_history(tmp_path):
    image = context_for(RAW, {LOCAL: 'x'}, '00837a843ab6', simulated=False).candidate()
    report = asyncio.run(verified_job(tmp_path, readback(image)).recover())
    assert report['status'] == 'completed' and report['error'] is None
    assert report['previous_error'] == OLD
    assert json.loads((tmp_path / 'report.json').read_text())['error'] is None


def test_a_recovery_that_fails_again_reports_its_own_error(tmp_path):
    image = context_for(RAW, {LOCAL: 'x'}, '00837a843ab6', simulated=False).candidate()
    broken = readback(image)
    broken['segments'][0]['data_hex'] = 'ff' * broken['segments'][0]['size']
    report = asyncio.run(verified_job(tmp_path, broken).recover())
    assert report['status'] == 'local_pending'
    assert report['error'] == 'ValueError: Die frischen Speicherbereiche stimmen nicht mit dem freigegebenen Stand überein.'
    assert report['previous_error'] == OLD
