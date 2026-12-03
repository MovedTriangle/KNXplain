"""The HTML pages are never taken from the browser cache without asking: after an update the browser loads the new index.html and
with it the new versioned scripts (found 30.11.2026: drag and drop was missing because an old index.html came from the cache)."""
from pathlib import Path

from fastapi.testclient import TestClient

from knxplain.projects.storage import ProjectStore
from knxplain.web.app import create_app
from knxplain.web.launcher import Launcher


def test_the_index_page_asks_the_server_every_time(model, tmp_path: Path) -> None:
    store = ProjectStore.create(tmp_path / "project.json", model.project_data(), "Test")
    with TestClient(create_app(store=store, draft_path=tmp_path / "draft.json", bus=False)) as client:
        page = client.get("/")
        assert page.status_code == 200 and page.headers["content-type"].startswith("text/html")
        assert page.headers["cache-control"] == "no-cache"
        assert "cache-control" not in client.get("/api/status").headers  # only HTML, the API answers stay as they were


def test_the_project_list_asks_the_server_every_time(tmp_path: Path) -> None:
    with TestClient(Launcher(tmp_path)) as client:
        page = client.get("/projects")
        assert page.status_code == 200 and page.headers["cache-control"] == "no-cache"
