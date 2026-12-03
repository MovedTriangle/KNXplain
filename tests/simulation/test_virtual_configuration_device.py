from fixture_data import current_archive
from device_fixtures import reading_device
"""Persistent model and explicit virtual capability boundaries (offline only)."""
import asyncio
import copy
import hashlib
from pathlib import Path

import pytest
from xknx.telegram import IndividualAddress, apci

from knxplain.configuration.archive import package_image, verify_archive
from knxplain.configuration.image import build_image, digest, verify_image
from knxplain.downloads.engine import DownloadWorkflow, SimulationError
from knxplain.downloads.candidate import archive_input
from knxplain.simulation.download import SimulatedSystemBDevice
from knxplain.simulation.adapter.simulator import SimulatorAdapter
from knxplain.configuration.decoding import decode_snapshot
from knxplain.simulation.virtual_device import DEVICE_ID, VIRTUAL_DEVICE, DEVICE_PROFILE_NAME, ADDRESS, PARAMETERS, INITIAL, PROFILE, VirtualDevice, VirtualExecution, capture, fixture_application, run_journey, virtual_contract, VirtualFault
from knxplain.simulation.adapter.virtual_download import VirtualDownloadAdapter


ROOT = Path(__file__).resolve().parents[2]


async def prepared(path, values=None):
    device = VirtualDevice(path)
    snapshot = await capture(device)
    app, _, sha = fixture_application()
    image = build_image(app, snapshot, values or {}, address=ADDRESS, product_sha256=sha)
    context = VirtualExecution(digest(snapshot), snapshot['virtual_context']['revision'], path,
                               snapshot['virtual_context']['epoch'])
    return device, image, context


def test_real_reader_decoder_and_table_reader_use_independent_fixed_fixture(tmp_path):
    async def scenario():
        device = VirtualDevice(tmp_path / 'model.json')
        snapshot = await capture(device)
        app, product, sha = fixture_application()
        assert sha == hashlib.sha256(product).hexdigest() == PROFILE
        # MV-07B0 declares PeiprogId on object 5; the virtual device has no PEI object and answers negatively.
        assert snapshot['complete'] and [(e['object_index'], e['property_id']) for e in snapshot['metadata_read_errors']] == [(5, 13)]
        assert snapshot['segments'][0]['data_hex'] == 'a5fffedeadbeef0123456789'
        assert snapshot['tables']['address_hex'] == '0901'
        assert snapshot['tables']['association_hex'] == '00010001'
        assert snapshot['tables']['links'] == [[1, '1/1/1']]
        values = decode_snapshot(app, snapshot, address=ADDRESS, product_sha256=sha)['values']
        assert values == {PARAMETERS['switch']: '1', PARAMETERS['mode']: '1', PARAMETERS['delay']: '-2'}
        assert not device.lease.exists() and device.owner is None
        assert all(row['type'] in {'DeviceDescriptorRead', 'PropertyValueRead', 'PropertyDescriptionRead', 'MemoryRead'} for row in snapshot['audit'])
    asyncio.run(scenario())


@pytest.mark.parametrize('values,expected,delay', [({}, 'a5fffedeadbeef0123456789', '-2'),
    ({'switch': '0'}, '25fffedeadbeef0123456789', '-2'),
    ({'mode': '2'}, 'c5fffedeadbeef0123456789', '-2'),
    ({'delay': '7'}, 'a50007deadbeef0123456789', '7'),
    ({'switch': '0', 'mode': '0', 'delay': '100'}, '050064deadbeef0123456789', '100')])
def test_noop_enum_bit_and_scalar_roundtrips_with_byte_preservation(tmp_path, values, expected, delay):
    path = tmp_path / 'model.json'
    result = asyncio.run(run_journey(path, values))
    assert result['success'], result['workflow']['error']
    assert result['before_values']['delay'] == '-2' and result['after_values']['delay'] == delay
    assert result['before_hex'] == 'a5fffedeadbeef0123456789' and result['after_hex'] == expected
    assert result['fresh_connection'] and result['simulation_only'] and not result['hardware_verified']
    assert not result['spec_conformant'] and not result['written']
    assert not result['download_ready'] and not result['restore_ready']
    assert result['unrequested_bits_preserved'] and result['tables_preserved']
    assert result['workflow']['completed_operations'] == list(range(22))
    assert result['workflow']['bytes_verified'] == 32
    assert result['table_allocations_preserved']
    writes = [row for row in result['workflow']['trace'] if row['service'] == 'MemoryWrite']
    assert {row['address'] for row in writes} >= {0x2000, 0x3000, 0x3100, 0x3200}
    assert VirtualDevice(path).raw.hex() == expected
    assert VirtualDevice(path).state['model_restarts'] == 1


def test_disconnect_reopen_isolation_and_explicit_reset(tmp_path):
    first, second = tmp_path / 'first.json', tmp_path / 'second.json'
    assert asyncio.run(run_journey(first, {'delay': '7'}))['success']
    assert VirtualDevice(second).raw == INITIAL
    again = asyncio.run(run_journey(first, {'mode': '2'}))
    assert again['before_values']['delay'] == '7'
    assert again['after_hex'] == 'c50007deadbeef0123456789'
    device = VirtualDevice(first)
    epoch = device.state['epoch']
    device.reset()
    assert device.raw == INITIAL and device.state['epoch'] != epoch
    assert len(list((tmp_path / 'device-readings' / 'history').glob('*.json'))) >= 4
    assert not (tmp_path / 'second.json.readings').exists()


def test_session_lease_blocks_other_instances_and_reset_without_erasing_state(tmp_path):
    path = tmp_path / 'model.json'
    device = VirtualDevice(path)
    other = VirtualDevice(path)
    owner = object()
    device.connect(owner)
    original = path.read_bytes()
    try:
        with pytest.raises(FileExistsError): other.connect(object())
        with pytest.raises(FileExistsError): other.reset()
        VirtualDevice(path)  # Construction must never rewrite a live instance.
        other.disconnect(object())
        assert device.lease.exists() and path.read_bytes() == original
    finally:
        device.disconnect(owner)
    assert not device.lease.exists()
    other.connect(owner)
    other.disconnect(owner)


def test_read_connection_rejects_mutations_and_wrong_address(tmp_path):
    async def scenario():
        device = VirtualDevice(tmp_path / 'model.json')
        with pytest.raises(SimulationError):
            async with device.connection(IndividualAddress('1.1.7')): pass
        async with device.connection(IndividualAddress(ADDRESS)) as connection:
            with pytest.raises(ValueError, match='Nur virtuelle Lese-Nutzdaten'):
                await connection.request(apci.MemoryWrite(address=8192, data=b'\x00'))
        assert device.raw == INITIAL and not device.calls
    asyncio.run(scenario())


@pytest.mark.parametrize('command', [
    {'service': 'MemoryWrite', 'address': 8192, 'count': 1, 'data': b'\x00'},
    {'service': 'MemoryRead', 'address': 8191, 'count': 1},
    {'service': 'ReadProperty', 'object_index': 1, 'property_id': 23, 'start_index': 2, 'count': 1},
    {'service': 'WriteProperty', 'object_index': 4, 'property_id': 13, 'start_index': 1, 'count': 1, 'data': b'\x00'*5},
    {'service': 'LoadEvent', 'object_index': 4, 'property_id': 5, 'start_index': 1, 'count': 1, 'data': b'\x02'+bytes(9)},
])
def test_model_checks_load_state_rights_active_extent_and_memory_bounds(tmp_path, command):
    device = VirtualDevice(tmp_path / 'model.json')
    owner = object()
    device.connect(owner)
    try:
        with pytest.raises(ValueError): device.dispatch(command, owner)
        assert device.raw == INITIAL and device.state['load_state'] == 1
    finally: device.disconnect(owner)


@pytest.mark.parametrize('values', [{'delay': '101'}, {'delay': '-3'}, {'mode': '3'},
                                  {'switch': '2'}, {'delay': '1.5'}, {'unknown': '0'}])
def test_invalid_edits_rejected_before_write(tmp_path, values):
    path = tmp_path / 'model.json'
    with pytest.raises(ValueError): asyncio.run(run_journey(path, values))
    device = VirtualDevice(path)
    assert device.raw == INITIAL and device.state['revision'] == 0
    assert not device.lease.exists()


@pytest.mark.parametrize('mutation', ['candidate_bytes', 'parameters', 'plan', 'snapshot', 'profile', 'context', 'adapter'])
def test_tampering_or_unbound_adapter_fails_before_connection(tmp_path, mutation):
    async def scenario():
        path = tmp_path / 'model.json'
        device, image, context = await prepared(path, {PARAMETERS['delay']: '7'})
        adapter = VirtualDownloadAdapter(device)
        device.calls.clear()
        if mutation == 'candidate_bytes': image['segments'][0]['data_hex'] = INITIAL.hex()
        elif mutation == 'parameters': image['parameters'][PARAMETERS['delay']] = '8'
        elif mutation == 'plan': image['bound_load_plan']['operations'][3]['attributes']['Size'] = '13'
        elif mutation == 'snapshot': image['source_snapshot']['virtual_context']['revision'] += 1
        elif mutation == 'profile': image['product_sha256'] = 'wrong'
        elif mutation == 'context': context = {'simulation_only': True}
        elif mutation == 'adapter': adapter = SimulatorAdapter(SimulatedSystemBDevice())
        result = await DownloadWorkflow(image, adapter, .1, contract=virtual_contract(), virtual_context=context).run()
        assert not result['success'] and not result['mutation_attempted']
        assert not device.calls and not device.lease.exists()
    asyncio.run(scenario())


@pytest.mark.parametrize('change', ['write', 'reset'])
def test_stale_snapshot_rejected_before_session(tmp_path, change):
    async def scenario():
        path = tmp_path / 'model.json'
        _, image, context = await prepared(path)
        if change == 'write': await run_journey(path, {'delay': '7'})
        else: VirtualDevice(path).reset()
        device = VirtualDevice(path)
        result = await DownloadWorkflow(image, VirtualDownloadAdapter(device), .1,
                                       contract=virtual_contract(), virtual_context=context).run()
        assert not result['success'] and 'Stale' in result['error']['message']
        assert device.session_count == 0 and not device.calls
    asyncio.run(scenario())


def test_virtual_candidate_needs_capability_and_native_model_stays_unchanged_only(tmp_path):
    async def scenario():
        device, image, _ = await prepared(tmp_path / 'model.json')
        device.calls.clear()
        result = await DownloadWorkflow(image, VirtualDownloadAdapter(device), .1,
                                       contract=virtual_contract()).run()
        assert not result['success'] and not device.calls
        image, contract = archive_input(current_archive('1.1.7'))
        adapter = SimulatorAdapter(SimulatedSystemBDevice())
        result = await DownloadWorkflow(image, adapter, .1, contract=contract).run()
        assert result['success'] and result['mcb_crc_owner'] == 'device_on_loaded'
        adapter = SimulatorAdapter(SimulatedSystemBDevice())
        changed = copy.deepcopy(image)
        changed['parameters'] = {'unproven': '1'}
        changed['changes'] = [{'id': 'unproven', 'after': '1'}]
        result = await DownloadWorkflow(changed, adapter, .1, contract=contract).run()
        assert not result['success'] and 'unchanged' in result['error']['message'] and not adapter.device.calls
    asyncio.run(scenario())


def test_archive_uses_regular_image_verification(tmp_path):
    import json
    async def scenario():
        _, image, _ = await prepared(tmp_path / 'model.json', {PARAMETERS['delay']: '7'})
        app, product, sha = fixture_application()
        assert verify_image(app, image, address=ADDRESS, product_sha256=sha)
        raw = package_image(image, product, json.dumps(image['source_snapshot']).encode())
        assert verify_archive(raw)['checks']['unrequested_bits_preserved']
        assert image['parameters'] and image['changes']
    asyncio.run(scenario())


def faulted_journey(tmp_path, service, kind, occurrence):
    result = asyncio.run(run_journey(tmp_path / 'model.json', {'delay': '7'},
                         faults=[VirtualFault(service, kind, occurrence)], timeout=.01))
    return result, result['workflow']


@pytest.mark.parametrize('service,kind,occurrence', [
    ('Connect', 'reject', 1), ('Connect', 'timeout_after_apply', 1),
    ('Identity', 'corrupt', 1), ('Description', 'corrupt', 1),
    ('LoadEvent', 'reject', 1), ('LoadEvent', 'corrupt', 2),
    ('MemoryWrite', 'reject', 1), ('MemoryWrite', 'timeout_after_apply', 1),
    ('MemoryRead', 'corrupt', 1), ('MemoryRead', 'wrong_target', 1),
    ('LoadEvent', 'reject', 4), ('Restart', 'timeout_after_apply', 1),
    ('Disconnect', 'timeout_after_apply', 1), ('Identity', 'reject', 2),
])
def test_faults_fail_honestly_without_replay_or_further_writes(tmp_path, service, kind, occurrence):
    result, report = faulted_journey(tmp_path, service, kind, occurrence)
    assert not result['success'] and (report['error'] or report.get('cleanup_error'))
    assert not result['written'] and not result['download_ready'] and not result['restore_ready']
    assert result['simulated_state_uncertain'] == report['mutation_attempted']
    trace = report['trace']
    failures = [index for index, row in enumerate(trace) if 'error' in row]
    assert failures, 'the fault leaves an error row in the trace'
    assert all(row['service'] == 'Disconnect' for row in trace[min(failures)+1:])
    assert not VirtualDevice(tmp_path / 'model.json').lease.exists()


def test_a_memory_write_confirmation_lost_after_apply_is_not_replayed_and_leaves_the_device_changed(tmp_path):
    _, report = faulted_journey(tmp_path, 'MemoryWrite', 'timeout_after_apply', 1)
    trace = report['trace']
    assert sum(row['service'] == 'MemoryWrite' for row in trace) == 1
    assert VirtualDevice(tmp_path / 'model.json').raw != INITIAL
    assert VirtualDevice(tmp_path / 'model.json').state['load_state'] == 2
    assert not any(row['service'] == 'Restart' for row in trace)


def test_fresh_read_failure_never_reports_success_or_repeats_write(tmp_path, monkeypatch):
    from knxplain.simulation import virtual_device as virtual
    original = virtual.capture
    calls = 0
    async def fail_fresh(device):
        nonlocal calls
        calls += 1
        if calls == 2: raise OSError('Injected fresh read failure')
        return await original(device)
    monkeypatch.setattr(virtual, 'capture', fail_fresh)
    result = asyncio.run(run_journey(tmp_path / 'model.json', {'delay': '7'}))
    assert result['workflow']['success'] and not result['success']
    assert result['readback_error']['type'] == 'OSError'
    assert result['simulated_state_uncertain'] and not result['fresh_connection']
    assert VirtualDevice(tmp_path / 'model.json').raw.hex() == 'a50007deadbeef0123456789'


def test_cli_reopens_persistent_state_in_a_new_process(tmp_path):
    import json
    import subprocess
    import sys
    command = [sys.executable, str(ROOT / 'scripts/simulation/virtual_configuration_journey.py'), '--device', str(tmp_path / 'model.json')]
    first = subprocess.run([*command, '--set', 'delay=7'], check=True, capture_output=True, text=True)
    second = subprocess.run([*command, '--set', 'mode=2'], check=True, capture_output=True, text=True)
    assert json.loads(first.stdout)['after_values']['delay'] == '7'
    result = json.loads(second.stdout)
    assert result['before_values']['delay'] == '7'
    assert result['after_hex'] == 'c50007deadbeef0123456789'
    artifacts = Path(result['artifacts'])
    assert (artifacts / 'before.json').is_file() and (artifacts / 'after.json').is_file()
    assert json.loads((artifacts / 'report.json').read_text())['success']
    assert verify_archive((artifacts / 'candidate.zip').read_bytes())['checks']


def test_inactive_session_cannot_access_state_even_with_null_owner(tmp_path):
    device = VirtualDevice(tmp_path / 'model.json')
    with pytest.raises(SimulationError, match='Inactive'):
        device.dispatch({'service': 'Identity'}, None)
    with pytest.raises(SimulationError, match='owner required'): device.connect(None)


def test_revision_change_between_preflight_and_connect_is_rejected(tmp_path, monkeypatch):
    async def scenario():
        path = tmp_path / 'model.json'
        device, image, context = await prepared(path)
        adapter = VirtualDownloadAdapter(device)
        original = adapter.exchange
        async def race(request):
            if request['service'] == 'Connect':
                VirtualDevice(path).reset()
            return await original(request)
        monkeypatch.setattr(adapter, 'exchange', race)
        result = await DownloadWorkflow(image, adapter, .1, contract=virtual_contract(), virtual_context=context).run()
        assert not result['success'] and not result['mutation_attempted']
        assert 'vor dem Verbindungsaufbau geändert' in result['error']['message']
        assert not device.lease.exists() and device.raw == INITIAL
    asyncio.run(scenario())


def test_nonvirtual_existing_file_is_never_replaced(tmp_path):
    path = tmp_path / 'project.json'
    original = b'{"name":"real project"}\n'
    path.write_bytes(original)
    with pytest.raises(SimulationError, match='provenance'): VirtualDevice(path)
    assert path.read_bytes() == original


def test_capture_covers_all_allocations_and_brackets_their_states(tmp_path):
    async def scenario():
        snapshot = await capture(VirtualDevice(tmp_path / 'model.json'))
        assert snapshot['virtual_scope']['captured_bytes'] == 32
        assert snapshot['virtual_scope']['region_objects'] == [1, 2, 3, 4]
        assert not snapshot['virtual_scope']['hardware_backup_complete']
        assert {s['object_index']: s['data_hex'] for s in snapshot['segments']} == {
            4: 'a5fffedeadbeef0123456789', 1: '00010901cafe',
            2: '000100010001aabbccdd', 3: '00010080'}
        metadata = snapshot['virtual_region_metadata']
        assert metadata['before'] == metadata['after']
        assert set(metadata['before']) == {'1', '2', '3', '4'}
        assert all(row['load_state_hex'] == '01' and row['load_control_writable'] for row in metadata['before'].values())
        assert len(metadata['before_audit']) == len(metadata['after_audit']) == 12
    asyncio.run(scenario())


def test_regular_draft_is_persisted_and_fresh_read_invalidates_old_fingerprint(tmp_path):
    import json
    from knxplain.configuration.service import ConfigurationError
    from knxplain.simulation.virtual_device import virtual_draft
    path = tmp_path / 'model.json'
    result = asyncio.run(run_journey(path, {'delay': '7'}))
    saved = json.loads((tmp_path / 'model.json.draft.json').read_text())
    assert saved['devices'][DEVICE_ID]['parameters'] == {PARAMETERS['delay']: '7'}
    assert saved['devices'][DEVICE_ID]['fingerprint'] == result['draft_fingerprint']
    draft = virtual_draft(path, tmp_path / 'model.json.readings')
    with pytest.raises(ConfigurationError, match='nicht mehr'): draft.describe(DEVICE_ID)
    with pytest.raises(ConfigurationError):
        draft.offline_image(DEVICE_ID, {PARAMETERS['delay']: '7'}, result['draft_fingerprint'])
    description = draft.describe(DEVICE_ID, {})
    assert description['basis'] == 'device_snapshot'
    assert description['fingerprint'] != result['draft_fingerprint']
    assert description['reading']['restoration']['declared_nonvolatile_coverage']


def test_invalid_region_capture_does_not_replace_good_saved_reading(tmp_path, monkeypatch):
    from knxplain.configuration.reader import save_reading
    async def scenario():
        device = VirtualDevice(tmp_path / 'model.json')
        app, _, _ = fixture_application()
        good = await capture(device)
        save_reading(tmp_path / 'readings', good, app, device=VIRTUAL_DEVICE)
        previous = (tmp_path / 'readings' / (DEVICE_PROFILE_NAME + '.json')).read_bytes()
        original = device.dispatch
        def invalid(request, owner):
            if request['service'] == 'ReadProperty' and (request['object_index'], request['property_id']) == (3, 5):
                return b'\x00'
            return original(request, owner)
        monkeypatch.setattr(device, 'dispatch', invalid)
        with pytest.raises(SimulationError, match='state/reference'): await capture(device)
        assert (tmp_path / 'readings' / (DEVICE_PROFILE_NAME + '.json')).read_bytes() == previous
        assert not device.lease.exists()
    asyncio.run(scenario())
