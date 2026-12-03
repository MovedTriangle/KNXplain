import asyncio

import pytest
from devices.test_scan import FakeManagement
from devices.test_table_image import B_ADDRESSES, B_ASSOCIATIONS, M_ADDRESS, M_ASSOCIATION

from knxplain.projects import dry_run as dryrun
from knxplain.devices.table_data import RawTables
from knxplain.devices.tables import DeviceTables
from knxplain.projects.dry_run import compute_device_dry_run, planned_links
from knxplain.projects.model import ProjectModel

PROPERTY = RawTables("property", B_ADDRESSES, B_ASSOCIATIONS)
MEMORY = RawTables("memory", M_ADDRESS, M_ASSOCIATION, 0x4000, 0x4201)
ROOMY = {"address_max": 250, "association_max": 250}


def run(raw: RawTables, additions, capacity=ROOMY, expected=None):
    return compute_device_dry_run("1.1.6", "Taster", 0x07B0, raw, additions, capacity, expected)


def test_new_link_changes_both_tables() -> None:
    result = run(PROPERTY, [(13, "1/1/11")])
    assert result["status"] == "ok" and result["layout"] == "property" and result["mask"] == "0x07b0"
    assert result["additions"] == [{"object_number": 13, "address": "1/1/11", "already_in_device": False}]
    assert (result["address_table"]["old_size"], result["address_table"]["new_size"]) == (12, 14)
    assert (result["association_table"]["old_size"], result["association_table"]["new_size"]) == (24, 28)
    assert result["address_table"]["new_hex"] == "09 02 09 03 09 04 09 0b 11 02 12 02 32 01"
    assert "1/1/11" in result["after"]["addresses"] and "1/1/11" not in result["before"]["addresses"]
    assert [13, "1/1/11"] in result["after"]["links"] and [13, "1/1/11"] not in result["before"]["links"]
    assert result["reasons"] == []


def test_memory_layout_reports_where_the_tables_live() -> None:
    result = compute_device_dry_run("1.1.2", "Aktor", 0x0705, MEMORY, [(8, "1/1/19")], ROOMY)
    assert result["status"] == "ok"
    assert result["address_table"]["memory_address"] == "0x4000" and result["association_table"]["memory_address"] == "0x4201"
    assert result["address_table"]["new_hex"].startswith("14 11 02")  # count 20, own address 1.1.2


def test_link_already_in_device_means_unchanged() -> None:
    result = run(PROPERTY, [(1, "1/1/2")])
    assert result["status"] == "unchanged" and result["additions"][0]["already_in_device"] is True
    assert result["address_table"]["changed"] is False and result["association_table"]["changed"] is False


def test_capacity_is_checked_for_the_address_table() -> None:
    result = run(PROPERTY, [(13, "1/1/11")], capacity={"address_max": 6, "association_max": 250})
    assert result["status"] == "refused" and "Adresstabelle" in result["reasons"][0]
    assert "after" in result


def test_capacity_is_checked_for_the_association_table() -> None:
    result = run(PROPERTY, [(30, "1/1/2")], capacity={"address_max": 250, "association_max": 6})
    assert result["status"] == "refused" and "Zuordnungstabelle" in result["reasons"][0]


def test_memory_layout_counts_the_own_address_against_capacity() -> None:
    full = {"address_max": 19, "association_max": 255}
    assert compute_device_dry_run("1.1.2", "A", 0x0705, MEMORY, [(8, "1/0/0")], full)["status"] == "ok"
    assert compute_device_dry_run("1.1.2", "A", 0x0705, MEMORY, [(8, "1/1/19")], full)["status"] == "refused"


def test_unknown_capacity_is_a_warning_not_a_refusal() -> None:
    result = run(PROPERTY, [(13, "1/1/11")], capacity=None)
    assert result["status"] == "ok" and "unbekannt" in result["warnings"][0]


def test_object_number_that_does_not_fit_is_refused() -> None:
    result = compute_device_dry_run("1.1.2", "A", 0x0705, MEMORY, [(300, "1/1/19")], ROOMY)
    assert result["status"] == "refused" and "konnten nicht berechnet werden" in result["reasons"][0]


def test_compact_layout_is_read_only() -> None:
    raw = RawTables("property_compact", bytes.fromhex("0100" "0101"), bytes.fromhex("0102" "0203"))
    result = compute_device_dry_run("1.1.20", "IP", 0x07B0, raw, [(5, "0/1/0")], ROOMY)
    assert result["status"] == "refused" and "nur gelesen" in result["reasons"][0] and "address_table" not in result


def test_invalid_group_address_is_refused() -> None:
    assert run(PROPERTY, [(13, "99/0/0")])["status"] == "refused"


def test_device_that_already_differs_from_the_project_is_flagged() -> None:
    expected = DeviceTables("1.1.6", (), frozenset({(99, "9/9/9")}))
    result = run(PROPERTY, [(13, "1/1/11")], expected=expected)
    assert any("weicht schon vom Projekt ab" in w for w in result["warnings"])
    matching = run(PROPERTY, [(13, "1/1/11")], expected=PROPERTY.decode())
    assert not any("weicht schon" in w for w in matching["warnings"])


def test_planned_links_group_by_device(model: ProjectModel) -> None:
    plans = [
        {"changes": [{"kind": "create_group_address", "address": "1/1/8"},
                     {"kind": "link_object", "object_id": "d956304dff2b56398d1da7d0929d43d1/O-2", "address": "1/1/8"},
                     {"kind": "link_object", "object_id": "2917dbd20f7b5633ba519ca8077600e1/O-2", "address": "1/1/8"}]},
        {"changes": [{"kind": "link_object", "object_id": "2917dbd20f7b5633ba519ca8077600e1/O-4", "address": "1/1/8"}]},
    ]
    assert planned_links(model, plans) == {"d956304dff2b56398d1da7d0929d43d1": [(5, "1/1/8")], "2917dbd20f7b5633ba519ca8077600e1": [(2, "1/1/8"), (4, "1/1/8")]}


def test_dry_run_reads_each_device_and_reports_failures_separately(model: ProjectModel, monkeypatch: pytest.MonkeyPatch) -> None:
    async def read_mask(conn):
        return 0x07B0

    async def read_raw(conn, mask):
        if management.opened[-1] == "1.1.1":
            raise RuntimeError("boom")
        return PROPERTY

    monkeypatch.setattr(dryrun, "read_device_mask", read_mask)
    monkeypatch.setattr(dryrun, "read_raw_tables", read_raw)
    management = FakeManagement()
    plans = [{"changes": [{"kind": "link_object", "object_id": "d956304dff2b56398d1da7d0929d43d1/O-2", "address": "1/1/8"},
                          {"kind": "link_object", "object_id": "2917dbd20f7b5633ba519ca8077600e1/O-2", "address": "1/1/8"}]}]
    results = asyncio.run(dryrun.dry_run(management, model, model, plans))
    assert management.opened == ["1.1.2", "1.1.1"]
    by_device = {r["device"]: r for r in results}
    assert by_device["d956304dff2b56398d1da7d0929d43d1"]["status"] == "ok" and by_device["d956304dff2b56398d1da7d0929d43d1"]["name"] == "Taster"
    assert by_device["2917dbd20f7b5633ba519ca8077600e1"]["status"] == "refused" and "technical" in by_device["2917dbd20f7b5633ba519ca8077600e1"]
    assert "konnte nicht gelesen werden" in by_device["2917dbd20f7b5633ba519ca8077600e1"]["reasons"][0]
