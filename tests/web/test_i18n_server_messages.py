"""The web routes answer in the language of KNXplain: English in the code, German from the catalog (plan 2026-12-01-i18n-server)."""
from fastapi.testclient import TestClient
from fixture_data import current_project

from knxplain.i18n import set_language
from knxplain.projects.model import ProjectModel
from knxplain.web.app import create_app
from knxplain.web.context import bus_busy_text
from knxplain.web.launcher import Launcher


def test_a_route_without_project_answers_in_the_language(tmp_path) -> None:
    (tmp_path / "projects").mkdir()
    with TestClient(Launcher(tmp_path / "projects")) as client:
        set_language("en")
        english = client.get("/api/project").json()["detail"]
        set_language("de")
        german = client.get("/api/project").json()["detail"]
    assert (english, german) == ("No project is open.", "Es ist kein Projekt geöffnet.")


def test_the_busy_text_is_translated_when_it_is_used() -> None:
    set_language("en")
    assert bus_busy_text() == "A scan, a bus search, a dry run or an adoption is running."
    set_language("de")
    assert bus_busy_text() == "Es läuft gerade ein Abgleich, eine Bus-Suche, ein Trockenlauf oder eine Übernahme."


def test_programming_api_english_is_scoped_to_the_request() -> None:
    with TestClient(create_app(ProjectModel(current_project()), bus=False)) as client:
        path = "/api/programming"
        assert client.get(path, params={"language": "en"}).json()["scope"].startswith("Virtual:")
        missing = client.get(f"{path}/missing", params={"language": "en"})
        assert (missing.status_code, missing.json()["detail"]) == (404, "Programming job not found.")
        assert client.get(path, headers={"Accept-Language": "en"}).json()["scope"].startswith("Virtuell:")


def test_programming_api_english_works_without_an_open_project(tmp_path) -> None:
    projects = tmp_path / "projects"
    projects.mkdir()
    with TestClient(Launcher(projects)) as client:
        response = client.get("/api/programming", params={"language": "en"})
        assert (response.status_code, response.json()["detail"]) == (409, "No project is open.")
