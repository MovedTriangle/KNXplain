"""The gate report of a project device: its stored captures, its sealed archive and its job reports."""
import json
import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from configuration.service_fixtures import DEVICE, project_raw
from knxplain.configuration import archive as archive_module
from knxplain.configuration import decoding
from knxplain.devices.keys import profile_name
from knxplain.devices.masks import registry
from knxplain.programming import gate_report
from knxplain.programming.gate_report import inspect_device, open_project_configuration, recent_history_snapshots
from knxplain.programming.release_gate import BASELINE_MAX_AGE
from knxplain.projects.storage import ProjectStore
from programming import gate_data as data
from programming.gate_data import NOW, SERIAL, ago

DEVICE_ID = data.DEVICE_ID
NAME = profile_name({'manufacturer_name': 'MDT', 'order_number': 'AKK'}, DEVICE_ID)
LIMIT = BASELINE_MAX_AGE + timedelta(hours=1)


@pytest.fixture(autouse=True)
def fresh_caches():
    for cache in (archive_module._VERIFIED, decoding._CACHE, registry._cache):
        cache.clear()
    yield
    for cache in (archive_module._VERIFIED, decoding._CACHE, registry._cache):
        cache.clear()


def configuration_of(folder, calls=None):
    """A configuration service that knows one device and serves the sealed archive of `data.device()`."""
    calls = [] if calls is None else calls

    def describe(device_id):
        calls.append(('describe', device_id))
        return {'fingerprint': 'print-1'}

    def offline_archive(device_id, values, fingerprint):
        calls.append(('archive', device_id, values, fingerprint))
        return data.device().raw

    identity = {'device_id': DEVICE_ID, 'profile_name': NAME}
    return SimpleNamespace(
        profile_store=SimpleNamespace(log_folder=folder), describe=describe, offline_archive=offline_archive,
        model=lambda: SimpleNamespace(device_configuration_identity={DEVICE_ID: identity}.__getitem__))


def store_capture(folder, suffix, content, *, age=timedelta(minutes=1), name=NAME):
    path = folder / f'{name}-{suffix}.json'
    path.write_text(content if isinstance(content, str) else json.dumps(content))
    stamp = (NOW - age).timestamp()
    os.utime(path, (stamp, stamp))
    return path


class TestHistory:
    def test_the_captures_of_the_device_are_read_in_name_order(self, tmp_path):
        store_capture(tmp_path, '2', {'snapshot': {'n': 2}})
        store_capture(tmp_path, '1', {'n': 1})
        other = profile_name({'manufacturer_name': 'MDT', 'order_number': 'AKK'}, 'c' * 32)
        store_capture(tmp_path, '3', {'n': 3}, name=other)
        (tmp_path / f'{NAME}.json').write_text('{"n": 4}')

        assert recent_history_snapshots(configuration_of(tmp_path), DEVICE_ID, NOW) == [{'n': 1}, {'n': 2}]

    @pytest.mark.parametrize('extra, count', [(timedelta(0), 1), (timedelta(seconds=2), 0)])
    def test_old_files_do_not_count(self, tmp_path, extra, count):
        store_capture(tmp_path, '1', {'n': 1}, age=LIMIT + extra)

        assert len(recent_history_snapshots(configuration_of(tmp_path), DEVICE_ID, NOW)) == count

    def test_unreadable_and_old_files_are_skipped_and_the_rest_is_read(self, tmp_path):
        store_capture(tmp_path, '1', '{')
        store_capture(tmp_path, '2', {'n': 2}, age=LIMIT * 2)
        (tmp_path / f'{NAME}-3.json').mkdir()
        store_capture(tmp_path, '4', {'n': 4})

        assert recent_history_snapshots(configuration_of(tmp_path), DEVICE_ID, NOW) == [{'n': 4}]

    @pytest.mark.parametrize('content', ['[]', '{"snapshot": null}'], ids=['list', 'empty snapshot'])
    def test_a_file_that_holds_no_object_is_skipped(self, tmp_path, content):
        store_capture(tmp_path, '1', content)

        assert recent_history_snapshots(configuration_of(tmp_path), DEVICE_ID, NOW) == []

    def test_a_missing_history_folder_has_no_captures(self, tmp_path):
        assert recent_history_snapshots(configuration_of(tmp_path / 'none'), DEVICE_ID, NOW) == []


def project(serial=SERIAL):
    return {'devices': {DEVICE_ID: {'knx_serial_number': serial, 'knx_identity': data.identity()}}}


class TestInspectDevice:
    def test_the_report_uses_the_archive_of_the_current_fingerprint(self, tmp_path):
        calls = []

        report = inspect_device(configuration_of(tmp_path, calls), project(), DEVICE_ID, NOW)

        assert calls == [('describe', DEVICE_ID), ('archive', DEVICE_ID, {}, 'print-1')]
        assert report['format'] == 'knxplain-real-profile-evidence'
        assert report['identity_assessment']['proven'] is True

    def test_the_stored_history_is_the_second_capture(self, tmp_path):
        store_capture(tmp_path, '1', {'snapshot': data.reading()})

        report = inspect_device(configuration_of(tmp_path), project(), DEVICE_ID, NOW)

        assert report['baseline_assessment']['fresh'] is True

    def test_job_reports_of_the_folder_are_shown_without_transport_evidence(self, tmp_path):
        job = tmp_path / 'jobs' / 'one'
        job.mkdir(parents=True)
        report = data.report()
        candidate = report.pop('candidate_archive')
        before, verified = report.pop('before_reading'), report.pop('verified_reading')
        (job / 'report.json').write_text(json.dumps(report))
        (job / 'candidate.zip').write_bytes(candidate)
        (job / 'before.json').write_text(json.dumps(before))
        (job / 'verified-reading.json').write_text(json.dumps({'snapshot': verified}))

        result = inspect_device(configuration_of(tmp_path), project(), DEVICE_ID, NOW, jobs_folder=tmp_path / 'jobs')

        assert [row['proves'] for row in result['trial_evidence']] == [['COMPLETION', 'RETENTION_AND_BASE']]

    def test_without_a_given_time_the_clock_is_used_for_history_and_gate(self, tmp_path, monkeypatch):
        seen = []
        monkeypatch.setattr(gate_report, 'recent_history_snapshots',
                            lambda configuration, device_id, now: seen.append(now) or [])
        monkeypatch.setattr(gate_report, 'inspect_release_evidence',
                            lambda raw, evidence, now: seen.append(now) or 'report')
        before = datetime.now(timezone.utc)

        assert inspect_device(configuration_of(tmp_path), project(), DEVICE_ID) == 'report'

        assert before <= seen[0] == seen[1] <= datetime.now(timezone.utc)


class TestOpenProject:
    def test_the_service_works_on_the_data_and_folders_of_the_project(self, tmp_path):
        ProjectStore.create(tmp_path / 'project.json', project_raw(), 'House')

        store, configuration = open_project_configuration(tmp_path / 'project.json')

        assert store.path == tmp_path / 'project.json'
        assert configuration.model().device_configuration_identity(DEVICE)['individual_address'] == '1.1.4'
        assert configuration.profiles_directory == tmp_path / 'device-profiles'
        assert configuration.products == [tmp_path / 'product-data']
        assert configuration.path is None
