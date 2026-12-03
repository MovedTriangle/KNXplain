"""Adding product data to a project over the web API: the device finds it at once, refused files change nothing."""
from fixture_data import current_fixture_archive
import base64
import io
import zipfile

import pytest
from fastapi.testclient import TestClient
from fixture_data import current_project, fixture_path

from knxplain.projects.storage import ProjectStore
from knxplain.web.app import create_app

ORIGIN = {"Origin": "http://testserver"}
DEVICE = "e853ca55d7c359e0963e1b093bc4ecef"  # the MDT actuator of the programming tests


def product_bytes() -> bytes:
    raw = current_fixture_archive(fixture_path('archives/led-parameter-write/corrected-task-candidate.zip')).read_bytes()
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        return archive.read("product.knxprod")


@pytest.fixture
def fresh(tmp_path):
    """A project with devices and no product data, as after creating it in the interface."""
    store = ProjectStore.create(tmp_path / "project.json", current_project(), "Neu")
    with TestClient(create_app(store=store, gateway_ip=None, draft_path=tmp_path / "draft.json")) as client:
        yield client, store


def upload(client, data, filename="mdt.knxprod", headers=ORIGIN):
    return client.post("/api/project/product-data", json={"filename": filename, "content_base64": base64.b64encode(data).decode()}, headers=headers)


def product_state(client) -> str:
    return client.get(f"/api/devices/{DEVICE}", headers=ORIGIN).json()["product_data"]["state"]


def test_an_uploaded_file_is_listed_and_found_by_the_device_without_restart(fresh):
    client, store = fresh
    assert client.get("/api/project/product-data", headers=ORIGIN).json() == {"files": [], "editable": True}
    assert product_state(client) != "exact"
    answer = upload(client, product_bytes())
    assert answer.status_code == 201, answer.text
    assert answer.json()["added"] is True and [f["name"] for f in answer.json()["files"]] == ["mdt.knxprod"]
    assert (store.product_data_folder / "mdt.knxprod").exists()
    assert product_state(client) == "exact"
    again = upload(client, product_bytes())
    assert again.status_code == 201 and again.json()["added"] is False


def test_a_broken_file_is_refused_with_a_text_and_nothing_is_written(fresh):
    client, store = fresh
    answer = upload(client, b"kein zip")
    assert answer.status_code == 422 and answer.json()["detail"] == "mdt.knxprod ist keine lesbare Produktdatenbank."
    assert not store.product_data_folder.exists() or not any(store.product_data_folder.iterdir())
    bad = client.post("/api/project/product-data", json={"filename": "a.knxprod", "content_base64": "%%%"}, headers=ORIGIN)
    assert bad.status_code == 422 and bad.json()["detail"] == "Die Datei konnte nicht gelesen werden."


def test_a_foreign_site_cannot_add_product_data(fresh):
    client, _ = fresh
    answer = upload(client, product_bytes(), headers={"Origin": "http://evil.example"})
    assert answer.status_code == 403
