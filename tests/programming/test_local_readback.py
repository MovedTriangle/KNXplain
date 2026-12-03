"""Job 757635a5 on an AKS-1210: the draft held channel texts (local, ETS project only) next to a new link. The device
read back exactly the written bytes, but the check expected the local texts in the device (delivery_unknown)."""
from fixture_data import current_archive
import asyncio
import copy
import hashlib
import json
from types import SimpleNamespace

import pytest

from knxplain.devices.profile import archive_application
from knxplain.products.parameters import describe_parameters
from knxplain.programming.job import ProgrammingJob, check_snapshot, context_for

RAW = current_archive('1.1.19')  # System B 07B0 (Enertex): real jobs are possible and the product has local fields
LOCAL = next(r['id'] for r in describe_parameters(archive_application(RAW)[0]) if r['local'])


def readback(image):
    """The device after a correct job: the reading with the written segment bytes."""
    snapshot = copy.deepcopy(image['source_snapshot'])
    written = {segment['id']: segment['data_hex'] for segment in image['segments']}
    for segment in snapshot['segments']:
        segment['data_hex'] = written.get(segment['id'], segment['data_hex'])
        segment['sha256'] = hashlib.sha256(bytes.fromhex(segment['data_hex'])).hexdigest()
    return snapshot


def context(value):
    return context_for(RAW, {LOCAL: value}, '00837a843ab6', simulated=True)


def test_a_local_text_in_the_job_is_not_expected_in_the_device():
    ctx = context('Abstellkammer Licht')
    check_snapshot(ctx, readback(ctx.candidate()), desired=True)


def test_a_readback_of_the_old_state_still_fails_for_a_device_value():
    ctx = context('x')
    image = ctx.candidate()
    broken = readback(image)
    broken['segments'][0]['data_hex'] = 'ff' * broken['segments'][0]['size']
    with pytest.raises(ValueError):
        check_snapshot(ctx, broken, desired=True)


def stored_job(folder, parameters, **report):
    """A real job as the service stores it at the start; the constructor of ProgrammingJob checks the folder."""
    source = {'device_id': '0e0190a39c9e435b8cb933f6871a0572', 'profile_name': 'mdt_technologies_aks_1210_03_0e0190a39c9e435b8cb933f6871a0572',
              'address': '1.1.19', 'serial_number': '00837a843ab6', 'parameters': parameters,
              'archive_sha256': hashlib.sha256(RAW).hexdigest(), 'mode': 'real'}
    digest = hashlib.sha256(json.dumps(source, sort_keys=True).encode()).hexdigest()
    (folder / 'source.json').write_text(json.dumps(source))
    (folder / 'report.json').write_text(json.dumps({**{k: v for k, v in source.items() if k != 'mode'}, 'approval_digest': digest,
                                                    'simulated': False, 'status': 'queued', **report}))
    (folder / 'candidate.zip').write_bytes(RAW)
    return ProgrammingJob(folder, SimpleNamespace(simulated=False))


def test_a_verified_job_reports_no_device_value_for_a_local_text(tmp_path):
    ctx = context_for(RAW, {LOCAL: 'x'}, '00837a843ab6', simulated=False)
    job = stored_job(tmp_path, {LOCAL: 'x'})
    asyncio.run(job.verified(readback(ctx.candidate())))
    report = json.loads((tmp_path / 'report.json').read_text())
    assert report['status'] == 'completed' and report['actual_values'] == {LOCAL: None}
