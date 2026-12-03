"""CRC agreement must not promote assumed segment ranges to proven addresses."""
from fixture_data import current_archive_path
from pathlib import Path

from knxplain.diagnostics.download_reference import analyze_reference_archive
from knxplain.programming.release_gate import inspect_release_evidence
import pytest

pytestmark = pytest.mark.research  # ETS research tool, run with -m research


ARCHIVE = current_archive_path('1.1.7')


def assert_hypothesis(rows):
    assert len(rows) == 11
    assert all(row['layout_hypothesis'] == 'MCB_CONTIGUOUS_LAYOUT' for row in rows)
    assert all(row['offset_basis'] == 'sum_of_preceding_mcb_sizes' for row in rows)
    assert all(row['segment_address_binding_proven'] is False for row in rows)
    assert all(row['normative_layout_rule_proven'] is False for row in rows)
    assert all(row['matching_hypotheses'] == ['init_1d0f'] for row in rows)


def test_reference_crc_agreement_retains_unproven_layout_on_every_row():
    report = analyze_reference_archive(ARCHIVE.read_bytes())
    assert_hypothesis(report['mcb_crc_observations'])
    assert report['selected_execution_crc'] is None
    assert report['download_ready'] is False


def test_release_gate_uses_source_layout_but_still_requires_device_binding():
    report = inspect_release_evidence(ARCHIVE.read_bytes())
    assert_hypothesis(report['crc_observations'])
    assert 'MCB_LAYOUT_BINDING' not in {row['code'] for row in report['blockers']}
    assert 'FRESH_BASELINE' in {row['code'] for row in report['blockers']}
    assert report['mcb_lifecycle']['range_binding'] == 'current_PID7_plus_preceding_sizes'
    assert report['real_profile_ready'] is False
    assert report['transport_binding'] is None
