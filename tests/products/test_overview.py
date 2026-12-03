"""The product files of a project per device type (plan product files page, Task 2)."""
from knxplain.products.overview import DeviceProduct, overview

AKTOR = "M-0083_A-0001-01-ABCD"
DIMMER = "M-0083_A-0002-01-ABCD"
TASTER = "M-00C8_A-0003-01-ABCD"


def device(name="Gerät", application_id=AKTOR, product_file="mdt.knxprod", label="Schaltaktor", manufacturer="MDT", order_number="AKS-0816"):
    return DeviceProduct(name, application_id, product_file, label, manufacturer, order_number)


def manual(name, *application_ids, sha="a"):
    return {"name": name, "sha256": sha * 64, "pages": [""] * 3, "application_ids": list(application_ids)}


def test_twelve_devices_of_one_product_are_one_block():
    result = overview([device(f"Aktor {n}") for n in range(12)], ["mdt.knxprod"], [])
    assert [(b["label"], b["devices"]) for b in result["products"]] == [("Schaltaktor", 12)]
    assert result["products"][0]["files"] == [{"kind": "knxprod", "name": "mdt.knxprod", "href": "/api/project/product-data/mdt.knxprod/file",
                                               "deletable": False, "used_by": 12}]


def test_blocks_sort_by_manufacturer_then_label():
    devices = [device(application_id=TASTER, label="Taster", manufacturer="Gira"), device(application_id=DIMMER, label="Dimmaktor"),
               device(application_id=AKTOR, label="Binäreingang")]
    labels = [b["label"] for b in overview(devices, ["mdt.knxprod"], [])["products"]]
    assert labels == ["Taster", "Binäreingang", "Dimmaktor"]


def test_a_device_without_product_data_is_missing_and_last():
    devices = [device("Alter Aktor", "", None, "", "", ""), device("Alter Aktor", "", None, "", "", ""), device()]
    blocks = overview(devices, ["mdt.knxprod"], [])["products"]
    assert blocks[-1] == {"application_id": "", "label": "Alter Aktor", "manufacturer": "", "order_number": "", "devices": 2, "files": [], "missing": True}
    assert "missing" not in blocks[0]


def test_a_used_product_file_is_not_deletable_and_an_unused_one_is_unassigned():
    result = overview([device("A"), device("B")], ["mdt.knxprod", "alt.knxprod"], [])
    assert result["products"][0]["files"][0]["used_by"] == 2
    assert result["unassigned"]["files"] == [{"kind": "knxprod", "name": "alt.knxprod", "href": "/api/project/product-data/alt.knxprod/file",
                                              "deletable": True, "used_by": 0}]


def test_a_manual_for_two_products_appears_twice_after_the_knxprod():
    devices = [device(), device(application_id=DIMMER, label="Dimmaktor")]
    blocks = overview(devices, ["mdt.knxprod"], [manual("Handbuch.pdf", AKTOR, DIMMER)])["products"]
    expected = {"kind": "pdf", "id": "a" * 64, "name": "Handbuch.pdf", "href": f"/api/project/manuals/{'a' * 64}/file", "pages": 3}
    assert [b["files"][1] for b in blocks] == [expected, expected]
    assert [b["files"][0]["kind"] for b in blocks] == ["knxprod", "knxprod"]


def test_manuals_without_a_project_product_are_unassigned():
    manuals = [manual("Leer.pdf", sha="b"), manual("Fremd.pdf", "M-0001_A-9999-01-ABCD", sha="c"), manual("Passt.pdf", AKTOR, sha="d")]
    result = overview([device()], ["mdt.knxprod"], manuals)
    assert [f["name"] for f in result["unassigned"]["files"]] == ["Fremd.pdf", "Leer.pdf"]


def test_a_file_name_is_quoted_in_its_link():
    result = overview([device(product_file="MDT Aktor #2.knxprod")], ["MDT Aktor #2.knxprod"], [])
    assert result["products"][0]["files"][0]["href"] == "/api/project/product-data/MDT%20Aktor%20%232.knxprod/file"
