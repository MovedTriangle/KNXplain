"""What `ConfigurationDraft.save` does today, written down BEFORE the retained-draft guard changes it (plan, Global Constraints: protected logic).

Green against the unchanged code and it stays unchanged and green afterwards: only the new behaviour (a retained draft that waits for
review is no longer overwritten) is added, in tests/configuration/test_configuration_retained_draft.py."""
import json
from datetime import datetime

import pytest
from cross_cutting.test_configuration import LIMIT
from device_fixtures import reading_filename
from projects.test_reading_draft_reconcile import DEVICE
from projects.test_reading_draft_reconcile import setup as drafts  # noqa: F401  (fixture: draft service with a stored reading)

from knxplain.configuration.service import ConfigurationError


def fingerprint(draft) -> str:
    return draft.describe(DEVICE)["fingerprint"]


def test_save_stores_exactly_the_fingerprint_the_values_and_the_digest_of_the_reading(drafts, tmp_path):
    draft, _, _ = drafts
    result = draft.save(DEVICE, {LIMIT: "7"}, fingerprint(draft))
    profile = json.loads((tmp_path / "device-profiles" / reading_filename("1.1.1")).read_text())
    assert result["proposals"] == {LIMIT: "7"}
    entries = draft.entries()
    saved_at = entries[DEVICE].pop("saved_at")  # added by the job list (plan Auftragsliste, Task 1), the rest is unchanged
    assert entries == {DEVICE: {"fingerprint": fingerprint(draft), "parameters": {LIMIT: "7"}, "reading_sha256": profile["derived"]["source"]["reading_sha256"]}}
    assert datetime.fromisoformat(saved_at).tzinfo is not None


def test_plans_carry_the_time_of_the_save(drafts):
    draft, _, _ = drafts
    draft.save(DEVICE, {LIMIT: "7"}, fingerprint(draft))
    assert draft.plans()[0]["saved_at"] == draft.entries()[DEVICE]["saved_at"]


def test_save_replaces_an_ordinary_draft_of_the_device(drafts):
    draft, propose, _ = drafts
    propose({LIMIT: "7"})
    draft.save(DEVICE, {LIMIT: "8"}, fingerprint(draft))
    assert draft.entries()[DEVICE]["parameters"] == {LIMIT: "8"}


def test_save_without_values_and_options_removes_the_draft(drafts):
    draft, propose, _ = drafts
    propose({LIMIT: "7"})
    draft.save(DEVICE, {}, fingerprint(draft))
    assert draft.entries() == {}


def test_save_refuses_a_stale_fingerprint_and_stores_nothing(drafts):
    draft, _, _ = drafts
    with pytest.raises(ConfigurationError, match="Bitte die Geräteseite neu laden"):
        draft.save(DEVICE, {LIMIT: "7"}, "0" * 64)
    assert draft.entries() == {}


@pytest.mark.parametrize("flag", ["readdress_pending", "review_required"])
def test_describe_shows_neither_kind_of_retained_draft_as_an_active_proposal(drafts, flag):
    draft, _, _ = drafts
    draft._set({DEVICE: {"fingerprint": "0" * 64, "parameters": {LIMIT: "3"}, flag: True}})
    assert draft.describe(DEVICE)["proposals"] == {} and draft.describe(DEVICE)["pending_address_proposal"]
