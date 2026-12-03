"""FRESH_BASELINE is derived from capture data; every other Hardware release gate stays closed."""
from fixture_data import current_archive_path
from copy import deepcopy
from datetime import datetime, timedelta
import json
import subprocess
import sys

import pytest

from knxplain.downloads.candidate import archive_input
from knxplain.programming.release_gate import (BASELINE_MAX_AGE, GateEvidence, ReleaseBlocked, assess_baseline,
                                               inspect_release_evidence, require_release)

ARCHIVE = current_archive_path('1.1.7')
RAW = ARCHIVE.read_bytes()
SNAPSHOT = archive_input(RAW)[0]['source_snapshot']
FINISHED = datetime.fromisoformat(SNAPSHOT['finished'])
NOW = FINISHED + timedelta(hours=1)


def later_reading(seconds=100, **changes):
    reading = deepcopy(SNAPSHOT)
    for key in ('started', 'finished'):
        reading[key] = (datetime.fromisoformat(SNAPSHOT[key]) + timedelta(seconds=seconds)).isoformat()
    reading.update(changes)
    return reading


def codes(report):
    return {row['code'] for row in report['blockers']}


def test_archive_alone_stays_a_single_capture_and_keeps_the_blocker():
    report = inspect_release_evidence(RAW, now=NOW)
    assert report['baseline_assessment']['reason'] == 'single_capture'
    assert not report['historical_capture']['fresh'] and 'FRESH_BASELINE' in codes(report)


def test_default_clock_rejects_the_old_archive_capture():
    report = inspect_release_evidence(RAW, GateEvidence(readings=(later_reading(),)))
    assert report['baseline_assessment']['reason'] == 'archive_capture_too_old'
    assert 'FRESH_BASELINE' in codes(report)


def test_identical_recent_captures_open_only_the_baseline_gate():
    report = inspect_release_evidence(RAW, GateEvidence(readings=(later_reading(),)), NOW)
    assert report['historical_capture']['fresh'] and report['baseline_assessment']['recent_captures'] == 2
    assert 'FRESH_BASELINE' not in codes(report)
    assert len(codes(report)) == 7 and {'HARDWARE_IDENTITY', 'ACTIVE_PATH', 'COMPLETION', 'USER_WRITE_APPROVAL'} <= codes(report)
    assert not report['real_profile_ready'] and not report['download_ready'] and not report['written']
    with pytest.raises(ReleaseBlocked):
        require_release(RAW, GateEvidence(readings=(later_reading(),)), NOW)


def test_reading_with_the_same_start_is_the_same_capture():
    assert assess_baseline(SNAPSHOT, [deepcopy(SNAPSHOT)], NOW)['reason'] == 'single_capture'


@pytest.mark.parametrize('now', [FINISHED - timedelta(seconds=1), FINISHED + BASELINE_MAX_AGE + timedelta(seconds=1)])
def test_captures_in_the_future_or_beyond_the_age_limit_do_not_count(now):
    assert assess_baseline(SNAPSHOT, [later_reading()], now)['reason'] == 'archive_capture_too_old'


def test_old_second_capture_is_ignored_not_trusted():
    old = later_reading(seconds=-3 * 86400)
    assert assess_baseline(SNAPSHOT, [old], NOW)['reason'] == 'single_capture'


@pytest.mark.parametrize('mutate', [
    lambda r: r['segments'][0].update(sha256='0' * 64),
    lambda r: r['properties'][0].update(sha256='0' * 64),
    lambda r: r['load_properties'][0]['after'].update(sha256='0' * 64),
    lambda r: r['tables'].update(address_hex='ff'),
    lambda r: r['group_object_table'].update(sha256='0' * 64),
    lambda r: r.update(address='1.1.8'),
    lambda r: r.update(program={'manufacturer': 100, 'number': 6209, 'version': 17}),
    lambda r: r.update(application_load_state_after='00')])
def test_any_difference_between_recent_captures_blocks(mutate):
    reading = later_reading()
    mutate(reading)
    assert assess_baseline(SNAPSHOT, [reading], NOW)['reason'] == 'captures_differ'


def with_property_record(snapshot, key, sha256='1' * 64, property_id=11):
    """The capture with one stored property record under `key` (reader format, hashes only matter here).

    Plan C5 identity and reference properties and the plan-write properties share this record format.
    """
    result = deepcopy(snapshot)
    record = {'object_index': 0, 'object_reference': 0, 'property_id': property_id, 'sha256': sha256}
    result.setdefault(key, []).append({'before': dict(record), 'after': dict(record)})
    return result


def with_write_property(snapshot, sha256='1' * 64, property_id=86):
    return with_property_record(snapshot, 'write_properties', sha256, property_id)


def test_the_order_of_the_plan_write_records_does_not_matter():
    first = with_write_property(with_write_property(SNAPSHOT, property_id=52), property_id=86)
    second = with_write_property(with_write_property(later_reading(), property_id=86), property_id=52)
    assert assess_baseline(first, [second], NOW)['fresh']


def test_a_plan_write_property_that_changed_while_reading_blocks():
    reading = with_write_property(later_reading())
    reading['write_properties'][0]['after']['sha256'] = '2' * 64
    assert assess_baseline(with_write_property(SNAPSHOT), [reading], NOW)['reason'] == 'captures_differ'


def test_captures_without_plan_write_properties_stay_fresh():
    assert 'write_properties' not in SNAPSHOT
    assert assess_baseline(SNAPSHOT, [later_reading()], NOW)['fresh']


@pytest.mark.parametrize('changes', [{'coverage_complete': False}, {'written': True},
                                     {'metadata_read_errors': ['x']}])
def test_incomplete_or_written_captures_block(changes):
    assert assess_baseline(SNAPSHOT, [later_reading(**changes)], NOW)['reason'] == 'incomplete_capture'


def test_an_aborted_reading_neither_counts_nor_blocks():
    # A5 Step 3, 1.1.11: readings that stopped at the missing IO list kept the gate closed for a day
    aborted = later_reading(50, complete=False, segments=[])
    assert assess_baseline(SNAPSHOT, [aborted], NOW)['reason'] == 'single_capture'
    assessment = assess_baseline(SNAPSHOT, [aborted, later_reading(100)], NOW)
    assert assessment['fresh'] and assessment['recent_captures'] == 2


def test_capture_missing_comparison_fields_blocks_instead_of_crashing():
    reading = later_reading()
    del reading['segments']
    assert assess_baseline(SNAPSHOT, [reading], NOW)['reason'] == 'unreadable_capture'


def test_cli_accepts_baseline_readings_and_keeps_the_old_archive_blocked(tmp_path):
    reading = tmp_path / 'reading.json'
    reading.write_text(json.dumps({'snapshot': later_reading()}))
    output = tmp_path / 'report.json'
    result = subprocess.run([sys.executable, 'scripts/offline/inspect_release_evidence.py', str(ARCHIVE),
                             '--output', str(output), '--baseline-reading', str(reading)],
                            capture_output=True, text=True, check=True)
    assert 'FRESH_BASELINE' in json.loads(result.stdout)['blockers']
    assert json.loads(output.read_text())['baseline_assessment']['reason'] == 'archive_capture_too_old'


def test_captures_before_the_last_verified_write_do_not_count():
    # A5 on 1.1.7: the readback of an own flag change differs, the device has been rolled back since
    changed = later_reading(50, group_object_table={**SNAPSHOT['group_object_table'], 'sha256': 'x' * 64})
    rollback = later_reading(100)
    assert assess_baseline(rollback, [changed, SNAPSHOT], NOW)['reason'] == 'captures_differ'
    after_write = rollback['started']
    assessment = assess_baseline(rollback, [changed, SNAPSHOT, later_reading(200)], NOW, since=after_write)
    assert assessment['fresh'] and assessment['recent_captures'] == 2


def test_the_archive_capture_must_follow_the_last_write():
    assessment = assess_baseline(SNAPSHOT, [later_reading()], NOW, since=later_reading(50)['started'])
    assert assessment['reason'] == 'archive_capture_too_old'


def test_the_last_write_is_the_readback_start_of_the_latest_real_write_job():
    from knxplain.programming.release_gate import last_write
    trials = ({'write_attempted': True, 'verified_reading': {'started': '2026-11-24T19:11:56+00:00'}},
              {'write_attempted': True, 'verified_reading': {'started': '2026-11-24T19:23:00+00:00'}},
              {'write_attempted': False, 'verified_reading': None, 'updated_at': '2026-11-24T20:00:00+00:00'},
              {'write_attempted': True, 'verified_reading': None, 'updated_at': '2026-11-24T18:00:00+00:00'})
    assert last_write(trials) == '2026-11-24T19:23:00+00:00'
    assert last_write(()) is None


@pytest.mark.parametrize('key', ['resource_properties', 'reference_properties', 'write_properties'])
def test_identity_reference_and_plan_write_properties_count_for_the_baseline(key):
    assert assess_baseline(with_property_record(SNAPSHOT, key), [with_property_record(later_reading(), key)], NOW)['fresh']
    assert assess_baseline(with_property_record(SNAPSHOT, key), [with_property_record(later_reading(), key, '2' * 64)],
                           NOW)['reason'] == 'captures_differ'
    # Intended: an old reading without the key cannot prove the stability of these properties, so the pair is no baseline
    assert assess_baseline(SNAPSHOT, [with_property_record(later_reading(), key)], NOW)['reason'] == 'captures_differ'
