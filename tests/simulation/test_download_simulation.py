from fixture_data import current_archive, current_archive_path, current_image
import asyncio
import copy
import json
from pathlib import Path

import pytest

from knxplain.transport.apdu import APDUCapacity
from knxplain.simulation.download import Fault, SimulatedSystemBDevice, SimulationError, simulation_input
from knxplain.simulation.adapter.simulator import _Rehearsal, simulate_archive

ARCHIVE = current_archive_path('1.1.7')


@pytest.fixture
def archive():
    return ARCHIVE.read_bytes()


def run(archive, **kwargs):
    kwargs.setdefault('capacity', APDUCapacity(255, 255))
    return asyncio.run(simulate_archive(archive, **kwargs))


def test_full_schneider_restore_rehearsal_with_new_addresses_and_final_recheck(archive):
    report = run(archive)
    assert report['success'] and report['error'] is None
    assert report['completed_operations'] == list(range(39))
    assert report['bytes_verified'] == 295
    assert not report['written'] and not report['restore_ready'] and not report['download_ready']
    assert not report['simulated_state_uncertain'] and report['simulation_only']
    assert not report['rollback_guaranteed']
    assert len(report['read_image_properties']) == 4
    assert all(r['source'] == 'device_read' for r in report['read_image_properties'])
    trace = report['trace']
    writes = [r for r in trace if r['service'] in {'MemoryWrite', 'UserMemoryWrite'}]
    assert [(r['service'], r['address'], r['count']) for r in writes[:3]] == [
        ('MemoryWrite', 65532, 4), ('UserMemoryWrite', 65536, 15), ('UserMemoryWrite', 65551, 15)]
    assert sum(r['count'] for r in writes) == 295
    assert trace[-1]['service'] == 'Disconnect'
    assert sum(r['service'] == 'Connect' for r in trace) == 2
    assert sum(r['service'] == 'RestartModel' for r in trace) == 1
    # Every allocated reference is freshly read again before the first write.
    for obj in (1, 2, 3, 4):
        refs = [r for r in trace if r['service'] == 'ReadProperty' and r['property_id'] == 7 and r['object_index'] == obj]
        assert len(refs) == 7
    # Both identities are read back after the simulated restart.
    assert any(r['operation_index'] == 38 and r['service'] == 'ReadProperty' and
               r['property_id'] == 13 and r['object_index'] == 4 and r['response_hex'] == '0064184110' for r in trace)


@pytest.mark.parametrize('service,occurrence,kind', [
    ('Connect', 1, 'reject'), ('Identity', 1, 'corrupt'),
    ('ReadProperty', 3, 'short'),  # Object type check of the first object.
    ('Description', 1, 'corrupt'), ('LoadEvent', 1, 'wrong_target'),
    ('LoadEvent', 1, 'wrong_state'), ('LoadEvent', 1, 'short'),
    ('LoadEvent', 8, 'reject'), ('LoadEvent', 8, 'timeout'),
    ('WriteProperty', 1, 'corrupt'), ('WriteProperty', 1, 'short'),
    ('ReadProperty', 17, 'wrong_state'),
    ('MemoryWrite', 1, 'reject'), ('UserMemoryWrite', 1, 'disconnect'),
    ('UserMemoryWrite', 1, 'timeout'), ('UserMemoryWrite', 1, 'timeout_after_apply'),
    ('UserMemoryRead', 1, 'corrupt'), ('UserMemoryRead', 1, 'short'),
    ('ReadProperty', 23, 'null_reference'),  # First allocation PID7 response.
    ('ReadProperty', 23, 'short'), ('ReadProperty', 23, 'corrupt'),
    ('ReadProperty', 33, 'corrupt'),  # PID7 changed before transfer.
    ('ReadProperty', 78, 'short'), ('ReadProperty', 81, 'short'),
    ('UserMemoryRead', 22, 'corrupt'),  # Recheck before Loaded.
    ('UserMemoryRead', 43, 'corrupt'),  # Recheck after model restart.
    ('ReadProperty', 129, 'corrupt'),  # Program identity after model restart.
    ('ReadProperty', 131, 'corrupt'),  # Metadata after model restart.
    ('RestartModel', 1, 'reject'), ('Identity', 2, 'corrupt'),
])
def test_failures_stop_without_replay_or_claiming_rollback(archive, service, occurrence, kind):
    report = run(archive, faults=[Fault(service, occurrence, kind)], timeout=0.005)
    assert not report['success'] and report['error']
    assert not report['written'] and not report['restore_ready'] and not report['rollback_guaranteed']
    error_pos = next(i for i, r in enumerate(report['trace']) if 'error' in r)
    assert all(r['service'] == 'Disconnect' for r in report['trace'][error_pos+1:])
    assert not report['completed_operations'] or report['completed_operations'][-1] < report['error']['operation_index']


@pytest.mark.parametrize('bases', [
    {4: 0, 3: 0x12000, 1: 0x13000, 2: 0x14000},
    {4: 0xffff0, 3: 0x12000, 1: 0x13000, 2: 0x14000},
    {4: 0x12000, 3: 0x12010, 1: 0x13000, 2: 0x14000},
])
def test_invalid_allocations_fail_before_any_memory_write(archive, bases):
    report = run(archive, bases=bases)
    assert not report['success']
    assert not any(r['service'].endswith('MemoryWrite') for r in report['trace'])


def test_the_rehearsal_refuses_anything_but_an_in_memory_device():
    with pytest.raises(SimulationError, match='in-memory'):
        _Rehearsal({}, object(), 1)


def test_archive_tampering_is_rejected_before_simulation(archive):
    import io
    import zipfile
    source = zipfile.ZipFile(io.BytesIO(archive))
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w') as target:
        for name in source.namelist():
            raw = source.read(name)
            target.writestr(name, raw + b' ' if name == 'offline-image.json' else raw)
    with pytest.raises(ValueError, match='Prüfsummen'):
        run(output.getvalue())


def test_other_devices_are_rejected_without_requests():
    report = run(current_archive('1.1.14'))
    assert not report['success'] and report['simulated_requests'] == 0


def image():
    return current_image('1.1.7')


@pytest.mark.parametrize('mutation', ['parameters', 'blocker', 'handler', 'unknown'])
def test_preflight_rejects_changes_and_unsupported_plans_before_connect(mutation):
    candidate = image()
    if mutation == 'parameters': candidate['parameters'] = {'R': '1'}
    elif mutation == 'blocker': candidate['bound_load_plan']['blockers'].append({'code': 'missing'})
    elif mutation == 'handler': candidate['bound_load_plan']['operations'][1]['handlers'] = [{}]
    else: candidate['bound_load_plan']['operations'][-1]['operation'] = 'LdCtrlUnknown'
    device = SimulatedSystemBDevice()
    report = asyncio.run(_Rehearsal(candidate, device, .1, contract=simulation_input(ARCHIVE.read_bytes())[1]).run())
    assert not report['success'] and not device.calls


def test_simulator_enforces_state_and_allocation_bounds_independently():
    async def scenario():
        d = SimulatedSystemBDevice()
        await d.exchange({'service': 'Connect'})
        loaded = await d.exchange({'service': 'LoadEvent', 'object_index': 4, 'property_id': 5, 'start_index': 1,
                                          'count': 1, 'data': bytes.fromhex('030b000000cf01000000')})
        assert loaded['data'] == b'\x01'
        assert not d.allocations
        with pytest.raises(SimulationError, match='outside allocation'):
            await d.exchange({'service': 'MemoryWrite', 'address': 200, 'count': 1, 'data': b'x'})
    asyncio.run(scenario())


def test_input_and_snapshot_stay_unchanged():
    candidate = image()
    before = copy.deepcopy(candidate)
    report = asyncio.run(_Rehearsal(candidate, SimulatedSystemBDevice(), .1, contract=simulation_input(ARCHIVE.read_bytes())[1]).run())
    assert report['success'] and candidate == before


def test_cancellation_disconnects_and_propagates():
    async def scenario():
        d = SimulatedSystemBDevice([Fault('LoadEvent', 1, 'timeout')])
        task = asyncio.create_task(_Rehearsal(image(), d, 1, contract=simulation_input(ARCHIVE.read_bytes())[1]).run())
        for _ in range(100):
            await asyncio.sleep(0)
            if d.counts.get('LoadEvent'): break
        assert d.counts.get('LoadEvent')
        task.cancel()
        with pytest.raises(asyncio.CancelledError): await task
        assert not d.connected and d.calls[-1]['service'] == 'Disconnect'
    asyncio.run(scenario())


def test_cleanup_failure_is_not_success(archive):
    report = run(archive, faults=[Fault('Disconnect')])
    assert not report['success'] and report['cleanup_error']
    assert report['simulated_state_uncertain']


@pytest.mark.parametrize('timeout', [0, -1, float('nan'), float('inf')])
def test_invalid_deadlines_rejected(archive, timeout):
    with pytest.raises(SimulationError): run(archive, timeout=timeout)


def test_timeout_after_write_keeps_uncertain_state_and_never_retries(archive):
    report = run(archive, faults=[Fault('UserMemoryWrite', 1, 'timeout_after_apply')], timeout=.005)
    assert report['simulated_mutation_attempted'] and report['simulated_state_uncertain']
    assert report['error']['type'] == 'TimeoutError'
    assert sum(t['service'] == 'UserMemoryWrite' for t in report['trace']) == 1
    assert not any(t['service'] == 'RestartModel' for t in report['trace'])


def test_cli_runs_without_product_directory_or_bus(tmp_path):
    import subprocess
    import sys
    script = str(Path(__file__).resolve().parents[2] / 'scripts/simulation/simulate_download.py')
    report_path = tmp_path / 'report.json'
    result = subprocess.run([sys.executable, script, str(ARCHIVE),
                             '--output', str(report_path)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert json.loads(report_path.read_text())['success']
    result = subprocess.run([sys.executable, script, str(ARCHIVE),
                             '--fault', 'UserMemoryWrite:1:timeout_after_apply'], capture_output=True, text=True)
    assert result.returncode == 1
    assert json.loads(result.stdout)['error']['type'] == 'TimeoutError'


@pytest.mark.parametrize('service', ['LoadEvent', 'Disconnect'])
def test_unused_fault_does_not_claim_success(archive, service):
    report = run(archive, faults=[Fault(service, 999)])
    assert not report['success'] and 'not exercised' in report['error']['message']


@pytest.mark.parametrize('service,occurrence,kind', [('Typo', 1, 'reject'), ('LoadEvent', 0, 'reject'),
                                                   ('LoadEvent', 1, 'typo')])
def test_invalid_faults_rejected(service, occurrence, kind):
    with pytest.raises(SimulationError): Fault(service, occurrence, kind)
