import copy
import json
from pathlib import Path

import pytest
from conftest import RAW
from fastapi.testclient import TestClient

import knxplain.web.app as app_module
from knxplain.web.app import create_app
from knxplain.projects.details import clean_communication, project_details
from knxplain.projects.editing import EditError
from knxplain.projects.format import encode_project
from knxplain.projects.storage import ProjectStore

DETAILS = {"name": "Haus Neu", "address": {"street": "Hauptstr. 1", "postal_code": "60311", "city": "Frankfurt"},
           "communication": {"type": "ip", "host": "10.10.1.61"}}


class FakeBus:
    connected = True

    def __init__(self, host: str) -> None:
        self.host, self.stopped = host, False

    def set_group_address_dpts(self, mapping) -> None:
        pass

    async def events(self):
        import asyncio
        await asyncio.Event().wait()
        yield  # pragma: no cover

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc) -> None:
        self.stopped = True


@pytest.fixture
def buses(monkeypatch) -> list[FakeBus]:
    created: list[FakeBus] = []

    def make(host, *args, **kwargs):
        created.append(FakeBus(host))
        return created[-1]

    monkeypatch.setattr(app_module, "BusMonitor", make)
    return created


@pytest.fixture
def project_file(tmp_path: Path) -> Path:
    return ProjectStore.create(tmp_path / "haus" / "project.json", copy.deepcopy(RAW), name="Haus").path


def make_client(project_file: Path, tmp_path: Path, **kwargs) -> TestClient:
    store = ProjectStore.open(project_file)
    return TestClient(create_app(store=store, draft_path=tmp_path / "draft.json", scan_path=tmp_path / "scan.json", products=[], **kwargs))


def test_details_start_with_the_project_name_and_no_connection(project_file: Path, tmp_path: Path) -> None:
    with make_client(project_file, tmp_path) as client:
        body = client.get("/api/project/details").json()
    assert body["name"] == "Haus" and body["communication"] is None
    assert body["address"] == {"street": "", "postal_code": "", "city": "", "country": ""}


def test_name_address_and_gateway_are_saved_and_survive_a_reload(project_file: Path, tmp_path: Path, buses) -> None:
    with make_client(project_file, tmp_path) as client:
        response = client.put("/api/project/details", json=DETAILS)
        assert response.status_code == 200
        assert response.json()["connected"] is False  # the next bus action connects (plan bus on demand)
        assert client.get("/api/project").json()["info"]["name"] == "Haus Neu"
        assert client.get("/api/status").json() == {"gateway": "10.10.1.61", "available": True, "connected": False}
    assert buses == []
    saved = json.loads(project_file.read_text())
    assert saved["metadata"]["name"] == "Haus Neu" and saved["info"]["name"] == "Haus Neu"
    assert saved["metadata"]["settings"]["communication"] == {"type": "ip", "host": "10.10.1.61"}
    assert saved["metadata"]["extensions"]["address"]["city"] == "Frankfurt"
    assert saved["metadata"]["history"][-1]["action"] == "edit_details"
    reopened = ProjectStore.open(project_file)
    assert project_details(reopened.meta)["address"]["street"] == "Hauptstr. 1"
    encode_project(reopened.data)


def test_the_advanced_view_is_off_without_a_setting(project_file: Path) -> None:
    assert project_details(ProjectStore.open(project_file).meta)["advanced_view"] is False


def test_the_advanced_view_is_saved_and_survives_a_reload(project_file: Path, tmp_path: Path, english) -> None:
    with make_client(project_file, tmp_path) as client:
        response = client.put("/api/project/details", json={**DETAILS, "advanced_view": True})
        assert response.status_code == 200, response.text
        assert "Advanced view switched on" in response.json()["messages"]
        assert client.get("/api/project/details").json()["advanced_view"] is True
        assert client.get("/api/project").json()["advanced_view"] is True
    reopened = ProjectStore.open(project_file)
    assert reopened.meta["settings"]["view"] == {"advanced": True}
    assert reopened.meta["history"][-1]["action"] == "edit_details"


def test_saving_without_the_advanced_view_keeps_it(project_file: Path, tmp_path: Path, english) -> None:
    with make_client(project_file, tmp_path) as client:
        client.put("/api/project/details", json={**DETAILS, "advanced_view": True})
        assert client.put("/api/project/details", json={**DETAILS, "name": "Haus Neu 2"}).status_code == 200
        assert client.get("/api/project/details").json()["advanced_view"] is True
        off = client.put("/api/project/details", json={**DETAILS, "name": "Haus Neu 2", "advanced_view": False})
        assert off.json()["messages"] == ["Advanced view switched off"]


@pytest.fixture
def english():
    from knxplain.i18n import set_language
    set_language("en")


@pytest.fixture
def german():
    from knxplain.i18n import set_language
    set_language("de")
    yield
    set_language("en")


def test_the_messages_are_english_by_default_and_german_from_the_catalog(project_file: Path, tmp_path: Path, german) -> None:
    from knxplain.i18n import set_language
    set_language("en")
    with make_client(project_file, tmp_path) as client:
        english = client.put("/api/project/details", json={**DETAILS, "advanced_view": True}).json()["messages"]
    assert english == ["Project name changed from “Haus” to “Haus Neu”", "Address changed", "Bus connection: KNX/IP gateway 10.10.1.61",
                       "Advanced view switched on"]
    set_language("de")
    with make_client(project_file, tmp_path) as client:
        german_messages = client.put("/api/project/details", json={**DETAILS, "name": "Haus", "communication": None, "advanced_view": False}).json()["messages"]
        refused = client.put("/api/project/details", json={**DETAILS, "address": {"street": "y" * 121}}).json()["detail"]
    assert german_messages == ["Projektname von „Haus Neu“ in „Haus“ geändert", "Verbindung zum Bus entfernt", "Erweiterte Ansicht ausgeschaltet"]
    assert refused == "Ein Adressfeld darf höchstens 120 Zeichen lang sein."


def test_a_stored_project_language_is_ignored_and_dropped_on_the_next_save(project_file: Path, tmp_path: Path) -> None:
    store = ProjectStore.open(project_file)
    store.meta.setdefault("settings", {})["language"] = "en-US"  # written by commit 9476bed, before the language left the project
    store.save("settings", ["language"])
    with make_client(project_file, tmp_path) as client:
        details = client.get("/api/project/details").json()
        assert "language" not in details and "languages" not in details
        assert client.put("/api/project/details", json=DETAILS).status_code == 200
    assert "language" not in ProjectStore.open(project_file).meta["settings"]


def test_the_language_is_no_field_of_the_details_any_more(project_file: Path, tmp_path: Path) -> None:
    with make_client(project_file, tmp_path) as client:
        assert client.put("/api/project/details", json={**DETAILS, "language": "en-US"}).status_code == 422


def connect(client: TestClient) -> None:
    client.portal.call(client.app.state.ensure_bus)  # what every bus action does first


def test_the_stored_gateway_connects_on_the_first_bus_action(project_file: Path, tmp_path: Path, buses) -> None:
    store = ProjectStore.open(project_file)
    store.meta.setdefault("settings", {})["communication"] = {"type": "ip", "host": "10.0.0.9"}
    store.save("settings", ["communication"])
    with make_client(project_file, tmp_path) as client:
        assert client.get("/api/status").json()["gateway"] == "10.0.0.9"
        assert buses == []
        connect(client)
    assert [bus.host for bus in buses] == ["10.0.0.9"] and buses[0].stopped


def test_a_new_gateway_replaces_the_old_connection(project_file: Path, tmp_path: Path, buses) -> None:
    with make_client(project_file, tmp_path) as client:
        client.put("/api/project/details", json=DETAILS)
        connect(client)
        client.put("/api/project/details", json={**DETAILS, "communication": {"type": "ip", "host": "10.10.1.62"}})
        assert client.get("/api/status").json() == {"gateway": "10.10.1.62", "available": True, "connected": False}
        assert buses[0].stopped and len(buses) == 1
        connect(client)
        client.put("/api/project/details", json={**DETAILS, "communication": None})
        assert client.get("/api/status").json() == {"gateway": None, "available": False, "connected": False}
    assert [bus.host for bus in buses] == ["10.10.1.61", "10.10.1.62"] and all(bus.stopped for bus in buses)


def test_a_gateway_from_the_environment_is_not_replaced(project_file: Path, tmp_path: Path, buses) -> None:
    with make_client(project_file, tmp_path, gateway_ip="192.168.0.5") as client:
        assert client.get("/api/project/details").json()["gateway_fixed_by_environment"] is True
        client.put("/api/project/details", json=DETAILS)
        assert client.get("/api/status").json()["gateway"] == "192.168.0.5"
        connect(client)
    assert [bus.host for bus in buses] == ["192.168.0.5"]


@pytest.mark.parametrize("change", [
    {"name": "  "}, {"name": "x" * 121}, {"address": {"street": "y" * 121}},
    {"communication": {"type": "usb", "host": "x"}}, {"communication": {"type": "ip", "host": "not a host"}},
    {"communication": {"type": "ip", "host": ""}},
])
def test_invalid_details_are_refused_and_nothing_is_saved(project_file: Path, tmp_path: Path, change: dict) -> None:
    before = project_file.read_bytes()
    with make_client(project_file, tmp_path) as client:
        assert client.put("/api/project/details", json={**DETAILS, **change}).status_code == 422
    assert project_file.read_bytes() == before


def test_unchanged_details_report_nothing_to_change(project_file: Path, tmp_path: Path) -> None:
    with make_client(project_file, tmp_path) as client:
        body = {"name": "Haus", "address": {}, "communication": None}
        assert client.put("/api/project/details", json=body).status_code == 422


def test_unknown_fields_are_refused(project_file: Path, tmp_path: Path) -> None:
    with make_client(project_file, tmp_path) as client:
        assert client.put("/api/project/details", json={**DETAILS, "address": {"planet": "Mars"}}).status_code == 422


def test_a_read_only_project_refuses_details(model) -> None:
    with TestClient(create_app(model)) as client:
        assert client.get("/api/project/details").status_code == 409
        assert client.put("/api/project/details", json=DETAILS).status_code == 409


@pytest.mark.parametrize("host", ["10.10.1.61", "knx-gateway.local", "fe80::1"])
def test_valid_hosts_are_accepted(host: str) -> None:
    assert clean_communication({"type": "ip", "host": f" {host} "}) == {"type": "ip", "host": host}


def test_no_communication_means_none() -> None:
    assert clean_communication(None) is None and clean_communication({}) is None
    with pytest.raises(EditError):
        clean_communication({"type": "ip"})
