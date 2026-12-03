"""Hardware release preparation never opens a real transport; fixed archived source evidence."""
from fixture_data import current_archive_path
import asyncio
import io
import json
from pathlib import Path
import subprocess
import sys
import zipfile

import pytest

from knxplain.configuration.image import digest
from knxplain.transport.adapter.management import PreparedRealManagementAdapter
from knxplain.programming.release_gate import inspect_release_evidence, ReleaseBlocked, require_release
from knxplain.simulation.adapter.management import ConnectedManagementAdapter
from knxplain.simulation.download import SimulatedSystemBDevice
from knxplain.simulation.adapter.simulator import SimulatorAdapter

ROOT = Path(__file__).resolve().parents[2]
ARCHIVE = current_archive_path('1.1.7')


def test_product_source_has_distinct_allocations_and_explicit_pid27_preparation():
    report = inspect_release_evidence(ARCHIVE.read_bytes())
    allocations = report['recipe_allocations']
    assert [(r['attributes']['AppliesTo'], r['attributes']['Mode'], r['attributes']['Size'])
            for r in allocations] == [('full', '1', '207'), ('par', '0', '207')]
    assert report['mode_diagnostics']['par']['allocations'] == [
        {'LsmIdx': '4', 'Size': '207', 'Mode': '0', 'Fill': '0', 'AppliesTo': 'par'}]
    assert report['mode_diagnostics']['par']['pid7_compare_objects'] == [5, 4]
    assert report['mode_diagnostics']['par']['pid27_write_count'] == 8
    assert report['mode_diagnostics']['grp']['pid27_write_count'] == 0
    assert not report['partial_bypasses_pid27']
    assert [r['inline_bytes'] for r in report['pid27_recipe']] == [10] * 8
    assert all(r['prepared_write_bytes'] == 8 and r['wire_length_validation']['valid']
               and not r['raw_wire_length_validation']['valid'] for r in report['pid27_recipe'])
    assert all(not view['executable'] for view in report['mode_diagnostics'].values())
    assert 'automatic_partial_control_selection_unverified' not in report['mode_diagnostics']['par']['compiler_blocker_counts']
    assert report['mode_diagnostics']['par']['compiler_blocker_counts']['partial_preliminaries_required'] == 1
    assert report['verified_archived_full_plan']['resource_binding_complete']
    assert report['verified_archived_full_plan']['instruction_graph_complete']
    assert report['verified_archived_full_plan']['blockers'] == []


def test_catalog_and_historical_hardware_type_do_not_become_device_or_firmware_attestation():
    report = inspect_release_evidence(ARCHIVE.read_bytes())
    assert report['application'] == 'M-0064_A-1841-10-47E1'
    capture = report['historical_capture']
    assert capture['hardware_type']['data_hex'] == '000064184110'
    assert capture['hardware_type']['data_type'] == 22 and not capture['fresh']
    assert report['catalog_is_not_device_attestation']
    assert len(report['catalog']) == 1
    catalog = report['catalog'][0]
    assert catalog['hardware']['Name'] == 'PB_PRO TEMPSENSOR'
    assert {p['OrderNumber'] for p in catalog['products']} == {'MTN6185-0xxx', 'MTN6185-60xx'}
    assert not catalog['loaded_image_present'] and not catalog['checksums_present']
    assert not report['hardware_verified'] and not report['real_profile_ready']


def test_empirical_crc_matches_stay_observations_without_algorithm_selection():
    report = inspect_release_evidence(ARCHIVE.read_bytes())
    assert len(report['crc_observations']) == 11
    assert all(row['matching_hypotheses'] == ['init_1d0f'] for row in report['crc_observations'])
    assert report['selected_execution_crc'] is None
    assert report['prepared_pid27_write_bytes'] == [8] * 8
    assert not report['download_ready'] and not report['restore_ready'] and not report['written']
    assert {'ACTIVE_PATH', 'COMPLETION',
            'FRESH_BASELINE', 'USER_WRITE_APPROVAL'} <= {b['code'] for b in report['blockers']}


@pytest.mark.parametrize('service', ['Connect', 'Disconnect', 'Identity', 'ReadProperty',
    'MemoryWrite', 'WriteProperty', 'LoadEvent', 'Restart'])
def test_every_real_adapter_request_is_refused_before_factory_even_with_tampered_report(service):
    calls = []
    def factory():
        calls.append('opened')
        raise AssertionError('No factory may be invoked while Hardware release gates are open')
    adapter = PreparedRealManagementAdapter(ARCHIVE.read_bytes(), factory)
    adapter.report.update(real_profile_ready=True, download_ready=True, blockers=[],
                          transport_binding={'local_address': '0.0.240', 'request_limit': 15, 'response_limit': 15})
    with pytest.raises(ReleaseBlocked) as error:
        asyncio.run(adapter.exchange({'service': service}))
    assert error.value.report['blockers'] and not error.value.report['real_profile_ready']
    assert not calls and adapter._adapter is None
    adapter.close()
    assert adapter.closed and not calls


def test_real_preparation_does_not_open_historical_offline_type_gates():
    prepared = PreparedRealManagementAdapter(ARCHIVE.read_bytes(), lambda: None)
    with pytest.raises(ValueError): ConnectedManagementAdapter(prepared)
    with pytest.raises(ValueError): SimulatorAdapter(prepared)
    assert type(SimulatorAdapter(SimulatedSystemBDevice()).device) is SimulatedSystemBDevice


def test_gate_rederives_evidence_and_never_uses_mutable_cached_report():
    raw = ARCHIVE.read_bytes()
    result = inspect_release_evidence(raw)
    result['blockers'].clear()
    with pytest.raises(ReleaseBlocked) as error: require_release(raw)
    assert error.value.report['blockers']


@pytest.mark.parametrize('kind', ['corrupt_member', 'forged_readiness', 'changed_candidate'])
def test_modified_archive_rejected_by_existing_regular_verifier(kind):
    with zipfile.ZipFile(ARCHIVE) as archive:
        parts = {name: archive.read(name) for name in archive.namelist()}
    image = json.loads(parts['offline-image.json'])
    if kind == 'corrupt_member': parts['product.knxprod'] += b'x'
    else:
        if kind == 'forged_readiness': image.update(download_ready=True, restore_ready=True)
        else: image['parameters'] = {'unverified': '1'}
        image.pop('sha256')
        image['sha256'] = digest(image)
        parts['offline-image.json'] = json.dumps(image).encode()
    # Also recompute transport manifest hashes: rejection must survive valid
    # ZIP hashes and reach the existing semantic regeneration/identity checks.
    manifest = json.loads(parts['manifest.json'])
    import hashlib
    manifest['sha256'] = {name: hashlib.sha256(data).hexdigest()
                          for name, data in parts.items() if name != 'manifest.json'}
    parts['manifest.json'] = json.dumps(manifest).encode()
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w') as archive:
        for name, raw in parts.items(): archive.writestr(name, raw)
    with pytest.raises(ValueError): inspect_release_evidence(output.getvalue())


def test_cli_writes_offline_source_report_and_refuses_overwrite(tmp_path):
    path = tmp_path / 'report.json'
    command = [sys.executable, str(ROOT / 'scripts/offline/inspect_release_evidence.py'), str(ARCHIVE), '--output', str(path)]
    result = subprocess.run(command, capture_output=True, text=True, check=True)
    assert json.loads(result.stdout)['real_profile_ready'] is False
    report = json.loads(path.read_text())
    assert report['offline_only'] and len(report['document_sources']) == 2
    assert report['installed_transport_source']['method'] == 'P2PConnection.send_data'
    assert report['installed_transport_source']['same_telegram_argument_in_retry_loop']
    assert len(report['installed_transport_source']['method_sha256']) == 64
    old = path.read_bytes()
    assert subprocess.run(command, capture_output=True).returncode != 0
    assert path.read_bytes() == old
