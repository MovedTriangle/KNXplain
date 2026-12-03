"""Routes of the technical manuals (plan Lücken, Task 5b): add a PDF, list, confirm its products, open the file. Never the bus."""
import base64
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from knxplain.projects.storage import ProjectStore
from knxplain.web.app import create_app
from products.test_manuals import MANUAL

ORIGIN = {"Origin": "http://testserver"}


@pytest.fixture
def client(model, tmp_path: Path):
    store = ProjectStore.create(tmp_path / "project.json", model.project_data(), "Test")
    with TestClient(create_app(store=store, draft_path=tmp_path / "draft.json", bus=False)) as app:
        yield app, tmp_path


def add(client, data=MANUAL, name="SCN-P360K4.pdf"):
    return client.post("/api/project/manuals", headers=ORIGIN, json={"filename": name, "content_base64": base64.b64encode(data).decode()})


def test_a_manual_is_added_once_and_listed(client):
    app, folder = client
    first = add(app)
    assert first.status_code == 201, first.text
    assert first.json()["added"] is True and first.json()["manual"]["pages"] == 3
    assert add(app).json()["added"] is False  # the same file again
    listed = app.get("/api/project/manuals").json()
    assert [m["name"] for m in listed["manuals"]] == ["SCN-P360K4.pdf"]
    assert (folder / "manuals" / f"{first.json()['manual']['id']}.pdf").exists()


def test_the_answers_fit_the_contract(client):
    from web.test_api_contracts import ENDPOINTS, validate_shape
    app, _ = client
    added = add(app).json()
    assert validate_shape(ENDPOINTS["project.manuals.add"]["response"], added) == []
    assert validate_shape(ENDPOINTS["project.manuals.list"]["response"], app.get("/api/project/manuals").json()) == []
    assigned = app.put(f"/api/project/manuals/{added['manual']['id']}", headers=ORIGIN, json={"application_ids": []}).json()
    assert validate_shape(ENDPOINTS["project.manuals.assign"]["response"], assigned) == []


def test_a_file_that_is_no_pdf_is_a_422_text(client):
    app, _ = client
    answer = add(app, data=b"no pdf")
    assert answer.status_code == 422 and "PDF" in answer.json()["detail"]


def test_the_pdf_opens_in_the_browser(client):
    app, _ = client
    manual_id = add(app).json()["manual"]["id"]
    answer = app.get(f"/api/project/manuals/{manual_id}/file")
    assert answer.status_code == 200 and answer.headers["content-type"] == "application/pdf" and answer.content == MANUAL
    assert answer.headers["content-disposition"].startswith("inline")
    assert app.get(f"/api/project/manuals/{'0' * 64}/file").status_code == 404
    assert app.get("/api/project/manuals/x/file").status_code == 404


def test_only_products_of_the_project_can_be_confirmed(client):
    app, _ = client
    manual_id = add(app).json()["manual"]["id"]
    assert app.put(f"/api/project/manuals/{manual_id}", headers=ORIGIN, json={"application_ids": ["M-0000_A-0000-00-0000"]}).status_code == 422
    answer = app.put(f"/api/project/manuals/{manual_id}", headers=ORIGIN, json={"application_ids": []})
    assert answer.status_code == 200 and answer.json()["application_ids"] == []
