"""A `par` / `par,grp` partial candidate carries the requested parameters, also without a table change.

1.1.7 System B archive (07B0), unlinked: the groups stay as read, only the parameter segment changes.
"""
from fixture_data import current_archive
from dataclasses import replace

import pytest

from knxplain.configuration.image import build_image, digest
from knxplain.downloads.partial import parameter_segments, partial_profile
from knxplain.programming.offline import OfflineSystemBExecution
from knxplain.programming.scope import validate_job_scope
from knxplain.simulation.system_b import SystemBExecution
from programming.test_programming_system_b import KEY
from programming.test_release_gate_evidence import SERIAL

RAW = current_archive('1.1.7')
PARAMETERS = ((KEY, '1'),)


def candidate_of(mode, parameters=PARAMETERS):
    return OfflineSystemBExecution(RAW, parameters=parameters, download_mode=mode).candidate()


def parameter_bytes(image, application_object):
    return bytes.fromhex(parameter_segments(image, application_object)[0]['data_hex'])


@pytest.mark.parametrize('mode', ['par', 'par,grp'])
def test_a_parameter_partial_candidate_carries_the_requested_parameters(mode):
    candidate = candidate_of(mode)
    assert candidate['parameters'] == dict(PARAMETERS)
    assert candidate['sha256'] == digest({k: v for k, v in candidate.items() if k != 'sha256'})
    assert candidate['bound_load_plan']['operations']


@pytest.mark.parametrize('mode', ['par', 'par,grp'])
def test_the_candidate_bytes_are_the_baseline_plus_exactly_the_computed_patches(mode):
    context = OfflineSystemBExecution(RAW, parameters=PARAMETERS, download_mode=mode)
    app, original = context.source()
    object_index = partial_profile(app, original)['application_object']
    baseline = build_image(app, original['source_snapshot'], {}, address=original['address'],
                           product_sha256=original['product_sha256'], load_context=original.get('load_context'))
    patches = context.partial().patches
    expected = bytearray(parameter_bytes(baseline, object_index))
    assert patches and all(expected[offset] != value for offset, value in patches)
    for offset, value in patches:
        expected[offset] = value
    candidate = context.candidate()
    assert parameter_bytes(candidate, object_index) == bytes(expected)
    desired = SystemBExecution(RAW, parameters=PARAMETERS).candidate()
    assert parameter_bytes(desired, object_index) == bytes(expected)
    assert candidate['parameters'] == desired['parameters'] and candidate['changes'] == desired['changes']
    assert [s['sha256'] for s in candidate['segments']] == [s['sha256'] for s in desired['segments']]


@pytest.mark.parametrize('mode', ['par', 'par,grp'])
def test_the_parameter_scope_check_accepts_the_partial_candidate_without_a_link_change(mode):
    context = OfflineSystemBExecution(RAW, parameters=PARAMETERS, download_mode=mode)
    app, _ = context.source()
    validate_job_scope(app, context.candidate(), dict(PARAMETERS), SERIAL)


@pytest.mark.parametrize('mode', ['par', 'par,grp'])
def test_a_partial_candidate_without_parameters_stays_parameterless(mode):
    assert candidate_of(mode, parameters=())['parameters'] == {}


@pytest.mark.parametrize('mode', ['par', 'par,grp'])
def test_a_missing_patch_is_refused_because_baseline_plus_patches_must_equal_the_parameter_image(mode):
    partial = OfflineSystemBExecution(RAW, parameters=PARAMETERS, download_mode=mode).partial()
    assert partial.patches
    assert replace(partial, patches=partial.patches).candidate()
    with pytest.raises(ValueError, match='Basisabbild plus Byteänderungen'):
        replace(partial, patches=partial.patches[1:]).candidate()


def test_group_partial_with_parameters_stays_refused():
    with pytest.raises(ValueError, match='Gruppen-Teilprogrammierung darf keine Parameteränderungen enthalten'):
        candidate_of('grp')
