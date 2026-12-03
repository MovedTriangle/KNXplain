"""A device taken over without product data is marked, and gets its product data when the file arrives."""
import copy
from pathlib import Path

import pytest
from conftest import RAW
from fastapi.testclient import TestClient
from devices.test_adopt import fixed_new_device_id  # noqa: F401  (autouse fixture)
from application_fixtures import A, product_database

from knxplain.configuration.service import ConfigurationDraft
from knxplain.devices.acquisition import AdoptionError, DeviceReport, adoption_from_report, adoption_from_stored
from knxplain.devices.reader import ProgramVersion
from knxplain.devices.tables import DeviceTables
from knxplain.projects.model import ProjectModel
from knxplain.projects.storage import ProjectStore
from knxplain.web.app import create_app

DEVICE = "929a318b0985597bb2521292262c1dee"
TABLES = DeviceTables(None, ("1/1/9",), frozenset({(1, "1/1/9")}))
REPORT = DeviceReport(0x07B0, ProgramVersion(1, 311, 32), "", TABLES)


def without_product(tmp_path: Path) -> dict:
    """A project in which the device 1.1.7 was taken over while no product file existed."""
    empty = tmp_path / "empty"
    empty.mkdir()
    raw, _ = adoption_from_report(copy.deepcopy(RAW), "1.1.7", REPORT, [empty])
    assert raw["devices"][DEVICE]["product_source"] == "device"
    return raw


def test_the_state_of_the_product_data_is_reported_per_device(tmp_path: Path) -> None:
    raw = without_product(tmp_path)
    products = tmp_path / "product-data"
    products.mkdir()
    configuration = ConfigurationDraft(lambda: ProjectModel(raw), [products])
    device = raw["devices"][DEVICE]
    assert configuration.product_data(device) == {"state": "missing", "source": "device", "can_adopt": False}
    product_database(products)
    assert configuration.product_data(device) == {"state": "exact", "source": "device", "can_adopt": True}
    assert configuration.product_data(raw["devices"]["d956304dff2b56398d1da7d0929d43d1"])["can_adopt"] is False


@pytest.fixture
def raw_with_serial(tmp_path: Path) -> dict:
    raw = without_product(tmp_path)
    raw["devices"][DEVICE]["knx_serial_number"] = "000112345678"
    return raw


def adopt_product_data(raw: dict, tmp_path: Path):
    product_database(tmp_path)
    return adoption_from_stored(raw, DEVICE, [tmp_path], {"source_sha256": "x", "tables": {"links": [[1, "1/1/9"]]}})


def test_adopting_the_product_data_keeps_identity_and_takes_the_links_of_the_reading(tmp_path: Path, raw_with_serial: dict) -> None:
    new, messages = adopt_product_data(raw_with_serial, tmp_path)
    device = new["devices"][DEVICE]
    assert device["product_source"] == "product" and device["application"] == A and device["manufacturer_name"] == "Acme"
    assert device["knx_serial_number"] == "000112345678" and device["profile_name"] == raw_with_serial["devices"][DEVICE]["profile_name"]
    assert device["communication_object_ids"] and "1/1/9" in new["group_addresses"] and messages


def test_adopting_the_product_data_twice_is_refused(tmp_path: Path, raw_with_serial: dict) -> None:
    new, _ = adopt_product_data(raw_with_serial, tmp_path)
    with pytest.raises(AdoptionError, match="schon"):
        adoption_from_stored(new, DEVICE, [tmp_path], None)


def test_adopting_the_product_data_without_a_product_database_is_refused(tmp_path: Path, raw_with_serial: dict) -> None:
    with pytest.raises(AdoptionError, match="fehlt weiterhin"):
        adoption_from_stored(raw_with_serial, DEVICE, [tmp_path / "leer"], None)
@pytest.mark.integration


def test_the_button_adds_the_product_data_without_a_bus(tmp_path: Path) -> None:
    store = ProjectStore.create(tmp_path / "project.json", without_product(tmp_path), "Ohne Herstellerdaten")
    with TestClient(create_app(store=store)) as client:
        row = next(d for d in client.get("/api/devices").json() if d["id"] == DEVICE)
        assert row["product_data"]["state"] == "missing" and row["profile_problem"] is None
        refused = client.post(f"/api/devices/{DEVICE}/product-data/adopt", headers={"Origin": "http://testserver"})
        assert refused.status_code == 422 and "fehlt weiterhin" in refused.json()["detail"]
        product_database(store.product_data_folder)
        assert client.get(f"/api/devices/{DEVICE}").json()["product_data"]["can_adopt"] is True
        done = client.post(f"/api/devices/{DEVICE}/product-data/adopt", headers={"Origin": "http://testserver"})
        assert done.status_code == 200, done.text
        assert done.json()["device"]["product_data"] == {"state": "exact", "source": "product", "can_adopt": False}
    assert ProjectStore.open(store.path).data["devices"][DEVICE]["product_source"] == "product"


def test_adopting_the_product_data_takes_the_flags_of_the_reading(tmp_path: Path, monkeypatch) -> None:
    raw = without_product(tmp_path)
    product_database(tmp_path)
    device = {"communication": True, "read": True, "write": False, "transmit": True, "update": True, "read_on_init": False}
    monkeypatch.setattr("knxplain.devices.acquisition.captured_object_flags", lambda app, snapshot: {1: device})
    new, messages = adoption_from_stored(raw, DEVICE, [tmp_path], {"source_sha256": "x", "tables": {"links": [[1, "1/1/9"]]}})
    first = next(new["communication_objects"][i] for i in new["devices"][DEVICE]["communication_object_ids"]
                 if new["communication_objects"][i]["number"] == 1)
    assert first["flags"] == device and "Objekt 1: Flags aus dem Gerät übernommen." in messages
