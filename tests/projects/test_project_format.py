import copy
import json
from pathlib import Path

import pytest
from conftest import RAW
from fastapi.testclient import TestClient

from knxplain.web.app import create_app
from knxplain.devices.facts import FACT_KEYS
from knxplain.projects.model import ProjectModel
from knxplain.projects.format import FORMAT, SCHEMA_VERSION, ProjectFormatError, decode_project, encode_project, json_schema, read_project
from knxplain.projects.storage import META_KEY, ProjectStore

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def raw_project() -> dict:
    raw = copy.deepcopy(RAW)
    raw[META_KEY] = {"schema_version": SCHEMA_VERSION, "name": "Haus", "created": "2026-01-01T00:00:00Z",
                     "modified": "2026-01-01T00:00:00Z", "sources": ["home.knxproj"], "history": [],
                     "settings": {}, "custom_metadata": {"a": 1}}
    raw["devices"]["c4a4fb45eb155d979b35a64a6572366f"] = {"name": "HomeAssistant", "hardware_name": "Dummy", "manufacturer_name": "Gira",
                                  "order_number": "Dummy", "communication_object_ids": []}
    raw["devices"]["2917dbd20f7b5633ba519ca8077600e1"]["adopted_from_device"] = {"application_number": 21, "application_version": 50}
    raw["future_import_field"] = {"unknown": [1, "ü"]}
    raw['devices']['c4a4fb45eb155d979b35a64a6572366f'].update(device_id='c4a4fb45eb155d979b35a64a6572366f', individual_address='0.0.240', profile_name='gira_dummy_c4a4fb45eb155d979b35a64a6572366f')
    return raw


def canonical(raw: dict) -> dict:
    result = copy.deepcopy(raw)
    for group in result["group_addresses"].values():
        group["communication_object_ids"].sort()
    return result


def test_the_document_has_its_envelope_and_holds_no_derived_data(raw_project: dict) -> None:
    document = encode_project(raw_project)
    assert document["format"] == FORMAT and document["schema_version"] == SCHEMA_VERSION
    assert "communication_objects" not in document and META_KEY not in document
    assert "communication_object_ids" not in document["group_addresses"]["1/1/1"]


def test_the_document_encodes_the_links_of_a_device_by_object_name(raw_project: dict) -> None:
    document = encode_project(raw_project)
    assert document["devices"]["2917dbd20f7b5633ba519ca8077600e1"]["links"] == {"O-1": ["1/1/1"]}


def test_the_document_leaves_the_facts_of_a_device_to_its_profile(raw_project: dict) -> None:
    document = encode_project(raw_project)
    # Facts and objects of a device belong to its profile and are not part of the project document.
    assert not {"manufacturer", "hardware", "order_number", "application", "objects"} & set(document["devices"]["2917dbd20f7b5633ba519ca8077600e1"])


def test_a_stored_project_reads_back_with_all_its_import_details(raw_project: dict, tmp_path: Path) -> None:
    expected = copy.deepcopy(raw_project)
    ProjectStore.create(tmp_path / "project.json", raw_project, "Haus")
    result = ProjectStore.open(tmp_path / "project.json").data
    result[META_KEY] = expected[META_KEY] = {}  # the store writes its own metadata
    assert canonical(result) == canonical(expected)


def test_storing_a_project_does_not_change_the_input(raw_project: dict, tmp_path: Path) -> None:
    ProjectStore.create(tmp_path / "project.json", raw_project, "Haus")
    assert raw_project[META_KEY]["schema_version"] == SCHEMA_VERSION


def test_the_dummy_device_is_kept_by_name_and_is_not_scannable_after_reloading(raw_project: dict, tmp_path: Path) -> None:
    ProjectStore.create(tmp_path / "project.json", raw_project, "Haus")
    model = ProjectModel(ProjectStore.open(tmp_path / "project.json").data)
    assert model.device_name('c4a4fb45eb155d979b35a64a6572366f') == "HomeAssistant"
    assert "c4a4fb45eb155d979b35a64a6572366f" not in model.scannable_devices()


@pytest.mark.parametrize(('case', 'expected'), [
    ('without_envelope', 'nicht unterstützt'),
    ('older', rf'älteren Version \(Schema 5\).*liest Schema {SCHEMA_VERSION}'),
    ('newer', rf'neueren Version \(Schema {SCHEMA_VERSION + 1}\).*liest Schema {SCHEMA_VERSION}'),
    ('unreadable', r"Unbekanntes Projektschema '6'"),
])
def test_another_project_schema_is_refused_by_name_and_the_file_stays_unchanged(raw_project, tmp_path, case, expected):
    from conftest import LEGACY_RAW
    from fixture_data import fixture_path
    documents = {'without_envelope': lambda: LEGACY_RAW,
                 'older': lambda: json.loads(fixture_path('projects/haus/project-v5.json').read_text()),
                 'newer': lambda: {**encode_project(raw_project), 'schema_version': SCHEMA_VERSION + 1},
                 'unreadable': lambda: {**encode_project(raw_project), 'schema_version': '6'}}
    path = tmp_path / 'project.json'
    path.write_text(json.dumps(documents[case]()))
    original = path.read_bytes()
    with pytest.raises(ProjectFormatError, match=expected):
        ProjectStore.open(path)
    assert path.read_bytes() == original


def test_function_group_defaults_do_not_change_an_absent_or_null_catalog(raw_project):
    from knxplain.projects.function_groups import group_catalog

    before = copy.deepcopy(raw_project)
    document = encode_project(raw_project)
    assert 'function_groups' not in document
    assert len(group_catalog(raw_project)) == 12
    assert raw_project == before

    document['function_groups'] = None
    decoded = decode_project(document)
    assert 'function_groups' not in decoded
    assert 'function_groups' not in encode_project(decoded)
    assert len(group_catalog(decoded)) == 12


def test_explicitly_empty_function_group_catalog_survives_storage(raw_project, tmp_path):
    from knxplain.projects.function_groups import group_catalog

    raw_project['function_groups'] = {}
    store = ProjectStore.create(tmp_path / 'project.json', raw_project, 'Leerer Katalog')
    assert json.loads(store.path.read_text())['function_groups'] == {}
    loaded = ProjectStore.open(store.path)
    assert loaded.data['function_groups'] == {}
    assert group_catalog(loaded.data) == []


def functional_group():
    return {'id': 'a' * 32, 'name': 'Beleuchtung', 'main_group': 1,
            'entries': [{'id': 'b' * 32, 'name': 'Schalten', 'dpt': '1.001'},
                        {'id': 'c' * 32, 'name': 'Status', 'dpt': '1.001'}]}


def test_function_group_entries_roundtrip_without_creating_addresses_or_links(raw_project, tmp_path):
    group = functional_group()
    raw_project['function_groups'] = {group['id']: group}
    before = encode_project(raw_project)
    store = ProjectStore.create(tmp_path / 'project.json', raw_project, 'Definitionen')
    loaded = ProjectStore.open(store.path)
    assert loaded.data['function_groups'] == raw_project['function_groups']
    after = encode_project(loaded.data)
    assert after['group_addresses'] == before['group_addresses']
    assert after['spaces'] == before['spaces']
    assert after['devices'] == before['devices']
    assert after['schema_version'] == 6


@pytest.mark.parametrize('mutate', [
    lambda groups: groups['a' * 32].update(main_group=32),
    lambda groups: groups['a' * 32].update(main_group=True),
    lambda groups: groups['a' * 32]['entries'][0].update(dpt='999.999'),
    lambda groups: groups['a' * 32]['entries'][1].update(id='b' * 32),
    lambda groups: groups.update({'d' * 32: {**functional_group(), 'id': 'd' * 32, 'entries': []}}),
    lambda groups: groups['a' * 32].update(id='e' * 32),
    lambda groups: groups['a' * 32].update(room_id='R-1'),
])
def test_invalid_function_group_definitions_are_rejected_before_storage(raw_project, mutate):
    group = functional_group()
    raw_project['function_groups'] = {group['id']: group}
    mutate(raw_project['function_groups'])
    with pytest.raises(ProjectFormatError):
        encode_project(raw_project)



@pytest.mark.parametrize("mutation, message", [
    (lambda d: d.update(format="other"), "Unbekanntes Projektformat"),
    (lambda d: d.update(schema_version=999), r"neueren Version \(Schema 999\)"),
    (lambda d: d.update(schema_version=True), "Unbekanntes Projektschema True"),
    (lambda d: d.update(schema_version="2"), "Unbekanntes Projektschema '2'"),
    (lambda d: d["devices"]["2917dbd20f7b5633ba519ca8077600e1"].update(objects={}), "Ungültige Projektstruktur"),
    (lambda d: d.update(unrecognized=True), "Ungültige Projektstruktur"),
    (lambda d: d["addressing"].update(scheme="another-scheme"), "Ungültige Projektstruktur"),
    (lambda d: d["addressing"].update(version=2), "Ungültige Projektstruktur"),
    (lambda d: d["addressing"]["areas"].update({"F-1": {"space_id": "F-1", "middle": 7}}), "Ungültige Projektstruktur"),
    (lambda d: d["devices"]["2917dbd20f7b5633ba519ca8077600e1"]["links"].update(bad="1/1/1"), "Ungültige Projektstruktur"),
    (lambda d: d["devices"]["2917dbd20f7b5633ba519ca8077600e1"]["links"]["O-1"].append("9/0/0"), "Unbekannte Gruppenadresse"),
    (lambda d: d["devices"]["2917dbd20f7b5633ba519ca8077600e1"]["links"]["O-1"].append("1/1/1"), "Doppelte Verknüpfung"),
    
    (lambda d: d["devices"]["2917dbd20f7b5633ba519ca8077600e1"].update(object_ids=[]), "Ungültige Projektstruktur"),
    (lambda d: d["devices"]["2917dbd20f7b5633ba519ca8077600e1"]["links"].update({"": ["1/1/1"]}), "Lokale Objekt-ID"),
    (lambda d: d["spaces"][0]["devices"].append("6441eb3d5f7d5e41877ea3c3765c461c"), "Raumzuordnung"),
    (lambda d: d["spaces"][0]["devices"].append("2917dbd20f7b5633ba519ca8077600e1"), "Raumzuordnung"),
    (lambda d: d["spaces"].append(copy.deepcopy(d["spaces"][0])), "Doppelter Raumname"),
    (lambda d: d["spaces"][0]["children"][0].update(id="B-1"), "Doppelte Raum-ID"),
    (lambda d: d.setdefault("extensions", {}).update(devices={}), "Erweiterungen"),
    (lambda d: d.setdefault("extensions", {}).update(addressing={}), "Erweiterungen"),
    (lambda d: d.setdefault("extensions", {}).update(function_units={}), "Erweiterungen"),
    (lambda d: d.setdefault("extensions", {}).update(function_groups={}), "Erweiterungen"),
    (lambda d: d["devices"]["2917dbd20f7b5633ba519ca8077600e1"].setdefault("extensions", {}).update(name="override"), "Erweiterungen"),
    (lambda d: d["metadata"].setdefault("extensions", {}).update(schema_version=999), "Erweiterungen"),
    (lambda d: d["group_addresses"]["1/1/1"].setdefault("extensions", {}).update(communication_object_ids=[]), "Erweiterungen"),
    (lambda d: d["group_addresses"]["1/1/1"].setdefault("extensions", {}).update(reservation_override="hidden-owner"), "Erweiterungen"),
    (lambda d: d["group_addresses"]["1/1/1"].update(reservation_override=7), "Ungültige Projektstruktur"),
    (lambda d: d["spaces"][0].setdefault("extensions", {}).update(spaces={}), "Erweiterungen"),
])
def test_rejects_invalid_documents(raw_project: dict, mutation, message: str) -> None:
    document = encode_project(raw_project)
    mutation(document)
    with pytest.raises(ProjectFormatError, match=message):
        decode_project(document)


def test_inconsistent_indexes_are_rejected_without_repair(raw_project):
    raw_project['group_addresses']['1/1/1']['communication_object_ids'].clear()
    with pytest.raises(ProjectFormatError, match='Teilnehmerindex'):
        encode_project(raw_project)



def test_invalid_save_keeps_disk_memory_history_and_backups(tmp_path: Path, raw_project: dict) -> None:
    store = ProjectStore.create(tmp_path / "project.json", raw_project, name="Haus")
    before = store.path.read_bytes(), copy.deepcopy(store.data)
    changed = copy.deepcopy(store.data)
    changed["communication_objects"]["2917dbd20f7b5633ba519ca8077600e1/O-1"]["group_address_links"].append("7/0/0")
    with pytest.raises(ProjectFormatError):
        store.save("bad", ["invalid"], changed)
    assert (store.path.read_bytes(), store.data) == before
    assert not (tmp_path / "backups").exists()


def test_failed_atomic_replace_keeps_old_file_and_memory(tmp_path: Path, raw_project: dict, monkeypatch) -> None:
    store = ProjectStore.create(tmp_path / "project.json", raw_project, name="Haus")
    before = store.path.read_bytes(), copy.deepcopy(store.data)
    def fail(*args):
        raise OSError("disk error")
    monkeypatch.setattr("knxplain.projects.storage.os.replace", fail)
    with pytest.raises(OSError, match="disk error"):
        store.save("edit", ["failure"])
    assert (store.path.read_bytes(), store.data) == before
    assert not store.path.with_suffix(".tmp").exists()


def test_current_project_can_be_edited_and_reopened(tmp_path, raw_project):
    store = ProjectStore.create(tmp_path / 'project.json', raw_project, 'Haus')
    with TestClient(create_app(store=store)) as client:
        assert client.patch('/api/devices/2917dbd20f7b5633ba519ca8077600e1', json={'name':'Aktor Bad','space_id':'R-2'}).status_code == 200
        assert client.delete('/api/devices/d956304dff2b56398d1da7d0929d43d1').status_code == 200
    model = ProjectModel.load(store.path)
    assert model.device_detail('2917dbd20f7b5633ba519ca8077600e1')['space_id'] == 'R-2'
    assert not model.has_device('d956304dff2b56398d1da7d0929d43d1')






def test_documented_schema_matches_runtime_contract() -> None:
    assert json.loads((REPO_ROOT / "docs/developer/projects/project-format.schema.json").read_text()) == json_schema()


def test_object_link_order_survives_a_round_trip(raw_project: dict, tmp_path: Path) -> None:
    obj = raw_project["communication_objects"]["2917dbd20f7b5633ba519ca8077600e1/O-1"]
    obj["group_address_links"] = ["1/1/7", "1/1/1"]
    raw_project["group_addresses"]["1/1/7"]["communication_object_ids"].append("2917dbd20f7b5633ba519ca8077600e1/O-1")
    ProjectStore.create(tmp_path / "project.json", raw_project, "Haus")
    result = read_project(tmp_path / "project.json")
    assert result["communication_objects"]["2917dbd20f7b5633ba519ca8077600e1/O-1"]["group_address_links"] == ["1/1/7", "1/1/1"]


def test_documented_example_builds_a_working_model() -> None:
    model = ProjectModel.load(REPO_ROOT / "docs/developer/projects/project-example/project.json")
    assert model.device_name('2917dbd20f7b5633ba519ca8077600e1') == "Lichtaktor"
    assert model.group_addresses["1/1/1"].receivers[0].device == "2917dbd20f7b5633ba519ca8077600e1"


@pytest.mark.parametrize("document", [[], {"info": {}, "devices": {}, "knxplain": None}])
def test_unsupported_or_malformed_envelope_is_rejected(tmp_path: Path, document) -> None:
    path = tmp_path / "invalid.json"
    path.write_text(json.dumps(document))
    with pytest.raises(ProjectFormatError):
        read_project(path)


def test_two_devices_can_share_a_number_and_new_objects_leave_other_devices_unchanged(raw_project: dict, tmp_path: Path) -> None:
    raw_project["communication_objects"]["2917dbd20f7b5633ba519ca8077600e1/O-1"]["number"] = 25
    raw_project["communication_objects"]["d956304dff2b56398d1da7d0929d43d1/O-1"]["number"] = 25
    before = encode_project(raw_project)
    other = copy.deepcopy(before["devices"]["d956304dff2b56398d1da7d0929d43d1"])
    added = copy.deepcopy(raw_project["communication_objects"]["2917dbd20f7b5633ba519ca8077600e1/O-1"])
    added.update(number=26, group_address_links=[])
    raw_project["communication_objects"]["2917dbd20f7b5633ba519ca8077600e1/O-new"] = added
    raw_project["devices"]["2917dbd20f7b5633ba519ca8077600e1"]["communication_object_ids"].append("2917dbd20f7b5633ba519ca8077600e1/O-new")
    after = encode_project(raw_project)
    assert after["devices"]["d956304dff2b56398d1da7d0929d43d1"] == other
    assert after["devices"]["2917dbd20f7b5633ba519ca8077600e1"]["links"] == before["devices"]["2917dbd20f7b5633ba519ca8077600e1"]["links"]
    ProjectStore.create(tmp_path / "project.json", raw_project, "Haus")
    model = ProjectModel.load(tmp_path / "project.json")
    assert model.object_by_number('2917dbd20f7b5633ba519ca8077600e1', 25).id == "2917dbd20f7b5633ba519ca8077600e1/O-1"
    assert model.object_by_number('d956304dff2b56398d1da7d0929d43d1', 25).id == "d956304dff2b56398d1da7d0929d43d1/O-1"
    assert model.object_by_number('2917dbd20f7b5633ba519ca8077600e1', 26).id == "2917dbd20f7b5633ba519ca8077600e1/O-new"



def test_the_objects_of_a_device_come_from_its_profile_and_the_project_keeps_only_links(raw_project: dict, tmp_path: Path) -> None:
    store = ProjectStore.create(tmp_path / "project.json", raw_project, "Haus")
    document = json.loads((tmp_path / "project.json").read_text())
    assert "objects" not in document["devices"]["2917dbd20f7b5633ba519ca8077600e1"]
    profile = json.loads((tmp_path / "device-profiles" / (store.data["devices"]["2917dbd20f7b5633ba519ca8077600e1"]["profile_name"] + ".json")).read_text())
    assert profile["objects"]["O-1"]["flags"] == raw_project["communication_objects"]["2917dbd20f7b5633ba519ca8077600e1/O-1"]["flags"]
    assert "group_address_links" not in profile["objects"]["O-1"] and "device_id" not in profile["objects"]["O-1"]
