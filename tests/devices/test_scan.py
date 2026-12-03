import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from xknx.exceptions import ManagementConnectionTimeout

from knxplain.devices import scan
from knxplain.devices.masks.errors import DeviceNotLoaded, UnsupportedLayout
from knxplain.devices.tables import DeviceTables
from knxplain.projects.model import ProjectModel
from knxplain.devices.scan import ScanBusy, ScanService, failure_reason, findings, scan_device

MATCHING = DeviceTables(None, ("1/1/1",), frozenset({(1, "1/1/1")}))
EMPTY = DeviceTables(None, (), frozenset())


class FakeManagement:
    def __init__(self) -> None:
        self.opened: list[str] = []

    @asynccontextmanager
    async def connection(self, address):
        self.opened.append(str(address))
        yield object()


def patch_reader(monkeypatch: pytest.MonkeyPatch, tables=MATCHING, error: Exception | None = None, mask: int = 0x0705) -> None:
    async def read_mask(conn):
        return mask

    async def read(conn, found_mask):
        if error:
            raise error
        return tables

    monkeypatch.setattr(scan, "read_device_mask", read_mask)
    monkeypatch.setattr(scan, "read_tables", read)


def run(coro):
    return asyncio.run(coro)


def test_scan_device_match(model: ProjectModel, monkeypatch: pytest.MonkeyPatch) -> None:
    patch_reader(monkeypatch)
    row = run(scan_device(FakeManagement(), model, '2917dbd20f7b5633ba519ca8077600e1'))
    assert row["status"] == "match" and row["mask"] == "0x0705" and row["name"] == "Aktor"
    assert row["missing_in_device"] == [] and row["extra_in_device"] == []


def test_scan_device_differs(model: ProjectModel, monkeypatch: pytest.MonkeyPatch) -> None:
    patch_reader(monkeypatch, tables=DeviceTables(None, ("1/1/7",), frozenset({(2, "1/1/7")})))
    row = run(scan_device(FakeManagement(), model, '2917dbd20f7b5633ba519ca8077600e1'))
    assert row["status"] == "differs"
    assert row["missing_in_device"] == [[1, "1/1/1"]] and row["extra_in_device"] == [[2, "1/1/7"]]


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (ManagementConnectionTimeout("no ack"), "no_response"),
        (DeviceNotLoaded("state 3"), "not_loaded"),
        (UnsupportedLayout("odd"), "unsupported"),
        (RuntimeError("boom"), "error"),
    ],
)
def test_scan_device_failures_become_rows(model: ProjectModel, monkeypatch: pytest.MonkeyPatch, error: Exception, reason: str) -> None:
    patch_reader(monkeypatch, error=error)
    row = run(scan_device(FakeManagement(), model, '2917dbd20f7b5633ba519ca8077600e1'))
    assert row["status"] == "error" and row["reason"] == reason and type(error).__name__ in row["error"]
    assert failure_reason(error) == reason


def test_findings_describe_both_directions(model: ProjectModel) -> None:
    row = {"device_id": "2917dbd20f7b5633ba519ca8077600e1", "address": "1.1.1", "missing_in_device": [[1, "1/1/1"]], "extra_in_device": [[9, "1/1/9"]]}
    missing, extra = findings(model, row)
    assert missing["kind"] == "missing" and missing["address_name"] == "Küche-Licht"
    assert missing["object_label"] == "Channel – Switch (Objekt 1)" and missing["object_in_project"] is True
    assert extra["kind"] == "extra" and extra["address_name"] is None
    assert extra["object_label"] == "Objekt 9" and extra["object_in_project"] is False


def test_service_scans_all_real_devices_and_persists(model: ProjectModel, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    patch_reader(monkeypatch)
    path = tmp_path / "scan.json"
    management = FakeManagement()

    async def scenario() -> dict:
        service = ScanService(model, path)
        service.start(management)
        assert service.running
        with pytest.raises(ScanBusy):
            service.start(management)
        await service._task
        return service.snapshot()

    snapshot = run(scenario())
    assert management.opened == ["1.1.1", "1.1.2"]
    assert snapshot["state"] == "idle" and snapshot["progress"] == {"done": 2, "total": 2, "current": None}
    assert [r["address"] for r in snapshot["rows"]] == ["1.1.1", "1.1.2"] and snapshot["finished"]
    reloaded = ScanService(model, path).snapshot()
    assert [r["address"] for r in reloaded["rows"]] == ["1.1.1", "1.1.2"]


def test_service_rescans_single_device_and_keeps_other_rows(model: ProjectModel, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    patch_reader(monkeypatch)
    management = FakeManagement()

    async def scenario() -> dict:
        service = ScanService(model, tmp_path / "scan.json")
        service.start(management)
        await service._task
        patch_reader(monkeypatch, error=DeviceNotLoaded("state 3"))
        service.start(management, ["d956304dff2b56398d1da7d0929d43d1"])
        await service._task
        return service.snapshot()

    rows = {r["address"]: r for r in run(scenario())["rows"]}
    assert rows["1.1.1"]["status"] == "match" and rows["1.1.2"]["reason"] == "not_loaded"


def test_service_rejects_unknown_devices(model: ProjectModel) -> None:
    async def scenario() -> None:
        ScanService(model).start(FakeManagement(), ["9.9.9"])

    with pytest.raises(ValueError, match="9.9.9"):
        run(scenario())


def test_service_rejects_legacy_list_file(model, tmp_path):
    path = tmp_path / 'scan.json'
    path.write_text('[]')
    with pytest.raises(ValueError, match='nicht unterstützt'):
        ScanService(model, path)
