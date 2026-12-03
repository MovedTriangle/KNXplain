"""The identity gate follows the supplied data, the product gate follows the device data in the archive.

Six blockers never open offline.
"""
from copy import deepcopy
from datetime import timedelta
import io
import json
import subprocess
import sys
import zipfile

import pytest

from fixture_data import fixture_path
from knxplain.products.application import Application
from knxplain.programming.release_gate import (BASELINE_MAX_AGE, GateEvidence, PRODUCT_LIMITATION, ReleaseBlocked, assess_identity,
                                               assess_product_id, inspect_release_evidence, require_release)
from cross_cutting.test_release_gate_baseline import ARCHIVE, NOW, RAW, SNAPSHOT, codes, later_reading

SERIAL = '000c00500ff1'
GATEWAY = {'host': '192.0.2.10', 'port': 3671, 'transport': 'TUNNELING'}
ALWAYS_CLOSED = {'PARTIAL_SELECTION', 'RETENTION_AND_BASE', 'COMPLETION', 'REAL_TRANSPORT', 'USER_WRITE_APPROVAL'}
NO_PATH_CLOSED = ALWAYS_CLOSED | {'ACTIVE_PATH'}


def observation(**changes):
    result = {'address': SNAPSHOT['address'], 'mask': SNAPSHOT['mask'], 'program': deepcopy(SNAPSHOT['program']),
              'read_only': True, 'written': False, 'address_write_tested': False, 'complete': True,
              'count_hex': '0001', 'serial_number': SERIAL, 'serial_repeat_hex': SERIAL,
              'serial_after_probe_hex': SERIAL, 'finished': (NOW - timedelta(minutes=5)).isoformat(),
              'serial_address_read': {'status': 'confirmed_at_expected_address', 'addresses': [SNAPSHOT['address']],
                                      'request_serial': SERIAL, 'responses': []}}
    result.update(changes)
    return result


def evidence(**changes):
    values = dict(readings=(later_reading(),), serial_number=SERIAL, identity=observation(), gateway=dict(GATEWAY))
    values.update(changes)
    return GateEvidence(**values)


def archive_app():
    with zipfile.ZipFile(io.BytesIO(RAW)) as outer, zipfile.ZipFile(io.BytesIO(outer.read('product.knxprod'))) as product:
        return Application.from_archive(product, SNAPSHOT['application'])


def test_complete_evidence_opens_exactly_the_three_data_driven_blockers():
    report = inspect_release_evidence(RAW, evidence(), NOW)
    assert codes(report) == NO_PATH_CLOSED
    assert report['identity_assessment']['proven'] and report['product_id_assessment']['proven']
    assert not report['real_profile_ready'] and not report['download_ready'] and not report['written']
    with pytest.raises(ReleaseBlocked) as error:
        require_release(RAW, evidence(), NOW)
    assert {row['code'] for row in error.value.report['blockers']} == NO_PATH_CLOSED


def test_without_evidence_only_the_product_gate_opens_because_it_needs_no_outside_data():
    report = inspect_release_evidence(RAW, now=NOW)
    assert codes(report) == NO_PATH_CLOSED | {'FRESH_BASELINE', 'HARDWARE_IDENTITY'}
    assert report['product_id_assessment']['proven']


@pytest.mark.parametrize('identity,reason', [
    (None, 'no_identity_observation'),
    (observation(complete=False), 'identity_not_confirmed'),
    (observation(written=True), 'identity_not_confirmed'),
    (observation(read_only=False), 'identity_not_confirmed'),
    (observation(count_hex='0002'), 'identity_not_confirmed'),
    (observation(serial_repeat_hex='000c00500ff2'), 'identity_not_confirmed'),
    (observation(serial_after_probe_hex='000c00500ff2'), 'identity_not_confirmed'),
    (observation(serial_number='000c00500ff2'), 'identity_not_confirmed'),
    (observation(serial_address_read={'status': 'conflicting_responses', 'addresses': ['1.1.7', '1.1.8']}),
     'identity_not_confirmed'),
    (observation(serial_address_read={'status': 'confirmed_at_expected_address', 'addresses': ['1.1.8']}),
     'identity_not_confirmed'),
    (observation(address='1.1.8'), 'identity_not_confirmed'),
    (observation(mask='0x0705'), 'identity_differs_from_archive'),
    (observation(program={'manufacturer': 100, 'number': 6209, 'version': 17}), 'identity_differs_from_archive'),
    (observation(finished=(NOW - timedelta(hours=25)).isoformat()), 'identity_too_old'),
    (observation(finished=(NOW + timedelta(minutes=1)).isoformat()), 'identity_too_old'),
    (observation(finished='garbage'), 'unreadable_identity'),
    ({'address': '1.1.7'}, 'unreadable_identity')])
def test_identity_stays_blocked_unless_every_condition_holds(identity, reason):
    assessed = assess_identity(SNAPSHOT, evidence(identity=identity), NOW)
    assert assessed['reason'] == reason and not assessed['proven']
    assert 'HARDWARE_IDENTITY' in codes(inspect_release_evidence(RAW, evidence(identity=identity), NOW))


@pytest.mark.parametrize('serial', [None, '', '000000000000', 'ffffffffffff', 'xyz', '000c00500f'])
def test_missing_or_invalid_stored_serial_blocks(serial):
    assert not assess_identity(SNAPSHOT, evidence(serial_number=serial), NOW)['proven']


def test_mask_is_compared_case_insensitively():
    assert assess_identity(SNAPSHOT, evidence(identity=observation(mask=SNAPSHOT['mask'].lower())), NOW)['proven']


def test_product_gate_compares_the_device_report_with_the_product_file():
    app = archive_app()
    proven = assess_product_id(app, SNAPSHOT)
    assert proven['proven'] and proven['reason'] == 'device_program_and_mask_match_product'
    assert proven['device_program'] == proven['product_program'] == {'manufacturer': 100, 'number': 6209, 'version': 16}
    assert proven['product_application'] == SNAPSHOT['application'] and proven['limitation'] == PRODUCT_LIMITATION


@pytest.mark.parametrize('change,reason', [
    ({'program': {'manufacturer': 100, 'number': 6209, 'version': 17}}, 'device_program_differs_from_product'),
    ({'program': {'manufacturer': 100, 'number': 6210, 'version': 16}}, 'device_program_differs_from_product'),
    ({'program': {'manufacturer': 99, 'number': 6209, 'version': 16}}, 'device_program_differs_from_product'),
    ({'mask': '0x0705'}, 'device_mask_differs_from_product'),
    ({'mask': 'zz'}, 'unreadable_program'),
    ({'program': None}, 'unreadable_program')])
def test_product_gate_blocks_when_the_device_report_differs(change, reason):
    reported = {**SNAPSHOT, **change}
    assessed = assess_product_id(archive_app(), reported)
    assert not assessed['proven'] and assessed['reason'] == reason


def test_project_application_ids_play_no_role():
    report = inspect_release_evidence(RAW, evidence(), NOW)
    assert 'PRODUCT_ID_EQUIVALENCE' not in codes(report)


def test_the_execution_blockers_cannot_be_opened_by_any_supplied_data():
    forged = evidence(identity=observation(real_profile_ready=True, download_ready=True, written=False))
    report = inspect_release_evidence(RAW, forged, NOW)
    assert NO_PATH_CLOSED <= codes(report)
    with_path = evidence(path=proven_path())
    assert ALWAYS_CLOSED <= codes(inspect_release_evidence(RAW, with_path, NOW))


def gateway_interface(endpoint=GATEWAY, **changes):
    """The local interface of a gateway whose router and tunnel addresses lie on the target's line (decision K12)."""
    local = {'endpoint': dict(endpoint), 'router_address': '1.1.0', 'tunnel_address': '1.1.241',
             'knxnetip_description': {'individual_address': '1.1.0'}}
    local.update(changes)
    return local


def proven_path(**changes):
    """What a read-only preflight records for a target on the gateway line (downloads.path.summarize_path)."""
    path = {'status': 'direct_line', 'route_verified': True, 'target_address': SNAPSHOT['address'],
            'session_consistent': True, 'candidates': [], 'observed_minimum': 55, 'usable_download_budget': 55,
            'address_conflict': False, 'finished': (NOW - timedelta(minutes=5)).isoformat(),
            'local_interface': gateway_interface()}
    path.update(changes)
    return path


@pytest.mark.parametrize('path,open_', [
    (proven_path(), True),
    (proven_path(target_address='1.1.99'), False),
    (proven_path(route_verified=False), False),
    (proven_path(route_verified='yes'), False),
    (proven_path(status='unresolved'), False),
    (proven_path(session_consistent=False), False),
    (proven_path(session_consistent=None), False),
    (proven_path(candidates=['1.1.0']), False),
    (proven_path(candidates=None), False),
    (proven_path(usable_download_budget=None), False),
    (proven_path(usable_download_budget=True, observed_minimum=1), False),
    (proven_path(usable_download_budget=240), False),
    (proven_path(observed_minimum=None), False),
    (proven_path(finished=(NOW - timedelta(hours=25)).isoformat()), False),
    (proven_path(finished=(NOW + timedelta(minutes=1)).isoformat()), False),
    (proven_path(finished='garbage'), False),
    (proven_path(finished=None), False),
    (proven_path(finished=NOW.replace(tzinfo=None).isoformat()), False),
    (proven_path(local_interface=gateway_interface({**GATEWAY, 'host': '192.0.2.11'})), False),
    (proven_path(local_interface={}), False), (proven_path(local_interface=None), False),
    (proven_path(local_interface={'endpoint': dict(GATEWAY)}), False),
    (proven_path(local_interface=gateway_interface(tunnel_address='15.15.241')), False),
    (proven_path(local_interface=gateway_interface(tunnel_address=None)), False),
    (proven_path(local_interface=gateway_interface(router_address='15.15.0',
                                                   knxnetip_description={'individual_address': '15.15.0'})), False),
    (proven_path(local_interface=gateway_interface(knxnetip_description={'individual_address': '15.15.0'})), False),
    (proven_path(local_interface=gateway_interface(knxnetip_description={'status': 'timeout'})), False),
    (proven_path(local_interface=gateway_interface(knxnetip_description=None)), False),
    (proven_path(address_conflict=True), False), (proven_path(address_conflict=None), False),
    ({'route_verified': True, 'target_address': SNAPSHOT['address']}, False),
    ({'route_verified': True}, False), ({}, False), (None, False)])
def test_gate_opens_active_path_only_for_the_observed_fresh_target(path, open_):
    report = inspect_release_evidence(RAW, evidence(path=path), NOW)
    assert ('ACTIVE_PATH' in codes(report)) is not open_
    assert not report['real_profile_ready']


def test_path_without_finish_time_is_not_proven_and_the_age_limit_is_the_baseline_age():
    without = proven_path()
    del without['finished']
    assert 'ACTIVE_PATH' in codes(inspect_release_evidence(RAW, evidence(path=without), NOW))
    edge = proven_path(finished=(NOW - BASELINE_MAX_AGE).isoformat())
    assert 'ACTIVE_PATH' not in codes(inspect_release_evidence(RAW, evidence(path=edge), NOW))


def test_evidence_is_taken_from_the_device_record_of_a_project():
    project = {'devices': {'abc': {'application': 'M-0064_A-1841-10-2560', 'knx_serial_number': SERIAL,
                                   'knx_identity': observation()}, 'def': {}}}
    taken = GateEvidence.from_project(project, 'abc', [later_reading()])
    assert taken.serial_number == SERIAL and taken.identity == observation() and len(taken.readings) == 1
    empty = GateEvidence.from_project(project, 'def')
    assert empty.identity is None and empty.serial_number is None and empty.readings == ()
    with pytest.raises(KeyError):
        GateEvidence.from_project(project, 'missing')


def cli(tmp_path, *extra, archive=True):
    command = [sys.executable, 'scripts/offline/inspect_release_evidence.py', *([str(ARCHIVE)] if archive else []),
               '--output', str(tmp_path / 'report.json'), *extra]
    return subprocess.run(command, capture_output=True, text=True)


@pytest.mark.research
def test_cli_takes_project_evidence_and_keeps_missing_serials_blocked(tmp_path):
    from fixture_data import current_project_file
    project = current_project_file(tmp_path / 'working-project')
    device = next(iter(json.loads(project.read_text())['devices']))
    result = cli(tmp_path, '--project', str(project), '--device-id', device)
    assert result.returncode == 0, result.stderr
    report = json.loads((tmp_path / 'report.json').read_text())
    assert report['identity_assessment']['reason'] == 'no_identity_observation'
    assert 'HARDWARE_IDENTITY' in json.loads(result.stdout)['blockers']


@pytest.mark.parametrize('arguments,archive,message', [
    (['--project', 'x.json'], True, 'belong together'),
    (['--device-id', 'abc'], True, 'belong together'),
    ([], False, 'give an archive or --project'),
    (['--project', 'x.json', '--device-id', 'abc', '--baseline-reading', 'r.json'], False, 'needs an archive')])
@pytest.mark.research
def test_cli_refuses_incomplete_arguments_before_reading_anything(tmp_path, arguments, archive, message):
    result = cli(tmp_path, *arguments, archive=archive)
    assert result.returncode == 2 and message in result.stderr
    assert not (tmp_path / 'report.json').exists()


@pytest.mark.parametrize('attributes,present', [('LoadedImage="AAEC" CheckSums="AwQF"', True), ('', False)])
def test_the_catalog_reads_loaded_image_and_checksums_as_hardware2program_attributes(attributes, present):
    from knxplain.programming.release_gate import _catalog
    hardware = (f'<KNX><Hardware Id="M-0001_H-1"><Hardware2Programs><Hardware2Program Id="M-0001_H-1_HP-1" '
                f'{attributes}><ApplicationProgramRef RefId="M-0001_A-1"/></Hardware2Program></Hardware2Programs>'
                '</Hardware></KNX>')
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as product:
        product.writestr('M-0001/Hardware.xml', hardware)
    with zipfile.ZipFile(buffer) as product:
        [entry] = _catalog(product, 'M-0001_A-1')
    assert entry['loaded_image_present'] is present and entry['checksums_present'] is present
