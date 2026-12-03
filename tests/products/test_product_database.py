"""The VD bridge must preserve source identity and use the existing application reader."""
from fixture_data import fixture_path
import json
import zipfile
from pathlib import Path

import pytest
from conftest import RAW
from devices.test_adopt_bus import report
from devices.test_adopt import fixed_new_device_id
from application_fixtures import A, product_database

from knxplain.devices.acquisition import AdoptionError, adoption_from_report
from knxplain.products.application import Application, find_application, index_applications, list_applications, read_mask_version, read_product
from knxplain.products.database import LegacyConversionRequired, ProductDatabaseError, product_files, register_conversion, xml_database


def legacy(tmp_path: Path, suffix: str = ".vd5") -> Path:
    path = tmp_path / ("old" + suffix)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("Ets/Database/ets.vd_", "EX-IM\r\nK PRODUCT\r\n")
        archive.writestr("installer.exe", "never execute or extract this")
    return path


@pytest.mark.parametrize("suffix", [".vd4", ".vd5", ".VD5"])
def test_registered_conversion_is_read_by_every_existing_reader(tmp_path: Path, suffix: str) -> None:
    source = legacy(tmp_path, suffix)
    original_bytes = source.read_bytes()
    native = product_database(tmp_path)
    destination = register_conversion(source, native)
    assert destination != native and xml_database(source) == destination
    assert source.read_bytes() == original_bytes
    assert list_applications(source) == list_applications(native)
    assert Application.load(source, A).object_refs() == Application.load(native, A).object_refs()
    assert read_mask_version(source, A) == 0x07B0
    assert read_product(source, A).order_number == "ORD1"
    assert find_application([source], 1, 311, 32) == (source, A)
    assert index_applications([source])[(1, 311, 32)]["file"] == source
    new, _ = adoption_from_report(RAW, "1.1.7", report(), [tmp_path])
    assert new["devices"]["929a318b0985597bb2521292262c1dee"]["order_number"] == "ORD1"
    assert not (tmp_path / "installer.exe").exists()


def test_xml_database_with_vd_suffix_needs_no_conversion(tmp_path: Path) -> None:
    source = product_database(tmp_path, name="new.VD4")
    assert xml_database(source) == source
    assert list_applications(source)[0]["Id"] == A


def test_unconverted_legacy_is_reported_and_does_not_hide_other_products(tmp_path: Path, caplog) -> None:
    source = legacy(tmp_path)
    with pytest.raises(LegacyConversionRequired, match=r"In \.knxprod konvertieren"):
        list_applications(source)
    assert index_applications([source]) == {}
    assert source.name in caplog.text and "konvertieren" in caplog.text
    with pytest.raises(AdoptionError, match="konvertieren"):
        adoption_from_report(RAW, "1.1.7", report(), [tmp_path])
    native = product_database(tmp_path)
    assert find_application([source, native], 1, 311, 32) == (native, A)


def test_changed_source_requires_a_new_conversion(tmp_path: Path) -> None:
    source = legacy(tmp_path)
    register_conversion(source, product_database(tmp_path))
    with zipfile.ZipFile(source, "a") as archive:
        archive.writestr("extra.txt", "new version")
    with pytest.raises(LegacyConversionRequired):
        xml_database(source)


@pytest.mark.parametrize("tamper, message", [
    pytest.param(lambda converted: converted.write_bytes(b"tampered"), "Prüfsummen", id="converted_bytes"),
    pytest.param(lambda converted: (converted.parent / "conversion.json").write_text("[]"), None, id="manifest_list"),
    pytest.param(lambda converted: (converted.parent / "conversion.json").write_text("{"), "nicht lesbar",
                 id="manifest_unreadable")])
def test_tampered_conversion_and_manifest_are_rejected(tmp_path: Path, tamper, message) -> None:
    source = legacy(tmp_path)
    converted = register_conversion(source, product_database(tmp_path))
    tamper(converted)
    with pytest.raises(ProductDatabaseError, match=message):
        xml_database(source)


def test_conversion_registration_is_idempotent_and_never_replaces_another(tmp_path: Path) -> None:
    source = legacy(tmp_path)
    native = product_database(tmp_path)
    first = register_conversion(source, native)
    assert register_conversion(source, native) == first
    other = product_database(tmp_path, name="different.knxprod", version="33")
    with pytest.raises(ProductDatabaseError, match="andere Konvertierung"):
        register_conversion(source, other)
    assert first.read_bytes() == native.read_bytes()


def test_invalid_conversion_is_not_registered(tmp_path: Path) -> None:
    source = legacy(tmp_path)
    target = tmp_path / "bad.knxprod"
    with zipfile.ZipFile(target, "w") as archive:
        archive.writestr("not-an-application.xml", "<KNX/>")
    with pytest.raises(ProductDatabaseError, match="keine Applikations-XML"):
        register_conversion(source, target)
    assert not (tmp_path / ".knxplain-products").exists()
    target = product_database(tmp_path)
    with zipfile.ZipFile(target, "a") as archive:
        archive.writestr("M-0001/M-0001_A-other.xml", '<KNX><ApplicationProgram Id="wrong"/></KNX>')
    with pytest.raises(ProductDatabaseError, match="Applikationskennung"):
        register_conversion(source, target)


def test_file_search_supports_legacy_and_case_without_reordering_folders(tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir(), b.mkdir()
    for folder, name in [(a, "z.knxprod"), (a, "c.VD4"), (b, "a.vd5"), (a, "ignore.zip")]:
        (folder / name).touch()
    (a / "directory.vd5").mkdir()
    assert [p.name for p in product_files([b, a, tmp_path / "absent"])] == ["a.vd5", "c.VD4", "z.knxprod"]

@pytest.mark.parametrize("filename", ["Gira_21609110.vd4", "Gira_23439100.vd5"])
def test_real_gira_archives_need_conversion_not_a_fake_xml_import(filename: str) -> None:
    path = fixture_path("archives/product-research") / filename
    before = path.read_bytes()
    with pytest.raises(LegacyConversionRequired):
        list_applications(path)
    assert path.read_bytes() == before
