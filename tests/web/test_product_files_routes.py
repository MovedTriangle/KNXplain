"""Routes of the product files page (plan product files page, Task 3): the blocks per device type, the download of a product
database and the delete of a product database or a manual. A product database a device needs is never deleted."""
import base64

import pytest
from fastapi.testclient import TestClient
from fixture_data import current_project

from knxplain.projects.storage import ProjectStore
from knxplain.web.app import create_app
from products.test_manuals import MANUAL
from products.test_product_upload import knxprod
from web.test_product_data_routes import ORIGIN, product_bytes, upload


@pytest.fixture
def fresh(tmp_path):
    store = ProjectStore.create(tmp_path / "project.json", current_project(), "Neu")
    with TestClient(create_app(store=store, gateway_ip=None, draft_path=tmp_path / "draft.json")) as client:
        yield client, store


def overview(client) -> dict:
    answer = client.get("/api/project/product-files", headers=ORIGIN)
    assert answer.status_code == 200, answer.text
    return answer.json()


def add_manual(client) -> str:
    answer = client.post("/api/project/manuals", headers=ORIGIN, json={"filename": "a.pdf", "content_base64": base64.b64encode(MANUAL).decode()})
    assert answer.status_code == 201, answer.text
    return answer.json()["manual"]["id"]


def test_the_overview_lists_one_block_per_product(fresh):
    client, _ = fresh
    assert all(block.get("missing") for block in overview(client)["products"])
    upload(client, product_bytes())
    data = overview(client)
    used = [b for b in data["products"] if b["files"]]
    assert len(used) == 1 and used[0]["files"][0]["name"] == "mdt.knxprod" and used[0]["files"][0]["used_by"] == used[0]["devices"]
    assert used[0]["manufacturer"] and used[0]["label"]
    assert data["editable"] is True and data["unassigned"] == {"files": []}


def test_a_product_file_downloads(fresh):
    client, _ = fresh
    upload(client, product_bytes())
    answer = client.get("/api/project/product-data/mdt.knxprod/file")
    assert answer.status_code == 200 and answer.content == product_bytes()
    assert answer.headers["content-disposition"].startswith("attachment")


def test_a_path_in_the_name_is_refused(fresh):
    client, store = fresh
    assert client.get("/api/project/product-data/..%2Fproject.json/file").status_code in (404, 422)
    assert client.get("/api/project/product-data/project.json/file").status_code == 422
    assert client.delete("/api/project/product-data/..%2Fproject.json", headers=ORIGIN).status_code in (404, 405, 422)
    assert (store.folder / "project.json").exists()


def test_a_missing_product_file_is_404(fresh):
    client, _ = fresh
    assert client.get("/api/project/product-data/a.knxprod/file").status_code == 404
    assert client.delete("/api/project/product-data/a.knxprod", headers=ORIGIN).status_code == 404


def test_a_used_product_file_is_not_deleted(fresh):
    client, store = fresh
    upload(client, product_bytes())
    answer = client.delete("/api/project/product-data/mdt.knxprod", headers=ORIGIN)
    assert answer.status_code == 409 and answer.json()["detail"].startswith("Wird von ")
    assert (store.product_data_folder / "mdt.knxprod").exists()


def test_an_unused_product_file_is_deleted(fresh):
    client, store = fresh
    upload(client, knxprod("0001-01-ABCD"), filename="alt.knxprod")
    assert [f["name"] for f in overview(client)["unassigned"]["files"]] == ["alt.knxprod"]
    answer = client.delete("/api/project/product-data/alt.knxprod", headers=ORIGIN)
    assert answer.status_code == 200, answer.text
    assert answer.json() == {"files": []} and not (store.product_data_folder / "alt.knxprod").exists()


def test_a_manual_is_deleted(fresh):
    client, _ = fresh
    manual_id = add_manual(client)
    assert [f["kind"] for f in overview(client)["unassigned"]["files"]] == ["pdf"]
    assert client.delete(f"/api/project/manuals/{manual_id}", headers=ORIGIN).status_code == 200
    assert overview(client)["unassigned"]["files"] == []
    assert client.delete(f"/api/project/manuals/{manual_id}", headers=ORIGIN).status_code == 404


def test_deleting_needs_the_same_origin(fresh):
    client, store = fresh
    upload(client, knxprod("0001-01-ABCD"), filename="alt.knxprod")
    manual_id = add_manual(client)
    assert client.delete("/api/project/product-data/alt.knxprod", headers={"Origin": "http://evil.example"}).status_code == 403
    assert client.delete(f"/api/project/manuals/{manual_id}", headers={"Origin": "http://evil.example"}).status_code == 403
    assert (store.product_data_folder / "alt.knxprod").exists()
