from fixture_data import fixture_path
import copy
import json
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from conftest import RAW

from knxplain.web.app import create_app
from knxplain.products.application import Application
from knxplain.configuration.service import ConfigurationDraft, ConfigurationError
from knxplain.projects.model import ProjectModel
from knxplain.products.parameters import describe_parameters, validate_parameters
from knxplain.projects.storage import ProjectStore

A = "M-0001_A-0001-10-AAAA"
ENABLE = A + "_P-1_R-1"
LIMIT = A + "_P-2_R-2"
READ = A + "_P-3_R-3"
XML = f'''<KNX><ApplicationProgram Id="{A}" Name="Test configuration" ApplicationNumber="1" ApplicationVersion="16" MaskVersion="MV-0705">
<Static><ParameterTypes>
 <ParameterType Id="BOOL"><TypeRestriction Base="Value" SizeInBit="1"><Enumeration Value="0" Text="Aus"/><Enumeration Value="1" Text="Ein"/></TypeRestriction></ParameterType>
 <ParameterType Id="NUMBER"><TypeNumber Type="signedInt" SizeInBit="8" minInclusive="-2" maxInclusive="10"/></ParameterType>
</ParameterTypes><Parameters>
 <Parameter Id="P1" Name="Mode" Text="Betriebsart" ParameterType="BOOL" Value="0"/>
 <Parameter Id="P2" Name="Delay" Text="Verzögerung" ParameterType="NUMBER" Value="5"/>
 <Parameter Id="P3" Name="Read" Text="Nur lesen" ParameterType="BOOL" Value="0" Access="Read"/>
</Parameters><ParameterRefs>
 <ParameterRef Id="{ENABLE}" RefId="P1"/><ParameterRef Id="{LIMIT}" RefId="P2"/><ParameterRef Id="{READ}" RefId="P3"/>
</ParameterRefs><ComObjectTable>
 <ComObject Id="O1" Number="1" Text="Switch" WriteFlag="Enabled"/><ComObject Id="O2" Number="2" Text="Delay" WriteFlag="Enabled"/>
</ComObjectTable><ComObjectRefs><ComObjectRef Id="{A}_O-1" RefId="O1"/><ComObjectRef Id="{A}_O-2" RefId="O2"/></ComObjectRefs>
</Static><Dynamic><Channel Text="Kanal A"><ParameterRefRef RefId="{ENABLE}"/><ParameterRefRef RefId="{READ}"/>
 <choose ParamRefId="{ENABLE}"><when test="0"><ComObjectRefRef RefId="{A}_O-1"/></when>
 <when test="1"><ParameterRefRef RefId="{LIMIT}"/><ComObjectRefRef RefId="{A}_O-2"/></when></choose>
</Channel></Dynamic></ApplicationProgram></KNX>'''


def database(tmp_path: Path) -> Path:
    tmp_path = tmp_path / "product-data"
    tmp_path.mkdir(exist_ok=True)
    path = tmp_path / "test.knxprod"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(f"M-0001/{A}.xml", XML)
    return path


def project_raw() -> dict:
    raw = copy.deepcopy(RAW)
    raw["devices"]["2917dbd20f7b5633ba519ca8077600e1"]["application"] = A
    return raw


def test_defaults_are_not_claimed_as_device_values_and_visibility_reacts(tmp_path: Path) -> None:
    app = Application.load(database(tmp_path), A)
    initial = {r["id"]: r for r in describe_parameters(app)}
    assert initial[ENABLE]["default"] == "0" and initial[ENABLE]["device_value"] is None
    assert initial[ENABLE]["visible"] and not initial[LIMIT]["visible"]
    after = {r["id"]: r for r in validate_parameters(app, {ENABLE: "1", LIMIT: "-2"})}
    assert after[LIMIT]["visible"] and after[LIMIT]["value"] == "-2"
    assert after[READ]["editable"] is False


@pytest.mark.parametrize("values", [{ENABLE: "2"}, {ENABLE: "1", LIMIT: "11"}, {ENABLE: "1", LIMIT: "1.5"},
                                    {LIMIT: "5"}, {READ: "1"}, {"unknown": "1"}, {ENABLE: "1", LIMIT: "9" * 100}])
def test_invalid_hidden_readonly_and_unknown_parameters_are_rejected(tmp_path: Path, values) -> None:
    with pytest.raises(ValueError):
        validate_parameters(Application.load(database(tmp_path), A), values)


def test_draft_persists_separately_and_plan_identifies_link_impacts(tmp_path: Path) -> None:
    database(tmp_path)
    model = ProjectModel(project_raw())
    path = tmp_path / "configuration-draft.json"
    draft = ConfigurationDraft(lambda: model, [tmp_path / "product-data"], path)
    original = copy.deepcopy(model.device_configuration_identity("2917dbd20f7b5633ba519ca8077600e1"))
    initial = draft.describe("2917dbd20f7b5633ba519ca8077600e1")
    proposal = draft.describe("2917dbd20f7b5633ba519ca8077600e1", {ENABLE: "1"}, initial["fingerprint"])
    assert not path.exists() and not draft.plans()
    assert proposal["plan"]["template_removed"] == [A + "_O-1"]
    assert proposal["plan"]["template_added"] == [A + "_O-2"]
    assert proposal["plan"]["link_impacts"][0]["addresses"] == ["1/1/1"]
    assert proposal["plan"]["download_ready"] is False and proposal["plan"]["written"] is False
    draft.save("2917dbd20f7b5633ba519ca8077600e1", {ENABLE: "1"}, initial["fingerprint"])
    loaded = ConfigurationDraft(lambda: model, [tmp_path / "product-data"], path)
    assert loaded.plans()[0]["proposals"] == {ENABLE: "1"}
    assert loaded.plans()[0]["plan"]["edits"][0]["device_value"] is None
    assert model.device_configuration_identity("2917dbd20f7b5633ba519ca8077600e1") == original
    loaded.remove("2917dbd20f7b5633ba519ca8077600e1")
    assert loaded.plans() == []


def test_the_preview_names_the_source_of_each_object_activation(tmp_path: Path) -> None:
    """Without a reading only manufacturer defaults decide (no link evidence): Mode 0 activates object 1."""
    database(tmp_path)
    draft = ConfigurationDraft(lambda: ProjectModel(project_raw()), [tmp_path / "product-data"])
    described = draft.describe("2917dbd20f7b5633ba519ca8077600e1")
    activation = {obj["number"]: obj["activation"] for obj in described["functions"]}
    assert activation[1] == {"state": True, "source": "default"}
    assert activation[2] == {"state": False, "source": "default"}
    assert described["plan"]["activation_conflicts"] == []


def test_changed_project_or_product_invalidates_the_review(tmp_path: Path) -> None:
    db = database(tmp_path)
    raw = project_raw()
    model = ProjectModel(raw)
    draft = ConfigurationDraft(lambda: model, [tmp_path / "product-data"])
    fingerprint = draft.describe("2917dbd20f7b5633ba519ca8077600e1")["fingerprint"]
    draft.save("2917dbd20f7b5633ba519ca8077600e1", {ENABLE: "1"}, fingerprint)
    model = ProjectModel({**raw, "devices": {**raw["devices"], "2917dbd20f7b5633ba519ca8077600e1": {**raw["devices"]["2917dbd20f7b5633ba519ca8077600e1"], "name": "Geändert"}}})
    with pytest.raises(ConfigurationError, match="geändert"):
        draft.save("2917dbd20f7b5633ba519ca8077600e1", {ENABLE: "0"}, fingerprint)
    assert draft.rebase() == ["config-2917dbd20f7b5633ba519ca8077600e1"] and draft.plans() == []
    fingerprint = draft.describe("2917dbd20f7b5633ba519ca8077600e1")["fingerprint"]
    with zipfile.ZipFile(db, "a") as archive:
        archive.writestr("changed.txt", "new bytes")
    with pytest.raises(ConfigurationError, match="geändert"):
        draft.save("2917dbd20f7b5633ba519ca8077600e1", {ENABLE: "1"}, fingerprint)


@pytest.mark.parametrize(("device_version", "same"), [("10", True), ("11", False)])
def test_nearest_application_version_comes_from_the_header_not_the_id(tmp_path: Path, device_version, same) -> None:
    """A product whose Id does not follow M-xxxx_A-nnnn-vv-… is matched by ApplicationNumber/ApplicationVersion."""
    other = "M-0001_A-1"
    folder = tmp_path / "product-data"
    folder.mkdir()
    with zipfile.ZipFile(folder / "test.knxprod", "w") as archive:
        archive.writestr(f"M-0001/{other}.xml", XML.replace(A, other))
    raw = project_raw()
    raw["devices"]["2917dbd20f7b5633ba519ca8077600e1"]["application"] = f"M-0001_A-0001-{device_version}-AAAA"
    draft = ConfigurationDraft(lambda: ProjectModel(raw), [folder])
    described = draft.describe("2917dbd20f7b5633ba519ca8077600e1")
    assert described["application"] == other and described["same_version"] is same


def test_corrupt_draft_is_preserved_without_preventing_startup(tmp_path: Path) -> None:
    path = tmp_path / "configuration-draft.json"
    path.write_text('{"format": "wrong"}')
    draft = ConfigurationDraft(lambda: ProjectModel(project_raw()), [], path)
    assert draft.plans() == []
    assert len(list(tmp_path.glob("*.broken-*"))) == 1


@pytest.fixture
def configuration_api(tmp_path: Path):
    database(tmp_path)
    store = ProjectStore.create(tmp_path / "project.json", project_raw(), "Test")
    app = create_app(store=store, products=[tmp_path / "product-data"], draft_path=tmp_path / "draft.json")
    with TestClient(app) as client:
        data = client.get("/api/devices/2917dbd20f7b5633ba519ca8077600e1/configuration").json()
        yield SimpleNamespace(client=client, store=store, original=store.path.read_bytes(),
                              url="/api/devices/2917dbd20f7b5633ba519ca8077600e1/configuration",
                              body={"fingerprint": data["fingerprint"], "parameters": {ENABLE: "1"}})


def test_a_configuration_preview_saves_nothing(configuration_api) -> None:
    api = configuration_api
    assert api.client.post(f"{api.url}/preview", json=api.body).status_code == 200
    assert api.client.get("/api/configuration-draft").json() == []


def test_a_saved_configuration_appears_once_in_the_draft(configuration_api) -> None:
    api = configuration_api
    assert api.client.put(api.url, json=api.body).status_code == 200
    assert len(api.client.get("/api/configuration-draft").json()) == 1


def test_the_download_plan_of_a_saved_configuration_has_written_nothing(configuration_api) -> None:
    api = configuration_api
    assert api.client.put(api.url, json=api.body).status_code == 200
    assert api.client.get("/api/draft/download-plan").json()["written"] is False


def test_a_saved_configuration_can_be_deleted_without_a_project_write(configuration_api) -> None:
    api = configuration_api
    assert api.client.put(api.url, json=api.body).status_code == 200
    assert api.client.delete("/api/configuration-draft/2917dbd20f7b5633ba519ca8077600e1").status_code == 204
    assert api.store.path.read_bytes() == api.original


def test_a_parameter_value_that_is_not_a_string_is_refused(configuration_api) -> None:
    api = configuration_api
    assert api.client.put(api.url, json={**api.body, "parameters": {ENABLE: True}}).status_code == 422


def test_saving_a_configuration_from_a_foreign_origin_is_refused(configuration_api) -> None:
    api = configuration_api
    assert api.client.put(api.url, json=api.body, headers={"Origin": "https://foreign.example"}).status_code == 403


def test_the_configuration_of_an_unknown_device_is_not_found(configuration_api) -> None:
    assert configuration_api.client.get("/api/devices/8f295d1f5a00525082df5569a1486015/configuration").status_code == 404


def test_device_edit_discards_a_configuration_for_the_previous_project_state(tmp_path: Path) -> None:
    database(tmp_path)
    store = ProjectStore.create(tmp_path / "project.json", project_raw(), "Test")
    with TestClient(create_app(store=store, products=[tmp_path / "product-data"], draft_path=tmp_path / "draft.json")) as client:
        data = client.get("/api/devices/2917dbd20f7b5633ba519ca8077600e1/configuration").json()
        assert client.put("/api/devices/2917dbd20f7b5633ba519ca8077600e1/configuration", json={"fingerprint": data["fingerprint"], "parameters": {ENABLE: "1"}}).status_code == 200
        changed = client.patch("/api/devices/2917dbd20f7b5633ba519ca8077600e1", json={"name": "Neuer Name"})
        assert changed.json()["dropped_plans"] == ["config-2917dbd20f7b5633ba519ca8077600e1"]
        assert client.get("/api/configuration-draft").json() == []


def test_readonly_project_allows_preview_but_no_saved_proposal(tmp_path: Path) -> None:
    database(tmp_path)
    with TestClient(create_app(ProjectModel(project_raw()), products=[tmp_path / "product-data"])) as client:
        data = client.get("/api/devices/2917dbd20f7b5633ba519ca8077600e1/configuration").json()
        body = {"fingerprint": data["fingerprint"], "parameters": {ENABLE: "1"}}
        assert client.post("/api/devices/2917dbd20f7b5633ba519ca8077600e1/configuration/preview", json=body).status_code == 200
        assert client.put("/api/devices/2917dbd20f7b5633ba519ca8077600e1/configuration", json=body).status_code == 409


def test_parameter_plan_checks_links_from_the_connection_draft(tmp_path: Path) -> None:
    from knxplain.projects.changes import LinkObject
    database(tmp_path)
    base = ProjectModel(project_raw())
    effective = base.with_changes([LinkObject("2917dbd20f7b5633ba519ca8077600e1/O-2", "1/1/7")])
    draft = ConfigurationDraft(lambda: base, [tmp_path / "product-data"], effective_model=lambda: effective)
    assert any(impact["object_number"] == 2 for impact in draft.describe("2917dbd20f7b5633ba519ca8077600e1")["plan"]["link_impacts"])


def link_only_draft(tmp_path: Path) -> ConfigurationDraft:
    from knxplain.projects.changes import LinkObject
    database(tmp_path)
    base = ProjectModel(project_raw())
    effective = base.with_changes([LinkObject("2917dbd20f7b5633ba519ca8077600e1/O-2", "1/1/7")])
    return ConfigurationDraft(lambda: base, [tmp_path / "product-data"], effective_model=lambda: effective)


def test_a_new_link_in_the_connection_draft_is_a_change_of_the_device(tmp_path: Path) -> None:
    draft = link_only_draft(tmp_path)
    assert draft.describe("2917dbd20f7b5633ba519ca8077600e1")["link_draft"] is True


def test_a_device_with_only_a_new_link_is_listed_for_programming(tmp_path: Path) -> None:
    draft = link_only_draft(tmp_path)
    assert [row["device"] for row in draft.plans()] == ["2917dbd20f7b5633ba519ca8077600e1"]


def test_real_gira_parameter_validation_and_mdt_module_parameters() -> None:
    from knxplain.products.database import product_files
    products = fixture_path("projects/haus/products")
    gira = products / "Gira_ETS6_product_data.knxprod"
    app = Application.load(gira, "M-0008_A-C016-02-1019")
    rows = describe_parameters(app)
    combined = next(row for row in rows if row["name"] == "CombinedAlarm")
    assert combined["editable"] and combined["visible"]
    assert app.visible_object_refs({combined["id"]: "0"}) != app.visible_object_refs()
    validate_parameters(app, {combined["id"]: "0"})
    mdt = products / "MDT_KP_AKI_AKS_03_Switch_Actuator_V32d.knxprod"
    app = Application.load(mdt, "M-0083_A-0015-32-D356")
    module = next(row for row in describe_parameters(app) if "_MI-1_" in row["id"] and row["editable"] and row["visible"])
    validate_parameters(app, {module["id"]: module["default"]})
