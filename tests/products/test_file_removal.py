"""Removing a product database or a manual from a project (plan product files page, Task 1). The web route decides whether a device still needs it."""
import pytest

from knxplain.products.database import ProductDatabaseError, add_product_file, list_product_files, remove_product_file
from knxplain.products.manual_store import ManualStore
from knxplain.products.manuals import ManualError
from products.test_manuals import MANUAL
from products.test_product_upload import knxprod


def test_a_product_file_is_removed(tmp_path):
    folder = tmp_path / "product-data"
    add_product_file(folder, "a.knxprod", knxprod("0001-01-ABCD"))
    remove_product_file(folder, "a.knxprod")
    assert list_product_files(folder) == []


def test_removing_a_missing_product_file_fails(tmp_path):
    with pytest.raises(ProductDatabaseError, match="gibt es nicht"):
        remove_product_file(tmp_path, "a.knxprod")


def test_removing_with_a_path_fails(tmp_path):
    folder = tmp_path / "product-data"
    add_product_file(folder, "a.knxprod", knxprod("0001-01-ABCD"))
    (tmp_path / "x.knxprod").write_bytes(b"outside")
    with pytest.raises(ProductDatabaseError, match="Ungültiger Dateiname"):
        remove_product_file(folder, "../x.knxprod")
    assert (tmp_path / "x.knxprod").exists()


def test_a_manual_is_removed(tmp_path):
    store = ManualStore(tmp_path / "manuals")
    manual, _ = store.add(MANUAL, "a.pdf")
    store.remove(manual["sha256"])
    assert store.all() == []
    assert list((tmp_path / "manuals").iterdir()) == []


def test_removing_an_unknown_manual_fails(tmp_path):
    with pytest.raises(ManualError, match="gibt es nicht"):
        ManualStore(tmp_path / "manuals").remove("0" * 64)
