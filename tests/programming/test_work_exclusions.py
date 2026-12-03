"""Which devices programming refuses: only the e-mail module 1.1.20 (user decision 27.11.2026). The smoke alarms are programmable
like every other device, with the approval every real job needs. Address commissioning still treats all house addresses as taken."""
import copy

import pytest
from fastapi.testclient import TestClient
from programming.test_programming import LED, setup

from knxplain.commissioning.project_update import HOUSE_EXCLUSIONS
from knxplain.programming import service
from knxplain.web.app import create_app

DEVICE = "e853ca55d7c359e0963e1b093bc4ecef"


def preview(client: TestClient):
    data = client.get(f"/api/devices/{DEVICE}/configuration").json()
    return client.post(f"/api/devices/{DEVICE}/programming/preview", json={"fingerprint": data["fingerprint"], "parameters": {LED: "192"}, "mode": "simulation"})


def test_the_email_module_at_1_1_20_is_refused_for_programming(tmp_path):
    _, store = setup(tmp_path)
    data = copy.deepcopy(store.data)
    email_module = next(row for row in data["devices"].values() if row["individual_address"] == "1.1.20")  # addresses are unique: swap
    email_module["individual_address"], data["devices"][DEVICE]["individual_address"] = data["devices"][DEVICE]["individual_address"], "1.1.20"
    store.save("test", ["Individual address of the device changed"], data)
    app = create_app(store=store, products=[tmp_path], draft_path=tmp_path / "draft.json", configuration_path=tmp_path / "configuration-draft.json")
    with TestClient(app) as client:
        answer = preview(client)
    assert answer.status_code == 422
    assert answer.json()["detail"] == "Ausführungsart oder Gerät ist nicht freigegeben."


@pytest.fixture
def house_excluded():
    """Adds an address to the shared set in place, so every module that imported HOUSE_EXCLUSIONS sees it."""
    original = set(HOUSE_EXCLUSIONS)
    yield HOUSE_EXCLUSIONS.add
    HOUSE_EXCLUSIONS.intersection_update(original)


def test_a_work_exclusion_refuses_programming(tmp_path, monkeypatch):
    app, store = setup(tmp_path)
    monkeypatch.setattr(service, "WORK_EXCLUSIONS", {store.data["devices"][DEVICE]["individual_address"]})
    with TestClient(app) as client:
        answer = preview(client)
    assert answer.status_code == 422
    assert answer.json()["detail"] == "Ausführungsart oder Gerät ist nicht freigegeben."


def test_a_house_exclusion_alone_does_not_refuse_programming(tmp_path, monkeypatch, house_excluded):
    app, store = setup(tmp_path)
    monkeypatch.setattr(service, "WORK_EXCLUSIONS", set())
    house_excluded(store.data["devices"][DEVICE]["individual_address"])
    with TestClient(app) as client:
        answer = preview(client)
    assert answer.status_code == 200, answer.text
