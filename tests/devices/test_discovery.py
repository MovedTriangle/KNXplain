import asyncio
import copy
from pathlib import Path

import pytest
from conftest import RAW
from devices.test_scan import FakeManagement
from xknx.exceptions import ManagementConnectionRefused
from xknx.management import management as xknx_management

from knxplain.devices import discovery
from knxplain.products.application import ProductInfo
from knxplain.devices.masks.catalog import MaskCatalog
from knxplain.devices.masks.errors import DeviceNotLoaded
from knxplain.devices.reader import ProgramVersion
from knxplain.devices.table_data import RawTables
from knxplain.devices.discovery import DiscoveryService, ack_timeout, classify, inspect_device, probe_address, probe_range
from knxplain.projects.model import ProjectModel

PROGRAM = ProgramVersion(0x0083, 311, 32)
INDEX = {(0x0083, 311, 32): {"file": Path("MDT_IP.knxprod"), "id": "M-0083_A-0137-20-7EB2", "name": "IP Router"}}


def run(coro):
    return asyncio.run(coro)


def project_model() -> ProjectModel:
    raw = copy.deepcopy(RAW)
    raw["devices"]["2917dbd20f7b5633ba519ca8077600e1"]["application"] = "M-0083_A-0137-20-7EB2"
    raw["devices"]["d956304dff2b56398d1da7d0929d43d1"]["application"] = "M-0083_A-0137-20-7EB2"
    return ProjectModel(raw)


def test_ack_timeout_is_patched_and_restored_even_after_an_error() -> None:
    original = xknx_management.MANAGEMENT_ACK_TIMEOUT
    with ack_timeout(0.1):
        assert xknx_management.MANAGEMENT_ACK_TIMEOUT == 0.1
    assert xknx_management.MANAGEMENT_ACK_TIMEOUT == original
    with pytest.raises(RuntimeError), ack_timeout(0.1):
        raise RuntimeError
    assert xknx_management.MANAGEMENT_ACK_TIMEOUT == original


@pytest.mark.parametrize("answer", [True, False])
def test_probe_address_reports_what_the_check_says(monkeypatch: pytest.MonkeyPatch, answer: bool) -> None:
    async def check(conn):
        return answer

    monkeypatch.setattr(discovery, "nm_individual_address_check_conn", check)
    management = FakeManagement()
    assert run(probe_address(management, "1.1.7")) is answer
    assert management.opened == ["1.1.7"]


def test_a_refused_connection_still_means_the_device_exists(monkeypatch: pytest.MonkeyPatch) -> None:
    async def check(conn):
        raise ManagementConnectionRefused("disconnect")

    monkeypatch.setattr(discovery, "nm_individual_address_check_conn", check)
    assert run(probe_address(FakeManagement(), "1.1.7")) is True


def fake_probe(present: set[str], failing: set[str] = frozenset(), tracker: dict | None = None):
    async def probe(management, address):
        if tracker is not None:
            tracker["now"] += 1
            tracker["max"] = max(tracker["max"], tracker["now"])
            await asyncio.sleep(0)
            tracker["now"] -= 1
        if address in failing:
            raise RuntimeError("boom")
        return address in present

    return probe


def test_probe_range_returns_present_addresses_sorted_by_number(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(discovery, "probe_address", fake_probe({"1.1.10", "1.1.2", "1.1.9"}))
    assert run(probe_range(FakeManagement(), "1.1", 1, 12)) == ["1.1.2", "1.1.9", "1.1.10"]


def test_probe_range_limits_concurrency_and_reports_progress(monkeypatch: pytest.MonkeyPatch) -> None:
    tracker = {"now": 0, "max": 0}
    monkeypatch.setattr(discovery, "probe_address", fake_probe(set(), tracker=tracker))
    seen = []
    run(probe_range(FakeManagement(), "1.1", 1, 20, concurrency=4, on_progress=lambda done, total, address: seen.append((done, total))))
    assert tracker["max"] <= 4 and tracker["max"] > 1
    assert [d for d, _ in seen] == list(range(1, 21)) and {t for _, t in seen} == {20}


def test_one_failing_address_does_not_stop_the_search(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(discovery, "probe_address", fake_probe({"1.1.3"}, failing={"1.1.2"}))
    assert run(probe_range(FakeManagement(), "1.1", 1, 4)) == ["1.1.3"]


def patch_inspection(
    monkeypatch: pytest.MonkeyPatch, *, tables_error: Exception | None = None, program: ProgramVersion | None = PROGRAM,
    products: list[ProductInfo] | None = None, order_info: str = "PIP100%",
) -> None:
    async def mask(conn):
        return 0x07B0

    async def version(conn, profile):
        return program

    async def order(conn, profile):
        return order_info

    async def tables(conn, found_mask):
        if tables_error:
            raise tables_error
        return RawTables("property", bytes.fromhex("0902" "0903"), bytes.fromhex("00010001" "00020002"))

    monkeypatch.setattr(discovery, "read_device_mask", mask)
    monkeypatch.setattr(discovery, "read_program_version", version)
    monkeypatch.setattr(discovery, "read_raw_tables", tables)
    monkeypatch.setattr(discovery, "read_order_info", order)
    candidates = products if products is not None else [ProductInfo("Hw", "IP Router Product", "ORD-1")]
    monkeypatch.setattr(discovery, "read_products", lambda path, app_id: candidates)
    monkeypatch.setattr(discovery, "read_manufacturer_name", lambda path, manufacturer: "MDT technologies")


def test_a_device_is_read_and_described_by_its_product_database(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_inspection(monkeypatch)
    found = run(inspect_device(FakeManagement(), "1.1.20", INDEX, {}))
    assert found["mask"] == "0x07b0" and found["program"] == {"manufacturer": 0x0083, "number": 311, "version": 32}
    assert found["application"] == {"id": "M-0083_A-0137-20-7EB2", "name": "IP Router", "file": "MDT_IP.knxprod", "version": 32, "exact": True}
    assert found["product"] == {"name": "IP Router Product", "hardware": "Hw", "order_number": "ORD-1"}
    assert found["manufacturer_name"] == "MDT technologies" and found["problem"] is None
    assert found["tables"] == {"group_addresses": ["1/1/2", "1/1/3"], "links": [[1, "1/1/2"], [2, "1/1/3"]]}


TWO_VARIANTS = [ProductInfo("Hw", "AKS-1216.03 Switch Actuator 16A", "AKS-1216.03"), ProductInfo("Hw", "AKS-1210.03 Switch Actuator 10A", "AKS-1210.03")]


def test_the_order_info_of_the_device_decides_between_products_sharing_an_application(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_inspection(monkeypatch, products=TWO_VARIANTS, order_info="1210S")
    found = run(inspect_device(FakeManagement(), "1.1.2", INDEX, {}))
    assert found["product"]["order_number"] == "AKS-1210.03" and found["product_candidates"] == [] and found["order_info"] == "1210S"


def test_without_a_clear_order_info_the_candidates_are_listed_instead_of_guessing(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_inspection(monkeypatch, products=TWO_VARIANTS, order_info="")
    found = run(inspect_device(FakeManagement(), "1.1.2", INDEX, {}))
    assert found["product"] is None
    assert found["product_candidates"] == ["AKS-1216.03 Switch Actuator 16A", "AKS-1210.03 Switch Actuator 10A"]


def test_manufacturer_names_are_looked_up_once_per_manufacturer(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_inspection(monkeypatch)
    calls = []
    monkeypatch.setattr(discovery, "read_manufacturer_name", lambda path, manufacturer: calls.append(manufacturer) or "MDT")
    names: dict = {}
    run(inspect_device(FakeManagement(), "1.1.20", INDEX, names))
    run(inspect_device(FakeManagement(), "1.1.21", INDEX, names))
    assert calls == ["M-0083"]


def test_a_newer_version_in_the_product_database_still_names_the_device_but_is_marked(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_inspection(monkeypatch, program=ProgramVersion(0x0083, 311, 31))  # the device runs version 31, the file describes 32
    found = run(inspect_device(FakeManagement(), "1.1.20", INDEX, {}))
    assert found["application"]["version"] == 32 and found["application"]["exact"] is False
    assert found["product"]["name"] == "IP Router Product" and found["program"]["version"] == 31


def test_an_application_without_product_database_is_reported_as_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_inspection(monkeypatch)
    found = run(inspect_device(FakeManagement(), "1.1.20", {}, {}))
    assert found["application"] is None and found["product"] is None and found["program"]["number"] == 311


def test_tables_that_cannot_be_read_leave_the_rest_intact(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_inspection(monkeypatch, tables_error=RuntimeError("odd layout"))
    found = run(inspect_device(FakeManagement(), "1.1.20", INDEX, {}))
    assert found["tables"] is None and found["program"] is not None and "gelesen" in found["problem"] and "odd layout" in found["technical"]


def test_a_device_that_does_not_answer_becomes_a_problem_text(monkeypatch: pytest.MonkeyPatch) -> None:
    async def mask(conn):
        raise TimeoutError("no answer")

    monkeypatch.setattr(discovery, "read_device_mask", mask)
    found = run(inspect_device(FakeManagement(), "1.1.20", INDEX, {}))
    assert "antwortet nicht" in found["problem"] and found["program"] is None


def test_a_device_without_a_loaded_application_carries_the_reason_code(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_inspection(monkeypatch, tables_error=DeviceNotLoaded("Load state of object 2 is 0 (unloaded)"))
    found = run(inspect_device(FakeManagement(), "1.1.27", INDEX, {}))
    assert found["reason"] == "not_loaded" and found["program"] is not None and "nicht geladen" in found["problem"]


def test_a_readable_device_has_no_reason_code(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_inspection(monkeypatch)
    assert "reason" not in run(inspect_device(FakeManagement(), "1.1.20", INDEX, {}))


SERIAL = bytes.fromhex("00837b821459")


def patch_property_read(monkeypatch: pytest.MonkeyPatch, answer: bytes | Exception = SERIAL) -> list[tuple]:
    reads: list[tuple] = []

    async def read(conn, object_index, property_id, count, start):
        reads.append((object_index, property_id, count, start))
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(discovery, "dmp_interface_object_read_r", read)
    return reads


def test_the_serial_number_is_read_where_the_mask_declares_it(monkeypatch: pytest.MonkeyPatch) -> None:
    reads = patch_property_read(monkeypatch)
    assert run(discovery.read_serial_number(object(), MaskCatalog().resolve(0x07B0))) == "00837b821459"
    assert reads == [(0, 11, 1, 1)]


def test_a_mask_without_serial_number_resource_is_not_asked(monkeypatch: pytest.MonkeyPatch) -> None:
    reads = patch_property_read(monkeypatch)
    assert run(discovery.read_serial_number(object(), MaskCatalog().resolve(0x0010))) is None
    assert reads == []


def test_an_invalid_serial_number_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_property_read(monkeypatch, bytes(6))
    with pytest.raises(ValueError):
        run(discovery.read_serial_number(object(), MaskCatalog().resolve(0x07B0)))


def test_the_found_device_carries_its_serial_number(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_inspection(monkeypatch)
    patch_property_read(monkeypatch)
    assert run(inspect_device(FakeManagement(), "1.1.20", INDEX, {}))["serial_number"] == "00837b821459"


def test_a_serial_number_that_cannot_be_read_is_not_a_problem_of_the_device(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_inspection(monkeypatch)
    patch_property_read(monkeypatch, TimeoutError("no answer"))
    found = run(inspect_device(FakeManagement(), "1.1.20", INDEX, {}))
    assert found["serial_number"] is None and found["problem"] is None and found["program"] is not None


def found_device(address: str, number: int = 311, version: int = 32, links=(), groups=()) -> dict:
    return {"address": address, "program": {"manufacturer": 0x0083, "number": number, "version": version},
            "tables": {"group_addresses": list(groups), "links": [list(link) for link in links]}}


@pytest.mark.parametrize("found, status", [
    pytest.param(found_device("1.1.99"), "new", id="new"),
    pytest.param({**found_device("1.1.1"), "program": None}, "unreadable", id="unreadable"),
    pytest.param(found_device("1.1.1", version=33), "other_application", id="other_application"),
    pytest.param(found_device("1.1.1", number=65535, version=255), "no_application", id="no_application"),
    pytest.param(found_device("1.1.99", number=65535, version=255), "new", id="new_without_application")])
def test_classification_status_against_the_project(found, status) -> None:
    assert classify(project_model(), found)["status"] == status


@pytest.mark.parametrize("found, differences", [
    pytest.param(found_device("1.1.1", links=[(1, "1/1/1")], groups=["1/1/1"]), 0, id="same"),
    pytest.param(found_device("1.1.1", links=[(1, "1/1/1"), (9, "1/1/7")], groups=["1/1/1", "1/1/7"]), 1,
                 id="extra_link"),
    pytest.param(found_device("1.1.1"), 1, id="missing_link"),
    pytest.param({**found_device("1.1.1"), "tables": None}, None, id="tables_unreadable")])
def test_a_known_device_counts_its_differences_to_the_project(found, differences) -> None:
    assert classify(project_model(), found) == {"status": "known", "differences": differences}


def patch_service(monkeypatch: pytest.MonkeyPatch, quick: list[str], confirm_present: set[str]) -> list[str]:
    inspected: list[str] = []

    async def search(management, prefix, first, last, **kwargs):
        kwargs["on_progress"](last - first + 1, last - first + 1, f"{prefix}.{last}")
        return quick

    async def inspect(management, address, index, names, *, catalog=None):
        inspected.append(address)
        return found_device(address, links=[(1, "1/1/1")], groups=["1/1/1"])

    monkeypatch.setattr(discovery, "probe_range", search)
    monkeypatch.setattr(discovery, "probe_address", fake_probe(confirm_present))
    monkeypatch.setattr(discovery, "inspect_device", inspect)
    monkeypatch.setattr(discovery, "index_applications", lambda paths: {})
    return inspected


def test_service_searches_confirms_silent_project_devices_and_reads_the_found_ones(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    inspected = patch_service(monkeypatch, quick=["1.1.1", "1.1.50"], confirm_present=set())

    async def scenario() -> dict:
        service = DiscoveryService(project_model(), [], tmp_path / "discovery.json")
        service.start(FakeManagement(), "1.1", 1, 60)
        assert service.running
        await service._task
        return service.snapshot()

    snapshot = run(scenario())
    assert inspected == ["1.1.1", "1.1.50"] and snapshot["state"] == "idle" and snapshot["line"] == "1.1" and snapshot["finished"]
    assert {d["address"]: d["status"] for d in snapshot["devices"]} == {"1.1.1": "known", "1.1.50": "new"}
    assert snapshot["not_found"] == [{"device_id":"d956304dff2b56398d1da7d0929d43d1","address": "1.1.2", "name": "Taster"}]
    reloaded = DiscoveryService(project_model(), [], tmp_path / "discovery.json").snapshot()
    assert [d["address"] for d in reloaded["devices"]] == ["1.1.1", "1.1.50"]


def test_a_silent_project_device_that_answers_the_second_time_counts_as_found(monkeypatch: pytest.MonkeyPatch) -> None:
    inspected = patch_service(monkeypatch, quick=["1.1.1"], confirm_present={"1.1.2"})

    async def scenario() -> dict:
        service = DiscoveryService(project_model())
        service.start(FakeManagement(), "1.1", 1, 10)
        await service._task
        return service.snapshot()

    snapshot = run(scenario())
    assert inspected == ["1.1.1", "1.1.2"] and snapshot["not_found"] == []


def test_devices_outside_the_searched_range_are_not_reported_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_service(monkeypatch, quick=[], confirm_present=set())

    async def scenario() -> dict:
        service = DiscoveryService(project_model())
        service.start(FakeManagement(), "1.1", 50, 60)
        await service._task
        return service.snapshot()

    assert run(scenario())["not_found"] == []


@pytest.mark.parametrize(("line", "first", "last"), [("x", 1, 10), ("1", 1, 10), ("16.1", 1, 10), ("1.1", 0, 10), ("1.1", 5, 4), ("1.1", 1, 255)])
def test_service_rejects_invalid_searches(line: str, first: int, last: int) -> None:
    async def scenario() -> None:
        DiscoveryService(project_model()).start(FakeManagement(), line, first, last)

    with pytest.raises(ValueError):
        run(scenario())


def test_service_does_not_start_twice(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_service(monkeypatch, quick=[], confirm_present=set())

    async def scenario() -> None:
        service = DiscoveryService(project_model())
        service.start(FakeManagement(), "1.1", 1, 10)
        with pytest.raises(RuntimeError):
            service.start(FakeManagement(), "1.1", 1, 10)
        await service._task

    run(scenario())


def test_unreadable_file_is_ignored(tmp_path: Path) -> None:
    path = tmp_path / "discovery.json"
    path.write_text("{not json")
    assert DiscoveryService(project_model(), [], path).snapshot()["devices"] == []


def test_unknown_mask_keeps_the_descriptor_and_never_probes_properties(monkeypatch):
    async def mask(conn):
        return 0xFFFF
    async def forbidden(*args, **kwargs):
        pytest.fail('No property or table reads are allowed before a supported mask is selected')
    monkeypatch.setattr(discovery, 'read_device_mask', mask)
    monkeypatch.setattr(discovery, 'read_order_info', forbidden)
    monkeypatch.setattr(discovery, 'read_program_version', forbidden)
    monkeypatch.setattr(discovery, 'read_raw_tables', forbidden)
    found = run(inspect_device(FakeManagement(), '1.1.20', {}, {}))
    assert found['mask'] == '0xffff'
    assert found['reason'] == 'unsupported'
    assert found['program'] is None and found['tables'] is None


def test_conflicting_product_mask_sources_are_reported_not_applied():
    from knxplain.devices.masks.catalog import MaskCatalog
    from xml.etree.ElementTree import fromstring
    catalog = MaskCatalog()
    for model in ('SystemB', 'BimM112'):
        catalog.add(fromstring(f'<MaskVersion Id="MV-07B0" ManagementModel="{model}"/>'), source=model, sha256='a'*64)
    profile = catalog.resolve(0x07B0)
    assert profile.management_model == 'SystemB' and profile.family == 'system_b'
    assert [d['source'] for d in profile.describe()['product_deviations']] == ['SystemB', 'BimM112']


def test_discovery_keeps_a_device_with_a_removed_mask(monkeypatch: pytest.MonkeyPatch) -> None:
    from master_data_fixtures import install
    install()
    patch_inspection(monkeypatch)

    async def mask(conn):
        return 0x1900

    monkeypatch.setattr(discovery, "read_device_mask", mask)
    found = run(inspect_device(FakeManagement(), "1.1.20", INDEX, {}))
    assert found["mask"] == "0x1900" and found["observation_id"] and found["program"] is None
    assert "entfallen" in found["technical"] and found["problem"]
