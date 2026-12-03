"""Document routes with facts outside the project model: the handover report and the archive of all documents (D4)."""
from fastapi.testclient import TestClient
from projects.test_app import add_function, client  # noqa: F401  (fixture `client` of the project app)
from projects.test_focus import ACTOR, BUTTON

ORIGIN = {"Origin": "http://testserver"}


def handover_rows(client: TestClient) -> dict:  # noqa: F811
    answer = client.get("/api/documents/handover", headers=ORIGIN)
    assert answer.status_code == 200, answer.text
    return {row["device"]: row for row in answer.json()["rows"]}


def test_the_archive_route_answers_a_zip_download(client: TestClient) -> None:  # noqa: F811
    import io
    import zipfile
    answer = client.get("/api/documents-archive", headers=ORIGIN)
    assert answer.status_code == 200
    assert answer.headers["content-type"] == "application/zip"
    assert answer.headers["content-disposition"] == 'attachment; filename="knxplain-dokumente.zip"'
    archive = zipfile.ZipFile(io.BytesIO(answer.content))
    single = client.get("/api/documents/address-list", params={"format": "csv"}, headers=ORIGIN).content
    assert archive.read("knxplain-adressliste.csv") == single
    assert "stand.txt" in archive.namelist()


def test_the_handover_route_counts_only_plans_of_the_device(client: TestClient, model) -> None:  # noqa: F811
    before = handover_rows(client)
    assert all(row["plans"] == 0 and row["reading"] == "keine" and row["configuration_draft"] == "nein" for row in before.values())
    only_button = {"template_id": "switch", "name": "Nur Taster", "room_id": "R-1", "bindings": {"switch": [f"{BUTTON}/O-2"]}}
    assert add_function(client, only_button).status_code == 201
    after = handover_rows(client)
    assert after[model.device_name(BUTTON)]["plans"] == 1 and after[model.device_name(ACTOR)]["plans"] == 0
    assert add_function(client).status_code == 201  # a second plan that links objects of both devices
    again = handover_rows(client)
    assert again[model.device_name(BUTTON)]["plans"] == 2 and again[model.device_name(ACTOR)]["plans"] == 1
