"""The offline gates no longer name one Schneider device. Any unchanged System B restore archive is judged from its own data."""
from fixture_data import current_archive
import copy

import pytest

from knxplain.downloads.candidate import archive_input
from knxplain.downloads.preflight import require_restore_candidate
from knxplain.programming.release_gate import inspect_release_evidence

NAMES = ['1.1.7', '1.1.11', '1.1.19']  # Schneider, Busch-Jaeger, Enertex


def load(name):
    raw = current_archive(name)
    image, contract = archive_input(raw)
    assert contract is not None, f'{name} has no System B contract'
    return raw, image, contract


@pytest.mark.parametrize('name', NAMES)
def test_the_evidence_gate_inspects_any_unchanged_system_b_archive(name) -> None:
    raw, image, _ = load(name)
    report = inspect_release_evidence(raw)
    assert report['address'] == image['address'] and report['application'] == image['application']
    assert report['real_profile_ready'] is False and report['written'] is False and report['blockers']


@pytest.mark.parametrize('name', ['1.1.7', '1.1.11'])
def test_an_archive_with_mcb_metadata_reports_crc_observations(name) -> None:
    observations = inspect_release_evidence(load(name)[0])['crc_observations']
    assert isinstance(observations, list) and observations


def test_an_older_capture_without_mcb_metadata_says_crc_evidence_is_unavailable() -> None:
    assert inspect_release_evidence(load('1.1.19')[0])['crc_observations']['status'] == 'unavailable'


@pytest.mark.parametrize('name', NAMES)
def test_the_preflight_accepts_any_unchanged_system_b_candidate(name) -> None:
    _, image, contract = load(name)
    require_restore_candidate(image, contract)


def test_a_changed_candidate_is_still_not_a_restore_candidate() -> None:
    _, image, contract = load('1.1.11')
    changed = copy.deepcopy(image)
    changed['parameters'] = {'P-1': '1'}
    with pytest.raises(ValueError, match='unveränderter Restore-Kandidat'):
        require_restore_candidate(changed, contract)


def test_a_candidate_without_a_system_b_contract_is_not_a_restore_candidate() -> None:
    _, image, _ = load('1.1.11')
    with pytest.raises(ValueError, match='System-B-Restore-Kandidat'):
        require_restore_candidate(image, None)
