import copy
import json
from pathlib import Path

import pytest
from conftest import RAW
from fastapi.testclient import TestClient

import knxplain.web.launcher as launcher_module
from knxplain.web.launcher import Launcher
from knxplain.projects.catalog import import_file, import_folder, list_projects
from knxplain.projects.editing import EditError
from knxplain.projects.storage import ProjectStore

ORIGIN = {"Origin": "http://testserver"}


def make_project(projects: Path, slug: str, name: str, **kwargs) -> Path:
    return ProjectStore.create(projects / slug / "project.json", copy.deepcopy(RAW), name=name, **kwargs).path


@pytest.fixture
def projects(tmp_path: Path) -> Path:
    folder = tmp_path / "projects"
    make_project(folder, "haus", "Haus am See")
    make_project(folder, "ferien", "Ferienwohnung")
    return folder


@pytest.fixture
def server(projects: Path):
    app = Launcher(projects)
    with TestClient(app) as client:
        client.app_under_test = app
        yield client


def test_the_landing_page_is_the_start_page_without_an_open_project(server: TestClient) -> None:
    for path in ("/", "/projects"):
        page = server.get(path)
        assert page.status_code == 200 and 'data-app="landing"' in page.text and "landing.js" in page.text
    assert server.get("/landing.js").status_code == 200
    assert server.get("/style.css").status_code == 200


def test_the_logo_and_fonts_of_the_landing_page_load_without_an_open_project(server: TestClient) -> None:
    assert server.get("/logo.svg").status_code == 200
    assert server.get("/kit.js").status_code == 200
    for name in ("latin", "latin-ext"):
        font = server.get(f"/fonts/open-sans-{name}-wght-normal.woff2")
        assert font.status_code == 200 and font.headers["content-type"] == "font/woff2"


def test_projects_are_listed_by_name_with_their_summary(server: TestClient) -> None:
    body = server.get("/api/projects").json()
    assert body["active"] is None
    assert [(p["slug"], p["name"], p["devices"]) for p in body["projects"]] == [("ferien", "Ferienwohnung", 2), ("haus", "Haus am See", 2)]


def test_a_broken_project_file_is_listed_with_an_error(projects: Path) -> None:
    (projects / "kaputt").mkdir()
    (projects / "kaputt" / "project.json").write_text("{nope")
    broken = [p for p in list_projects(projects) if p["slug"] == "kaputt"]
    assert broken and broken[0]["error"]


def test_the_api_calls_of_a_project_wait_for_one_to_be_opened(server: TestClient) -> None:
    response = server.get("/api/devices")
    assert response.status_code == 409 and "kein Projekt" in response.json()["detail"]


def test_opening_a_project_serves_it_at_the_root(server: TestClient) -> None:
    assert server.post("/api/projects/haus/open", headers=ORIGIN).json() == {"active": "haus"}
    assert server.get("/api/project").json()["info"]["name"] == "Testhaus"
    assert 'data-app="knxplain"' in server.get("/").text and "app.js" in server.get("/").text
    assert server.get("/api/projects").json()["active"] == "haus"
    assert server.get("/projects").status_code == 200


def test_switching_closes_the_open_project_first(projects: Path) -> None:
    events: list[str] = []
    real_build = launcher_module.build_project_app

    def build(path: Path):
        events.append(f"build {path.parent.name}")
        app = real_build(path)
        original = app.router.lifespan_context

        class Spy:
            def __init__(self, inner): self.inner = inner
            async def __aenter__(self): events.append(f"start {path.parent.name}"); return await self.inner.__aenter__()
            async def __aexit__(self, *exc): events.append(f"stop {path.parent.name}"); return await self.inner.__aexit__(*exc)

        app.router.lifespan_context = lambda a: Spy(original(a))
        return app

    with TestClient(Launcher(projects, build=build)) as client:
        client.post("/api/projects/haus/open", headers=ORIGIN)
        client.post("/api/projects/ferien/open", headers=ORIGIN)
        client.post("/api/projects/ferien/open", headers=ORIGIN)
    assert events == ["build haus", "start haus", "stop haus", "build ferien", "start ferien", "stop ferien"]


def test_a_busy_project_is_not_left(server: TestClient) -> None:
    server.post("/api/projects/haus/open", headers=ORIGIN)
    server.app_under_test.active.app.state.busy = lambda: True
    refused = server.post("/api/projects/ferien/open", headers=ORIGIN)
    assert refused.status_code == 422 and "Auftrag" in refused.json()["detail"]
    assert server.post("/api/projects/close", headers=ORIGIN).status_code == 422
    assert server.get("/api/projects").json()["active"] == "haus"


def test_closing_returns_to_the_landing_page(server: TestClient) -> None:
    server.post("/api/projects/haus/open", headers=ORIGIN)
    assert server.post("/api/projects/close", headers=ORIGIN).json() == {"active": None}
    assert 'data-app="landing"' in server.get("/").text


@pytest.mark.parametrize("slug", ["nope", ".hidden"])
def test_an_unknown_or_unsafe_project_is_not_opened(server: TestClient, slug: str) -> None:
    assert server.post(f"/api/projects/{slug}/open", headers=ORIGIN).status_code == 404


@pytest.mark.parametrize("slug", ["..", ".", ".hidden", "a/b", "../haus", "", "haus/..", "x" * 101])
def test_project_file_refuses_names_that_leave_the_projects_directory(projects: Path, slug: str) -> None:
    from knxplain.projects.catalog import ProjectNotFound, project_file
    (projects.parent / "project.json").write_text("{}")
    with pytest.raises(ProjectNotFound):
        project_file(projects, slug)


@pytest.mark.parametrize("slug", ["HAUS", "Haus", "haus.", "haus "])
def test_project_file_needs_the_exact_folder_name_on_every_platform(projects: Path, slug: str) -> None:
    from knxplain.projects.catalog import ProjectNotFound, project_file
    assert project_file(projects, "haus") == projects / "haus" / "project.json"
    with pytest.raises(ProjectNotFound):
        project_file(projects, slug)


def test_project_file_without_a_projects_directory_is_not_found(tmp_path: Path) -> None:
    from knxplain.projects.catalog import ProjectNotFound, project_file
    with pytest.raises(ProjectNotFound):
        project_file(tmp_path / "missing", "haus")


def test_an_unreadable_project_does_not_close_the_open_one(server: TestClient, projects: Path) -> None:
    server.post("/api/projects/haus/open", headers=ORIGIN)
    (projects / "ferien" / "project.json").write_text("{nope")
    assert server.post("/api/projects/ferien/open", headers=ORIGIN).status_code >= 400
    assert server.get("/api/projects").json()["active"] == "haus"


@pytest.mark.parametrize("name, slug", [
    pytest.param("Ferienwohnung", "ferienwohnung", id="plain-name"),
    pytest.param("Café Müller", "cafe-mueller", id="umlaut-transliteration"),
    pytest.param("Wilhelm-Leuschner-Straße 8", "wilhelm-leuschner-strasse-8", id="sharp-s-transliteration"),
])
def test_a_new_project_gets_a_slug_from_its_name(server: TestClient, name: str, slug: str) -> None:
    response = server.post("/api/projects", json={"name": name}, headers=ORIGIN)
    assert response.status_code == 201 and response.json() == {"slug": slug}


def test_a_second_project_with_the_same_name_gets_the_next_free_slug(server: TestClient) -> None:
    server.post("/api/projects", json={"name": "Ferienwohnung"}, headers=ORIGIN)
    assert server.post("/api/projects", json={"name": "Ferienwohnung"}, headers=ORIGIN).json() == {"slug": "ferienwohnung-2"}


def test_a_new_project_is_empty(server: TestClient, projects: Path) -> None:
    server.post("/api/projects", json={"name": "Ferienwohnung"}, headers=ORIGIN)
    saved = json.loads((projects / "ferienwohnung" / "project.json").read_text())
    assert saved["devices"] == {} and saved["spaces"] == [] and saved["metadata"]["name"] == "Ferienwohnung"


def test_an_empty_project_opens_and_takes_a_building(server: TestClient) -> None:
    slug = server.post("/api/projects", json={"name": "Neu"}, headers=ORIGIN).json()["slug"]
    server.post(f"/api/projects/{slug}/open", headers=ORIGIN)
    assert server.get("/api/project").json()["tree"] == [] and server.get("/api/devices").json() == []
    assert server.post("/api/spaces", json={"parent_id": None, "name": "Haus", "type": "Building"}).status_code == 201


@pytest.mark.parametrize("name", ["", "   ", "x" * 121])
def test_a_new_project_needs_a_valid_name(server: TestClient, name: str, projects: Path) -> None:
    assert server.post("/api/projects", json={"name": name}, headers=ORIGIN).status_code == 422
    assert len(list_projects(projects)) == 2


def test_a_project_file_is_imported_as_a_new_project(server: TestClient, projects: Path, tmp_path: Path) -> None:
    empty = server.post("/api/projects", json={"name": "Leer"}, headers=ORIGIN).json()["slug"]
    content = (projects / empty / "project.json").read_bytes()
    response = server.post("/api/projects/import/file", content=content, headers=ORIGIN)
    assert response.status_code == 201
    assert (projects / response.json()["slug"] / "project.json").read_bytes() == content
    assert len(list_projects(projects)) == 4


def test_a_project_file_without_profiles_imports_with_a_hint_per_device(server: TestClient, projects: Path) -> None:
    content = (projects / "haus" / "project.json").read_bytes()
    response = server.post("/api/projects/import/file", content=content, headers=ORIGIN)
    assert response.status_code == 201 and len(list_projects(projects)) == 3
    server.post(f"/api/projects/{response.json()['slug']}/open", headers=ORIGIN)
    devices = server.get("/api/devices").json()
    assert devices and all(d["profile_problem"]["status"] == "missing" for d in devices)


@pytest.mark.parametrize("content", [b"{nope", b"[]", b'{"format": "other"}', b'{"format": "knxplain-project", "schema_version": 99}'])
def test_a_broken_import_file_is_refused_and_leaves_nothing_behind(server: TestClient, projects: Path, content: bytes) -> None:
    assert server.post("/api/projects/import/file", content=content, headers=ORIGIN).status_code == 422
    assert sorted(p.name for p in projects.iterdir()) == ["ferien", "haus"]


def test_a_folder_is_copied_without_backups(server: TestClient, projects: Path, tmp_path: Path) -> None:
    source = tmp_path / "elsewhere" / "wohnung"
    store = ProjectStore.create(source / "project.json", copy.deepcopy(RAW), name="Wohnung")
    store.save("edit", ["again"])
    (source / "products").mkdir()
    (source / "products" / "a.knxprod").write_bytes(b"x")
    response = server.post("/api/projects/import/folder", json={"path": str(source)}, headers=ORIGIN)
    assert response.status_code == 201 and response.json() == {"slug": "wohnung"}
    target = projects / "wohnung"
    assert (target / "products" / "a.knxprod").read_bytes() == b"x" and not (target / "backups").exists()
    assert (source / "backups").exists()


@pytest.mark.parametrize("folder", [
    pytest.param("leer", id="folder-without-a-project"),
    pytest.param("gibtsnicht", id="missing-folder"),
])
def test_a_folder_without_a_project_is_refused(server: TestClient, tmp_path: Path, folder: str) -> None:
    (tmp_path / "leer").mkdir()
    assert server.post("/api/projects/import/folder", json={"path": str(tmp_path / folder)}, headers=ORIGIN).status_code == 422


def test_a_folder_around_the_projects_is_refused(projects: Path, tmp_path: Path) -> None:
    (tmp_path / "project.json").write_bytes((projects / "haus" / "project.json").read_bytes())
    with pytest.raises(EditError, match="enthält das Projektverzeichnis"):
        import_folder(projects, tmp_path)


@pytest.mark.parametrize("path, kwargs", [
    ("/api/projects", {"json": {"name": "X"}}), ("/api/projects/haus/open", {}), ("/api/projects/close", {}),
    ("/api/projects/import/file", {"content": b"{}"}), ("/api/projects/import/folder", {"json": {"path": "/tmp"}}),
])
def test_other_websites_cannot_change_projects(server: TestClient, projects: Path, path: str, kwargs: dict) -> None:
    response = server.post(path, headers={"Origin": "http://evil.example"}, **kwargs)
    assert response.status_code == 403
    assert sorted(p.name for p in projects.iterdir()) == ["ferien", "haus"]
    assert server.get("/api/projects").json()["active"] is None


def test_the_project_named_at_start_is_opened(projects: Path) -> None:
    with TestClient(Launcher(projects, open_at_start=projects / "haus" / "project.json")) as client:
        assert client.get("/api/projects").json()["active"] == "haus"
        assert client.get("/api/devices").status_code == 200


def test_the_bus_websocket_needs_an_open_project(server: TestClient) -> None:
    from starlette.websockets import WebSocketDisconnect
    with pytest.raises(WebSocketDisconnect):
        with server.websocket_connect("/ws/bus"):
            pass


def test_import_file_rejects_oversized_content(projects: Path) -> None:
    with pytest.raises(EditError, match="zu groß"):
        import_file(projects, b"x" * (50 * 1024 * 1024 + 1))
