"""Adding a product database (.knxprod) to a project folder: checked, atomic, never overwriting another file of the same name."""
import io
import re
import zipfile

import pytest

from knxplain.products.database import ProductDatabaseError, add_product_file, list_product_files


def knxprod(*applications: str, extra: bytes = b"") -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("knx_master.xml", "<KNX/>")
        for name in applications:
            archive.writestr(f"M-0083/M-0083_A-{name}.xml", f"<KNX><Application Id='{name}'/></KNX>{extra.decode()}")
    return buffer.getvalue()


def test_a_valid_file_is_added_and_listed(tmp_path):
    folder = tmp_path / "product-data"
    added = add_product_file(folder, "MDT_Aktor.knxprod", knxprod("0001-01-ABCD", "0002-01-ABCD"))
    assert added == {"name": "MDT_Aktor.knxprod", "added": True, "applications": 2, "message": "MDT_Aktor.knxprod hinzugefügt (2 Applikationen)."}
    assert [(item["name"], item["applications"]) for item in list_product_files(folder)] == [("MDT_Aktor.knxprod", 2)]
    assert not list(folder.glob("*.pending"))


def test_the_same_file_again_changes_nothing(tmp_path):
    folder = tmp_path / "product-data"
    data = knxprod("0001-01-ABCD")
    add_product_file(folder, "a.knxprod", data)
    again = add_product_file(folder, "a.knxprod", data)
    assert again["added"] is False and again["message"] == "a.knxprod ist bereits vorhanden."


def test_another_file_with_the_same_name_is_refused(tmp_path):
    folder = tmp_path / "product-data"
    add_product_file(folder, "a.knxprod", knxprod("0001-01-ABCD"))
    before = (folder / "a.knxprod").read_bytes()
    with pytest.raises(ProductDatabaseError, match="Eine andere Datei mit dem Namen a.knxprod ist schon vorhanden."):
        add_product_file(folder, "a.knxprod", knxprod("0009-01-ABCD"))
    assert (folder / "a.knxprod").read_bytes() == before


@pytest.mark.parametrize(("filename", "data", "message"), [
    ("../a.knxprod", knxprod("0001-01-ABCD"), "Ungültiger Dateiname."),
    ("sub/a.knxprod", knxprod("0001-01-ABCD"), "Ungültiger Dateiname."),
    ("a.zip", knxprod("0001-01-ABCD"), "Bitte eine Produktdatenbank (.knxprod) wählen."),
    ("a.knxprod", b"not a zip", "a.knxprod ist keine lesbare Produktdatenbank."),
    ("a.knxprod", knxprod(), "a.knxprod enthält keine Applikation."),
])
def test_unusable_files_are_refused_and_nothing_is_written(tmp_path, filename, data, message):
    folder = tmp_path / "product-data"
    with pytest.raises(ProductDatabaseError, match=f"^{re.escape(message)}$"):
        add_product_file(folder, filename, data)
    assert not folder.exists() or not any(folder.iterdir())


def test_a_too_large_file_is_refused(tmp_path, monkeypatch):
    from knxplain.products import database
    monkeypatch.setattr(database, "MAX_PRODUCT_BYTES", 10)
    with pytest.raises(ProductDatabaseError, match="zu groß"):
        add_product_file(tmp_path / "product-data", "a.knxprod", knxprod("0001-01-ABCD"))


def test_a_missing_folder_lists_no_product_files(tmp_path):
    assert list_product_files(tmp_path / "missing") == []


def test_an_upper_case_suffix_is_accepted(tmp_path):
    assert add_product_file(tmp_path / "p", "A.KNXPROD", knxprod("0001-01-ABCD"))["added"] is True
