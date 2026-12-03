"""The gate report is built from the project: current reading, product file and stored serial identity."""
from fixture_data import current_archive, current_project
from copy import deepcopy
import io
import json
import os
import subprocess
import sys
import zipfile

import pytest

from device_fixtures import key as device_key, reading_device
from knxplain.configuration.reader import save_reading
from knxplain.devices.keys import reading_name
from knxplain.devices.profile import DeviceProfile
from knxplain.programming.gate_report import inspect_device, open_project_configuration, recent_history_snapshots
from knxplain.projects.format import read_project
from knxplain.projects.storage import ProjectStore
from cross_cutting.test_release_gate_baseline import FINISHED, NOW, codes, later_reading
from programming.test_release_gate_evidence import NO_PATH_CLOSED, SERIAL, observation

DEVICE = device_key('1.1.7')


def make_project(tmp_path):
    raw = current_archive('1.1.7')
    profile = DeviceProfile.from_archive(raw)
    (tmp_path / 'product-data').mkdir()
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        (tmp_path / 'product-data' / 'device.knxprod').write_bytes(archive.read('product.knxprod'))
    store = ProjectStore.create(tmp_path / 'project.json', current_project(), 'Gate')
    save_reading(tmp_path / 'device-profiles', profile.snapshot, profile.application,
                 device=reading_device(profile.snapshot))
    return profile.snapshot


def history_file(tmp_path, snapshot, suffix='extra'):
    folder = tmp_path / 'device-readings' / 'history'
    folder.mkdir(parents=True, exist_ok=True)
    name = reading_name(open_project_configuration(tmp_path / 'project.json')[1].model().device_configuration_identity(DEVICE))
    path = folder / f'{name}-{suffix}.json'
    path.write_text(json.dumps({'snapshot': snapshot}))
    return path


def store_identity(tmp_path):
    store = ProjectStore.open(tmp_path / 'project.json')
    raw = deepcopy(store.data)
    raw['devices'][DEVICE]['knx_serial_number'] = SERIAL
    raw['devices'][DEVICE]['knx_identity'] = observation()
    store.save('observe_serial', ['fixture identity'], raw)


def report(tmp_path):
    store, configuration = open_project_configuration(tmp_path / 'project.json')
    return inspect_device(configuration, store.data, DEVICE, NOW), store


def test_report_needs_no_archive_file_and_takes_the_product_from_device_data(tmp_path):
    make_project(tmp_path)
    result, store = report(tmp_path)
    assert result['product_id_assessment']['proven'] and 'PRODUCT_ID_EQUIVALENCE' not in codes(result)
    assert codes(result) == NO_PATH_CLOSED | {'FRESH_BASELINE', 'HARDWARE_IDENTITY'}
    assert result['baseline_assessment']['reason'] == 'single_capture'
    assert not result['real_profile_ready'] and not result['written']
    assert store.data['devices'][DEVICE].get('application') != result['application'], 'project id must be outdated here'


def test_serial_identity_and_a_second_stored_capture_open_their_blockers(tmp_path):
    snapshot = make_project(tmp_path)
    history_file(tmp_path, later_reading())
    store_identity(tmp_path)
    result, _ = report(tmp_path)
    assert codes(result) == NO_PATH_CLOSED
    assert result['baseline_assessment']['recent_captures'] == 2 and result['identity_assessment']['proven']
    assert snapshot['started'] in result['baseline_assessment']['capture_started']


def test_old_unreadable_and_foreign_history_files_do_not_break_or_count(tmp_path):
    make_project(tmp_path)
    old = history_file(tmp_path, later_reading(), 'old')
    os.utime(old, (0, 0))
    broken = history_file(tmp_path, {}, 'broken')
    broken.write_text('not json')
    (broken.parent / 'unrelated-device-20261107.json').write_text(json.dumps({'snapshot': later_reading()}))
    result, _ = report(tmp_path)
    assert result['baseline_assessment']['reason'] == 'single_capture'


def test_a_differing_recent_capture_blocks_the_baseline(tmp_path):
    make_project(tmp_path)
    changed = later_reading()
    changed['segments'][0]['sha256'] = '0' * 64
    history_file(tmp_path, changed)
    result, _ = report(tmp_path)
    assert result['baseline_assessment']['reason'] == 'captures_differ' and 'FRESH_BASELINE' in codes(result)


def test_history_listing_only_returns_snapshots_of_this_device(tmp_path):
    make_project(tmp_path)
    history_file(tmp_path, later_reading())
    store, configuration = open_project_configuration(tmp_path / 'project.json')
    found = recent_history_snapshots(configuration, DEVICE, NOW)
    assert found and all(item['address'] == '1.1.7' for item in found)


def test_cli_builds_the_report_from_the_project_without_an_archive_file(tmp_path):
    make_project(tmp_path)
    output = tmp_path / 'report.json'
    result = subprocess.run([sys.executable, 'scripts/offline/inspect_release_evidence.py', '--output', str(output),
                             '--project', str(tmp_path / 'project.json'), '--device-id', DEVICE],
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    report = json.loads(output.read_text())
    assert report['product_id_assessment']['proven'] and report['real_profile_ready'] is False
    assert 'PRODUCT_ID_EQUIVALENCE' not in json.loads(result.stdout)['blockers']
