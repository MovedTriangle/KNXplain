"""A draft that is retained for review (`review_required`) is never overwritten by a save, like one that waits for the address change.

Before this guard `ConfigurationDraft.save` replaced such an entry without a word (the parameter view only protected it on the client side)."""
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from cross_cutting.test_configuration import LIMIT
from programming.test_programming import LED
from programming.test_programming import setup as product_setup
from projects.test_reading_draft_reconcile import DEVICE
from projects.test_reading_draft_reconcile import setup as drafts  # noqa: F401  (fixture: draft service with a stored reading)

from knxplain.configuration.service import ConfigurationError

REFUSAL = "Für dieses Gerät liegt ein zurückgehaltener Konfigurationsentwurf zur Prüfung vor. Ihn zuerst prüfen oder verwerfen."
PRODUCT_DEVICE = "e853ca55d7c359e0963e1b093bc4ecef"
ORIGIN = {"Origin": "http://testserver"}


READDRESS_REFUSAL = "Nach dem Adresswechsel zuerst frisch auslesen und den erhaltenen Entwurf prüfen."


@pytest.mark.parametrize("flags,message", [
    pytest.param({"review_required": True}, REFUSAL, id="retained_for_review"),
    pytest.param({"readdress_pending": True, "previous_address": "1.1.9"}, READDRESS_REFUSAL, id="waits_for_the_address_change"),
])
def test_save_refuses_a_retained_draft_and_keeps_it(drafts, flags, message):
    draft, _, _ = drafts
    retained = {"fingerprint": "0" * 64, "parameters": {LIMIT: "3"}, **flags}
    draft._set({DEVICE: retained})
    with pytest.raises(ConfigurationError, match=message):
        draft.save(DEVICE, {LIMIT: "7"}, draft.describe(DEVICE)["fingerprint"])
    assert draft.entries() == {DEVICE: retained}


def test_saving_nothing_does_not_remove_a_draft_retained_for_review(drafts):
    draft, _, _ = drafts
    retained = {"fingerprint": "0" * 64, "parameters": {LIMIT: "3"}, "review_required": True}
    draft._set({DEVICE: retained})
    with pytest.raises(ConfigurationError, match=REFUSAL):
        draft.save(DEVICE, {}, draft.describe(DEVICE)["fingerprint"])
    assert draft.entries() == {DEVICE: retained}


def test_the_retained_draft_can_still_be_discarded_on_purpose(drafts):
    draft, _, _ = drafts
    draft._set({DEVICE: {"fingerprint": "0" * 64, "parameters": {LIMIT: "3"}, "review_required": True}})
    draft.remove(DEVICE)
    assert draft.entries() == {}
    assert draft.save(DEVICE, {LIMIT: "7"}, draft.describe(DEVICE)["fingerprint"])["proposals"] == {LIMIT: "7"}


def test_the_put_route_answers_422_with_the_text_and_leaves_the_file_as_it_was(tmp_path: Path):
    retained = {"fingerprint": "0" * 64, "parameters": {"M-0083_A-006E-43-AEDC_P-138_R-256": "0"}, "review_required": True}
    path = tmp_path / "configuration-draft.json"
    path.write_text(json.dumps({"format": "knxplain-configuration-draft", "version": 2, "devices": {PRODUCT_DEVICE: retained}}))
    before = path.read_bytes()
    app, _ = product_setup(tmp_path)
    with TestClient(app) as client:
        got = client.get(f"/api/devices/{PRODUCT_DEVICE}/configuration").json()
        response = client.put(f"/api/devices/{PRODUCT_DEVICE}/configuration", json={"fingerprint": got["fingerprint"], "parameters": {LED: "192"}}, headers=ORIGIN)
    assert response.status_code == 422 and response.json() == {"detail": REFUSAL}
    assert path.read_bytes() == before
