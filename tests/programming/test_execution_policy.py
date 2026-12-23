"""Hardware evidence per mask: what a real job and a first hardware trial may run on."""
from types import SimpleNamespace

import pytest

from configuration.conftest import refused
from knxplain.products import application
from knxplain.programming import execution_policy
from knxplain.programming.execution_policy import require_hardware_evidence, require_trial_mask

PROVEN, UNPROVEN, TRIAL = 0x0705, 0x0701, 0x0012


def app(mask):
    return SimpleNamespace(mask_version=mask)


@pytest.fixture
def trial_mask(monkeypatch):
    monkeypatch.setattr(execution_policy, 'TRIAL_MASKS', frozenset({TRIAL}))


class TestTrialMask:
    def test_only_the_two_proven_masks_have_hardware_evidence(self):
        assert execution_policy.HARDWARE_PROVEN_MASKS == {0x0705, 0x07B0}
        assert execution_policy.TRIAL_MASKS == frozenset()

    @pytest.mark.parametrize('mask,mode', [(TRIAL, 'full'), (TRIAL, 'par'), (PROVEN, 'par'), (PROVEN, 'grp')])
    def test_a_planned_trial_is_admitted(self, trial_mask, mask, mode):
        assert require_trial_mask(app(mask), mode) is None

    @pytest.mark.parametrize('mask,mode', [(PROVEN, 'full'), (UNPROVEN, 'full'), (UNPROVEN, 'par')])
    def test_a_trial_that_is_not_planned_is_refused(self, trial_mask, mask, mode):
        with refused() as caught:
            require_trial_mask(app(mask), mode)

        assert f'0x{mask:04X}' in caught.value.args[0]

    def test_the_default_mode_of_a_trial_is_full(self):
        with refused():
            require_trial_mask(app(PROVEN))


class TestHardwareEvidence:
    @pytest.mark.parametrize('mask', [0x0705, 0x07B0])
    def test_a_proven_mask_is_admitted(self, mask):
        assert require_hardware_evidence(app(mask)) is None

    def test_a_first_trial_is_judged_by_the_trial_rule(self):
        with refused():
            require_hardware_evidence(app(PROVEN), first_hardware_trial=True)

    def test_a_first_partial_trial_of_a_proven_mask_is_admitted(self):
        assert require_hardware_evidence(app(PROVEN), first_hardware_trial=True, download_mode='par') is None

    def test_a_trial_is_not_the_default(self, trial_mask, monkeypatch):
        monkeypatch.setattr(application, 'management_model', lambda a: 'Bcu1')

        with refused():
            require_hardware_evidence(app(TRIAL))

    def test_an_unproven_mask_is_named_with_its_management_model(self, monkeypatch):
        seen = []
        monkeypatch.setattr(application, 'management_model', lambda a: seen.append(a) or 'Bcu1')
        unproven = app(0x0012)

        with refused() as caught:
            require_hardware_evidence(unproven)

        assert seen == [unproven] and '0x0012' in caught.value.args[0] and "'Bcu1'" in caught.value.args[0]
