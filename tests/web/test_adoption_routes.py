"""The routes of the room view that list and adopt proposed functions (house fixture, no bus)."""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from fixture_data import current_project_file, current_project

import knxplain.web.app as app_module
from knxplain.projects.storage import ProjectStore
from knxplain.web.app import create_app

ORIGIN = {"Origin": "http://testserver"}


@pytest.fixture
def bus_calls(monkeypatch) -> list:
    calls: list = []

    async def start_bus(*args) -> None:
        calls.append(args)

    monkeypatch.setattr(app_module, "_start_bus", start_bus)
    monkeypatch.setattr(app_module, "BusMonitor", lambda *args, **kwargs: calls.append(args))
    return calls


@pytest.fixture
def client(tmp_path: Path, bus_calls) -> TestClient:
    store = ProjectStore.open(current_project_file(tmp_path / "haus"))
    with TestClient(create_app(store=store, draft_path=tmp_path / "draft.json", products=[], bus=False)) as test_client:
        yield test_client



@pytest.fixture
def client_with_gateway(tmp_path: Path, bus_calls) -> TestClient:
    store = ProjectStore.create(tmp_path / "project.json", current_project(), "Test")
    store.meta.setdefault("settings", {})["communication"] = {"type": "ip", "host": "10.10.1.61"}
    with TestClient(create_app(store=store, draft_path=tmp_path / "draft.json", products=[])) as test_client:
        yield test_client

def picks(listing: dict, count: int) -> list[dict]:
    return [{"key": p["key"], "name": p["name"], "room_id": p["room_id"]} for p in listing["proposals"][:count]]


def test_adoption_lists_proposals(client: TestClient) -> None:
    listing = client.get("/api/functions/adoption").json()
    assert len(listing["digest"]) == 64
    channel_a = next(p for p in listing["proposals"] if p["roles"].get("switch", {}).get("address") == "1/1/0")
    assert channel_a["roles"]["switch_status"]["address"] == "1/5/0" and channel_a["room_id"] == "P-0A0B-0_BP-22"
    assert any(link["address"] == "1/5/4" for link in listing["existing_links"])


def test_adopt_saves_and_second_listing_is_shorter(client: TestClient) -> None:
    before = client.get("/api/functions/adoption").json()
    addresses = client.get("/api/group-addresses").json()
    answer = client.post("/api/functions/adopt", json={"digest": before["digest"], "accepted": picks(before, 2)}, headers=ORIGIN)
    assert answer.status_code == 200, answer.text
    assert answer.json()["messages"][0].startswith("2 Funktionen übernommen")
    after = client.get("/api/functions/adoption").json()
    assert len(after["proposals"]) == len(before["proposals"]) - 2 and after["digest"] != before["digest"]
    assert client.get("/api/group-addresses").json() == addresses
    adopted = [f for f in client.get("/api/functions").json() if f.get("origin") == "adopted"]
    assert len(adopted) == 2 and not any(f["planned"] for f in adopted)


def test_adopt_with_old_digest_is_409(client: TestClient) -> None:
    listing = client.get("/api/functions/adoption").json()
    first = client.post("/api/functions/adopt", json={"digest": listing["digest"], "accepted": picks(listing, 1)}, headers=ORIGIN)
    assert first.status_code == 200
    again = client.post("/api/functions/adopt", json={"digest": listing["digest"], "accepted": picks(listing, 1)[:1]}, headers=ORIGIN)
    assert again.status_code == 409
    assert again.json()["detail"] == "Das Projekt hat sich geändert. Bitte die Vorschläge neu laden."


def test_adopt_in_a_read_only_project_is_409(tmp_path: Path, bus_calls) -> None:
    from knxplain.projects.model import ProjectModel
    from fixture_data import current_project
    with TestClient(create_app(model=ProjectModel(current_project()), draft_path=tmp_path / "draft.json", products=[], bus=False)) as client:
        listing = client.get("/api/functions/adoption").json()
        answer = client.post("/api/functions/adopt", json={"digest": listing["digest"], "accepted": picks(listing, 1)}, headers=ORIGIN)
    assert answer.status_code == 409


def test_adopt_never_touches_the_bus(client_with_gateway: TestClient, bus_calls) -> None:
    listing = client_with_gateway.get("/api/functions/adoption").json()
    answer = client_with_gateway.post("/api/functions/adopt", json={"digest": listing["digest"], "accepted": picks(listing, 3)}, headers=ORIGIN)
    assert answer.status_code == 200
    assert bus_calls == []

