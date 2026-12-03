"""Stored test cases of the logic simulation: the optional project field, the routes and their errors."""
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from projects.test_app import client  # noqa: F401  (fixture `client` of the project app)
from projects.test_focus import ACTOR, BUTTON

from knxplain.projects.format import ProjectFormatError, decode_project, encode_project
from knxplain.projects.logic_cases import case_list, delete_case, put_case
from knxplain.projects.model import ProjectModel
from knxplain.projects.storage import ProjectStore

SENDER = f"{BUTTON}/O-1"  # "Switch A", linked to 1/1/1
RECEIVER = f"{ACTOR}/O-1"
CASE_ID = "0123456789abcdef0123456789abcdef"
BODY = {"name": "Küche an", "stimulus": {"sender_object_id": SENDER, "value": "Ein"}, "expect": [{"object_id": RECEIVER, "value": "Ein"}]}
ORIGIN = {"Origin": "http://testserver"}


def stored(model: ProjectModel, tmp_path: Path) -> dict:
    """Project data as a store holds it (with its metadata), which is what the file format encodes."""
    return ProjectStore.create(tmp_path / "format.json", model.project_data(), "Format").data


def put(test_client: TestClient, case_id: str = CASE_ID, body: dict | None = None):
    return test_client.put(f"/api/logic-sim/cases/{case_id}", json=body or BODY, headers=ORIGIN)


def test_a_project_without_cases_has_none_and_keeps_no_field(model: ProjectModel, tmp_path: Path):
    raw = stored(model, tmp_path)
    assert case_list(raw) == [] and "test_cases" not in encode_project(raw)


def test_put_and_delete_change_only_the_field_test_cases(model: ProjectModel):
    raw = model.project_data()
    new_raw, messages, case = put_case(raw, CASE_ID, **BODY)
    assert case["id"] == CASE_ID and messages == ["Testfall „Küche an“ angelegt"]
    assert {key: new_raw[key] for key in raw} == raw and list(new_raw["test_cases"]) == [CASE_ID] and "test_cases" not in raw
    again, replaced, _ = put_case(new_raw, CASE_ID, **{**BODY, "name": "  Küche   aus "})
    assert replaced == ["Testfall „Küche aus“ gespeichert"] and again["test_cases"][CASE_ID]["name"] == "Küche aus"
    back, removed = delete_case(new_raw, CASE_ID)
    assert removed == ["Testfall „Küche an“ entfernt"] and back == raw


def test_the_cases_are_sorted_by_name(model: ProjectModel):
    raw = model.project_data()
    for case_id, name in (("a" * 32, "Zimmer"), ("b" * 32, "bad"), ("c" * 32, "Abend")):
        raw, _, _ = put_case(raw, case_id, **{**BODY, "name": name})
    assert [case["name"] for case in case_list(raw)] == ["Abend", "bad", "Zimmer"]


@pytest.mark.parametrize("case_id, changes, text", [
    (CASE_ID, {"name": "   "}, "name"), (CASE_ID, {"name": "x" * 81}, "name"), ("not-hex", {}, "id"),
    (CASE_ID, {"expect": []}, "expect"), (CASE_ID, {"stimulus": {"sender_object_id": "", "value": "Ein"}}, "stimulus.sender_object_id"),
    (CASE_ID, {"stimulus": {"sender_object_id": SENDER, "value": "x" * 41}}, "stimulus.value"), (CASE_ID, {"expect": [{"object_id": RECEIVER}]}, "expect"),
])
def test_an_invalid_case_is_refused_with_a_german_text(model: ProjectModel, case_id, changes, text):
    from knxplain.projects.editing import EditError
    with pytest.raises(EditError) as exc_info:
        put_case(model.project_data(), case_id, **{**BODY, **changes})
    assert text in str(exc_info.value)


@pytest.fixture
def project_with_200_cases(model: ProjectModel) -> dict:
    raw = model.project_data()
    raw["test_cases"] = {f"{n:032x}": {"id": f"{n:032x}", "name": "x", "stimulus": BODY["stimulus"], "expect": BODY["expect"]} for n in range(200)}
    return raw


def test_a_201st_case_is_refused(project_with_200_cases: dict):
    from knxplain.projects.editing import EditError
    with pytest.raises(EditError, match="höchstens 200"):
        put_case(project_with_200_cases, CASE_ID, **BODY)


def test_a_case_can_be_replaced_when_the_limit_is_reached(project_with_200_cases: dict):
    put_case(project_with_200_cases, f"{0:032x}", **BODY)


def test_deleting_an_unknown_case_is_not_found(model: ProjectModel):
    from knxplain.projects.editing import NotFound
    with pytest.raises(NotFound):
        delete_case(model.project_data(), CASE_ID)


def test_the_field_survives_the_file_and_a_key_that_is_not_the_id_is_refused(model: ProjectModel, tmp_path: Path):
    raw, _, _ = put_case(stored(model, tmp_path), CASE_ID, **BODY)
    document = json.loads(json.dumps(encode_project(raw)))
    assert list(document["test_cases"]) == [CASE_ID]
    assert decode_project(document)["test_cases"] == raw["test_cases"]
    document["test_cases"] = {"f" * 32: document["test_cases"][CASE_ID]}
    with pytest.raises(ProjectFormatError, match="unter ihrer Kennung"):
        decode_project(document)


def test_a_case_of_a_vanished_object_stays_valid_in_the_file(model: ProjectModel, tmp_path: Path):
    raw, _, _ = put_case(stored(model, tmp_path), CASE_ID, **{**BODY, "stimulus": {"sender_object_id": "gone/O-1", "value": "Ein"}})
    assert decode_project(json.loads(json.dumps(encode_project(raw))))["test_cases"][CASE_ID]["stimulus"]["sender_object_id"] == "gone/O-1"


# --- routes --------------------------------------------------------------------------------------------------------------

def test_the_run_route_returns_steps_and_reactions_and_saves_nothing(client: TestClient):
    response = client.post("/api/logic-sim/run", json=BODY["stimulus"], headers=ORIGIN)
    assert response.status_code == 200
    body = response.json()
    assert body["steps"][0]["t"] == 0 and RECEIVER in {r["object_id"] for r in body["reactions"]}
    assert client.get("/api/logic-sim/cases").json() == []


@pytest.mark.parametrize("stimulus", [{"sender_object_id": "x/O-1", "value": "Ein"}, {"sender_object_id": RECEIVER, "value": "Ein"}, {"sender_object_id": SENDER, "value": " "}])
def test_a_stimulus_that_cannot_happen_is_a_422_text(client: TestClient, stimulus):
    response = client.post("/api/logic-sim/run", json=stimulus, headers=ORIGIN)
    assert response.status_code == 422 and isinstance(response.json()["detail"], str)


def test_a_malformed_stimulus_is_a_422_list(client: TestClient):
    response = client.post("/api/logic-sim/run", json={"sender_object_id": SENDER}, headers=ORIGIN)
    assert response.status_code == 422 and isinstance(response.json()["detail"], list)


def test_the_sender_search_route_filters_and_refuses_a_long_query(client: TestClient):
    found = client.get("/api/logic-sim/senders", params={"q": "switch a"}).json()
    assert SENDER in {row["id"] for row in found["items"]} and found["total"] >= 1
    assert client.get("/api/logic-sim/senders", params={"q": "a" * 81}).status_code == 422


def test_a_case_is_stored_listed_with_its_result_and_removed(client: TestClient, tmp_path: Path):
    saved = put(client)
    assert saved.status_code == 200, saved.text
    assert saved.json()["case"]["result"]["status"] == "passed" and saved.json()["messages"]
    listed = client.get("/api/logic-sim/cases").json()
    assert [case["id"] for case in listed] == [CASE_ID] and listed[0]["result"] == {"status": "passed", "detail": "1 von 1 Erwartungen erfüllt"}
    assert listed[0]["stimulus_label"] == "Taster, Switch A" and listed[0]["expect"] == [{"object_id": RECEIVER, "value": "Ein", "label": "Aktor, Channel"}]
    assert json.loads((tmp_path / "project.json").read_text(encoding="utf-8"))["test_cases"][CASE_ID]["name"] == "Küche an"
    removed = client.delete(f"/api/logic-sim/cases/{CASE_ID}", headers=ORIGIN)
    assert removed.status_code == 200 and client.get("/api/logic-sim/cases").json() == []
    assert "test_cases" not in json.loads((tmp_path / "project.json").read_text(encoding="utf-8"))


def test_a_stored_case_that_no_longer_holds_shows_its_deviation(client: TestClient):
    put(client, body={**BODY, "expect": [{"object_id": RECEIVER, "value": "Aus"}]})
    assert client.get("/api/logic-sim/cases").json()[0]["result"]["status"] == "deviation"


@pytest.mark.parametrize("send, status, detail_type", [
    pytest.param(lambda c: put(c, "not-hex"), 422, str, id="bad-id"),
    pytest.param(lambda c: put(c, body={"name": "x"}), 422, list, id="malformed-body"),
    pytest.param(lambda c: c.delete(f"/api/logic-sim/cases/{CASE_ID}", headers=ORIGIN), 404, str, id="unknown-delete"),
    pytest.param(lambda c: c.put(f"/api/logic-sim/cases/{CASE_ID}", json=BODY, headers={"Origin": "http://evil.example"}), 403, str, id="foreign-origin"),
])
def test_the_case_routes_refuse_with_text_or_list(client: TestClient, send, status, detail_type):
    response = send(client)
    assert response.status_code == status and isinstance(response.json()["detail"], detail_type)
