"""The API contract of the web frontend (web/static/api-contract.json) against the real apps.

Every endpoint the frontend uses has an entry. A required field that disappears, changes its type or name, or a changed
status code turns a test red before the interface breaks. `validate_shape` here and `Api.validateShape` in api.js run
the same vectors (tests/js/validate-vectors.json).
"""
import json
import re
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from projects.test_app import NEW_FUNCTION, add_function, client  # noqa: F401  (fixture `client` of the project app)
from projects.test_launcher import ORIGIN, projects, server  # noqa: F401  (fixture `server`: launcher without open project)

from knxplain.web.launcher import Launcher

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "src/knxplain/web/static"
VECTORS = json.loads((ROOT / "tests/js/validate-vectors.json").read_text(encoding="utf-8"))
CONTRACT = json.loads((STATIC / "api-contract.json").read_text(encoding="utf-8"))
ENDPOINTS = CONTRACT["endpoints"]
# virtual.js talks to the separate virtual test app (/api/virtual/*), not to the project API (controller ruling R2).
NOT_PROJECT_API = {"virtual.js": "separate virtual app"}
# These entries need a stored device reading and a preview. The plain fixture only probes that the backend accepts
# the request shape; the real flows run in the e2e tests below (same data as tests/*/test_programming*.py).
NEEDS_DEVICE_READING = {"programming.preview", "programming.execute", "programming.recover",
                        "programming.batch.preview", "programming.batch.execute", "programming.batch.status", "configuration.read",
                        "draft.dry-run", "programming.status"}
# The parameter search needs a device with product data and a stored reading: it runs against the MDT actuator app of
# tests/programming/test_programming.py (see the dedicated tests below), the plain fixture has no product files.
NEEDS_PRODUCT_DATA = {"parameters.search", "parameters.help", "parameters.objects", "parameters.intents", "parameters.intent", "parameters.copy", "configuration.get", "configuration.put"}
# The test telegram needs a connected bus in the released network: never sent from this plain fixture. The shape probe below
# checks the request; the real answer against a fake bus is checked in tests/transport/test_test_send.py.
NEEDS_BUS = {"bus-test.send", "discovery.start", "discovery.adopt", "refresh.start", "devices.identity-read"}
# An address job needs a device with serial number and identity, a reviewed preview or an open job: the real flows run in the
# e2e tests below (same data as tests/projects/test_address_commissioning.py and test_coupler_address_web.py).
NEEDS_ADDRESS_JOB = {"address.preview", "address.execute", "address.rollback-preview", "address.recover"}
# The start mode of the setup needs the digest of the current project: tests/web/test_setup_start_mode.py checks its answers against
# this contract.
NEEDS_FRESH_PREVIEW = {"project.setup.start-mode"}
# Adding product data needs a real .knxprod: its own test below. A manual needs a real PDF (and assigning or opening one an added
# manual): tests/web/test_manual_routes.py checks those answers against this contract.
NEEDS_PRODUCT_FILE = {"project.product-data.add", "project.manuals.add", "project.manuals.assign", "project.manuals.file", "project.manuals.delete",
                      "project.product-data.file", "project.product-data.delete"}
WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
RUNNING = {"queued", "reading_before", "programming", "reading_after", "resolving"}


def _kind(value) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    return {str: "string", list: "array", dict: "object"}.get(type(value), "unknown")


def _optional(shape) -> bool:
    return isinstance(shape, str) and shape.endswith("?")


def _wrong_type(path: str, expected: str, value) -> list[str]:
    return [f"{path} hat den falschen Typ (erwartet {expected}, erhalten {_kind(value)})"]


def validate_shape(shape, value, path: str = "$") -> list[str]:
    """Problems of `value` against `shape`, empty if it fits. Extra fields are allowed, `?` means optional or null."""
    if isinstance(shape, str):
        optional = shape.endswith("?")
        base = shape[:-1] if optional else shape
        if value is None:
            return [] if optional else ([f"{path} fehlt"] if base == "any" else _wrong_type(path, base, value))
        return [] if base == "any" or _kind(value) == base else _wrong_type(path, base, value)
    if "array" in shape:
        if not isinstance(value, list):
            return _wrong_type(path, "array", value)
        return [problem for index, item in enumerate(value) for problem in validate_shape(shape["array"], item, f"{path}[{index}]")]
    if "object" in shape:
        if not isinstance(value, dict):
            return _wrong_type(path, "object", value)
        problems: list[str] = []
        for name, field in shape["object"].items():
            if name not in value:
                if not _optional(field):
                    problems.append(f"{path}.{name} fehlt")
                continue
            problems += validate_shape(field, value[name], f"{path}.{name}")
        return problems
    if "enum" in shape:
        if value is None or isinstance(value, (list, dict)):
            return _wrong_type(path, "enum", value)
        if shape.get("open") or value in shape["enum"]:
            return []
        return [f"{path} hat den unzulässigen Wert {json.dumps(value, ensure_ascii=False)}"]
    if "const" in shape:
        same = type(value) is type(shape["const"]) and value == shape["const"]
        return [] if same else [f"{path} muss {json.dumps(shape['const'])} sein"]
    raise ValueError(f"unknown shape {shape!r}")


@pytest.mark.parametrize("vector", VECTORS, ids=[v["name"] for v in VECTORS])
def test_the_shape_vectors(vector: dict) -> None:
    assert validate_shape(vector["shape"], vector["value"], vector.get("path", "$")) == vector["errors"]


# --- the contract itself -------------------------------------------------------------------------------------------

def test_every_entry_is_complete() -> None:
    assert isinstance(CONTRACT["version"], int)
    for name, entry in ENDPOINTS.items():
        assert entry["app"] in {"project", "launcher"}, name
        assert entry["method"] in {"GET", *WRITE_METHODS} and entry["path"].startswith("/api/"), name
        assert isinstance(entry["status"], int), name
        assert "response" in entry, name
        if entry["response"] is not None:
            assert "example" in entry, name
        if entry["method"] in WRITE_METHODS:
            assert "request" in entry, name
        for placeholder in re.findall(r"\{(\w+)\}", entry["path"]):
            assert placeholder in entry.get("params", {}), f"{name}: example for {{{placeholder}}}"


def test_the_examples_satisfy_their_own_shape() -> None:
    for name, entry in ENDPOINTS.items():
        if entry["response"] is not None:
            assert validate_shape(entry["response"], entry["example"]) == [], name
        if "example_request" in entry:
            assert validate_shape(entry["request"], entry["example_request"]) == [], name


def test_a_204_entry_has_no_response_shape() -> None:
    assert all(e["response"] is None for e in ENDPOINTS.values() if e["status"] == 204)


def test_the_guarded_execute_requests_demand_the_approval_fields() -> None:
    single = ENDPOINTS["programming.execute"]["request"]["object"]
    batch = ENDPOINTS["programming.batch.execute"]["request"]["object"]
    assert single == {"review_token": "string", "approval_digest": "string", "confirmed": {"const": True}}
    assert batch == {"batch_token": "string", "batch_digest": "string", "confirmed": {"const": True}}


def _routes(app) -> set[tuple[str, str]]:
    return {(route.path, method) for route in app.routes for method in getattr(route, "methods", None) or ()}


def test_every_contract_route_exists(client: TestClient, server: TestClient) -> None:  # noqa: F811
    routes = {"project": _routes(client.app), "launcher": _routes(server.app_under_test.api)}
    missing = [name for name, e in ENDPOINTS.items() if (e["path"], e["method"]) not in routes[e["app"]]]
    assert missing == []


# --- every entry against the real app ------------------------------------------------------------------------------

def _send(test_client: TestClient, entry: dict, params: dict):
    kwargs = {"json": entry["example_request"]} if "example_request" in entry else {}
    return test_client.request(entry["method"], entry["path"].format(**params), headers=ORIGIN, **kwargs)


def _assert_as_contracted(response, name: str) -> None:
    entry = ENDPOINTS[name]
    assert response.status_code == entry["status"], response.text
    if entry.get("content_type"):  # a download: its type, and some bytes
        assert response.headers["content-type"] == entry["content_type"] and response.content, name
    elif entry["response"] is None:
        assert response.content == b""
    else:
        assert validate_shape(entry["response"], response.json()) == [], name


def _preview_token(client: TestClient) -> str:
    return _send(client, ENDPOINTS["connections.preview"], {}).json()["preview_token"]


def _commit_connection(client: TestClient, token: str, **changes):
    entry = ENDPOINTS["draft.connections.add"]
    return client.post(entry["path"], json={**entry["example_request"], "preview_token": token, **changes}, headers=ORIGIN)


def _first_function_id(client: TestClient) -> str:
    return client.get(ENDPOINTS["functions.list"]["path"], headers=ORIGIN).json()[0]["id"]


def _room_template_id(client: TestClient) -> str:
    response = _send(client, ENDPOINTS["room-templates.create"], {})
    assert response.status_code == 201, response.text
    return response.json()["template"]["id"]


def _reviewed_commit(client: TestClient, name: str, preview: str, params: dict, body: dict):
    """A commit with the objects and the token of a fresh preview of the same rooms (template or function)."""
    rooms = ENDPOINTS[name]["example_request"]["room_ids"]
    answer = client.post(ENDPOINTS[preview]["path"].format(**params), json={"room_ids": rooms}, headers=ORIGIN).json()
    return client.post(ENDPOINTS[name]["path"], headers=ORIGIN,
                       json={**body, "room_ids": rooms, "bindings": answer["bindings"], "preview_token": answer["preview_token"]})


def _room_template_response(client: TestClient, name: str, params: dict):
    """Template and duplicate entries need a stored template or function and, for a commit, a fresh preview token."""
    if name.startswith("room-templates.") and name != "room-templates.create" or name == "draft.room-templates.add":
        params["template_id"] = _room_template_id(client)
    if name in {"functions.duplicate.preview", "draft.function-duplicates.add"}:
        assert add_function(client).status_code == 201
        params["function_id"] = _first_function_id(client)
    if name == "draft.room-templates.add":
        return _reviewed_commit(client, name, "room-templates.preview", params, {"template_id": params["template_id"]})
    if name == "draft.function-duplicates.add":
        return _reviewed_commit(client, name, "functions.duplicate.preview", params, {"function_id": params["function_id"]})
    return _send(client, ENDPOINTS[name], params)


ROOM_TEMPLATE_ENTRIES = {"room-templates.list", "room-templates.create", "room-templates.update", "room-templates.delete",
                         "room-templates.preview", "draft.room-templates.add", "functions.duplicate.preview",
                         "draft.function-duplicates.add"}
FUNCTION_GROUP: dict = {}  # the default group the update and delete entries work on, set by the live test
NEEDS_STORED_FUNCTION = {"functions.delete"}  # a saved function exists only in a project file that has one: own test below
PROJECT_LIVE = [n for n, e in ENDPOINTS.items() if e["app"] == "project" and n not in NEEDS_DEVICE_READING | NEEDS_PRODUCT_DATA | NEEDS_STORED_FUNCTION | NEEDS_BUS | NEEDS_ADDRESS_JOB | NEEDS_FRESH_PREVIEW | NEEDS_PRODUCT_FILE]
LAUNCHER_LIVE = [n for n, e in ENDPOINTS.items() if e["app"] == "launcher"]


@pytest.mark.parametrize("name", PROJECT_LIVE)
def test_a_project_endpoint_answers_as_contracted(name: str, client: TestClient) -> None:  # noqa: F811
    params = dict(ENDPOINTS[name].get("params", {}))
    if name in {"draft.list", "draft.remove"}:  # a plan in the draft, so that the list items are checked too
        plan = add_function(client)
        assert plan.status_code == 201
        params["plan_id"] = plan.json()["id"]
    if name == "logic-sim.cases.delete":  # a stored case to remove
        stored = _send(client, ENDPOINTS["logic-sim.cases.put"], ENDPOINTS["logic-sim.cases.put"]["params"])
        assert stored.status_code == 200, stored.text
    if name in {"functions.edit.preview", "functions.edit"}:  # a planned function to change
        assert add_function(client).status_code == 201
        params["function_id"] = _first_function_id(client)
    if name == "spaces.delete":  # an empty space of its own: the rooms of the fixture hold devices
        created = client.post(ENDPOINTS["spaces.create"]["path"], json=ENDPOINTS["spaces.create"]["example_request"], headers=ORIGIN)
        assert created.status_code == 201, created.text
        params["space_id"] = created.json()["id"]
    if name in {"function-groups.update", "function-groups.delete"}:  # a default group, its entry ids and the fingerprint of the list
        group = client.get(ENDPOINTS["function-groups.list"]["path"], headers=ORIGIN).json()[0]
        params["group_id"] = group["id"]
        FUNCTION_GROUP.update(group)
    if name in {"focus.get", "functions.list"}:  # a function unit, so that the list items and the neighbours are checked too
        assert add_function(client).status_code == 201
        params["function_id"] = _first_function_id(client)
    if name == "draft.connections.add":  # the commit needs the token of a fresh preview of the same entries
        response = _commit_connection(client, _preview_token(client))
    elif name == "draft.functions.add":  # the same for a function: the token of a fresh preview of the same body
        body = ENDPOINTS[name]["example_request"]
        preview = client.post(ENDPOINTS["functions.preview"]["path"], json=ENDPOINTS["functions.preview"]["example_request"], headers=ORIGIN).json()
        response = client.post(ENDPOINTS[name]["path"], json={**body, "preview_token": preview["preview_token"]}, headers=ORIGIN)
    elif name == "function-groups.update":
        body = {"name": FUNCTION_GROUP["name"], "main_group": FUNCTION_GROUP["main_group"], "entries": FUNCTION_GROUP["entries"], "expected": FUNCTION_GROUP["fingerprint"]}
        response = client.patch(ENDPOINTS[name]["path"].format(**params), json=body, headers=ORIGIN)
    elif name == "function-groups.delete":
        response = client.request("DELETE", ENDPOINTS[name]["path"].format(**params), json={"expected": FUNCTION_GROUP["fingerprint"]}, headers=ORIGIN)
    elif name == "functions.edit":  # the same for a change: the token of a fresh preview of the same body
        body = ENDPOINTS[name]["example_request"]
        preview = client.post(ENDPOINTS["functions.edit.preview"]["path"].format(**params), json=ENDPOINTS["functions.edit.preview"]["example_request"], headers=ORIGIN).json()
        response = client.patch(ENDPOINTS[name]["path"].format(**params), json={**body, "preview_token": preview["preview_token"]}, headers=ORIGIN)
    elif name == "functions.adopt":  # the digest and a key of a fresh listing
        listing = client.get(ENDPOINTS["functions.adoption"]["path"], headers=ORIGIN).json()
        pick = {"key": listing["proposals"][0]["key"], "name": "Deckenlicht Küche", "room_id": None}
        response = client.post(ENDPOINTS[name]["path"], json={"digest": listing["digest"], "accepted": [pick]}, headers=ORIGIN)
    elif name in ROOM_TEMPLATE_ENTRIES:
        response = _room_template_response(client, name, params)
    else:
        response = _send(client, ENDPOINTS[name], params)
    _assert_as_contracted(response, name)
    if name == "functions.list":
        assert len(response.json()) == 1
    if name == "draft.list":
        assert len(response.json()) == 1
    if name == "draft.connections.add":
        assert len(client.get("/api/draft", headers=ORIGIN).json()) == len(response.json()["plans"]) == 1


@pytest.mark.parametrize("name", LAUNCHER_LIVE)
def test_a_launcher_endpoint_answers_as_contracted(name: str, server: TestClient) -> None:  # noqa: F811
    _assert_as_contracted(_send(server, ENDPOINTS[name], ENDPOINTS[name].get("params", {})), name)


def test_the_list_of_projects_counts_a_broken_project_with_its_error(server: TestClient, projects: Path) -> None:  # noqa: F811
    (projects / "kaputt").mkdir()
    (projects / "kaputt" / "project.json").write_text("{nope")
    response = server.get("/api/projects")
    assert validate_shape(ENDPOINTS["projects.list"]["response"], response.json()) == []
    assert any(p.get("error") for p in response.json()["projects"])


@pytest.mark.parametrize("name", sorted(NEEDS_DEVICE_READING | NEEDS_BUS | NEEDS_ADDRESS_JOB | NEEDS_FRESH_PREVIEW | NEEDS_PRODUCT_FILE))
def test_the_backend_accepts_the_request_shape_of_a_guarded_endpoint(name: str, client: TestClient) -> None:  # noqa: F811
    """No reading and no preview exist here: the backend refuses the content, but never the shape (no validation error)."""
    response = _send(client, ENDPOINTS[name], ENDPOINTS[name].get("params", {}))
    assert response.status_code != 202 and response.status_code < 500, response.text
    assert not (response.status_code == 422 and isinstance(response.json()["detail"], list)), response.text


def _model_keys(model) -> tuple[set[str], set[str]]:
    """(all field names, required field names) of a Pydantic request model."""
    return set(model.model_fields), {n for n, f in model.model_fields.items() if f.is_required()}


def _assert_shape_matches_model(shape: dict, model, name: str) -> None:
    contract = shape["object"]
    fields, required = _model_keys(model)
    assert set(contract) <= fields, f"{name}: contract keys unknown to the model: {sorted(set(contract) - fields)}"
    assert required <= set(contract), f"{name}: required model fields missing in the contract: {sorted(required - set(contract))}"


def test_the_guarded_request_shapes_match_the_backend_models() -> None:
    """Default-run guard for the endpoints whose real flow needs a device reading (see NEEDS_DEVICE_READING).
    `confirmed: {const: true}` stays frontend-only: the model takes any boolean, the contract is stricter."""
    from knxplain.web.app import (AddressExecuteRequest, AddressPreviewRequest, AddressRollbackRequest, BatchDevice, BatchExecuteRequest,
                                  BatchPreviewRequest, BusTestSendRequest, ConfigurationReadRequest, ProgrammingPreviewRequest)
    models = {"bus-test.send": BusTestSendRequest, "configuration.read": ConfigurationReadRequest, "programming.preview": ProgrammingPreviewRequest, "programming.execute": AddressExecuteRequest,
              "programming.batch.preview": BatchPreviewRequest, "programming.batch.execute": BatchExecuteRequest,
              "address.preview": AddressPreviewRequest, "address.execute": AddressExecuteRequest, "address.rollback-preview": AddressRollbackRequest}
    for name, model in models.items():
        _assert_shape_matches_model(ENDPOINTS[name]["request"], model, name)
    devices = ENDPOINTS["programming.batch.preview"]["request"]["object"]["devices"]["array"]
    _assert_shape_matches_model(devices, BatchDevice, "programming.batch.preview devices[]")


def test_the_discovery_request_shapes_match_the_backend_models() -> None:
    from knxplain.web.models import AdoptRequest, DiscoveryRequest
    _assert_shape_matches_model(ENDPOINTS["discovery.start"]["request"], DiscoveryRequest, "discovery.start")
    _assert_shape_matches_model(ENDPOINTS["discovery.adopt"]["request"], AdoptRequest, "discovery.adopt")


def test_the_connection_request_shapes_match_the_backend_models() -> None:
    """The matrix view sends one `connection` entry. Keys of the contract exist in the model, required model keys are in it."""
    from knxplain.web.app import ConnectionEntry, ConnectionsCommitRequest, ConnectionsRequest, LinkRequest
    preview, commit = ENDPOINTS["connections.preview"]["request"], ENDPOINTS["draft.connections.add"]["request"]
    _assert_shape_matches_model(preview, ConnectionsRequest, "connections.preview")
    _assert_shape_matches_model(commit, ConnectionsCommitRequest, "draft.connections.add")
    for shape in (preview, commit):
        entry = shape["object"]["entries"]["array"]
        _assert_shape_matches_model(entry, ConnectionEntry, "entries[]")
        _assert_shape_matches_model(entry["object"]["request"], LinkRequest, "entries[].request")
        assert entry["object"]["kind"] == {"const": "connection"}
    assert {"preview_token", "confirmed_reservations"} <= set(commit["object"])


def test_removing_a_saved_function_answers_as_contracted(model, tmp_path: Path) -> None:  # noqa: F811
    from projects.test_functions import persisted_function_store

    from knxplain.web.app import create_app
    store, function_id = persisted_function_store(model, tmp_path)
    with TestClient(create_app(store=store, gateway_ip=None, draft_path=tmp_path / "draft.json")) as saved_client:
        _assert_as_contracted(_send(saved_client, ENDPOINTS["functions.delete"], {"function_id": function_id}), "functions.delete")


def test_every_entry_is_covered_by_one_of_the_tests_above() -> None:
    assert (set(PROJECT_LIVE) | set(LAUNCHER_LIVE) | NEEDS_DEVICE_READING | NEEDS_PRODUCT_DATA | NEEDS_STORED_FUNCTION | NEEDS_BUS
            | NEEDS_ADDRESS_JOB | NEEDS_FRESH_PREVIEW | NEEDS_PRODUCT_FILE) == set(ENDPOINTS)


# --- the guarded programming endpoints with real data (simulation, no bus) ------------------------------------------

def _finished(client: TestClient, url: str, key: str) -> dict:
    for _ in range(1600):
        report = client.get(url).json()
        if report[key] not in RUNNING | {"running"}:
            return report
        time.sleep(.01)
    raise AssertionError(report)


@pytest.mark.e2e
def test_the_single_device_flow_answers_as_contracted(tmp_path: Path) -> None:
    from programming.test_programming import LED, setup
    app, _ = setup(tmp_path)
    device = ENDPOINTS["programming.preview"]["params"]["address"]
    with TestClient(app) as test_client:
        data = test_client.get(f"/api/devices/{device}/configuration").json()
        body = {"fingerprint": data["fingerprint"], "parameters": {LED: "192"}, "mode": "simulation"}
        assert validate_shape(ENDPOINTS["programming.preview"]["request"], body) == []
        preview = test_client.post(f"/api/devices/{device}/programming/preview", json=body)
        _assert_as_contracted(preview, "programming.preview")
        approval = {k: preview.json()[k] for k in ("review_token", "approval_digest")} | {"confirmed": True}
        assert validate_shape(ENDPOINTS["programming.execute"]["request"], approval) == []
        started = test_client.post(f"/api/devices/{device}/programming/execute", json=approval)
        _assert_as_contracted(started, "programming.execute")
        job_id = started.json()["job_id"]
        _finished(test_client, f"/api/programming/{job_id}", "status")
        _assert_as_contracted(test_client.get(f"/api/programming/{job_id}"), "programming.status")
        assert test_client.get(f"/api/programming/{job_id}").json()["simulated"] is True


@pytest.mark.e2e
def test_the_recovery_of_an_unclear_job_answers_as_contracted(tmp_path: Path) -> None:
    from programming.test_programming import ContractBus, execute, finished, prepare, setup
    app, _ = setup(tmp_path)
    app.state.programming.connected_bus = lambda: ContractBus(lose_result=True)  # in-memory bus, no socket
    with TestClient(app) as test_client:
        job_id = execute(test_client, prepare(test_client, mode="real")).json()["job_id"]
        assert finished(test_client, job_id)["status"] == "delivery_unknown"
        _assert_as_contracted(test_client.post(f"/api/programming/{job_id}/recover"), "programming.recover")
        finished(test_client, job_id)


@pytest.mark.e2e
def test_the_batch_flow_answers_as_contracted(tmp_path: Path) -> None:
    from projects.test_programming_batch import confirm, finished_batch, request_for, two_device_app
    with TestClient(two_device_app(tmp_path)) as test_client:
        body = request_for(test_client)
        assert validate_shape(ENDPOINTS["programming.batch.preview"]["request"], body) == []
        preview = test_client.post("/api/programming/batch/preview", headers=ORIGIN, json=body)
        _assert_as_contracted(preview, "programming.batch.preview")
        started = confirm(test_client, preview.json())
        _assert_as_contracted(started, "programming.batch.execute")
        finished_batch(test_client, started.json()["batch_id"])
        _assert_as_contracted(test_client.get(f"/api/programming/batch/{started.json()['batch_id']}"), "programming.batch.status")


def test_project_get_stays_valid_for_a_top_level_space_without_identifier(model, tmp_path: Path) -> None:  # noqa: F811
    """The tree nodes of project.get are all optional text: a space without `identifier` (id null) must not break the
    contract, or the header project name (same call) would fail with it. The name is the key of the space, so it exists."""
    from knxplain.projects.storage import ProjectStore
    from knxplain.web.app import create_app
    data = model.project_data()
    data["locations"]["Garage"] = {"type": "Building", "devices": [], "spaces": {}}  # no identifier
    store = ProjectStore.create(tmp_path / "project.json", data, "Testhaus")
    with TestClient(create_app(store=store, gateway_ip=None, draft_path=tmp_path / "draft.json")) as test_client:
        response = test_client.get("/api/project")
    assert response.status_code == 200
    garage = [node for node in response.json()["tree"] if node["name"] == "Garage"]
    assert garage and garage[0]["id"] is None
    assert validate_shape(ENDPOINTS["project.get"]["response"], response.json()) == []


# --- error forms ---------------------------------------------------------------------------------------------------

def test_a_stale_preview_token_is_a_409_with_a_text(client: TestClient) -> None:  # noqa: F811
    response = client.post("/api/draft/functions", json={**NEW_FUNCTION, "preview_token": "0" * 64})
    assert response.status_code == 409
    assert validate_shape(CONTRACT["errors"]["text"], response.json()) == []


def test_an_invalid_body_is_a_422_with_a_list(client: TestClient) -> None:  # noqa: F811
    response = client.post("/api/links/preview", json={})
    assert response.status_code == 422
    assert validate_shape(CONTRACT["errors"]["list"], response.json()) == []


def test_a_stale_connection_token_is_a_409_with_a_text(client: TestClient) -> None:  # noqa: F811
    response = _commit_connection(client, "0" * 64)
    assert response.status_code == 409
    assert validate_shape(CONTRACT["errors"]["text"], response.json()) == []


def test_a_connection_commit_of_a_refused_preview_is_a_422_with_the_plan_form(client: TestClient) -> None:  # noqa: F811
    """The backend answers with the whole preview as `detail`: the lines are in `detail.entries[].errors`."""
    entry = ENDPOINTS["draft.connections.add"]
    refused = {"entries": [{"kind": "connection", "request": {"sender": "nope/O-1", "receiver": "nope/O-2"}}]}
    preview = client.post(ENDPOINTS["connections.preview"]["path"], json=refused, headers=ORIGIN).json()
    assert preview["ok"] is False
    response = client.post(entry["path"], json={**refused, "preview_token": preview["preview_token"], "confirmed_reservations": []}, headers=ORIGIN)
    assert response.status_code == 422
    assert validate_shape(CONTRACT["errors"]["plan"], response.json()) == []
    assert [name for name in entry["errors"]["422"] if validate_shape(CONTRACT["errors"][name], response.json()) == []] == ["plan"]


def test_the_matrix_of_the_fixture_has_rows_and_columns_so_that_their_shape_is_really_checked(client: TestClient) -> None:  # noqa: F811
    body = client.get(ENDPOINTS["matrix.get"]["path"], headers=ORIGIN).json()
    assert body["rows"] and body["cols"] and body["cells"] and body["reasons"]
    assert validate_shape(ENDPOINTS["matrix.get"]["response"], body) == []


@pytest.mark.parametrize("params, form", [({"limit": 61}, "text"), ({"space": "R-nope"}, "text"),
                                          ({"limit": "abc"}, "list"), ({"offset": "abc"}, "list"),
                                          ({"only_unlinked": "maybe"}, "list")])
def test_the_matrix_refuses_a_bad_request_with_one_of_the_contracted_error_forms(client: TestClient, params: dict, form: str) -> None:  # noqa: F811
    """Range and room checks answer with a text, FastAPI's own type validation (not a number) with a list."""
    declared = ENDPOINTS["matrix.get"]["errors"]["422"]
    assert set(declared) == {"text", "list"}
    response = client.get(ENDPOINTS["matrix.get"]["path"], params=params, headers=ORIGIN)
    assert response.status_code == 422
    matching = [name for name in declared if validate_shape(CONTRACT["errors"][name], response.json()) == []]
    assert matching == [form]


def test_the_focus_of_the_fixture_has_neighbours_and_candidates_so_that_their_shape_is_really_checked(client: TestClient) -> None:  # noqa: F811
    assert add_function(client).status_code == 201
    path = ENDPOINTS["focus.get"]["path"].format(function_id=_first_function_id(client))
    body = client.get(path, params={"depth": 2}, headers=ORIGIN).json()
    assert body["senders"] and body["receivers"] and body["candidates"]["receivers"] and body["candidates"]["partner_of_senders"]
    assert validate_shape(ENDPOINTS["focus.get"]["response"], body) == []


def test_the_focus_filter_q_answers_in_the_contracted_shape(client: TestClient) -> None:  # noqa: F811
    assert add_function(client).status_code == 201
    path = ENDPOINTS["focus.get"]["path"].format(function_id=_first_function_id(client))
    body = client.get(path, params={"q": "aktor", "depth": 2}, headers=ORIGIN).json()
    assert validate_shape(ENDPOINTS["focus.get"]["response"], body) == []
    assert body["candidates_total"]["senders"] == 0 and body["candidates_total"]["receivers"] >= 1


@pytest.mark.parametrize("function_id, params, status, form", [("0" * 32, {}, 404, "text"), (None, {"depth": 3}, 422, "text"),
                                                               (None, {"depth": 0}, 422, "text"), (None, {"depth": "abc"}, 422, "list"),
                                                               (None, {"q": "a" * 81}, 422, "text")])
def test_the_focus_refuses_a_bad_request_with_one_of_the_contracted_error_forms(client: TestClient, function_id, params: dict, status: int, form: str) -> None:  # noqa: F811
    """An unknown function is a 404 text, a depth outside 1 and 2 a 422 text, a depth that is no number FastAPI's 422 list."""
    entry = ENDPOINTS["focus.get"]
    assert add_function(client).status_code == 201
    path = entry["path"].format(function_id=function_id or _first_function_id(client))
    response = client.get(path, params=params, headers=ORIGIN)
    assert response.status_code == status
    declared = entry["errors"][str(status)]
    matching = [name for name in declared if validate_shape(CONTRACT["errors"][name], response.json()) == []]
    assert matching == [form]


def _declared_form(name: str, response) -> list[str]:
    declared = ENDPOINTS[name]["errors"][str(response.status_code)]
    return [form for form in declared if validate_shape(CONTRACT["errors"][form], response.json()) == []]


@pytest.fixture(scope="module")
def product_client(tmp_path_factory):
    """The app of tests/programming/test_programming.py: a project with the MDT actuator, its product file and a stored reading (no bus)."""
    from programming.test_programming import setup
    app, _ = setup(tmp_path_factory.mktemp("contract-products"))
    with TestClient(app) as test_client:
        yield test_client


def _search(client: TestClient, **params):
    entry = ENDPOINTS["parameters.search"]
    return client.get(entry["path"].format(**entry["params"]), params=params, headers=ORIGIN)


def test_the_help_of_a_parameter_names_the_passages_of_an_assigned_manual(product_client: TestClient) -> None:
    import base64
    from products.test_manuals import pdf
    address = ENDPOINTS["parameters.search"]["params"]["address"]
    hit = _search(product_client).json()["hits"][0]
    help_path = f"/api/devices/{address}/parameters/help"
    before = product_client.get(help_path, params={"id": hit["id"]})
    _assert_as_contracted(before, "parameters.help")
    assert before.json()["manuals"] == 0 and before.json()["passages"] == []
    manual = pdf(["Handbuch", f"{hit['label']}\nDieser Parameter legt fest, wie sich der Kanal verhält."])
    added = product_client.post("/api/project/manuals", headers=ORIGIN, json={"filename": "aktor.pdf", "content_base64": base64.b64encode(manual).decode()}).json()
    application = product_client.get("/api/project/manuals").json()["products"][0]["application_id"]
    manual_path = f"/api/project/manuals/{added['manual']['id']}"
    try:  # the client is shared by the tests of this module: leave no manual behind
        assert product_client.put(manual_path, headers=ORIGIN, json={"application_ids": [application]}).status_code == 200
        after = product_client.get(help_path, params={"id": hit["id"]}).json()
        assert after["manuals"] == 1 and [p["page"] for p in after["passages"]] == [2] and "verhält" in after["passages"][0]["text"]
        assert product_client.get(help_path, params={"id": "unknown"}).status_code == 422
    finally:
        assert product_client.delete(manual_path, headers=ORIGIN).status_code == 200
    assert product_client.get(help_path, params={"id": hit["id"]}).json()["manuals"] == 0


def test_the_parameter_search_answers_as_contracted_with_hits_hidden_rows_and_groups(product_client: TestClient) -> None:
    response = _search(product_client)
    _assert_as_contracted(response, "parameters.search")
    body = response.json()
    assert body["groups"] and body["hidden"] > 0 and body["hits"] and body["total"] >= len(body["hits"])
    everything = _search(product_client, relevant="false", changed="false", q="").json()
    assert everything["truncated"] is True and len(everything["hits"]) == 200 and everything["hidden"] == 0
    assert validate_shape(ENDPOINTS["parameters.search"]["response"], everything) == []
    assert body["notes"] == [] and "changed_total" not in body
    named = _search(product_client, q="Channel mode").json()
    assert named["hits"] and {hit["source"] for hit in named["hits"]} <= {"entwurf", "gerät", "standard"}


def test_the_parameter_search_response_has_notes_and_no_changed_total() -> None:
    response = ENDPOINTS["parameters.search"]["response"]["object"]
    assert "changed_total" not in response
    assert "notes" in response


def test_the_parameter_search_group_parameter_filters_the_hits_and_keeps_the_tree(product_client: TestClient) -> None:
    everything = _search(product_client, relevant="false").json()
    first = everything["groups"][0]["path_ids"][0]
    late = next(g for g in everything["groups"] if g["path_ids"][0] not in {hit["path_ids"][0] for hit in everything["hits"]})
    for group in ([first], late["path_ids"]):
        response = _search(product_client, relevant="false", group=group)
        _assert_as_contracted(response, "parameters.search")
        body = response.json()
        assert body["hits"] and all(hit["path_ids"][:len(group)] == group for hit in body["hits"])
        assert body["groups"] == everything["groups"]
    assert _search(product_client, group="Gibt es nicht").json()["hits"] == []
    assert _search(product_client, relevant="false", group=late["path"]).json()["hits"] == []  # a text path is no key
    assert set(ENDPOINTS["parameters.search"]["errors"]) == {"404", "409", "422"}


def test_the_parameter_search_refuses_a_bad_request_with_one_of_the_contracted_error_forms(product_client: TestClient) -> None:
    unknown = product_client.get("/api/devices/" + "0" * 32 + "/parameters/search", headers=ORIGIN)
    assert unknown.status_code == 404 and _declared_form("parameters.search", unknown) == ["text"]
    too_long = _search(product_client, q="a" * 81)
    assert too_long.status_code == 422 and _declared_form("parameters.search", too_long) == ["text"]
    wrong_flag = _search(product_client, relevant="maybe")
    assert wrong_flag.status_code == 422 and _declared_form("parameters.search", wrong_flag) == ["list"]
    programming = product_client.app.state.programming
    programming.busy = True
    try:
        running = _search(product_client)
    finally:
        programming.busy = False
    assert running.status_code == 409 and _declared_form("parameters.search", running) == ["text"]


LIGHT = ["M-0083_A-006E-43-AEDC_PB-22", "M-0083_A-006E-43-AEDC_PB-1"]  # "Channel selection › Light channel 1"
GENERAL = ["M-0083_A-006E-43-AEDC_PB-21"]  # "General setting"


def _entry_request(client: TestClient, name: str, **kwargs):
    entry = ENDPOINTS[name]
    return client.request(entry["method"], entry["path"].format(**entry.get("params", {})), headers=ORIGIN, **kwargs)


def test_the_intents_answer_as_contracted_with_and_without_a_driver(product_client: TestClient) -> None:
    found = _entry_request(product_client, "parameters.intents", params={"channel": LIGHT})
    _assert_as_contracted(found, "parameters.intents")
    assert found.json()["options"] and found.json()["parameter"]["label"]
    none = _entry_request(product_client, "parameters.intents", params={"channel": GENERAL})
    _assert_as_contracted(none, "parameters.intents")
    assert none.json()["options"] == [] and none.json()["parameter"] is None


def test_the_objects_of_a_channel_answer_as_contracted_and_an_empty_channel_has_none(product_client: TestClient) -> None:
    found = _entry_request(product_client, "parameters.objects", params={"channel": LIGHT})
    _assert_as_contracted(found, "parameters.objects")
    body = found.json()
    assert body["objects"] and all(o["label"] and isinstance(o["present"], bool) for o in body["objects"])
    assert [o["number"] for o in body["objects"]] == sorted(o["number"] for o in body["objects"])
    nothing = _entry_request(product_client, "parameters.objects", params={"channel": ["Gibt es nicht"]})
    _assert_as_contracted(nothing, "parameters.objects")
    assert nothing.json()["objects"] == []
    assert _entry_request(product_client, "parameters.objects").json()["objects"] == []


def test_the_objects_route_refuses_like_the_other_parameter_routes(product_client: TestClient) -> None:
    unknown = product_client.get("/api/devices/" + "0" * 32 + "/parameters/objects", params={"channel": LIGHT}, headers=ORIGIN)
    assert unknown.status_code == 404 and _declared_form("parameters.objects", unknown) == ["text"]
    too_long = _entry_request(product_client, "parameters.objects", params={"channel": ["x"] * 11})
    assert too_long.status_code == 422 and _declared_form("parameters.objects", too_long) == ["text"]


@pytest.mark.parametrize("name", ["parameters.intent", "parameters.copy"])
def test_the_contract_example_requests_of_the_proposals_work(product_client: TestClient, name: str) -> None:
    response = _entry_request(product_client, name, json=ENDPOINTS[name]["example_request"])
    _assert_as_contracted(response, name)
    assert product_client.get(ENDPOINTS["configuration.get"]["path"].format(**ENDPOINTS["configuration.get"]["params"])).json()["proposals"] == {}


def test_the_intent_proposal_of_the_example_changes_one_parameter(product_client: TestClient) -> None:
    body = _entry_request(product_client, "parameters.intent", json=ENDPOINTS["parameters.intent"]["example_request"]).json()
    assert body["values"] == ENDPOINTS["parameters.intent"]["example"]["values"] and len(body["changes"]) == 1


def test_the_configuration_draft_round_trip_answers_as_contracted(product_client: TestClient) -> None:
    got = _entry_request(product_client, "configuration.get")
    _assert_as_contracted(got, "configuration.get")
    body = {**ENDPOINTS["configuration.put"]["example_request"], "fingerprint": got.json()["fingerprint"]}
    assert validate_shape(ENDPOINTS["configuration.put"]["request"], body) == []
    try:
        saved = _entry_request(product_client, "configuration.put", json=body)
        _assert_as_contracted(saved, "configuration.put")
        assert _entry_request(product_client, "configuration.get").json()["proposals"] == body["parameters"]
    finally:
        assert product_client.delete("/api/configuration-draft/" + ENDPOINTS["configuration.put"]["params"]["address"], headers=ORIGIN).status_code == 204


def test_the_proposal_and_draft_routes_refuse_with_the_contracted_error_forms(product_client: TestClient) -> None:
    no_channel = _entry_request(product_client, "parameters.intents")
    assert no_channel.status_code == 422 and _declared_form("parameters.intents", no_channel) == ["text"]
    not_offered = _entry_request(product_client, "parameters.intent", json={"channel": LIGHT, "parameter_id": "x", "value": "1"})
    assert not_offered.status_code == 422 and _declared_form("parameters.intent", not_offered) == ["text"]
    malformed = _entry_request(product_client, "parameters.copy", json={"source": LIGHT})
    assert malformed.status_code == 422 and _declared_form("parameters.copy", malformed) == ["list"]
    stale = _entry_request(product_client, "configuration.put", json=ENDPOINTS["configuration.put"]["example_request"])
    assert stale.status_code == 422 and _declared_form("configuration.put", stale) == ["text"]
    unknown = product_client.get("/api/devices/" + "0" * 32 + "/configuration")
    assert unknown.status_code == 404 and _declared_form("configuration.get", unknown) == ["text"]
    programming = product_client.app.state.programming
    programming.busy = True
    try:
        running = [_entry_request(product_client, name, json=ENDPOINTS[name]["example_request"]) for name in ("parameters.copy", "configuration.put")]
    finally:
        programming.busy = False
    assert [(r.status_code, _declared_form(n, r)) for r, n in zip(running, ("parameters.copy", "configuration.put"))] == [(409, ["text"])] * 2


def test_a_proposal_names_the_configuration_state_it_was_computed_on(product_client: TestClient) -> None:
    got = _entry_request(product_client, "configuration.get").json()
    for name in ("parameters.intent", "parameters.copy"):
        body = _entry_request(product_client, name, json=ENDPOINTS[name]["example_request"]).json()
        assert body["fingerprint"] == got["fingerprint"]
        assert body["draft"] == {"parameters": got["proposals"], "download_options": got["download_options"]}


def test_configuration_get_reports_the_age_of_the_reading_as_contracted(product_client: TestClient) -> None:
    body = _entry_request(product_client, "configuration.get").json()
    assert validate_shape(ENDPOINTS["configuration.get"]["response"], body) == []
    assert body["reading_age"]["state"] == "stale" and body["reading_age"]["transfer_allowed"] is False
    assert "reading_age" in ENDPOINTS["configuration.get"]["response"]["object"]


def test_reading_the_configuration_without_a_bus_is_a_409_text_and_writes_nothing(product_client: TestClient) -> None:
    response = _entry_request(product_client, "configuration.read", json=ENDPOINTS["configuration.read"]["example_request"])
    assert response.status_code == 409 and _declared_form("configuration.read", response) == ["text"]
    malformed = _entry_request(product_client, "configuration.read", json={})
    assert malformed.status_code == 422 and _declared_form("configuration.read", malformed) == ["list"]


def test_the_transfer_view_reads_the_configuration_drafts_the_preview_and_the_capabilities_as_contracted(product_client: TestClient) -> None:
    got = _entry_request(product_client, "configuration.get").json()
    led = "M-0083_A-006E-43-AEDC_P-63_R-1172"  # the one parameter of this fixture with a memory mapping, so that a job can be reviewed
    body = {**ENDPOINTS["configuration.put"]["example_request"], "fingerprint": got["fingerprint"], "parameters": {led: "192"}}
    try:
        assert _entry_request(product_client, "configuration.put", json=body).status_code == 200
        listed = _entry_request(product_client, "configuration-draft.list")
        _assert_as_contracted(listed, "configuration-draft.list")
        row = listed.json()[0]
        assert row["device"] == ENDPOINTS["configuration.put"]["params"]["address"] and row["plan"]["edits"] and row["proposals"] == body["parameters"]
        summary = _entry_request(product_client, "configuration-draft.summary")
        _assert_as_contracted(summary, "configuration-draft.summary")
        assert [(item["device"], item["edits"]) for item in summary.json()] == [(row["device"], len(row["plan"]["edits"]))]
        preview = _entry_request(product_client, "programming.preview", json={"fingerprint": got["fingerprint"], "parameters": body["parameters"], "mode": "simulation"})
        _assert_as_contracted(preview, "programming.preview")
        assert preview.json()["changes"] and preview.json()["address"]
        _assert_as_contracted(_entry_request(product_client, "programming.capabilities"), "programming.capabilities")
    finally:
        assert _entry_request(product_client, "configuration-draft.remove").status_code == 204
    assert _entry_request(product_client, "configuration-draft.list").json() == []
    assert _entry_request(product_client, "configuration-draft.summary").json() == []


def test_the_download_plan_is_never_executable_and_a_dry_run_without_a_bus_is_a_409_text(client: TestClient) -> None:  # noqa: F811
    plan = _send(client, ENDPOINTS["draft.download-plan"], {})
    _assert_as_contracted(plan, "draft.download-plan")
    assert plan.json()["download_ready"] is False and plan.json()["blockers"]
    assert add_function(client).status_code == 201
    dry = _send(client, ENDPOINTS["draft.dry-run"], {})
    assert dry.status_code == 409 and _declared_form("draft.dry-run", dry) == ["text"]


def test_the_logic_simulation_answers_as_contracted_with_steps_reactions_and_a_stored_case(client: TestClient) -> None:  # noqa: F811
    run = _send(client, ENDPOINTS["logic-sim.run"], {})
    _assert_as_contracted(run, "logic-sim.run")
    assert run.json()["reactions"] and run.json()["steps"][0]["t"] == 0
    _assert_as_contracted(_send(client, ENDPOINTS["logic-sim.cases.put"], ENDPOINTS["logic-sim.cases.put"]["params"]), "logic-sim.cases.put")
    listed = _send(client, ENDPOINTS["logic-sim.cases.list"], {})
    _assert_as_contracted(listed, "logic-sim.cases.list")
    assert listed.json()[0]["result"] == {"status": "passed", "detail": "1 von 1 Erwartungen erfüllt"}
    found = client.get("/api/logic-sim/senders", params={"q": "switch"}, headers=ORIGIN)
    assert validate_shape(ENDPOINTS["logic-sim.senders"]["response"], found.json()) == [] and found.json()["items"]


def test_the_logic_simulation_refuses_with_the_contracted_error_forms(client: TestClient) -> None:  # noqa: F811
    cases = ENDPOINTS["logic-sim.cases.put"]
    bad_stimulus = client.post("/api/logic-sim/run", json={"sender_object_id": "x/O-1", "value": "Ein"}, headers=ORIGIN)
    assert bad_stimulus.status_code == 422 and _declared_form("logic-sim.run", bad_stimulus) == ["text"]
    malformed = client.post("/api/logic-sim/run", json={}, headers=ORIGIN)
    assert malformed.status_code == 422 and _declared_form("logic-sim.run", malformed) == ["list"]
    invalid = client.put("/api/logic-sim/cases/not-hex", json=cases["example_request"], headers=ORIGIN)
    assert invalid.status_code == 422 and _declared_form("logic-sim.cases.put", invalid) == ["text"]
    unknown = client.delete("/api/logic-sim/cases/" + "f" * 32, headers=ORIGIN)
    assert unknown.status_code == 404 and _declared_form("logic-sim.cases.delete", unknown) == ["text"]
    too_long = client.get("/api/logic-sim/senders", params={"q": "a" * 81}, headers=ORIGIN)
    assert too_long.status_code == 422 and _declared_form("logic-sim.senders", too_long) == ["text"]
    for space in ("R-99", "x" * 201):
        unknown_room = client.get("/api/logic-sim/senders", params={"space": space}, headers=ORIGIN)
        assert unknown_room.status_code == 422 and unknown_room.json()["detail"] == "Raum oder Bereich nicht gefunden."


def test_the_senders_of_one_room_answer_as_contracted(client: TestClient) -> None:  # noqa: F811
    kitchen = client.get("/api/logic-sim/senders", params={"space": "R-1"}, headers=ORIGIN)
    _assert_as_contracted(kitchen, "logic-sim.senders")
    assert kitchen.json()["items"]
    assert client.get("/api/logic-sim/senders", params={"space": "R-2"}, headers=ORIGIN).json() == {"items": [], "total": 0}


def test_the_logic_simulation_request_shapes_match_the_backend_models() -> None:
    from knxplain.web.app import LogicCaseRequest, LogicStimulusRequest
    _assert_shape_matches_model(ENDPOINTS["logic-sim.run"]["request"], LogicStimulusRequest, "logic-sim.run")
    _assert_shape_matches_model(ENDPOINTS["logic-sim.cases.put"]["request"], LogicCaseRequest, "logic-sim.cases.put")


def test_an_unknown_job_is_a_404_text(client: TestClient) -> None:  # noqa: F811
    response = client.get("/api/programming/" + "0" * 32, headers=ORIGIN)
    assert response.status_code == 404 and _declared_form("programming.status", response) == ["text"]


def test_a_retained_draft_that_needs_review_shows_as_pending_in_configuration_get(tmp_path: Path) -> None:
    """The view must not save over it: `describe` returns no proposals for such an entry, a save would replace it."""
    from programming.test_programming import setup
    device = ENDPOINTS["configuration.get"]["params"]["address"]
    entry = {"fingerprint": "0" * 64, "parameters": {"M-0083_A-006E-43-AEDC_P-138_R-256": "0"}, "review_required": True}
    (tmp_path / "configuration-draft.json").write_text(json.dumps({"format": "knxplain-configuration-draft", "version": 2, "devices": {device: entry}}))
    app, _ = setup(tmp_path)
    with TestClient(app) as test_client:
        response = _entry_request(test_client, "configuration.get")
    _assert_as_contracted(response, "configuration.get")
    assert response.json()["pending_address_proposal"] and response.json()["proposals"] == {}


def test_the_proposal_request_shapes_match_the_backend_models() -> None:
    from knxplain.web.app import ChannelCopyRequest, ChannelIntentRequest, ConfigurationRequest
    for name, model in {"parameters.intent": ChannelIntentRequest, "parameters.copy": ChannelCopyRequest, "configuration.put": ConfigurationRequest}.items():
        _assert_shape_matches_model(ENDPOINTS[name]["request"], model, name)


def test_the_room_template_list_after_an_application_has_applied_units_so_that_their_shape_is_really_checked(client: TestClient) -> None:  # noqa: F811
    params = {"template_id": _room_template_id(client)}
    assert _reviewed_commit(client, "draft.room-templates.add", "room-templates.preview", params, params).status_code == 201
    body = client.get(ENDPOINTS["room-templates.list"]["path"], headers=ORIGIN).json()
    assert body[0]["applications"] == 1 and body[0]["applied"]  # Bad (R-2) has no devices: a conflict, left out
    assert validate_shape(ENDPOINTS["room-templates.list"]["response"], body) == []


def test_the_room_template_commit_refuses_with_the_contracted_error_forms(client: TestClient) -> None:  # noqa: F811
    name, template_id = "draft.room-templates.add", _room_template_id(client)
    path = ENDPOINTS[name]["path"]
    objects = client.post(f"/api/room-templates/{template_id}/preview", json={"room_ids": ["R-1"]}, headers=ORIGIN).json()["bindings"]
    stale = client.post(path, json={"template_id": template_id, "room_ids": ["R-1"], "bindings": objects, "preview_token": "0" * 64}, headers=ORIGIN)
    assert stale.status_code == 409 and _declared_form(name, stale) == ["text"]
    unknown = client.post(path, json={"template_id": "f" * 32, "room_ids": ["R-1"], "preview_token": "0" * 64}, headers=ORIGIN)
    assert unknown.status_code == 404 and _declared_form(name, unknown) == ["text"]
    preview = client.post(f"/api/room-templates/{template_id}/preview", json={"room_ids": ["R-2"]}, headers=ORIGIN).json()
    assert preview["conflicts"] and preview["functions"] == 0  # Bad has no devices, so no free objects
    refused = client.post(path, json={"template_id": template_id, "room_ids": ["R-2"], "preview_token": preview["preview_token"]}, headers=ORIGIN)
    assert refused.status_code == 422 and _declared_form(name, refused) == ["preview"]
    too_many = client.post(path, json={"template_id": template_id, "room_ids": [str(i) for i in range(201)], "preview_token": "0" * 64}, headers=ORIGIN)
    assert too_many.status_code == 422 and _declared_form(name, too_many) == ["text"]
    unknown_room = client.post(f"/api/room-templates/{template_id}/preview", json={"room_ids": ["X-1"]}, headers=ORIGIN)
    assert unknown_room.status_code == 422 and unknown_room.json()["detail"] == "Unbekannter Raum: X-1"
    assert _declared_form("room-templates.preview", unknown_room) == ["text"]
    malformed = client.post(path, json={"template_id": template_id}, headers=ORIGIN)
    assert malformed.status_code == 422 and _declared_form(name, malformed) == ["list"]


def test_the_room_template_editor_refuses_with_the_contracted_error_forms(client: TestClient) -> None:  # noqa: F811
    template_id = _room_template_id(client)
    path = ENDPOINTS["room-templates.update"]["path"].format(template_id=template_id)
    stale = client.patch(path, json={**ENDPOINTS["room-templates.update"]["example_request"], "version": 9}, headers=ORIGIN)
    assert stale.status_code == 409 and _declared_form("room-templates.update", stale) == ["text"]
    long_name = client.post(ENDPOINTS["room-templates.create"]["path"], json={"name": "x" * 61, "functions": []}, headers=ORIGIN)
    assert long_name.status_code == 422 and _declared_form("room-templates.create", long_name) == ["text"]
    gone = client.request("DELETE", path.replace(template_id, "f" * 32), json={"version": 1}, headers=ORIGIN)
    assert gone.status_code == 404 and _declared_form("room-templates.delete", gone) == ["text"]
    unknown = client.post(ENDPOINTS["functions.duplicate.preview"]["path"].format(function_id="0" * 32), json={"room_ids": ["R-1"]}, headers=ORIGIN)
    assert unknown.status_code == 404 and _declared_form("functions.duplicate.preview", unknown) == ["text"]


def test_the_room_template_request_shapes_match_the_backend_models() -> None:
    from knxplain.web.app import (FunctionDuplicateCommitRequest, FunctionDuplicateRequest, RoomTemplateApplyRequest,
                                  RoomTemplateCommitRequest, RoomTemplateDeleteRequest, RoomTemplateFunctionRequest,
                                  RoomTemplateRequest, RoomTemplateUpdateRequest)
    models = {"room-templates.create": RoomTemplateRequest, "room-templates.update": RoomTemplateUpdateRequest,
              "room-templates.delete": RoomTemplateDeleteRequest, "room-templates.preview": RoomTemplateApplyRequest,
              "draft.room-templates.add": RoomTemplateCommitRequest, "functions.duplicate.preview": FunctionDuplicateRequest,
              "draft.function-duplicates.add": FunctionDuplicateCommitRequest}
    for name, model in models.items():
        _assert_shape_matches_model(ENDPOINTS[name]["request"], model, name)
    for name in ("room-templates.create", "room-templates.update"):
        _assert_shape_matches_model(ENDPOINTS[name]["request"]["object"]["functions"]["array"], RoomTemplateFunctionRequest, name)


def test_the_launcher_errors_are_texts_or_lists(server: TestClient) -> None:  # noqa: F811
    unknown = server.post("/api/projects/nix/open", headers=ORIGIN)
    no_project = server.get("/api/devices")
    invalid = server.post("/api/projects", json={}, headers=ORIGIN)
    assert [unknown.status_code, no_project.status_code, invalid.status_code] == [404, 409, 422]
    assert validate_shape(CONTRACT["errors"]["text"], unknown.json()) == []
    assert validate_shape(CONTRACT["errors"]["text"], no_project.json()) == []
    assert validate_shape(CONTRACT["errors"]["list"], invalid.json()) == []


# --- coverage: every API path that frontend code uses is in the contract --------------------------------------------

LITERAL = re.compile(r"""["'`](/api/[^"'`\s?#]*)""")
# Views call the API as Api.request("name") (also root.Api.request) or through its alias Kit.api / kit.api (also window.Kit.api).
# A local alias such as `const api = Kit.api` would not be seen: do not write one.
REQUEST_NAME = re.compile(r"""\b(?:Api\.request|[Kk]it\.api)\(\s*["']([\w.-]+)["']""")


def _template(path: str) -> str:
    return re.sub(r"\$?\{[^}]*\}", "{}", path)


def uncovered(sources: dict[str, str], endpoints: dict) -> list[str]:
    """API paths and request names in the frontend sources (virtual.js excluded) that the contract does not know."""
    known = {_template(e["path"]) for e in endpoints.values()}
    found = []
    for file, text in sorted(sources.items()):
        if file in NOT_PROJECT_API:
            continue
        found += [f"{file}: {path}" for path in map(_template, LITERAL.findall(text)) if path not in known]
        found += [f"{file}: api call {name!r}" for name in REQUEST_NAME.findall(text) if name not in endpoints]
    return found


def _sources() -> dict[str, str]:
    return {path.name: path.read_text(encoding="utf-8") for path in sorted(STATIC.glob("*.js"))}


def test_the_frontend_uses_only_contracted_paths_and_names() -> None:
    assert uncovered(_sources(), ENDPOINTS) == []


def test_the_frontend_sources_are_really_scanned() -> None:
    sources = _sources()
    assert {"app.js", "landing.js", "api.js", "virtual.js"} <= set(sources)
    used = {name for text in sources.values() for name in REQUEST_NAME.findall(text)}
    assert {"project.get", "draft.list", "projects.list"} <= used
    # the Kit.api route of the views is scanned too: the matrix view files and the palette name their endpoints this way
    by_file = {file: set(REQUEST_NAME.findall(text)) for file, text in sources.items()}
    assert {"matrix.get", "connections.preview", "draft.connections.add", "project.get"} <= by_file["matrix-view.js"]
    assert {"project.get", "devices.list", "functions.list"} <= by_file["palette.js"]
    # focus-view.js also names the duplicate flow, templates-view.js every call of the room template view
    assert {"focus.get", "connections.preview", "draft.connections.add", "project.get", "functions.catalog", "functions.duplicate.preview",
            "draft.function-duplicates.add"} <= by_file["focus-view.js"]
    assert {"room-templates.list", "room-templates.create", "room-templates.update", "room-templates.delete", "room-templates.preview",
            "draft.room-templates.add", "functions.catalog", "project.get"} <= by_file["templates-view.js"]
    # the parameter views compute proposals and store only the configuration draft: never a programming or execute call
    assert by_file["parameters-view.js"] and by_file["parameters-actions-view.js"]
    assert not any("programming" in name or "execute" in name for name in by_file["parameters-actions-view.js"] | by_file["parameters-view.js"])
    # trades-view.js manages the Gewerke (function groups with their entries); the palette reads function units, not the groups
    assert "function-groups.list" in by_file["trades-view.js"] and "function-groups.list" not in by_file["palette.js"]


def test_a_new_path_or_name_turns_the_coverage_red() -> None:
    sources = {"new.js": 'fetch("/api/brand-new"); fetch(`/api/devices/${id}/other`); Api.request("brand.new");',
               "virtual.js": 'fetch("/api/virtual/read")',
               "ok.js": 'fetch(`/api/projects/${encodeURIComponent(slug)}/open`); Api.request("status");'}
    assert uncovered(sources, ENDPOINTS) == ["new.js: /api/brand-new", "new.js: /api/devices/{}/other", "new.js: api call 'brand.new'"]


@pytest.mark.parametrize("call", ['Kit.api("unknown.name")', 'kit.api( "unknown.name", {params: {}})', "window.Kit.api('unknown.name')",
                                  'root.Api.request("unknown.name")', 'root.Kit.api("unknown.name")'])
def test_an_unknown_name_in_any_api_call_form_turns_the_coverage_red(call: str) -> None:
    assert uncovered({"view.js": f"await {call};"}, ENDPOINTS) == ["view.js: api call 'unknown.name'"]


def test_a_name_with_a_hyphen_is_scanned_too() -> None:
    """`room-templates.*` and `draft.function-duplicates.add` contain a hyphen: they must not slip past the scan."""
    sources = {"view.js": 'await kit.api("room-templates.unknown"); await Kit.api("draft.function-duplicates.nope");'}
    assert uncovered(sources, ENDPOINTS) == ["view.js: api call 'room-templates.unknown'", "view.js: api call 'draft.function-duplicates.nope'"]
    assert uncovered({"view.js": 'await kit.api("room-templates.list");'}, ENDPOINTS) == []


@pytest.mark.parametrize("call", ['Kit.api("matrix.get", {params})', 'kit.api("connections.preview", {body})', "root.Kit.api('project.get')"])
def test_a_known_name_in_a_kit_api_call_stays_green(call: str) -> None:
    assert uncovered({"view.js": f"await {call};"}, ENDPOINTS) == []


def test_the_launcher_serves_what_the_project_list_page_loads(server: TestClient) -> None:  # noqa: F811
    assert isinstance(server.app_under_test, Launcher)
    for path in ("/api.js", "/api-contract.json"):
        assert server.get(path).status_code == 200, path


# --- the address jobs with real data (simulation and an injected fake gateway, no network) --------------------------

def _address_post(test_client: TestClient, name: str, params: dict, body: dict | None = None):
    entry = ENDPOINTS[name]
    if body is not None:
        assert validate_shape(entry["request"], body) == [], name
    return test_client.post(entry["path"].format(**params), headers=ORIGIN, **({"json": body} if body is not None else {}))


def _approval(review: dict) -> dict:
    return {"review_token": review["review_token"], "approval_digest": review["approval_digest"], "confirmed": True,
            "accept": list(review.get("acceptance_required", []))}


@pytest.mark.e2e
def test_the_address_flow_of_a_device_answers_as_contracted(tmp_path: Path) -> None:
    from projects.test_address_commissioning import setup
    _, app, _, _ = setup(tmp_path)
    device = ENDPOINTS["address.preview"]["params"]
    with TestClient(app) as test_client:
        _assert_as_contracted(test_client.get(ENDPOINTS["address.capabilities"]["path"]), "address.capabilities")
        preview = _address_post(test_client, "address.preview", device, {"target_address": "1.1.50", "mode": "simulation"})
        _assert_as_contracted(preview, "address.preview")
        done = _address_post(test_client, "address.execute", device, _approval(preview.json()))
        _assert_as_contracted(done, "address.execute")
        assert done.json()["simulated"] is True and done.json()["project_preview"]["address"] == "1.1.50"


@pytest.mark.e2e
def test_the_address_flow_of_a_coupler_answers_as_contracted(tmp_path: Path) -> None:
    from projects.test_coupler_address_web import DEVICE, regression, setup
    _, plain = setup(tmp_path / "plain")
    with TestClient(plain) as test_client:
        preview = _address_post(test_client, "address.preview", {"address": DEVICE},
                                {"target_address": "1.1.0", "mode": "simulation", "tunnel_strategy": "keep", "path": "auto"})
        _assert_as_contracted(preview, "address.preview")
        assert preview.json()["network_impact"] and preview.json()["acceptance_required"]
    _, app, service, bus = regression(tmp_path / "regression")
    job_id = service.jobs()[0]["job_id"]
    bus.individual_address, bus.adapter = "1.1.241", None
    with TestClient(app) as test_client:
        listed = test_client.get(ENDPOINTS["address.capabilities"]["path"])
        _assert_as_contracted(listed, "address.capabilities")
        assert [job["status"] for job in listed.json()["pending_jobs"]] == ["forwarding_regression"]
        offer = _address_post(test_client, "address.rollback-preview", {"job_id": job_id}, {"mode": "real"})
        _assert_as_contracted(offer, "address.rollback-preview")
        assert offer.json()["rollback_of"] == job_id
        _assert_as_contracted(_address_post(test_client, "address.recover", {"job_id": job_id}), "address.recover")


def test_moving_a_function_into_another_area_answers_as_contracted(model, tmp_path: Path) -> None:  # noqa: F811
    from projects.test_custom_addresses import MOVE, saved_function_store

    from knxplain.web.app import create_app
    store, function_id = saved_function_store(model, tmp_path, second_floor=True)
    preview_entry, edit_entry = ENDPOINTS["functions.edit.preview"], ENDPOINTS["functions.edit"]
    with TestClient(create_app(store=store, gateway_ip=None, draft_path=tmp_path / "draft.json")) as test_client:
        assert validate_shape(preview_entry["request"], MOVE) == []
        preview = test_client.post(preview_entry["path"].format(function_id=function_id), json=MOVE, headers=ORIGIN)
        _assert_as_contracted(preview, "functions.edit.preview")
        move = preview.json()["address_move"]
        assert set(move) == {"from_area", "to_area", "roles", "devices"}
        assert all(set(row) == {"role", "label", "old", "new"} for row in move["roles"])
        assert all(set(device) == {"id", "name"} for device in move["devices"])
        body = {**MOVE, "preview_token": preview.json()["preview_token"], "confirmed_reservations": [], "confirmed_address_move": True}
        assert validate_shape(edit_entry["request"], body) == []
        _assert_as_contracted(test_client.patch(edit_entry["path"].format(function_id=function_id), json=body, headers=ORIGIN), "functions.edit")


def test_adding_product_data_answers_as_contracted(tmp_path: Path) -> None:
    import base64

    from fixture_data import current_project
    from web.test_product_data_routes import product_bytes

    from knxplain.projects.storage import ProjectStore
    from knxplain.web.app import create_app
    from knxplain.web.models import ProductFileRequest
    entry = ENDPOINTS["project.product-data.add"]
    _assert_shape_matches_model(entry["request"], ProductFileRequest, "project.product-data.add")
    store = ProjectStore.create(tmp_path / "project.json", current_project(), "Neu")
    with TestClient(create_app(store=store, gateway_ip=None, draft_path=tmp_path / "draft.json")) as test_client:
        body = {"filename": "mdt.knxprod", "content_base64": base64.b64encode(product_bytes()).decode()}
        assert validate_shape(entry["request"], body) == []
        _assert_as_contracted(test_client.post(entry["path"], json=body, headers=ORIGIN), "project.product-data.add")
        _assert_as_contracted(test_client.get(ENDPOINTS["project.product-data.list"]["path"], headers=ORIGIN), "project.product-data.list")
