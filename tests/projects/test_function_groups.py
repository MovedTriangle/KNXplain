"""Function groups describe editable trades and functions, independently of consumers."""
import copy
import re

import pytest
from fastapi.testclient import TestClient

from knxplain.projects.function_groups import default_function_groups, group_catalog
from knxplain.projects.catalog import create_project
from knxplain.projects.model import ProjectModel
from knxplain.projects.storage import ProjectStore
from knxplain.web.app import create_app

ROWS = [
    {"name": "Schalten", "dpt": "1.001"},
    {"name": "Dimmen", "dpt": "3.007"},
    {"name": "Status", "dpt": "1.001"},
]
CREATE = {"name": "Außenbeleuchtung", "main_group": 12, "entries": ROWS}


@pytest.fixture
def group_client(model, tmp_path):
    store = ProjectStore.create(tmp_path / "project.json", model.project_data(), "Funktionsgruppen")
    historical = tmp_path / "device-readings" / "history" / "synthetic-reading.json"
    historical.parent.mkdir(parents=True)
    historical.write_bytes(b'{"origin":"synthetic-test-only","unchanged":true}\n')
    with TestClient(create_app(store=store, gateway_ip=None, draft_path=tmp_path / "draft.json")) as client:
        yield client, store


def create(client, **changes):
    response = client.post("/api/function-groups", json={**copy.deepcopy(CREATE), **changes})
    assert response.status_code == 201, response.text
    return response.json()["group"]


def current(client, identifier):
    return next(group for group in client.get("/api/function-groups").json() if group["id"] == identifier)


def payload(group, **changes):
    return {"name": group["name"], "main_group": group["main_group"],
            "entries": copy.deepcopy(group["entries"]), "expected": group["fingerprint"], **changes}


def files(folder):
    return {str(path.relative_to(folder)): path.read_bytes() for path in folder.rglob("*") if path.is_file()}


def test_default_catalog_is_stable_and_has_no_consumer_assignment():
    first = default_function_groups()
    assert first == default_function_groups()
    assert len(first) == 12
    assert {group["main_group"] for group in first.values()} == set(range(12))
    assert all(re.fullmatch(r"[0-9a-f]{32}", identifier) and group["id"] == identifier for identifier, group in first.items())
    light = next(group for group in first.values() if group["main_group"] == 1)
    assert light["name"] == "Beleuchtung"
    assert any("Schalten" in row["name"] for row in light["entries"])
    assert any("Dimm" in row["name"] for row in light["entries"])
    assert any("status" in row["name"].casefold() or "rückmeldung" in row["name"].casefold() for row in light["entries"])
    assert all(not ({"room_id", "device_id", "area_id", "bindings", "address"} & set(row))
               for group in first.values() for row in group["entries"])


def test_air_weather_energy_and_alarm_defaults_are_in_their_existing_or_new_groups():
    groups = {group["main_group"]: group for group in default_function_groups().values()}
    assert [groups[main]["name"] for main in [6, 7, 10, 11]] == ["Wetter", "Energie", "Raumluftqualität", "Stör- und Alarmmeldung"]


@pytest.mark.parametrize("main, dpts", [
    (6, {"9.005", "1.002", "9.004", "9.001"}),
    (7, {"14.056", "13.010", "14.019", "14.027"}),
    (10, {"9.008", "5.001", "1.002"}),
    (11, {"1.005", "1.011", "1.016"}),
])
def test_the_default_entries_of_a_group_carry_their_datapoint_types(main, dpts):
    groups = {group["main_group"]: group for group in default_function_groups().values()}
    assert {entry["dpt"] for entry in groups[main]["entries"]} == dpts


def test_default_entry_ids_are_unique_across_all_groups():
    ids = [entry["id"] for group in default_function_groups().values() for entry in group["entries"]]
    assert len(set(ids)) == len(ids)


@pytest.mark.parametrize("value", ["absent", None])
def test_absent_or_null_function_groups_use_defaults_instead_of_consumer_units(model, value):
    raw = model.project_data()
    if value == "absent":
        raw.pop("function_groups", None)
    else:
        raw["function_groups"] = None
    catalog = group_catalog(raw)
    assert len(catalog) == 12 and all(group["fingerprint"] for group in catalog)
    assert len({group["main_group"] for group in catalog}) == 12


def test_explicit_empty_catalog_stays_empty_after_saving_and_reloading(model, tmp_path):
    raw = model.project_data()
    raw["function_groups"] = {}
    assert group_catalog(raw) == []
    store = ProjectStore.create(tmp_path / "project.json", raw, "Leerer Katalog")
    loaded = ProjectStore.open(store.path)
    assert loaded.data["function_groups"] == {}
    with TestClient(create_app(store=loaded, gateway_ip=None)) as client:
        assert client.get("/api/function-groups").json() == []


def test_new_project_seeds_definitions_without_creating_consumers_or_addresses(tmp_path):
    root = tmp_path / "projects"
    slug = create_project(root, "Neues Haus")
    store = ProjectStore.open(root / slug / "project.json")
    assert store.data["function_groups"] == default_function_groups()
    assert store.data["devices"] == {} and store.data["communication_objects"] == {}
    assert store.data["group_addresses"] == {} and store.data["locations"] == {}
    assert store.data.get("function_units", {}) == {}


def test_get_groups_is_readonly_and_returns_edit_fingerprints(group_client):
    client, store = group_client
    before = files(store.folder)
    groups = client.get("/api/function-groups").json()
    assert len(groups) == 12 and all(group["fingerprint"] for group in groups)
    assert files(store.folder) == before


def test_create_multiple_rows_atomically_generates_stable_ids_and_roundtrips(group_client):
    client, store = group_client
    original = copy.deepcopy(store.data)
    history = len(store.meta["history"])
    created = create(client)
    group = current(client, created["id"])
    assert re.fullmatch(r"[0-9a-f]{32}", group["id"])
    assert len(group["entries"]) == 3
    ids = [entry["id"] for entry in group["entries"]]
    assert len(set(ids)) == 3 and all(re.fullmatch(r"[0-9a-f]{32}", identifier) for identifier in ids)
    assert [{"name": entry["name"], "dpt": entry["dpt"]} for entry in group["entries"]] == ROWS
    assert len(store.meta["history"]) == history + 1
    loaded = ProjectStore.open(store.path)
    assert loaded.data["function_groups"][group["id"]]["entries"] == group["entries"]
    assert loaded.data["group_addresses"] == original["group_addresses"]
    assert loaded.data["communication_objects"] == original["communication_objects"]
    assert loaded.data["locations"] == original["locations"]
    assert loaded.data.get("function_units", {}) == original.get("function_units", {})


def test_edit_can_rename_retype_append_and_remove_rows_in_one_save(group_client):
    client, store = group_client
    group = current(client, create(client)["id"])
    keep = group["entries"][0]
    request = payload(group, name="Außenfunktionen", entries=[
        {**keep, "name": "Freigeben", "dpt": "1.003"},
        {"name": "Helligkeit", "dpt": "5.001"},
    ])
    before_history = len(store.meta["history"])
    response = client.patch(f"/api/function-groups/{group['id']}", json=request)
    assert response.status_code == 200, response.text
    edited = current(client, group["id"])
    assert edited["name"] == "Außenfunktionen" and edited["fingerprint"] != group["fingerprint"]
    assert len(edited["entries"]) == 2
    assert edited["entries"][0] == {**keep, "name": "Freigeben", "dpt": "1.003"}
    assert edited["entries"][1]["id"] not in {entry["id"] for entry in group["entries"]}
    assert len(store.meta["history"]) == before_history + 1
    loaded = ProjectStore.open(store.path)
    assert loaded.data["function_groups"][group["id"]]["entries"] == edited["entries"]


def test_renaming_trade_syncs_main_range_label_without_modifying_bus_data(group_client):
    client, store = group_client
    group = next(group for group in client.get("/api/function-groups").json() if group["main_group"] == 1)
    original = copy.deepcopy(store.data)
    protected = {key: value for key, value in files(store.folder).items() if key.startswith(("device-readings/", "device-profiles/"))}
    response = client.patch(f"/api/function-groups/{group['id']}", json=payload(group, name="Licht und Lampen"))
    assert response.status_code == 200, response.text
    loaded = ProjectStore.open(store.path)
    assert loaded.data["group_ranges"]["1"]["name"] == "Licht und Lampen"
    for key in ("group_addresses", "communication_objects", "locations", "function_units"):
        assert loaded.data.get(key, {}) == original.get(key, {})
    assert {key: value for key, value in files(store.folder).items() if key in protected} == protected


def test_changing_definition_main_group_does_not_renumber_existing_addresses(group_client):
    client, store = group_client
    group = next(group for group in client.get("/api/function-groups").json() if group["main_group"] == 1)
    original = copy.deepcopy(store.data["group_addresses"])
    response = client.patch(f"/api/function-groups/{group['id']}", json=payload(group, main_group=12))
    assert response.status_code == 200, response.text
    assert current(client, group["id"])["main_group"] == 12
    assert ProjectStore.open(store.path).data["group_addresses"] == original


@pytest.mark.parametrize("rows", [
    [{"name": "Gültig", "dpt": "1.001"}, {"name": "", "dpt": "3.007"}],
    [{"name": "Gültig", "dpt": "1.001"}, {"name": "Unbekannt", "dpt": "9999.999"}],
    [{"name": "Gültig", "dpt": "1.001"}, {"name": "Ohne Untertyp", "dpt": "1"}],
])
def test_invalid_row_rejects_whole_create_without_files_backups_or_history(group_client, rows):
    client, store = group_client
    before = files(store.folder)
    history = copy.deepcopy(store.meta["history"])
    response = client.post("/api/function-groups", json={**CREATE, "entries": rows})
    assert response.status_code == 422, response.text
    assert files(store.folder) == before and store.meta["history"] == history
    assert len(client.get("/api/function-groups").json()) == 12


def test_invalid_edited_row_does_not_save_earlier_valid_row_changes(group_client):
    client, store = group_client
    group = current(client, create(client)["id"])
    before = files(store.folder)
    response = client.patch(f"/api/function-groups/{group['id']}", json=payload(group, entries=[
        {**group["entries"][0], "name": "Wäre geändert"},
        {**group["entries"][1], "dpt": "9999.999"},
    ]))
    assert response.status_code == 422
    assert files(store.folder) == before and current(client, group["id"]) == group


@pytest.mark.parametrize("main", [-1, 32, True, "10"])
def test_main_group_requires_an_actual_integer_within_knx_range(group_client, main):
    client, store = group_client
    before = store.path.read_bytes()
    response = client.post("/api/function-groups", json={**CREATE, "main_group": main})
    assert response.status_code == 422 and store.path.read_bytes() == before


def test_duplicate_main_group_is_rejected_for_create_and_edit(group_client):
    client, store = group_client
    group = current(client, create(client)["id"])
    before = files(store.folder)
    assert client.post("/api/function-groups", json={**CREATE, "name": "Doppelt"}).status_code == 422
    assert client.patch(f"/api/function-groups/{group['id']}", json=payload(group, main_group=1)).status_code == 422
    assert files(store.folder) == before


def test_duplicate_row_id_is_rejected_without_partial_update(group_client):
    client, store = group_client
    group = current(client, create(client)["id"])
    before = files(store.folder)
    first = group["entries"][0]
    response = client.patch(f"/api/function-groups/{group['id']}", json=payload(group, entries=[first, {**first, "name": "Anderer Name"}]))
    assert response.status_code == 422 and files(store.folder) == before


def test_row_identity_cannot_be_reused_from_another_function_group(group_client):
    client, store = group_client
    existing = next(group for group in client.get("/api/function-groups").json() if group["entries"])
    before = files(store.folder)
    response = client.post("/api/function-groups", json={**CREATE, "entries": [existing["entries"][0]]})
    assert response.status_code == 422 and files(store.folder) == before


def test_stale_group_edit_and_delete_are_conflicts_without_changes(group_client):
    client, store = group_client
    group = current(client, create(client)["id"])
    response = client.patch(f"/api/function-groups/{group['id']}", json=payload(group, name="Aktueller Name"))
    assert response.status_code == 200
    before = files(store.folder)
    assert client.patch(f"/api/function-groups/{group['id']}", json=payload(group, name="Veralteter Name")).status_code == 409
    assert client.request("DELETE", f"/api/function-groups/{group['id']}", json={"expected": group["fingerprint"]}).status_code == 409
    assert files(store.folder) == before


def test_group_delete_roundtrips_and_does_not_delete_existing_group_addresses(group_client):
    client, store = group_client
    group = next(group for group in client.get("/api/function-groups").json() if group["main_group"] == 1)
    original = copy.deepcopy(store.data)
    response = client.request("DELETE", f"/api/function-groups/{group['id']}", json={"expected": group["fingerprint"]})
    assert response.status_code == 200, response.text
    assert group["id"] not in {entry["id"] for entry in client.get("/api/function-groups").json()}
    loaded = ProjectStore.open(store.path)
    assert group["id"] not in loaded.data["function_groups"]
    for key in ("group_addresses", "communication_objects", "locations", "function_units"):
        assert loaded.data.get(key, {}) == original.get(key, {})


def test_deleting_last_definition_keeps_intentionally_empty_catalog_after_reload(model, tmp_path):
    raw = model.project_data()
    raw["function_groups"] = {}
    store = ProjectStore.create(tmp_path / "project.json", raw, "Eigene Definitionen")
    with TestClient(create_app(store=store, gateway_ip=None)) as client:
        group = current(client, create(client)["id"])
        response = client.request("DELETE", f"/api/function-groups/{group['id']}", json={"expected": group["fingerprint"]})
        assert response.status_code == 200
        assert client.get("/api/function-groups").json() == []
    assert ProjectStore.open(store.path).data["function_groups"] == {}


def test_group_writes_require_editable_project_and_same_origin(model, group_client):
    client, store = group_client
    before = store.path.read_bytes()
    assert client.post("/api/function-groups", json=CREATE, headers={"Origin": "https://foreign.example"}).status_code == 403
    assert store.path.read_bytes() == before
    with TestClient(create_app(model, gateway_ip=None)) as readonly:
        assert readonly.get("/api/function-groups").status_code == 200
        assert readonly.post("/api/function-groups", json=CREATE).status_code == 409


def test_definition_payload_has_no_device_or_room_fields(group_client):
    client, store = group_client
    before = store.path.read_bytes()
    response = client.post("/api/function-groups", json={**CREATE, "room_id": "R-1", "bindings": {}})
    assert response.status_code == 422 and store.path.read_bytes() == before


def test_deleted_or_unknown_group_does_not_mutate_project(group_client):
    client, store = group_client
    before = files(store.folder)
    identifier = "f" * 32
    assert client.patch(f"/api/function-groups/{identifier}", json={**CREATE, "expected": "0" * 64}).status_code == 404
    assert client.request("DELETE", f"/api/function-groups/{identifier}", json={"expected": "0" * 64}).status_code == 404
    assert files(store.folder) == before
