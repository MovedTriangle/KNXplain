"""A real programming job may only be built from a reading that is at most 24 hours old, and the view shows that age.

`reading_age` only reads the time stamp and the constant of the backend gate. It never replaces `require_recent_reading`.
"""
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from cross_cutting.test_configuration import LIMIT
from programming.test_programming import LED, ContractBus
from programming.test_programming import setup as product_setup
from projects.test_reading_draft_reconcile import setup as drafts  # noqa: F401  (fixture: draft service with a stored reading)

from knxplain.programming.job import require_recent_reading
from knxplain.projects import reading_age as module
from knxplain.projects.reading_age import reading_age, with_reading_age

NOW = datetime(2026, 11, 12, 12, 0, tzinfo=timezone.utc)


def reading(age: timedelta) -> dict:
    return {'finished': (NOW - age).isoformat()}


def test_a_reading_of_the_last_24_hours_is_accepted() -> None:
    require_recent_reading(reading(timedelta(hours=23, minutes=59)), NOW)
    require_recent_reading(reading(timedelta(0)), NOW)


def test_an_older_reading_is_refused_with_the_reason() -> None:
    with pytest.raises(ValueError, match='älter als 24 Stunden'):
        require_recent_reading(reading(timedelta(hours=24, minutes=1)), NOW)


def test_a_reading_from_the_future_is_refused() -> None:
    with pytest.raises(ValueError, match='älter als 24 Stunden'):
        require_recent_reading(reading(-timedelta(minutes=5)), NOW)


def test_a_reading_without_a_timestamp_is_refused() -> None:
    with pytest.raises(ValueError, match='Zeitpunkt'):
        require_recent_reading({}, NOW)


# --- the age the view shows ---------------------------------------------------------------------------------------

DEVICE = "e853ca55d7c359e0963e1b093bc4ecef"
CLOCK = datetime(2026, 11, 18, 12, 0, 0, tzinfo=timezone.utc)


def stamp(**ago) -> str:
    return (CLOCK - timedelta(**ago)).isoformat()


@pytest.mark.parametrize("captured_at, state, allowed", [
    (stamp(hours=23, minutes=59), "fresh", True),
    (stamp(seconds=0), "fresh", True),
    (stamp(hours=24), "fresh", True),  # the backend gate takes exactly 24 hours (<=), the view is not stricter
    (stamp(hours=24, seconds=1), "stale", False),
    (stamp(days=9), "stale", False),
    (stamp(minutes=-5), "invalid", False),
    (stamp(seconds=-1), "invalid", False),
    (None, "missing", False),
    ("not a time", "invalid", False),
    ("", "invalid", False),
    ("2026-11-18T11:00:00", "invalid", False),  # no zone: the backend gate cannot compare it either
    (12345, "invalid", False),
])
def test_the_state_follows_the_age_and_only_fresh_allows_the_transfer(captured_at, state, allowed):
    result = reading_age(captured_at, CLOCK)
    assert result["state"] == state and result["transfer_allowed"] is allowed


def test_the_age_is_given_in_hours_only_when_there_is_one():
    assert reading_age(stamp(hours=3, minutes=30), CLOCK)["age_hours"] == 3.5
    assert reading_age(stamp(hours=30), CLOCK)["age_hours"] == 30.0
    for odd in (None, "x", stamp(minutes=-5)):
        assert reading_age(odd, CLOCK)["age_hours"] is None


def test_the_time_stamp_is_passed_on_as_the_view_needs_it_for_the_source_text():
    assert reading_age(stamp(hours=1), CLOCK)["captured_at"] == stamp(hours=1)
    assert reading_age(None, CLOCK)["captured_at"] is None
    assert reading_age(12345, CLOCK)["captured_at"] is None


@pytest.mark.parametrize("seconds", [-3600, -1, 0, 1, 86399, 86400, 86401, 90000])
def test_the_gate_agrees_with_the_backend_gate_at_every_boundary(seconds):
    captured_at = (CLOCK - timedelta(seconds=seconds)).isoformat()
    try:
        require_recent_reading({"finished": captured_at}, CLOCK)
        backend_allows = True
    except ValueError:
        backend_allows = False
    assert reading_age(captured_at, CLOCK)["transfer_allowed"] is backend_allows


def test_the_view_uses_the_constant_of_the_backend_gate(monkeypatch):
    from knxplain.programming import release_gate
    assert module.BASELINE_MAX_AGE is release_gate.BASELINE_MAX_AGE
    monkeypatch.setattr(module, "BASELINE_MAX_AGE", timedelta(hours=1))
    assert reading_age(stamp(hours=2), CLOCK)["state"] == "stale"


def test_with_reading_age_adds_one_key_and_changes_nothing_else():
    description = {"fingerprint": "x", "reading": {"available": True, "captured_at": stamp(hours=2)}}
    result = with_reading_age(description, CLOCK)
    assert {key: value for key, value in result.items() if key != "reading_age"} == description
    assert result["reading_age"]["state"] == "fresh"
    assert with_reading_age({"reading": {"available": False, "captured_at": None}}, CLOCK)["reading_age"]["state"] == "missing"
    assert with_reading_age({}, CLOCK)["reading_age"]["state"] == "missing"
    assert description == {"fingerprint": "x", "reading": {"available": True, "captured_at": stamp(hours=2)}}


# --- the route -----------------------------------------------------------------------------------------------------

@pytest.fixture
def client(tmp_path):
    app, _ = product_setup(tmp_path)
    with TestClient(app) as test_client:
        yield test_client, app


EARLIER_KEYS = {"address", "application", "device", "device_id", "fingerprint", "mask", "name", "parameters", "plan", "reading"}


def test_the_configuration_answer_keeps_its_earlier_keys_and_adds_reading_age_from_the_reading(client):
    test_client, _ = client
    body = test_client.get(f"/api/devices/{DEVICE}/configuration").json()
    assert EARLIER_KEYS <= set(body) and "reading_age" in body
    assert set(body["reading_age"]) == {"state", "age_hours", "transfer_allowed", "captured_at"}
    assert body["reading_age"]["captured_at"] == body["reading"]["captured_at"]


@pytest.mark.reading_age  # keeps the real 24 hour rule of the backend active (conftest relaxes it for every other test)
def test_a_reading_older_than_24_hours_shows_as_stale_and_the_real_preview_is_still_refused(client):
    test_client, app = client
    body = test_client.get(f"/api/devices/{DEVICE}/configuration").json()
    assert body["reading_age"]["state"] == "stale" and body["reading_age"]["transfer_allowed"] is False
    assert body["reading_age"]["captured_at"] == body["reading"]["captured_at"]
    app.state.programming.connected_bus = lambda: ContractBus()
    response = test_client.post(f"/api/devices/{DEVICE}/programming/preview", json={
        "fingerprint": body["fingerprint"], "parameters": {LED: "192"}, "mode": "real"})
    assert response.status_code == 422 and "älter als 24 Stunden" in response.json()["detail"]


def test_a_current_reading_shows_as_fresh(client, monkeypatch):
    test_client, _ = client
    captured = test_client.get(f"/api/devices/{DEVICE}/configuration").json()["reading"]["captured_at"]
    monkeypatch.setattr(module, "_now", lambda: datetime.fromisoformat(captured) + timedelta(hours=2))
    body = test_client.get(f"/api/devices/{DEVICE}/configuration").json()
    assert body["reading_age"] == {"state": "fresh", "age_hours": 2.0, "transfer_allowed": True, "captured_at": captured}


# --- the draft after a new reading: the lines the view shows -------------------------------------------------------

def notes_after(drafts, values, data):
    draft, propose, read = drafts
    propose(values)
    read(bytes.fromhex(data))
    draft.rebase()
    return draft.take_notes()


def kinds_after(drafts, values, data):
    draft, propose, read = drafts
    propose(values)
    read(bytes.fromhex(data))
    draft.rebase()
    return [note["kind"] for note in draft.take_outcomes()]


@pytest.mark.parametrize("values,data,kind", [({LIMIT: "3"}, "01 00 03 00 aa", "fulfilled"), ({LIMIT: "7"}, "01 00 03 00 aa", "open"),
                                              ({LIMIT: "7"}, "00 ff fe 00 aa", "dropped")])
@pytest.mark.parametrize("language", ["de", "en"])
def test_every_note_of_the_draft_carries_its_kind_in_every_language(drafts, values, data, kind, language):
    from knxplain.i18n import set_language
    set_language(language)
    assert kind in kinds_after(drafts, values, data)


def test_take_notes_gives_the_texts_of_the_outcomes(drafts):
    draft, propose, read = drafts
    propose({LIMIT: "7"})
    read(bytes.fromhex("01 00 03 00 aa"))
    draft.rebase()
    outcomes = draft.take_outcomes()
    assert outcomes and all(set(note) == {"kind", "text"} for note in outcomes) and draft.take_notes() == []


def test_a_value_the_new_reading_already_has_is_fulfilled_and_the_note_says_the_draft_goes(drafts):
    notes = notes_after(drafts, {LIMIT: "3"}, "01 00 03 00 aa")
    assert any(note.startswith("Konfigurationsentwurf") and "entfällt" in note for note in notes)
    assert drafts[0].entries() == {}


def test_a_value_that_is_still_open_stays_and_the_note_says_how_many(drafts):
    notes = notes_after(drafts, {LIMIT: "7"}, "01 00 03 00 aa")
    assert any(note.startswith("Konfigurationsentwurf") and "1 Änderung bleibt offen" in note for note in notes)
    assert drafts[0].entries()["2917dbd20f7b5633ba519ca8077600e1"]["parameters"] == {LIMIT: "7"}


def test_a_value_that_no_longer_fits_is_dropped_and_the_note_names_the_reason(drafts):
    notes = notes_after(drafts, {LIMIT: "7"}, "00 ff fe 00 aa")
    assert any("Verzögerung = 7 verworfen (" in note for note in notes)
    assert drafts[0].entries() == {}
