"""Joint review and atomic persistence of connection/consumer entries."""
import copy

import pytest
from fastapi.testclient import TestClient

from knxplain.projects.draft import DraftStore
from knxplain.projects.linking_batch import plan_connections
from knxplain.projects.storage import ProjectStore
from knxplain.web.app import create_app
from projects.test_functions import REQUEST, SENDER, RECEIVER, OTHER_RECEIVER


def consumers():
    return [{"kind": "consumer", "request": {**copy.deepcopy(REQUEST), "name": name}}
            for name in ["Deckenlicht", "Wandlicht"]]


@pytest.fixture
def client(model, tmp_path):
    store = ProjectStore.create(tmp_path / "project.json", model.project_data(), "Test")
    with TestClient(create_app(store=store, gateway_ip=None, draft_path=tmp_path / "draft.json")) as app:
        yield app


def preview(client, entries):
    response = client.post("/api/connections/preview", json={"entries": entries})
    assert response.status_code == 200, response.text
    return response.json()


def test_batch_allocates_separate_blocks_without_writing(client):
    result = preview(client, consumers())
    assert result["ok"]
    assert [row["reservation"]["start"] for row in result["entries"]] == ["1/0/10", "1/0/20"]
    assert client.get("/api/draft").json() == []
    saved = client.post("/api/draft/connections", json={"entries": consumers(), "preview_token": result["preview_token"]})
    assert saved.status_code == 201, saved.text
    assert len(saved.json()["plans"]) == len(client.get("/api/draft").json()) == 2


def test_later_single_connection_can_reuse_earlier_consumer(client):
    entries = consumers()[:1] + [{"kind": "connection", "request": {"sender": SENDER, "receiver": OTHER_RECEIVER}}]
    result = preview(client, entries)
    assert result["ok"], result
    assert result["entries"][1]["address"] == "1/0/10"


def test_conflicting_addresses_never_partially_save(client):
    entries = [{"kind": "connection", "request": {"sender": SENDER, "receiver": RECEIVER,
                 "custom_address": "1/0/40", "name": name}} for name in ["A", "B"]]
    result = preview(client, entries)
    assert not result["ok"]
    assert result["entries"][1]["errors"]
    assert client.post("/api/draft/connections", json={"entries": entries, "preview_token": result["preview_token"]}).status_code == 422
    assert client.get("/api/draft").json() == []


def test_new_entries_and_project_changes_require_new_review(client):
    result = preview(client, consumers())
    changed = consumers()
    changed[1]["request"]["name"] = "Geändert"
    assert client.post("/api/draft/connections", json={"entries": changed, "preview_token": result["preview_token"]}).status_code == 409
    first = preview(client, consumers()[:1])
    assert client.post("/api/draft/connections", json={"entries": consumers()[:1], "preview_token": first["preview_token"]}).status_code == 201
    assert client.post("/api/draft/connections", json={"entries": consumers(), "preview_token": result["preview_token"]}).status_code == 409
    assert len(client.get("/api/draft").json()) == 1


def test_manual_address_in_earlier_reserved_block_requires_confirmation(client):
    entries = consumers()[:1] + [{"kind": "connection", "request": {
        "sender": SENDER, "receiver": OTHER_RECEIVER, "custom_address": "1/0/19", "name": "Zusatz"}}]
    result = preview(client, entries)
    assert result["ok"], result
    body = {"entries": entries, "preview_token": result["preview_token"]}
    assert client.post("/api/draft/connections", json=body).status_code == 422
    assert client.get("/api/draft").json() == []
    body["confirmed_reservations"] = [w["id"] for w in result["entries"][1]["reservation_warnings"]]
    assert client.post("/api/draft/connections", json=body).status_code == 201


def test_atomic_draft_write_failure_keeps_model_and_records(model, monkeypatch, tmp_path):
    path = tmp_path / "draft.json"
    draft = DraftStore(model, path)
    plans, result = plan_connections(model, consumers())
    assert result["ok"]
    def fail(*args):
        raise OSError("disk full")
    monkeypatch.setattr("knxplain.projects.draft.os.replace", fail)
    with pytest.raises(OSError):
        draft.add_many(plans)
    assert draft.plans() == []
    assert draft.model.group_addresses == model.group_addresses
    assert not path.exists()


@pytest.mark.parametrize("entries", [[], [{}], [{"kind": "other", "request": {}}], consumers() * 16])
def test_invalid_batch_payloads_rejected(client, entries):
    assert client.post("/api/connections/preview", json={"entries": entries}).status_code == 422


def test_cross_origin_commit_rejected(client):
    result = preview(client, consumers())
    assert client.post("/api/draft/connections", headers={"Origin": "http://evil.invalid"},
                       json={"entries": consumers(), "preview_token": result["preview_token"]}).status_code == 403
    assert client.get("/api/draft").json() == []
