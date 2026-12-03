"""Independent DPT reference regressions; no changes to locked specification tests."""
from fixture_data import current_project
import hashlib

import pytest
from fastapi.testclient import TestClient

from knxplain.devices.datapoint_catalog import (
    canonical_dpt, datapoint_catalog, datapoint_source_path, describe_datapoint,
)
from knxplain.web.app import create_app

SOURCE_SHA256 = "72f924a6c793314d1e20573d71f697f07ce76072525b80c53ee0f68e3b7190af"


def fields(label):
    return {field["label"]: field["value"]
            for definition in describe_datapoint(label)["definitions"]
            for field in definition["fields"]}


def test_catalog_has_all_index_entries_and_the_definition_missing_from_the_index():
    catalog = datapoint_catalog()
    entries = catalog["entries"]
    assert len(entries) == len({e["id"] for e in entries}) == 454
    assert sum(e["overview_page"] is not None for e in entries) == 453
    assert describe_datapoint("249.600")["overview_page"] is None
    assert describe_datapoint("249.600")["source_pages"] == [192]
    assert all(e["definitions"] and e["name"].startswith("DPT_") for e in entries)
    assert all(1 <= p <= 251 for e in entries for p in e["source_pages"])


def test_original_pdf_is_preserved_and_source_identity_is_pinned():
    assert hashlib.sha256(datapoint_source_path().read_bytes()).hexdigest() == SOURCE_SHA256
    assert datapoint_catalog()["source"]["sha256"] == SOURCE_SHA256
    assert datapoint_catalog()["source"]["version"] == "02.02.01 AS"


def test_boolean_encodings_keep_distinct_meanings_from_page_26():
    assert fields("1.001")["Encoding: b"] == "0 = Off\n1 = On"
    assert fields("1.008")["Encoding: b"] == "0 = Up\n1 = Down"
    assert fields("1.011")["Encoding: b"] == "0 = Inactive\n1 = Active"


def test_range_unit_and_resolution_do_not_shift_between_table_columns():
    assert fields("5.001")["Range"] == "[0…100]"
    assert fields("5.001")["Unit"] == "%"
    assert fields("9.001")["Unit"] == "°C 8)"
    assert fields("9.001")["Range"].startswith("-273 °C")
    assert fields("9.001")["Resol."] == "0,01 °C"
    assert fields("9.024")["Unit"] == "kW"
    assert fields("14.056")["Unit"] == "W"


def test_compound_and_variable_types_do_not_get_synthetic_scalar_definitions():
    assert describe_datapoint("28.001")["format"] == "A[n]"
    assert describe_datapoint("28.001")["source_pages"] == [65, 66]
    assert describe_datapoint("240.800")["format"] == "U8U8B8"
    assert describe_datapoint("249.600")["notes_de"]
    assert "Parameter" in describe_datapoint("31.101")["notes_de"][0]


def test_source_name_differences_and_wrapped_names_are_retained():
    assert describe_datapoint("268.1204")["name"] == "DPT_DateTime_Euridis_Communication_Interface_Status"
    assert describe_datapoint("201.105")["aliases"] == ["DPT_EnableH/Cstage_Z"]
    assert describe_datapoint("205.103")["aliases"] == ["DPT_HVACAirQualRel_Z"]


def test_a_short_type_label_is_canonicalized():
    assert canonical_dpt("009.1") == "9.001"


@pytest.mark.parametrize("value", ["9", "9.999", "1.020", "text", "-1.001", "1.1/../source", "1.65536"])
def test_unknown_and_incomplete_types_are_never_guessed(value):
    assert describe_datapoint(value) is None


def test_fixture_project_types_have_references_except_missing_or_main_only_types():
    from fixture_data import fixture_path
    from knxplain.projects.format import read_project
    from knxplain.projects.model import ProjectModel
    model = ProjectModel(current_project())
    for ga in model.group_address_list():
        if ga["dpt"] and "." in ga["dpt"]:
            assert describe_datapoint(ga["dpt"]) is not None


def test_catalog_and_source_are_read_only_project_independent_resources(model, tmp_path):
    with TestClient(create_app(model, gateway_ip=None, draft_path=tmp_path / "draft.json")) as client:
        response = client.get("/api/datapoint-types")
        assert response.status_code == 200
        assert len(response.json()["entries"]) == 454
        source = client.get("/api/datapoint-types/source")
        assert source.headers["content-type"] == "application/pdf"
        assert source.headers["content-disposition"].startswith("inline;")
        assert hashlib.sha256(source.content).hexdigest() == SOURCE_SHA256
        assert client.get("/api/status").json() == {"gateway": None, "available": False, "connected": False}
        assert not (tmp_path / "draft.json").exists()


def test_catalog_presence_is_distinct_from_available_library_codecs():
    from knxplain.devices.datapoint_catalog import catalog_with_codec_support
    catalog = catalog_with_codec_support()
    assert all(type(entry["library_codec_available"]) is bool for entry in catalog["entries"])
    assert catalog["library_codec_count"] == sum(entry["library_codec_available"] for entry in catalog["entries"])
    assert "kein vollständiger Testnachweis" in catalog["codec_note_de"]
