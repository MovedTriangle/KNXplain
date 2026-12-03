"""A device set back to the defaults of its manufacturer (plan Einrichtung, Task 3, decision E10): a configuration draft, nothing else."""
import pytest
from cross_cutting.test_configuration import ENABLE, LIMIT, READ
from projects.test_reading_draft_reconcile import DEVICE, with_bytes  # noqa: F401
from projects.test_reading_draft_reconcile import setup as drafts  # noqa: F401  (fixture: draft service with a stored reading)


def test_reset_writes_defaults_for_changed_values(drafts):
    """The device has ENABLE=1 and LIMIT=-2. ENABLE's default 0 hides LIMIT, so the changed LIMIT leaves the draft."""
    draft, propose, _ = drafts
    propose({LIMIT: "7"})
    draft.reset_to_defaults(DEVICE)
    assert draft.entries()[DEVICE]["parameters"] == {ENABLE: "0"}
    assert {r["id"]: r["value"] for r in draft.describe(DEVICE)["parameters"]} == {ENABLE: "0", READ: "0"}


def test_reset_of_a_device_at_its_defaults_leaves_no_draft(drafts):
    """The device reads ENABLE=0, READ=0, which are the defaults. The open draft ENABLE=1 goes."""
    draft, propose, read = drafts
    read(bytes.fromhex("00 ff fe 00 aa"))
    propose({ENABLE: "1"})
    assert draft.entries()[DEVICE]["parameters"] == {ENABLE: "1"}
    draft.reset_to_defaults(DEVICE)
    assert draft.entries() == {}


def test_reset_of_an_unknown_device_is_refused(drafts):
    """KeyError is the not-found signal the web layer turns into 404."""
    draft, _, _ = drafts
    with pytest.raises(KeyError):
        draft.reset_to_defaults("00000000000000000000000000000000")
    assert draft.entries() == {}
