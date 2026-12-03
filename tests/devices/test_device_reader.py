import asyncio
from types import SimpleNamespace

import pytest
from xknx.exceptions import ManagementConnectionError

from knxplain.devices import reader as device_reader
from knxplain.devices.masks.errors import DeviceNotLoaded, UnsupportedLayout, UnsupportedMask
from knxplain.devices.reader import read_raw_tables, read_tables

OBJECT_TYPES = {1: 1, 2: 2}
STANDARD = {1: 132, 2: 148}  # address table 2 byte elements, association table 4 byte elements (with write flag)
COMPACT = {1: 132, 2: 146}  # association table with 2 byte elements (MDT IP module)


class FakeConnection:
    """Answers property description requests with a fixed element type and capacity per object index."""

    def __init__(self, element_types: dict[int, int] | None = None, capacity: int = 250) -> None:
        self._types = element_types or STANDARD
        self._capacity = capacity

    async def request(self, payload):
        description = SimpleNamespace(property_id=payload.property_id, type_=self._types[payload.object_index], max_count=self._capacity)
        return SimpleNamespace(payload=description)


def fake_reader(load_state: int = 1, count: int = 2, silent_type_at: int | None = None, tables: dict[int, bytes] | None = None):
    """Fake dmp_interface_object_read_r for a device with tiny tables. `tables` maps object index to its element bytes."""
    tables = tables or {1: bytes.fromhex("0902" "0903"), 2: bytes.fromhex("00010001" "00020002")}
    size = {1: 2, 2: len(tables[2]) // max(count, 1) if count and count <= len(tables[2]) else 4}

    async def read(conn, index, pid, count_=1, start=1, max_apdu=15):
        if pid == device_reader.PID_MAX_APDU_LENGTH:
            return (55).to_bytes(2, "big")
        if pid == device_reader.PID_OBJECT_TYPE:
            if index == silent_type_at:
                raise ManagementConnectionError("nr_of_elem=0")
            return OBJECT_TYPES[index].to_bytes(2, "big")
        if pid == device_reader.PID_LOAD_STATE_CONTROL:
            return bytes([load_state])
        if pid == device_reader.PID_TABLE and start == 0:
            return count.to_bytes(2, "big")
        element = size[index] if index in size else 2
        data = tables[index]
        return data[(start - 1) * element : (start - 1 + count_) * element].ljust(count_ * element, b"\x00")

    return read


def test_reads_system_b_tables(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(device_reader, "dmp_interface_object_read_r", fake_reader())
    raw = asyncio.run(read_raw_tables(FakeConnection(), 0x07B0))
    assert raw.layout == "property"
    tables = raw.decode()
    assert tables.group_addresses == ("1/1/2", "1/1/3")
    assert tables.links == {(1, "1/1/2"), (2, "1/1/3")}


def test_table_is_recognised_by_element_format_when_the_device_does_not_answer_the_type(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(device_reader, "dmp_interface_object_read_r", fake_reader(silent_type_at=2))
    tables = asyncio.run(read_tables(FakeConnection({1: 132, 2: 148}), 0x07B0))
    assert tables.links == {(1, "1/1/2"), (2, "1/1/3")}


def test_silent_object_with_the_wrong_element_format_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(device_reader, "dmp_interface_object_read_r", fake_reader(silent_type_at=2))
    with pytest.raises(ManagementConnectionError, match="does not look like"):
        asyncio.run(read_tables(FakeConnection({1: 132, 2: 132}), 0x07B0))  # 2 byte elements are an address table


def test_a_wrong_type_value_is_still_rejected_without_the_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(OBJECT_TYPES, 2, 9)
    monkeypatch.setattr(device_reader, "dmp_interface_object_read_r", fake_reader())
    with pytest.raises(ManagementConnectionError, match="has type 9"):
        asyncio.run(read_tables(FakeConnection(), 0x07B0))


def test_unloaded_device_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(device_reader, "dmp_interface_object_read_r", fake_reader(load_state=3))
    with pytest.raises(DeviceNotLoaded, match="3 \\(Ladefehler\\)"):
        asyncio.run(read_tables(FakeConnection(), 0x07B0))


def test_unknown_table_element_types_are_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(device_reader, "dmp_interface_object_read_r", fake_reader())
    with pytest.raises(UnsupportedLayout, match="Unbekannte Tabellenelement-Typen"):
        asyncio.run(read_tables(FakeConnection({1: 132, 2: 150}), 0x07B0))


# Real elements of the MDT IP module 1.1.20: the device reports a count of 0x0300 although it holds more entries.
IP_ADDRESSES = bytes.fromhex("0100" "0101" "0501" "1003" "1100" "1101")
IP_ASSOCIATIONS = bytes.fromhex("0301" "0102" "0203" "0404" "0505" "0606")


def test_implausible_element_count_reads_to_capacity_and_drops_trailing_empty_elements(monkeypatch: pytest.MonkeyPatch) -> None:
    padded = {1: IP_ADDRESSES + bytes(2 * 20), 2: IP_ASSOCIATIONS + bytes(2 * 20)}
    monkeypatch.setattr(device_reader, "dmp_interface_object_read_r", fake_reader(count=0x0300, tables=padded))
    raw = asyncio.run(read_raw_tables(FakeConnection(COMPACT, capacity=26), 0x07B0))
    assert raw.layout == "property_compact"
    assert raw.address == IP_ADDRESSES and raw.association == IP_ASSOCIATIONS
    tables = raw.decode()
    assert tables.group_addresses == ("0/1/0", "0/1/1", "0/5/1", "2/0/3", "2/1/0", "2/1/1")
    assert tables.links == {(1, "0/5/1"), (2, "0/1/0"), (3, "0/1/1"), (4, "2/0/3"), (5, "2/1/0"), (6, "2/1/1")}


def test_plausible_count_is_still_trusted_on_the_compact_layout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(device_reader, "dmp_interface_object_read_r", fake_reader(count=3, tables={1: IP_ADDRESSES, 2: IP_ASSOCIATIONS}))
    raw = asyncio.run(read_raw_tables(FakeConnection(COMPACT, capacity=255), 0x07B0))
    assert raw.address == IP_ADDRESSES[:6] and raw.association == IP_ASSOCIATIONS[:6]


def program_version_reader(types: dict[int, int], data: bytes = bytes.fromhex("0083" "0137" "20")):
    """Fake reader: object types per index (missing index = object does not answer) and a program version value."""

    async def read(conn, index, pid, count_=1, start=1, max_apdu=15):
        if pid == device_reader.PID_OBJECT_TYPE:
            if index not in types:
                raise ManagementConnectionError("nr_of_elem=0")
            return types[index].to_bytes(2, "big")
        assert pid == device_reader.PID_PROGRAM_VERSION and types[index] == 3
        return data

    return read


def test_program_version_is_read_from_the_application_object(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(device_reader, "dmp_interface_object_read_r", program_version_reader({0: 0, 1: 1, 2: 2, 4: 3}))
    version = asyncio.run(device_reader.read_program_version(None, 0x07B0))
    assert (version.manufacturer, version.number, version.version) == (0x0083, 311, 32)


def test_program_version_is_none_without_application_object_or_with_odd_data(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(device_reader, "dmp_interface_object_read_r", program_version_reader({0: 0, 1: 1}))
    assert asyncio.run(device_reader.read_program_version(None, 0x07B0)) is None
    monkeypatch.setattr(device_reader, "dmp_interface_object_read_r", program_version_reader({3: 3}, data=b"\x00\x01"))
    assert asyncio.run(device_reader.read_program_version(None, 0x07B0)) is None


def test_order_info_is_returned_as_readable_text(monkeypatch: pytest.MonkeyPatch) -> None:
    async def read(conn, index, pid, count_=1, start=1, max_apdu=15):
        assert (index, pid) == (0, device_reader.PID_ORDER_INFO)
        return bytes.fromhex("1530383136ffff030f53")  # real order info of an MDT actuator, type number 0816

    monkeypatch.setattr(device_reader, "dmp_interface_object_read_r", read)
    assert asyncio.run(device_reader.read_order_info(None, 0x07B0)) == "0816S"


def test_missing_order_info_is_an_empty_text(monkeypatch: pytest.MonkeyPatch) -> None:
    async def read(conn, index, pid, count_=1, start=1, max_apdu=15):
        raise ManagementConnectionError("nr_of_elem=0")

    monkeypatch.setattr(device_reader, "dmp_interface_object_read_r", read)
    assert asyncio.run(device_reader.read_order_info(None, 0x07B0)) == ""


def test_unknown_mask_is_reported() -> None:
    with pytest.raises(UnsupportedMask):
        asyncio.run(read_tables(FakeConnection(), 0xFFFF))


@pytest.mark.parametrize('mask,index', [(0x0705, 3), (0x07B0, 4)])
def test_each_family_reads_only_its_application_object(monkeypatch, mask, index):
    asked = []
    async def read(conn, obj, pid, *args):
        asked.append((obj, pid))
        assert obj == index
        return b'\0\x03' if pid == 1 else bytes.fromhex('0083001520')
    monkeypatch.setattr(device_reader, 'dmp_interface_object_read_r', read)
    found = asyncio.run(device_reader.read_program_version(None, mask))
    assert found.number == 21
    assert asked == [(index, 1), (index, 13)]


def test_application_object_comes_from_the_mask_file_not_the_product(monkeypatch):
    from knxplain.devices.masks.catalog import MaskCatalog
    from xml.etree.ElementTree import fromstring
    catalog = MaskCatalog()
    catalog.add(fromstring('''<MaskVersion Id="MV-0705" ManagementModel="BimM112">
      <HawkConfigurationData><Resources><Resource Name="ApplicationId" Access="remote">
        <Location AddressSpace="SystemProperty" InterfaceObjectRef="6" PropertyID="13" StartAddress="0"/>
        <ResourceType Length="5"/>
      </Resource></Resources></HawkConfigurationData></MaskVersion>'''), source='product', sha256='a'*64)
    asked = []
    async def read(conn, obj, pid, *args):
        asked.append(obj)
        return b'\0\x03' if pid == 1 else bytes.fromhex('0083001520')
    monkeypatch.setattr(device_reader, 'dmp_interface_object_read_r', read)
    profile = catalog.resolve(0x0705)
    assert asyncio.run(device_reader.read_program_version(None, profile)).number == 21
    assert asked == [3, 3]  # MV-0705 ApplicationId: InterfaceObjectRef 3, product object 6 is ignored
    assert len(profile.product_deviations) == 1


def test_unknown_mask_never_uses_a_known_familys_program_reader(monkeypatch):
    async def forbidden(*args):
        pytest.fail('No reads for an unsupported mask')
    monkeypatch.setattr(device_reader, 'dmp_interface_object_read_r', forbidden)
    with pytest.raises(UnsupportedMask):
        asyncio.run(device_reader.read_program_version(None, 0xFFFF))
