from knxplain.devices.tables import DeviceTables, compare_tables, expected_tables, format_group_address, format_individual_address
from knxplain.devices.masks.system7.schema import parse_memory_tables
from knxplain.devices.masks.system_b.schema import parse_property_tables

# Real bytes read from the Schneider button 1.1.6 (mask 0x07B0)
B_ADDRESSES = bytes.fromhex("0902" "0903" "0904" "1102" "1202" "3201")
B_ASSOCIATIONS = bytes.fromhex("00010001" "00030004" "00020007" "0005000a" "0004000b" "00060012")

# Real bytes read from the MDT actuator 1.1.2 (mask 0x0705), shortened to the used part plus stale bytes
M_ADDRESS = bytes.fromhex("13" "1102" "0800" "0801" "0900" "0901" "0902" "0903" "0904" "0905" "0906" "0907" "0d00" "0d01" "0d02" "0d03" "0d04" "0d05" "0d06" "0d07" "0913" "0914")
M_ASSOCIATION = bytes.fromhex("12" "0300" "0b07" "050c" "0d13" "0618" "0e1f" "0724" "0f2b" "0930" "1137" "043c" "0c43" "0854" "105b" "0a60" "1267" "0190" "0292" "1343" "144f")


def test_formats() -> None:
    assert format_group_address(0x0902) == "1/1/2"
    assert format_group_address(0x3201) == "6/2/1"
    assert format_individual_address(0x1102) == "1.1.2"


def test_property_tables_resolve_links() -> None:
    tables = parse_property_tables(B_ADDRESSES, B_ASSOCIATIONS)
    assert tables.own_address is None
    assert tables.group_addresses == ("1/1/2", "1/1/3", "1/1/4", "2/1/2", "2/2/2", "6/2/1")
    assert tables.links == {(1, "1/1/2"), (4, "1/1/4"), (7, "1/1/3"), (10, "2/2/2"), (11, "2/1/2"), (18, "6/2/1")}


def test_memory_tables_respect_the_count_and_ignore_stale_bytes() -> None:
    tables = parse_memory_tables(M_ADDRESS, M_ASSOCIATION)
    assert tables.own_address == "1.1.2"
    assert len(tables.group_addresses) == 18 and "1/1/19" not in tables.group_addresses
    assert len(tables.links) == 18
    assert {(0, "1/1/0"), (7, "1/5/0"), (144, "1/0/0"), (146, "1/0/1")} <= tables.links


def test_links_with_unknown_address_index_are_dropped() -> None:
    tables = parse_property_tables(bytes.fromhex("0902"), bytes.fromhex("00050001"))
    assert tables.links == frozenset()


def test_compare_reports_both_directions() -> None:
    actual = DeviceTables(None, ("1/1/1",), frozenset({(1, "1/1/1"), (2, "1/1/9")}))
    expected = DeviceTables("1.1.2", ("1/1/1",), frozenset({(1, "1/1/1"), (3, "1/1/1")}))
    diff = compare_tables(actual, expected)
    assert diff.missing_in_device == ((3, "1/1/1"),)
    assert diff.extra_in_device == ((2, "1/1/9"),)
    assert not diff.matches
    assert compare_tables(expected, expected).matches


def test_expected_tables_from_project_dump() -> None:
    from conftest import RAW

    tables = expected_tables(RAW, "d956304dff2b56398d1da7d0929d43d1")
    assert tables.links == {(4, "1/1/1")}
    assert tables.group_addresses == ("1/1/1",)
