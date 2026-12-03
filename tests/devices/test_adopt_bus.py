import asyncio
import zipfile
from pathlib import Path

import pytest
from conftest import RAW
from devices.test_adopt import fixed_new_device_id
from application_fixtures import A, HARDWARE, MASTER, app_xml, product_database
from devices.test_scan import FakeManagement

from knxplain.devices import acquisition as adopt_bus
from knxplain.devices.acquisition import AdoptionError, DeviceReport, adoption_from_report, read_device_report
from knxplain.devices.reader import ProgramVersion
from knxplain.devices.table_data import RawTables
from knxplain.devices.tables import DeviceTables

TABLES = DeviceTables(None, ("1/1/9",), frozenset({(1, "1/1/9")}))


def report(program: ProgramVersion | None = ProgramVersion(1, 311, 32), order_info: str = "") -> DeviceReport:
    return DeviceReport(0x07B0, program, order_info, TABLES)


def test_a_device_is_described_from_its_report_and_the_projects_product_database(tmp_path: Path) -> None:
    product_database(tmp_path)
    new, messages = adoption_from_report(RAW, "1.1.7", report(), [tmp_path])
    device = new["devices"]["929a318b0985597bb2521292262c1dee"]
    assert (device["name"], device["manufacturer_name"], device["order_number"], device["application"]) == ("Product One", "Acme", "ORD1", A)
    assert "1/1/9" in new["group_addresses"] and any("übernommen" in m for m in messages)


@pytest.mark.parametrize("program, message", [
    pytest.param(None, "meldet seine Applikation nicht", id="program_not_reported"),
    pytest.param(ProgramVersion(0xFFFF, 0xFFFF, 0xFF), "keine Applikation geladen", id="no_application_loaded")])
def test_a_device_without_application_cannot_be_described(tmp_path: Path, program, message) -> None:
    product_database(tmp_path)
    with pytest.raises(AdoptionError, match=message):
        adoption_from_report(RAW, "1.1.7", report(program=program), [tmp_path])


def test_an_application_version_missing_in_the_product_database_adopts_the_device_without_product_data(tmp_path: Path) -> None:
    product_database(tmp_path)
    new, messages = adoption_from_report(RAW, "1.1.7", report(program=ProgramVersion(1, 311, 33), order_info="X-1"), [tmp_path])
    assert any("Applikation 311 in Version 33" in m and "Herstellerdaten übernehmen" in m for m in messages)
    device = next(d for d in new["devices"].values() if d["individual_address"] == "1.1.7")
    assert device["product_source"] == "device" and device["hardware_name"] == "X-1"
    assert device["application"] == "M-0001_A-0137-21-" and device["communication_object_ids"] == []
    assert "table_capacity" not in device and "1/1/9" not in new["group_addresses"]


def test_a_missing_product_database_is_reported_as_missing() -> None:
    _, messages = adoption_from_report(RAW, "1.1.7", report(), [])
    assert any("fehlt eine Produktdatenbank" in m for m in messages)


def test_the_order_info_decides_between_products_and_a_tie_is_reported(tmp_path: Path) -> None:
    shared = HARDWARE.replace("HP-9-9", "HP-1").replace('Name=""', 'Name="Hw Two"').replace("ORD2", "ORD1X")
    path = tmp_path / "shared.knxprod"
    xml = app_xml("").replace('Name="Test"', 'Name="Test" ApplicationNumber="311" ApplicationVersion="32"')
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(f"M-0001/{A}.xml", xml)
        archive.writestr("M-0001/Hardware.xml", shared)
        archive.writestr("knx_master.xml", MASTER)
    undecided, messages = adoption_from_report(RAW, "1.1.7", report(order_info="ORD"), [tmp_path])
    assert any("Mehrere Produkte" in m for m in messages) and undecided["devices"]["929a318b0985597bb2521292262c1dee"]["order_number"] == ""
    decided, messages = adoption_from_report(RAW, "1.1.7", report(order_info="ORD1X"), [tmp_path])
    assert decided["devices"]["929a318b0985597bb2521292262c1dee"]["order_number"] == "ORD1X" and not any("Mehrere" in m for m in messages)


def test_the_report_collects_what_the_reads_return(monkeypatch: pytest.MonkeyPatch) -> None:
    async def mask(conn):
        return 0x07B0

    async def order(conn, profile):
        return "0816S"

    async def program(conn, profile):
        return ProgramVersion(0x83, 21, 50)

    async def tables(conn, found_mask):
        return RawTables("property", bytes.fromhex("0902"), bytes.fromhex("00010001"))

    for name, function in (("read_device_mask", mask), ("read_order_info", order), ("read_program_version", program), ("read_raw_tables", tables)):
        monkeypatch.setattr(adopt_bus, name, function)
    management = FakeManagement()
    found = asyncio.run(read_device_report(management, "1.1.28"))
    assert management.opened == ["1.1.28"]
    assert (found.mask, found.order_info, found.program.number) == (0x07B0, "0816S", 21)
    assert found.tables.links == {(1, "1/1/2")}
