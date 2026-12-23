"""The release gate: which evidence lifts which blocker, and that nothing else does. No bus, no real clock."""
import copy
import hashlib
import io
import json
import zipfile
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from xml.etree import ElementTree

import pytest

from configuration.conftest import APP, make_app, refused
from configuration.image_snapshots import ADDRESS, Product, reading
from knxplain import i18n
from knxplain.configuration import archive as archive_module
from knxplain.configuration import decoding
from knxplain.configuration.archive import package_image
from knxplain.configuration.image import build_image
from knxplain.devices.masks import registry
from knxplain.i18n import language, using_language
from knxplain.programming import job, release_gate as gate
from knxplain.programming.release_gate import (BASELINE_MAX_AGE, BASELINE_REASONS, MCB_LIFECYCLE, PRODUCT_LIMITATION,
                                               GateEvidence, ReleaseBlocked, assess_baseline, assess_identity,
                                               assess_product_id, inspect_release_evidence, last_write, path_proven,
                                               proven_partial_modes, real_job_trials, require_release, trial_proves)
from programming import gate_data as data
from programming.gate_data import DEVICE_ID, GATEWAY, NOW, SERIAL, ago

ALWAYS = {'USER_WRITE_APPROVAL', 'PARTIAL_SELECTION'}
HARDWARE = {'PARTIAL_SELECTION', 'RETENTION_AND_BASE', 'COMPLETION', 'REAL_TRANSPORT'}
DATA_DRIVEN = {'HARDWARE_IDENTITY', 'PRODUCT_ID_EQUIVALENCE', 'FRESH_BASELINE', 'ACTIVE_PATH'}
PROVEN_BY_TRIAL = {'REAL_TRANSPORT', 'COMPLETION', 'RETENTION_AND_BASE'}


@pytest.fixture(autouse=True)
def fresh_caches():
    archive_module._VERIFIED.clear()
    decoding._CACHE.clear()
    registry._cache.clear()
    yield
    archive_module._VERIFIED.clear()
    decoding._CACHE.clear()
    registry._cache.clear()


def codes(report):
    return {row['code'] for row in report['blockers']}


def evidence(**changes):
    values = dict(readings=(data.reading(),), serial_number=SERIAL, identity=data.identity(), path=data.direct_path(),
                  trials=(), gateway=dict(GATEWAY), device_id=DEVICE_ID)
    values.update(changes)
    return GateEvidence(**values)


def property_record(reference, pid, before='aa', after=None):
    return {'before': {'object_reference': reference, 'property_id': pid, 'sha256': before},
            'after': {'sha256': after or before}}


class TestBaselineContent:
    """Two recent captures count only if every part that a write depends on is equal."""

    @pytest.mark.parametrize('part', [
        'address', 'application', 'mask', 'program', 'segment id', 'segment hash', 'property reference', 'property id',
        'property hash', 'load before', 'load after', 'write_properties', 'resource_properties',
        'reference_properties', 'state before', 'state after', 'tables', 'group table'])
    def test_a_different_part_makes_the_captures_differ(self, part):
        first = self.full(data.reading(started=ago(hours=2), finished=ago(hours=2)))
        second = self.full(data.reading())
        self.change(second, part)

        result = assess_baseline(first, (second,), NOW)

        assert (result['reason'], result['fresh'], result['recent_captures']) == ('captures_differ', False, 2)

    def test_equal_full_captures_are_fresh(self):
        first = self.full(data.reading(started=ago(hours=2), finished=ago(hours=2)))

        result = assess_baseline(first, (self.full(data.reading()),), NOW)

        assert result == {'fresh': True, 'reason': 'identical_recent_captures', 'recent_captures': 2,
                          'max_age_hours': 24.0, 'min_captures': 2,
                          'capture_started': [ago(hours=2), ago(minutes=51)]}

    @staticmethod
    def full(snapshot):
        snapshot['segments'] = [{'id': 'one', 'sha256': '01'}]
        snapshot['properties'] = [{'object_reference': 4, 'property_id': 13, 'sha256': '02'}]
        snapshot['load_properties'] = [{'before': {'sha256': '03'}, 'after': {'sha256': '03'}}]
        for key in ('write_properties', 'resource_properties', 'reference_properties'):
            snapshot[key] = [property_record(4, 27), property_record(5, 27)]
        snapshot['tables'] = {'links': []}
        snapshot['group_object_table'] = {'sha256': '04'}
        return snapshot

    @staticmethod
    def change(snapshot, part):
        if part in ('address', 'application', 'mask'):
            snapshot[part] += 'x'
        elif part == 'program':
            snapshot['program'] = dict(snapshot['program'], version=99)
        elif part.startswith('segment'):
            snapshot['segments'][0]['id' if part.endswith('id') else 'sha256'] = 'other'
        elif part.startswith('property'):
            key = {'reference': 'object_reference', 'id': 'property_id', 'hash': 'sha256'}[part.split()[1]]
            snapshot['properties'][0][key] = 99
        elif part.startswith('load'):
            snapshot['load_properties'][0][part.split()[1]]['sha256'] = 'other'
        elif part.endswith('_properties'):
            snapshot[part][0]['after']['sha256'] = 'other'
        elif part.startswith('state'):
            snapshot['application_load_state_' + part.split()[1]] = '02'
        elif part == 'tables':
            snapshot['tables'] = {'links': [[1, '1/1/1']]}
        else:
            snapshot['group_object_table'] = {'sha256': 'other'}

    @pytest.mark.parametrize('key', ['write_properties', 'resource_properties', 'reference_properties'])
    @pytest.mark.parametrize('field', ['object_reference', 'property_id', 'sha256'])
    def test_each_field_of_a_property_record_counts(self, key, field):
        first, second = data.reading(started=ago(hours=2), finished=ago(hours=2)), data.reading()
        first[key], second[key] = [property_record(4, 27)], [property_record(4, 27)]
        second[key][0]['before'][field] = 99

        assert assess_baseline(first, (second,), NOW)['reason'] == 'captures_differ'

    def test_the_order_of_the_property_records_is_free(self):
        first, second = data.reading(started=ago(hours=2), finished=ago(hours=2)), data.reading()
        first['write_properties'] = [property_record(4, 27), property_record(5, 27, 'bb')]
        second['write_properties'] = first['write_properties'][::-1]

        assert assess_baseline(first, (second,), NOW)['fresh']

    @pytest.mark.parametrize('key', ['load_properties', 'write_properties', 'resource_properties',
                                     'reference_properties', 'group_object_table', 'tables'])
    def test_an_older_reading_without_a_part_matches_one_that_has_it_empty(self, key):
        first, second = data.reading(started=ago(hours=2), finished=ago(hours=2)), data.reading()
        first.pop(key, None)
        second[key] = None if key in ('group_object_table', 'tables') else []

        assert assess_baseline(first, (second,), NOW)['fresh']

    @pytest.mark.parametrize('key', ['address', 'application', 'mask', 'program', 'segments', 'properties'])
    def test_a_capture_without_a_required_field_is_unreadable(self, key):
        first, second = data.reading(started=ago(hours=2), finished=ago(hours=2)), data.reading()
        del second[key]

        result = assess_baseline(first, (second,), NOW)

        assert (result['reason'], result['fresh']) == ('unreadable_capture', False)

    def test_a_list_of_wrong_shape_is_unreadable(self):
        first, second = data.reading(started=ago(hours=2), finished=ago(hours=2)), data.reading()
        second['segments'] = [None]

        assert assess_baseline(first, (second,), NOW)['reason'] == 'unreadable_capture'

    def test_the_order_of_keys_inside_a_capture_is_free(self):
        first, second = data.reading(started=ago(hours=2), finished=ago(hours=2)), data.reading()
        second['program'] = dict(reversed(list(first['program'].items())))

        assert assess_baseline(first, (second,), NOW)['fresh']

    def test_property_records_with_and_without_reference_can_be_ordered(self):
        first, second = data.reading(started=ago(hours=2), finished=ago(hours=2)), data.reading()
        first['write_properties'] = [property_record(None, 27), property_record(5, 27)]
        second['write_properties'] = first['write_properties'][::-1]

        assert assess_baseline(first, (second,), NOW)['fresh']


class TestBaselineSelection:
    def test_a_reading_without_start_time_blocks_instead_of_raising(self):
        second = data.reading()
        del second['started']

        result = assess_baseline(data.reading(), (second,), NOW)

        assert result['fresh'] is False and result['reason'] == 'unreadable_capture'
        assert result['recent_captures'] == 0 and result['capture_started'] == []

    @pytest.mark.parametrize('key', ['started', 'finished'])
    def test_an_archive_capture_without_a_time_blocks(self, key):
        first = data.reading()
        del first[key]

        assert assess_baseline(first, (data.reading(),), NOW)['reason'] == 'unreadable_capture'

    @pytest.mark.parametrize('value', ['yesterday', None, '2026-12-23T08:00:00'], ids=['text', 'none', 'no zone'])
    def test_a_capture_with_an_unusable_time_blocks(self, value):
        second = data.reading(started=ago(hours=1), finished=value)

        assert assess_baseline(data.reading(), (second,), NOW)['reason'] == 'unreadable_capture'

    @pytest.mark.parametrize('key, value', [
        ('complete', False), ('complete', 1), ('complete', None), ('coverage_complete', False),
        ('coverage_complete', None), ('written', True), ('metadata_read_errors', 'x')])
    def test_an_unusable_capture_blocks(self, key, value):
        first = data.reading(started=ago(hours=2), finished=ago(hours=2), **{key: value})

        assert assess_baseline(first, (data.reading(),), NOW)['reason'] == 'incomplete_capture'

    def test_the_archive_capture_alone_is_not_enough(self):
        result = assess_baseline(data.reading(), (), NOW)

        assert (result['reason'], result['recent_captures']) == ('single_capture', 1)

    def test_a_reading_with_the_start_of_the_archive_capture_is_the_same_capture(self):
        first = data.reading()

        result = assess_baseline(first, (data.reading(mask='0x0000'),), NOW)

        assert result['reason'] == 'single_capture'

    def test_an_aborted_reading_does_not_count_but_does_not_end_the_search(self):
        first = data.reading(started=ago(hours=2), finished=ago(hours=2))
        aborted = data.reading(started=ago(hours=3), finished=ago(hours=3), complete=False)

        result = assess_baseline(first, (aborted, data.reading()), NOW)

        assert (result['reason'], result['recent_captures']) == ('identical_recent_captures', 2)

    def test_a_reading_without_the_completion_flag_counts_and_blocks(self):
        second = data.reading()
        del second['complete']

        assert assess_baseline(data.reading(started=ago(hours=2)), (second,), NOW)['reason'] == 'incomplete_capture'

    @pytest.mark.parametrize('age, reason', [
        (timedelta(0), 'identical_recent_captures'), (BASELINE_MAX_AGE, 'identical_recent_captures'),
        (BASELINE_MAX_AGE + timedelta(seconds=1), 'archive_capture_too_old'),
        (timedelta(seconds=-1), 'archive_capture_too_old')])
    def test_the_archive_capture_must_lie_within_the_allowed_age(self, age, reason):
        first = data.reading(started=ago(hours=30), finished=(NOW - age).isoformat())

        assert assess_baseline(first, (data.reading(),), NOW)['reason'] == reason

    @pytest.mark.parametrize('offset, count', [(0, 2), (1, 1)])
    def test_a_capture_started_before_the_last_write_does_not_count(self, offset, count):
        first, second = data.reading(), data.reading(started=ago(minutes=55))
        since = (datetime.fromisoformat(second['started']) + timedelta(seconds=offset)).isoformat()

        assert assess_baseline(first, (second,), NOW, since=since)['recent_captures'] == count

    def test_without_a_given_time_the_clock_is_used(self):
        now = datetime.now(timezone.utc)
        first = data.reading(started=(now - timedelta(hours=2)).isoformat(),
                             finished=(now - timedelta(hours=2)).isoformat())
        second = data.reading(started=(now - timedelta(hours=1)).isoformat(),
                              finished=(now - timedelta(hours=1)).isoformat())

        assert assess_baseline(first, (second,))['fresh']


class TestLastWrite:
    def test_no_real_write_gives_none(self):
        assert last_write([{'write_attempted': False, 'updated_at': ago(hours=1)}, {'updated_at': ago()}]) is None

    def test_a_write_without_any_time_is_skipped(self):
        assert last_write([{'write_attempted': True}, {'write_attempted': True, 'verified_reading': None}]) is None

    def test_the_readback_start_wins_over_the_report_update(self):
        trial = {'write_attempted': True, 'verified_reading': {'started': ago(hours=3)}, 'updated_at': ago(hours=1)}

        assert last_write([trial]) == ago(hours=3)

    def test_the_latest_instant_wins_whatever_the_time_zone(self):
        early, late = '2026-12-01T12:00:00+02:00', '2026-12-01T11:00:00+00:00'
        trials = [{'write_attempted': True, 'updated_at': late}, {'write_attempted': True, 'updated_at': early}]

        assert last_write(trials) == late


class TestProjectEvidence:
    def test_the_serial_and_identity_come_from_the_project_device(self):
        project = {'devices': {'d': {'knx_serial_number': SERIAL, 'knx_identity': {'a': 1}, 'application': 'other'}}}

        result = GateEvidence.from_project(project, 'd', [1, 2], path={'p': 1}, gateway={'g': 1})

        assert result == GateEvidence((1, 2), SERIAL, {'a': 1}, {'p': 1}, (), {'g': 1}, 'd')

    def test_missing_fields_stay_empty_and_job_folders_are_read(self, tmp_path):
        write_job(tmp_path, 'one', device_id='d')

        result = GateEvidence.from_project({'devices': {'d': {}}}, 'd', jobs_folder=tmp_path)

        assert (result.serial_number, result.identity, result.readings, result.path) == (None, None, (), None)
        assert [trial['job_id'] for trial in result.trials] == ['one']


def write_job(folder, name, *, files=None, **changes):
    target = folder / name
    target.mkdir()
    report = {'job_id': name, 'device_id': DEVICE_ID, 'simulated': False} | changes
    (target / 'report.json').write_text(json.dumps(report))
    for filename, content in (files or {}).items():
        (target / filename).write_bytes(content if isinstance(content, bytes) else json.dumps(content).encode())
    return target


class TestJobReports:
    def test_the_report_comes_with_its_stored_readings_and_candidate(self, tmp_path):
        write_job(tmp_path, 'one', files={'before.json': {'b': 1}, 'verified-reading.json': {'snapshot': {'v': 2}},
                                          'source.json': {'language': 'de'}, 'candidate.zip': b'zip'})

        trials = real_job_trials(tmp_path, DEVICE_ID)

        assert trials == ({'job_id': 'one', 'device_id': DEVICE_ID, 'simulated': False, 'before_reading': {'b': 1},
                           'verified_reading': {'v': 2}, 'candidate_archive': b'zip', 'candidate_language': 'de'},)

    @pytest.mark.parametrize('content', [None, 'not json', '[1]'], ids=['none', 'text', 'list'])
    def test_missing_or_broken_side_files_give_none(self, tmp_path, content):
        target = write_job(tmp_path, 'one')
        if content is not None:
            for name in ('before.json', 'verified-reading.json', 'source.json'):
                (target / name).write_text(content)

        trial, = real_job_trials(tmp_path, DEVICE_ID)

        side = (trial['verified_reading'], trial['candidate_archive'], trial['candidate_language'])
        assert side == (None, None, None)
        assert trial['before_reading'] == ([1] if content == '[1]' else None)

    @pytest.mark.parametrize('key, value', [('device_id', 'other'), ('simulated', True), ('simulated', None)])
    def test_only_real_jobs_of_the_device_count(self, tmp_path, key, value):
        write_job(tmp_path, 'a-skipped', **{key: value})
        write_job(tmp_path, 'b-kept')

        assert [t['job_id'] for t in real_job_trials(tmp_path, DEVICE_ID)] == ['b-kept']

    @pytest.mark.parametrize('content', ['{', '[]'], ids=['broken', 'list'])
    def test_an_unreadable_report_is_skipped(self, tmp_path, content):
        (write_job(tmp_path, 'a-broken') / 'report.json').write_text(content)
        write_job(tmp_path, 'b-kept')

        assert [t['job_id'] for t in real_job_trials(tmp_path, DEVICE_ID)] == ['b-kept']

    def test_jobs_are_listed_in_name_order(self, tmp_path):
        for name in ('c', 'a', 'b'):
            write_job(tmp_path, name)

        assert [t['job_id'] for t in real_job_trials(tmp_path, DEVICE_ID)] == ['a', 'b', 'c']

    def test_without_a_job_folder_there_is_no_evidence(self, tmp_path):
        (tmp_path / 'file').write_text('x')

        assert [real_job_trials(folder, DEVICE_ID) for folder in (None, tmp_path / 'no', tmp_path / 'file')] == \
            [(), (), ()]


def path_with(where, key, value):
    path = data.direct_path()
    target = path if where == 'path' else path['local_interface']
    if value == 'absent':
        del target[key]
    else:
        target[key] = value
    return path


class TestActivePath:
    def test_a_fresh_direct_line_over_the_active_gateway_is_proven(self):
        assert path_proven(data.direct_path(), ADDRESS, NOW, dict(GATEWAY)) is True

    @pytest.mark.parametrize('where, key, value', [
        ('path', 'route_verified', False), ('path', 'route_verified', 1), ('path', 'status', 'unresolved'),
        ('path', 'session_consistent', False), ('path', 'session_consistent', 1), ('path', 'candidates', 'absent'),
        ('path', 'address_conflict', True), ('path', 'address_conflict', 'absent'),
        ('path', 'target_address', '1.1.9'), ('path', 'usable_download_budget', 54),
        ('path', 'usable_download_budget', 55.0), ('path', 'usable_download_budget', 'absent'),
        ('path', 'finished', 'absent'), ('path', 'finished', 'yesterday'), ('path', 'finished', 5),
        ('path', 'finished', '2026-12-01T11:55:00'), ('local', 'tunnel_address', '1.2.3'),
        ('local', 'router_address', 'absent'), ('local', 'endpoint', 'absent')])
    def test_one_broken_invariant_keeps_the_path_closed(self, where, key, value):
        assert path_proven(path_with(where, key, value), ADDRESS, NOW, dict(GATEWAY)) is False

    @pytest.mark.parametrize('path', [None, 'direct_line', 7])
    def test_something_else_than_a_record_is_no_path(self, path):
        assert path_proven(path, ADDRESS, NOW, dict(GATEWAY)) is False

    def test_a_local_interface_that_is_no_record_has_no_endpoint(self):
        assert gate._endpoint({'local_interface': 'x'}) is None and gate._endpoint({}) is None

    @pytest.mark.parametrize('gateway', [None, {'host': 'other.invalid', 'port': 3671}])
    def test_the_path_counts_only_for_the_gateway_it_was_observed_over(self, gateway):
        assert path_proven(data.direct_path(), ADDRESS, NOW, gateway) is False

    def test_a_missing_gateway_never_matches_a_missing_endpoint(self):
        assert path_proven(path_with('local', 'endpoint', 'absent'), ADDRESS, NOW, None) is False

    @pytest.mark.parametrize('age, proven', [
        (timedelta(0), True), (BASELINE_MAX_AGE, True), (BASELINE_MAX_AGE + timedelta(seconds=1), False),
        (timedelta(seconds=-1), False)])
    def test_the_observation_must_be_recent(self, age, proven):
        path = data.direct_path(finished=(NOW - age).isoformat())

        assert path_proven(path, ADDRESS, NOW, dict(GATEWAY)) is proven

    def test_without_a_given_time_the_clock_is_used(self):
        path = data.direct_path(finished=(datetime.now(timezone.utc) - timedelta(hours=1)).isoformat())

        assert path_proven(path, ADDRESS, None, dict(GATEWAY))


class TestIdentity:
    def assess(self, observed=None, *, serial=SERIAL, snapshot=None):
        evidence_ = GateEvidence(serial_number=serial, identity=data.identity() if observed is None else observed)
        return assess_identity(snapshot or data.device().snapshot, evidence_, NOW)

    def test_one_confirmed_serial_at_the_archive_address_is_proven(self):
        assert self.assess() == {'proven': True, 'reason': 'serial_confirmed_at_expected_address',
                                 'serial_number': SERIAL}

    @pytest.mark.parametrize('observed, serial', [({}, SERIAL), (None, None), (None, '')])
    def test_without_observation_or_stored_serial_there_is_no_proof(self, observed, serial):
        assert self.assess(observed, serial=serial)['reason'] == 'no_identity_observation'

    @pytest.mark.parametrize('key, value', [
        ('complete', False), ('complete', 1), ('read_only', False), ('written', True), ('written', None),
        ('count_hex', '0002'), ('serial_number', '000c00500ff2'), ('serial_repeat_hex', '000c00500ff2'),
        ('serial_after_probe_hex', '000c00500ff2'), ('address', '1.1.9')])
    def test_an_unconfirmed_answer_is_no_proof(self, key, value):
        result = self.assess(data.identity(**{key: value}))

        assert (result['reason'], result['proven']) == ('identity_not_confirmed', False)

    @pytest.mark.parametrize('status, addresses', [
        ('conflict', (ADDRESS,)), ('confirmed_at_expected_address', ('1.1.9',)),
        ('confirmed_at_expected_address', (ADDRESS, '1.1.9'))])
    def test_the_address_probe_must_confirm_exactly_this_address(self, status, addresses):
        observed = data.identity(serial_address_read={'status': status, 'addresses': list(addresses)})

        assert self.assess(observed)['reason'] == 'identity_not_confirmed'

    @pytest.mark.parametrize('key, value', [
        ('address', '1.1.9'), ('program', 'other'), ('mask', '0x0705')])
    def test_the_answer_must_match_the_capture_of_the_archive(self, key, value):
        snapshot = data.reading(**{key: value})

        assert self.assess(snapshot=snapshot)['reason'] == 'identity_differs_from_archive'

    def test_the_mask_is_compared_without_case(self):
        assert self.assess(data.identity(mask='0X07b0'), snapshot=data.reading(mask='0x07B0'))['proven']

    @pytest.mark.parametrize('change', ['finished', 'no probe', 'mask type', 'serial', 'count'])
    def test_an_observation_that_cannot_be_read_is_no_proof(self, change):
        observed, serial = data.identity(), SERIAL
        if change == 'finished':
            observed['finished'] = 'yesterday'
        elif change == 'no probe':
            del observed['serial_address_read']
        elif change == 'mask type':
            observed['mask'] = 7
        elif change == 'serial':
            serial = 'zz'
        else:
            del observed['count_hex']

        assert self.assess(observed, serial=serial)['reason'] == 'unreadable_identity'

    @pytest.mark.parametrize('age, reason', [
        (timedelta(0), 'serial_confirmed_at_expected_address'),
        (BASELINE_MAX_AGE, 'serial_confirmed_at_expected_address'),
        (BASELINE_MAX_AGE + timedelta(seconds=1), 'identity_too_old'), (timedelta(seconds=-1), 'identity_too_old')])
    def test_the_observation_must_be_recent(self, age, reason):
        assert self.assess(data.identity(finished=(NOW - age).isoformat()))['reason'] == reason

    def test_without_a_given_time_the_clock_is_used(self):
        recent = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        evidence_ = GateEvidence(serial_number=SERIAL, identity=data.identity(finished=recent))

        assert assess_identity(data.device().snapshot, evidence_)['proven']


class TestProductId:
    def app(self, *, mask=0x07B0, number='176', version='11', app_id='M-0083_A-1'):
        program = {'ApplicationNumber': number, 'ApplicationVersion': version}
        return SimpleNamespace(id=app_id, program=program, mask_version=mask)

    def test_equal_program_and_mask_prove_the_product(self):
        result = assess_product_id(self.app(), data.device().snapshot)

        program = {'manufacturer': 131, 'number': 176, 'version': 11}
        assert result == {'proven': True, 'reason': 'device_program_and_mask_match_product',
                          'device_program': program, 'product_program': program,
                          'product_application': 'M-0083_A-1', 'limitation': PRODUCT_LIMITATION}

    @pytest.mark.parametrize('options, reason', [
        ((('number', '177'),), 'device_program_differs_from_product'),
        ((('version', '12'),), 'device_program_differs_from_product'),
        ((('app_id', 'M-0084_A-1'),), 'device_program_differs_from_product'),
        ((('mask', 0x0705),), 'device_mask_differs_from_product')])
    def test_a_different_product_is_not_proven(self, options, reason):
        result = assess_product_id(self.app(**dict(options)), data.device().snapshot)

        assert (result['proven'], result['reason']) == (False, reason)

    @pytest.mark.parametrize('key, value', [('mask', 'zz'), ('mask', None), ('program', 5), ('program', None)])
    def test_an_unreadable_report_of_the_device_names_no_program(self, key, value):
        result = assess_product_id(self.app(), data.reading(**{key: value}))

        assert (result['reason'], result['proven'], result['device_program'], result['product_program']) == \
            ('unreadable_program', False, None, None)

    def test_the_whole_manufacturer_number_counts(self):
        snapshot = data.reading(program={'manufacturer': 0x1083, 'number': 176, 'version': 11})

        assert assess_product_id(self.app(app_id='M-1083_A-1'), snapshot)['proven']

    def test_an_unreadable_product_names_no_program(self):
        app = SimpleNamespace(id='bad', program=None, mask_version=1)

        assert assess_product_id(app, data.device().snapshot)['reason'] == 'unreadable_program'


IMAGE_MODES = ('full', 'par', 'grp', 'par,grp')


def proves(report, **binding):
    values = dict(device_id=DEVICE_ID, serial_number=SERIAL, gateway=dict(GATEWAY))
    values.update(binding)
    return trial_proves(report, data.device().image, **values)


class TestTrial:
    def test_a_completed_job_proves_transport_completion_and_retention(self):
        assert proves(data.report()) == PROVEN_BY_TRIAL

    @pytest.mark.parametrize('key, value', [
        ('simulated', True), ('simulated', None), ('status', 'failed'), ('success', 1), ('success', False),
        ('verified', False), ('hardware_verified', None), ('state_uncertain', True), ('state_uncertain', None),
        ('serial_number', '000c00500ff2'), ('device_id', 'other'), ('verified_reading', None)])
    def test_a_report_that_is_no_settled_success_of_this_device_proves_nothing(self, key, value):
        assert proves(data.report(**{key: value})) == frozenset()

    @pytest.mark.parametrize('key, value', [('mask', '0x0705'), ('program', 'other')])
    def test_a_reading_of_another_device_kind_proves_nothing(self, key, value):
        assert proves(data.report(verified_reading=data.reading(**{key: value}))) == frozenset()

    def test_the_mask_of_the_readback_is_compared_without_case(self):
        assert proves(data.report(verified_reading=data.reading(mask='0X07b0'))) == PROVEN_BY_TRIAL

    @pytest.mark.parametrize('binding', [('serial_number', None), ('serial_number', ''), ('device_id', None)])
    def test_without_a_bound_device_nothing_counts(self, binding):
        key, value = binding
        report = data.report(**{key: value})

        assert proves(report, **{key: value}) == frozenset()

    @pytest.mark.parametrize('key, value', [
        ('candidate_archive', None), ('candidate_archive', b'no zip'), ('archive_sha256', '0' * 64),
        ('archive_sha256', None), ('parameters', None)])
    def test_the_candidate_must_be_the_approved_archive(self, key, value):
        assert proves(data.report(**{key: value})) == frozenset()

    def test_a_readback_that_differs_from_the_candidate_proves_nothing(self):
        differing = data.reading()
        differing['segments'][0]['data_hex'] = 'ff' + differing['segments'][0]['data_hex'][2:]

        assert proves(data.report(verified_reading=differing)) == frozenset()

    @pytest.mark.parametrize('before', [None, 'x', 'differs'])
    def test_retention_needs_the_source_state_stored_before_the_write(self, before):
        if before == 'differs':
            before = data.reading()
            before['segments'][0]['data_hex'] = 'ff' + before['segments'][0]['data_hex'][2:]

        assert proves(data.report(before_reading=before)) == PROVEN_BY_TRIAL - {'RETENTION_AND_BASE'}

    @pytest.mark.parametrize('mode', ['par', 'grp', 'par,grp'])
    def test_a_partial_job_adds_only_its_mode(self, mode, monkeypatch):
        monkeypatch.setattr(gate, '_candidate_context', lambda report: object())
        monkeypatch.setattr(gate, '_matches', lambda context, reading, desired: True)

        assert proves(data.report(download_mode=mode)) == PROVEN_BY_TRIAL | {'PARTIAL_SELECTION:' + mode}

    def test_the_readback_is_checked_as_target_and_the_earlier_reading_as_source(self, monkeypatch):
        seen = []
        monkeypatch.setattr(gate, '_candidate_context', lambda report: 'context')
        monkeypatch.setattr(gate, '_matches', lambda context, reading, desired: seen.append((reading, desired)) or True)
        report = data.report()

        proves(report)

        assert seen == [(report['verified_reading'], True), (report['before_reading'], False)]

    def test_the_candidate_is_built_offline_in_the_language_of_the_job(self, monkeypatch):
        seen = []

        def context_for(raw, parameters, serial, **options):
            seen.append((raw, parameters, serial, options, language()))
            raise ValueError('not buildable')

        monkeypatch.setattr(job, 'context_for', context_for)
        report = data.report(candidate_language='de')

        assert proves(report) == frozenset()
        assert seen == [(report['candidate_archive'], {}, SERIAL, {'simulated': True, 'download_mode': 'full'}, 'de')]

    def test_a_report_without_download_mode_is_a_full_job(self, monkeypatch):
        seen = []
        monkeypatch.setattr(job, 'context_for', lambda *a, **options: seen.append(options['download_mode']))
        report = data.report()
        del report['download_mode']

        gate._candidate_context(report)

        assert seen == ['full']

    def test_the_candidate_is_built_in_the_mode_of_the_job(self, monkeypatch):
        seen = []
        monkeypatch.setattr(job, 'context_for', lambda *a, **options: seen.append(options['download_mode']))

        gate._candidate_context(data.report(download_mode='par'))

        assert seen == ['par']

    @pytest.mark.parametrize('desired', [True, False])
    def test_the_stored_reading_is_checked_against_the_wanted_state(self, monkeypatch, desired):
        seen = []
        monkeypatch.setattr(job, 'check_snapshot', lambda *a, **options: seen.append((a, options)))

        assert gate._matches('context', 'reading', desired=desired) is True
        assert seen == [(('context', 'reading'), {'desired': desired})]

    def test_an_unreadable_record_proves_nothing(self):
        assert proves({}) == frozenset() and proves(None) == frozenset()
        assert trial_proves(data.report(), {}, device_id=DEVICE_ID, serial_number=SERIAL) == frozenset()


class TestTrialCodes:
    """The separate conditions of each code, without the repeated check of the readings."""

    def report(self, **changes):
        segment = {'id': 's', 'address': 1, 'base_address': 2, 'size': 3}
        report = data.report(before_reading={'segments': [dict(segment)]})
        report['verified_reading'] = {'segments': [dict(segment)], 'application_load_state_before': '01',
                                      'application_load_state_after': '01'}
        report.update(changes)
        return report

    def codes(self, report, *, gateway=GATEWAY, before_is_source=True):
        return gate._trial_codes(report, SERIAL, gateway, before_is_source)

    def test_all_conditions_give_all_codes(self):
        assert self.codes(self.report()) == PROVEN_BY_TRIAL

    @pytest.mark.parametrize('key, value', [
        ('endpoint', None), ('endpoint', 'other'), ('connection_epoch', None), ('connection_epoch', 'None'),
        ('identity_before_capture', None), ('identity_after_capture', None),
        ('identity_after_capture', 'other serial'), ('identity_after_capture', 'no probe'),
        ('identity_before_capture', 'unconfirmed')])
    def test_transport_needs_the_gateway_the_session_and_both_serials(self, key, value):
        replaced = {'other serial': data.confirmed_serial() | {'serial_number': 'x'},
                    'no probe': {'serial_number': SERIAL},
                    'unconfirmed': {'serial_number': SERIAL, 'serial_address_read': {'status': 'no'}}}
        report = self.report(**{key: replaced.get(value, value) if value is not None else None})

        assert self.codes(report) == PROVEN_BY_TRIAL - {'REAL_TRANSPORT'}

    def test_without_an_active_gateway_there_is_no_transport(self):
        report = self.report(endpoint=None)

        assert self.codes(report, gateway=None) == PROVEN_BY_TRIAL - {'REAL_TRANSPORT'}

    @pytest.mark.parametrize('key, value', [
        ('restart_dispatched', False), ('restart_dispatched', 1), ('application_load_state_before', '02'),
        ('application_load_state_after', '02'), ('both states', '02')])
    def test_completion_needs_the_restart_and_loaded_states(self, key, value):
        report = self.report()
        reading = report['verified_reading']
        if key == 'restart_dispatched':
            report[key] = value
        elif key == 'both states':
            reading['application_load_state_before'] = reading['application_load_state_after'] = value
        else:
            reading[key] = value

        assert self.codes(report) == PROVEN_BY_TRIAL - {'COMPLETION'}

    @pytest.mark.parametrize('field', ['id', 'address', 'base_address', 'size'])
    def test_retention_needs_an_unchanged_layout(self, field):
        report = self.report()
        report['verified_reading']['segments'][0][field] = 99

        assert self.codes(report) == PROVEN_BY_TRIAL - {'RETENTION_AND_BASE'}

    def test_retention_needs_the_earlier_reading_to_be_the_source(self):
        assert self.codes(self.report(), before_is_source=False) == PROVEN_BY_TRIAL - {'RETENTION_AND_BASE'}

    def test_a_reading_without_segments_has_an_empty_layout(self):
        assert gate._layout({}) == []

    def test_a_full_job_selects_no_partial_mode(self):
        assert not any(c.startswith('PARTIAL') for c in self.codes(self.report()))


class TestTrialEvidence:
    def test_only_jobs_that_prove_something_are_listed_with_sorted_codes(self):
        records = (None, 'x', data.report(job_id='bad', success=False), data.report())

        rows = gate._trial_evidence(evidence(trials=records), data.device().image)

        assert rows == [{'job_id': 'c' * 32, 'endpoint': GATEWAY, 'proves': sorted(PROVEN_BY_TRIAL)}]

    def test_the_proven_partial_modes_name_only_the_mode(self, monkeypatch):
        rows = [{'proves': ['COMPLETION', 'PARTIAL_SELECTION:par']}, {'proves': ['PARTIAL_SELECTION:par,grp']}]
        seen = []
        monkeypatch.setattr(gate, '_trial_evidence', lambda evidence_, image: seen.append((evidence_, image)) or rows)
        source = GateEvidence()

        assert proven_partial_modes(source, {'i': 1}) == {'par', 'par,grp'}
        assert seen == [(source, {'i': 1})]


REPORT_KEYS = {
    'format', 'version', 'offline_only', 'address', 'application', 'mask', 'archive_sha256', 'image_sha256',
    'snapshot_sha256', 'product_sha256', 'application_member_sha256', 'master_data_sha256', 'historical_capture',
    'baseline_assessment', 'identity_assessment', 'product_id_assessment', 'catalog',
    'catalog_is_not_device_attestation', 'recipe_allocations', 'pid27_recipe', 'mode_diagnostics',
    'verified_archived_full_plan', 'partial_bypasses_pid27', 'pid27_wire_lengths_valid', 'crc_observations',
    'crc_algorithm_conventions', 'basic_restart_contract', 'selected_execution_crc', 'prepared_pid27_write_bytes',
    'mcb_lifecycle', 'resolved_source_rules', 'partial_requirements', 'trial_evidence', 'partial_selection_proven',
    'first_hardware_trial', 'waived_for_first_hardware_trial', 'blockers', 'real_profile_ready', 'hardware_verified',
    'spec_conformant', 'transport_binding', 'download_ready', 'restore_ready', 'written'}


def inspect(evidence_=None, **options):
    return inspect_release_evidence(data.device().raw, evidence_, NOW, **options)


class TestReport:
    def test_complete_data_leaves_only_the_hardware_blockers_and_the_approval(self):
        assert codes(inspect(evidence())) == HARDWARE | {'USER_WRITE_APPROVAL'}

    def test_without_evidence_only_the_product_blocker_is_lifted(self):
        assert codes(inspect()) == HARDWARE | (DATA_DRIVEN - {'PRODUCT_ID_EQUIVALENCE'}) | {'USER_WRITE_APPROVAL'}

    @pytest.mark.parametrize('field, code', [
        ('readings', 'FRESH_BASELINE'), ('identity', 'HARDWARE_IDENTITY'), ('path', 'ACTIVE_PATH'),
        ('gateway', 'ACTIVE_PATH')])
    def test_each_data_blocker_follows_its_own_evidence(self, field, code):
        report = inspect(evidence(**{field: () if field == 'readings' else None}))

        assert codes(report) == HARDWARE | {'USER_WRITE_APPROVAL', code}

    def test_a_real_job_lifts_the_hardware_blockers_it_proves(self):
        report = inspect(evidence(readings=(data.reading(started=ago(minutes=8), finished=ago(minutes=7)),),
                                  trials=(data.report(verified_reading=data.reading(started=ago(minutes=9))),)))

        assert codes(report) & PROVEN_BY_TRIAL == set() and ALWAYS <= codes(report)
        assert report['trial_evidence'][0]['proves'] == sorted(PROVEN_BY_TRIAL)

    def test_a_write_makes_the_older_captures_worthless(self):
        trial = data.report(verified_reading=data.reading(started=ago(minutes=30)))

        report = inspect(evidence(trials=(trial,)))

        assert report['baseline_assessment']['reason'] == 'archive_capture_too_old'
        assert 'FRESH_BASELINE' in codes(report)

    def test_the_first_hardware_trial_waives_exactly_the_hardware_blockers(self):
        report = inspect(first_hardware_trial=True)

        assert report['first_hardware_trial'] is True
        assert report['waived_for_first_hardware_trial'] == sorted(HARDWARE)
        assert codes(report) == (DATA_DRIVEN - {'PRODUCT_ID_EQUIVALENCE'}) | {'USER_WRITE_APPROVAL'}

    def test_a_normal_inspection_waives_nothing(self):
        report = inspect()

        assert (report['first_hardware_trial'], report['waived_for_first_hardware_trial']) == (False, [])

    def test_the_report_never_grants_anything(self):
        report = inspect(evidence(trials=(data.report(),)), first_hardware_trial=True)

        assert [report[k] for k in ('real_profile_ready', 'hardware_verified', 'spec_conformant', 'download_ready',
                                    'restore_ready', 'written', 'transport_binding')] == [False] * 6 + [None]

    def test_the_report_names_the_sources_of_its_evidence(self):
        device = data.device()

        report = inspect()

        assert set(report) == REPORT_KEYS
        assert (report['format'], report['version'], report['offline_only']) == \
            ('knxplain-real-profile-evidence', 1, True)
        assert (report['address'], report['application'], report['mask']) == (ADDRESS, APP, '0x07B0')
        assert report['archive_sha256'] == hashlib.sha256(device.raw).hexdigest()
        assert report['image_sha256'] == device.image['sha256']
        assert report['snapshot_sha256'] == device.image['snapshot_sha256']
        assert report['product_sha256'] == device.sha256
        with zipfile.ZipFile(io.BytesIO(device.product)) as product:
            assert report['application_member_sha256'] == hashlib.sha256(product.read(data.MEMBER)).hexdigest()
        assert report['master_data_sha256'] is None
        assert report['historical_capture'] == {
            'started': ago(hours=1, minutes=1), 'finished': ago(hours=1), 'program': device.snapshot['program'],
            'application_object': 4, 'hardware_type': None, 'fresh': False}
        assert report['catalog'][0]['hardware']['Id'] == 'M-0083_H-1'
        assert report['catalog_is_not_device_attestation'] is True
        assert report['mcb_lifecycle'] == MCB_LIFECYCLE and report['mcb_lifecycle'] is not MCB_LIFECYCLE
        assert report['selected_execution_crc'] is None
        assert report['resolved_source_rules'] == ['PID27_REPRESENTATION', 'CRC_SOURCE_CONFLICT',
                                                   'MCB_LAYOUT_BINDING']
        assert report['partial_requirements']['profile_mask'] == '0x07B0'
        assert report['crc_observations']['status'] == 'unavailable' and report['crc_observations']['reason']
        assert report['crc_algorithm_conventions'] == gate.convention_evidence()
        assert report['basic_restart_contract'] == gate.basic_restart_contract()
        plan = report['verified_archived_full_plan']
        assert (plan['resource_binding_complete'], plan['instruction_graph_complete'], plan['blockers']) == \
            (True, True, [])
        assert set(report['mode_diagnostics']) == set(IMAGE_MODES)
        assert set(plan) == {'resource_binding_complete', 'instruction_graph_complete', 'blockers', 'note'}

    def test_the_capture_is_fresh_when_the_baseline_is(self):
        assert inspect(evidence())['historical_capture']['fresh'] is True

    def test_the_report_without_a_given_time_uses_the_clock(self):
        report = inspect_release_evidence(data.device().raw)

        assert report['baseline_assessment']['reason'] == 'archive_capture_too_old'

    def test_computed_crc_observations_are_reported(self, monkeypatch):
        monkeypatch.setattr(gate, 'crc_observations', lambda image: ('seen', image['address']))

        assert inspect()['crc_observations'] == ('seen', ADDRESS)

    def test_the_hardware_type_is_the_property_78_of_the_device_object(self, monkeypatch):
        image = copy.deepcopy(data.device().image)
        rows = [{'object_index': 0, 'property_id': 11}, {'object_index': 1, 'property_id': 78},
                {'object_index': 0, 'property_id': 78, 'data_hex': 'aa'}]
        image['source_snapshot']['properties'] = rows
        monkeypatch.setattr(gate, 'archive_input', lambda raw: (image, {}))

        assert inspect()['historical_capture']['hardware_type'] == rows[2]

    def test_missing_crc_evidence_says_why(self, monkeypatch):
        def fail(image):
            raise ValueError('no control blocks')

        monkeypatch.setattr(gate, 'crc_observations', fail)

        assert inspect()['crc_observations'] == {'status': 'unavailable', 'reason': 'no control blocks'}

    def test_a_capture_without_properties_names_no_hardware_type(self, monkeypatch):
        image = copy.deepcopy(data.device().image)
        del image['source_snapshot']['properties']
        monkeypatch.setattr(gate, 'archive_input', lambda raw: (image, {}))

        assert inspect()['historical_capture']['hardware_type'] is None

    def test_recipe_rows_are_summarised(self, monkeypatch):
        rows = [{'wire_length_validation': {'valid': True}, 'prepared_write_bytes': 8},
                {'wire_length_validation': {'valid': False}, 'prepared_write_bytes': 4}]
        monkeypatch.setattr(gate, '_recipe_inventory', lambda app: (['a'], rows))
        monkeypatch.setattr(gate, '_mode_diagnostics', lambda app, image: {'par': {'pid27_write_count': 1}})

        report = inspect()

        assert (report['recipe_allocations'], report['pid27_recipe']) == (['a'], rows)
        assert (report['pid27_wire_lengths_valid'], report['prepared_pid27_write_bytes'],
                report['partial_bypasses_pid27']) == (False, [8, 4], False)

    def test_a_proven_partial_mode_is_listed_but_keeps_the_general_blocker(self, monkeypatch):
        rows = [{'job_id': 'j', 'endpoint': None, 'proves': ['PARTIAL_SELECTION:grp', 'PARTIAL_SELECTION:par']}]
        monkeypatch.setattr(gate, '_trial_evidence', lambda evidence_, image: rows)

        report = inspect()

        assert report['partial_selection_proven'] == ['grp', 'par'] and 'PARTIAL_SELECTION' in codes(report)

    def test_the_blockers_keep_their_order_and_name_the_open_reason(self):
        report = inspect()

        rows = report['blockers']
        assert [row['code'] for row in rows] == ['HARDWARE_IDENTITY', 'PARTIAL_SELECTION', 'FRESH_BASELINE',
                                                 'RETENTION_AND_BASE', 'ACTIVE_PATH', 'COMPLETION', 'REAL_TRANSPORT',
                                                 'USER_WRITE_APPROVAL']
        assert rows[0]['reason'].endswith('no_identity_observation')
        assert rows[2]['reason'].endswith(BASELINE_REASONS['single_capture'])

    def test_the_product_blocker_names_its_reason(self, monkeypatch):
        image = copy.deepcopy(data.device().image)
        image['source_snapshot']['mask'] = '0x0705'
        monkeypatch.setattr(gate, 'archive_input', lambda raw: (image, {}))

        row, = [r for r in inspect()['blockers'] if r['code'] == 'PRODUCT_ID_EQUIVALENCE']

        assert row['reason'].endswith('device_mask_differs_from_product')


class TestArchiveRefusals:
    def test_an_archive_without_profile_contract_is_refused(self):
        memory = Product()
        snapshot = reading(memory)
        image = build_image(memory.app, snapshot, {}, address=ADDRESS, product_sha256=memory.sha256)
        raw = package_image(image, memory.bytes, json.dumps(snapshot).encode())

        with refused():
            inspect_release_evidence(raw, None, NOW)

    @pytest.mark.parametrize('key, value', [('version', 0), ('parameters', 'x'), ('changes', 'x')])
    def test_only_an_unchanged_restore_image_of_the_current_format_is_accepted(self, monkeypatch, key, value):
        image = copy.deepcopy(data.device().image)
        image[key] = value
        monkeypatch.setattr(gate, 'archive_input', lambda raw: (image, {}))

        with refused():
            inspect()

    def test_a_missing_contract_alone_refuses(self, monkeypatch):
        monkeypatch.setattr(gate, 'archive_input', lambda raw: (data.device().image, None))

        with refused():
            inspect()


class TestRequireRelease:
    @pytest.mark.parametrize('blockers, ready', [((), False), (('A', 'B'), True), (('A',), False)])
    def test_open_points_refuse_the_release(self, monkeypatch, blockers, ready):
        report = {'blockers': [{'code': c} for c in blockers], 'real_profile_ready': ready}
        monkeypatch.setattr(gate, 'inspect_release_evidence', lambda *a, **k: report)

        with pytest.raises(ReleaseBlocked) as caught:
            require_release(b'raw')

        assert caught.value.report is report
        assert ', '.join(blockers) in str(caught.value)

    def test_a_ready_report_without_blockers_is_returned(self, monkeypatch):
        seen = []

        def inspection(raw, evidence_, now, **options):
            seen.append((raw, evidence_, now, options))
            return {'blockers': [], 'real_profile_ready': True}

        monkeypatch.setattr(gate, 'inspect_release_evidence', inspection)

        assert require_release(b'r', 'e', NOW, first_hardware_trial=True) == {'blockers': [],
                                                                            'real_profile_ready': True}
        assert require_release(b'r') and seen == [(b'r', 'e', NOW, {'first_hardware_trial': True}),
                                                  (b'r', None, None, {'first_hardware_trial': False})]

    def test_the_real_gate_refuses_even_with_complete_evidence(self):
        with pytest.raises(ReleaseBlocked) as caught:
            require_release(data.device().raw, evidence(), NOW)

        assert codes(caught.value.report) == HARDWARE | {'USER_WRITE_APPROVAL'}


HARDWARE_XML = (
    '<KNX xmlns="urn:x"><Hardware><Hardware Id="H1"><Products><Product Id="P1"/><Product Id="P2"/></Products>'
    '<Hardware2Program Id="HP1" LoadedImage="x"><ApplicationProgramRef RefId="APP"/></Hardware2Program>'
    '<Hardware2Program Id="HP2" CheckSums="y"><ApplicationProgramRef RefId="APP"/></Hardware2Program>'
    '<Hardware2Program Id="HP3"><ApplicationProgramRef RefId="OTHER"/><Something RefId="APP"/></Hardware2Program>'
    '</Hardware><Hardware><Hardware2Program Id="HP4"><ApplicationProgramRef RefId="APP"/></Hardware2Program>'
    '</Hardware></Hardware></KNX>')


class TestCatalog:
    def test_every_mapping_of_the_application_is_listed(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w') as archive:
            archive.writestr('M-0001/Other.xml', HARDWARE_XML)
            archive.writestr('M-0001/Hardware.xml', HARDWARE_XML)
        with zipfile.ZipFile(buffer) as product:
            rows = gate._catalog(product, 'APP')

        assert [(r['hardware_to_program']['Id'], r['loaded_image_present'], r['checksums_present'])
                for r in rows] == [('HP1', True, False), ('HP2', False, True)]
        assert rows[0]['member'] == 'M-0001/Hardware.xml'
        assert rows[0]['member_sha256'] == hashlib.sha256(HARDWARE_XML.encode()).hexdigest()
        assert rows[0]['hardware'] == {'Id': 'H1'} and rows[0]['products'] == [{'Id': 'P1'}, {'Id': 'P2'}]


PROCEDURES = (
    '<ApplicationProgram><Static><LoadProcedures><LoadProcedure MergeId="2">'
    '<LdCtrlRelSegment LsmIdx="4" Size="8"/><LdCtrlWriteProp PropId="13" ObjIdx="4" InlineData="00"/>'
    '<LdCtrlWriteProp PropId="27" ObjIdx="4" InlineData="0000000200000000" Count="1" StartElement="3" '
    'AppliesTo="full"/></LoadProcedure></LoadProcedures></Static></ApplicationProgram>')


class TestRecipes:
    def test_allocations_and_pid27_writes_are_listed_from_the_load_procedures(self):
        allocations, pid27 = gate._recipe_inventory(SimpleNamespace(program=ElementTree.fromstring(PROCEDURES)))

        assert allocations == [{'merge_id': '2', 'attributes': {'LsmIdx': '4', 'Size': '8'},
                                'source': 'embedded_product_xml', 'device_behavior_proven': False}]
        assert [row['attributes']['PropId'] for row in pid27] == ['27']

    def row(self, **attributes):
        node = ElementTree.Element('LoadProcedure', MergeId='7')
        control = ElementTree.Element('LdCtrlWriteProp', ObjIdx='4', PropId='27', **attributes)
        return gate._pid27_row(node, control)

    def test_a_row_describes_the_inline_data_and_its_preparation(self):
        row = self.row(InlineData=data.PID27_DATA, StartElement='3', Count='1', AppliesTo='full')

        payload = bytes.fromhex(data.PID27_DATA)
        prepared = gate.prepare_mcb_recipe(payload, count=1)
        assert row['inline_bytes'] == 8 and row['inline_sha256'] == hashlib.sha256(payload).hexdigest()
        assert (row['merge_id'], row['start_element'], row['count_source'], row['applies_to']) == \
            ('7', 3, 'explicit', 'full')
        assert (row['prepared_write_bytes'], row['prepared_data_hex']) == (len(prepared), prepared.hex())
        assert row['attributes']['ObjIdx'] == '4' and row['preparation_authority']
        assert row['wire_length_validation']['valid'] and row['raw_wire_length_validation']['valid']

    def test_missing_attributes_have_their_defaults(self):
        row = self.row(InlineData=data.PID27_DATA)

        assert (row['start_element'], row['count_source'], row['applies_to']) == (1, 'default_1', 'auto')
        assert row['wire_length_validation']['valid']

    def test_the_wire_check_uses_the_block_property(self):
        row = self.row(InlineData=data.PID27_DATA)

        assert row['wire_length_validation'] == {'valid': True, 'property_id': 27, 'pdt': 24, 'count': 1,
                                                 'element_size': 8, 'expected_length': 8, 'actual_length': 8}

    def test_the_count_of_the_control_is_used(self):
        row = self.row(InlineData=data.PID27_DATA * 2, Count='2')

        assert row['wire_length_validation']['expected_length'] == 16 and row['prepared_write_bytes'] == 16

    @pytest.mark.parametrize('attributes', [(), (('Count', '4096'), ('InlineData', '00' * 8 * 4096))],
                             ids=['no inline data', 'count beyond the property'])
    def test_data_that_no_write_can_carry_raises(self, attributes):
        with pytest.raises(ValueError):
            self.row(**dict(attributes))

    def test_a_wrong_wire_length_is_reported_and_not_raised(self):
        row = self.row(InlineData=data.PID27_DATA + '00' * 2)

        assert row['raw_wire_length_validation']['valid'] is False
        assert row['inline_bytes'] == 10


class TestModeDiagnostics:
    def test_every_mode_is_compiled_and_counted(self, monkeypatch):
        def op(name, **attributes):
            return {'operation': name, 'attributes': attributes}

        operations = [op('LdCtrlRelSegment', Size='4'), op('LdCtrlWriteProp', PropId='27'),
                      op('LdCtrlWriteProp', PropId='13'), op('LdCtrlCompareProp', PropId='7', ObjIdx='5'),
                      op('LdCtrlCompareProp', PropId='13', ObjIdx='6'), op('LdCtrlWriteProp', PropId='7', ObjIdx='9')]
        seen = []

        def compile_plan(app, image, *, mode):
            seen.append((app, image, mode))
            return {'operations': operations, 'blockers': [{'code': 'x'}, {'code': 'x'}, {'code': 'y'}]}

        monkeypatch.setattr(gate, 'compile_load_plan', compile_plan)

        modes = gate._mode_diagnostics('app', 'image')

        assert seen == [('app', 'image', mode) for mode in IMAGE_MODES]
        row = modes['par,grp']
        assert {k: v for k, v in row.items() if k != 'view'} == {
            'operation_count': 6, 'compiler_blocker_counts': {'x': 2, 'y': 1}, 'allocations': [{'Size': '4'}],
            'pid27_write_count': 1, 'pid7_compare_objects': [5], 'executable': False}


class TestPartialRequirements:
    def test_the_requirements_name_the_mask_and_the_applicable_scopes(self):
        result = gate._partial_requirements(SimpleNamespace(mask_version=0x7B0))

        assert result['profile_mask'] == '0x07B0'
        assert [s['directly_applicable_to_profile'] for s in result['source_scopes']] == [True, True, False]
        assert set(result) == {'source', 'profile_mask', 'source_scopes', 'check_lists_authority',
                               'checks_before_mutation', 'checks_after_allocation_before_memory_write', 'on_mismatch'}
        assert len(result['checks_before_mutation']) == 4
        assert len(result['checks_after_allocation_before_memory_write']) == 3
        common = {'section', 'scope', 'rule', 'directly_applicable_to_profile'}
        assert [set(scope) for scope in result['source_scopes']] == [common, common, common | {'use'}]
