import zipfile
from pathlib import Path

import pytest
from application_fixtures import A, product_database

from knxplain.products.application import Application
from knxplain.products.database import ProductDatabaseError

from knxplain.products import extraction as module


def project(tmp_path: Path) -> Path:
    path = product_database(tmp_path, name="test.knxproj")
    with zipfile.ZipFile(path, "a") as archive:
        archive.writestr("P-1234/0.xml", "private project information")
        archive.writestr("P-1234.info", "private metadata")
        archive.writestr("P-1234.signature", "project signature")
        archive.writestr("M-0001.signature", "manufacturer signature")
    return path


def test_manufacturer_data_is_preserved_and_project_data_excluded(tmp_path: Path) -> None:
    source = project(tmp_path)
    original = source.read_bytes()
    target = tmp_path / "products.knxprod"
    manifest = module.extract_product_data(source, target)
    assert Application.load(target, A).name == "Test"
    with zipfile.ZipFile(source) as before, zipfile.ZipFile(target) as after:
        assert not any(name.startswith("P-") for name in after.namelist())
        for name in after.namelist():
            assert before.read(name) == after.read(name)
    assert manifest["source"] == source.name and len(manifest["applications"]) == 1
    assert target.with_suffix(".provenance.json").exists()
    assert source.read_bytes() == original


def test_extraction_does_not_overwrite_an_existing_result(tmp_path: Path) -> None:
    source = project(tmp_path)
    target = tmp_path / "products.knxprod"
    target.write_bytes(b"existing")
    with pytest.raises(ProductDatabaseError, match="existiert"):
        module.extract_product_data(source, target)
    assert target.read_bytes() == b"existing"


def test_project_without_accessible_products_does_not_create_output(tmp_path: Path) -> None:
    source = tmp_path / "empty.knxproj"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr("P-1234/0.xml", "private")
    target = tmp_path / "products.knxprod"
    with pytest.raises(ProductDatabaseError, match="Keine zugänglichen"):
        module.extract_product_data(source, target)
    assert not target.exists()


def test_unsafe_manufacturer_entry_is_rejected_without_extracting(tmp_path: Path) -> None:
    source = project(tmp_path)
    with zipfile.ZipFile(source, "a") as archive:
        archive.writestr("M-0001/../../escape", "bad")
    target = tmp_path / "products.knxprod"
    with pytest.raises(ProductDatabaseError, match="Archiveintrag"):
        module.extract_product_data(source, target)
    assert not target.exists()
